"""Qobuz file/url 端口（profile=qbz-1）的音频解密模块。

背景
----
track/getFileUrl 返回的是可直接下载的裸 FLAC/MP3；而 file/url 返回的是
**加密的 fMP4 分段**，响应里带三个关键字段：

    key     : "qbz-1.<被包裹的内容密钥>.<AES-CBC 的 IV>"
    key_id  : 内容密钥的索引（UUID），同时写在首个分段的 init box 里
    blob    : 播放上报用的凭据，**与解密无关**，本模块不使用

密钥是两层结构：

    1. session/start 返回 infos = "<base64url salt>.<base64url info>"
       用 HKDF-SHA256(salt, info, IKM) 派生 16 字节 session key（AES-CBC-128）。
       IKM 是 bundle.js 里的固定常量，不随会话变化。

    2. 用 session key 对 key 的第 2 段做 AES-CBC 解密（IV 是第 3 段），
       去掉 PKCS#7 填充后得到 16 字节 **内容密钥**（AES-CTR-128）。

媒体结构
--------
    s=0            : ftyp + uuid(c7c75df0...) + moov
                     uuid 这个 box 是 init box，依次存放：
                     track_id / file_id / sample_rate / bits / channels /
                     总采样数 / FLAC 头（以 "fLaC" 开头）/ key_id / 分段表

    s=1..n_segments: styp + uuid(3b421292...) + moof + mdat
                     uuid 这个 box 是 segment box，存放：
                     mdat 相对偏移 / IV 长度（固定 8） / 帧数 /
                     每帧 16 字节的表项：长度(4) + 未知(2) + flags(2) + IV(8)

                     flags != 0 的帧用 AES-CTR 加密，密钥是上面的内容密钥，
                     计数器 = 8 字节 IV 后补 8 个零字节（即 64 位计数器从 0 开始）。
                     帧数据按表项顺序平铺在 mdat 里，长度之和等于 mdat 负载大小。

组装
----
FLAC 的帧本身是自定界的，所以：

    init box 里的 "fLaC" 头 + 各分段 mdat 负载按顺序拼接 = 标准 .flac

依赖
----
需要 pycryptodome（`pip install pycryptodome`），只用到 AES-CBC 和 AES-CTR。
"""

import base64
import hashlib
import hmac

from exceptions import DecryptError

try:
    from Crypto.Cipher import AES
except ImportError:  # 延迟到真正解密时再报错，避免 import 阶段把整个项目带崩
    AES = None


# bundle.js 里写死的 HKDF 输入密钥（IKM），由种子串 + Europe/Berlin 的 info/extras 拼成
SESSION_IKM = bytes.fromhex('abb21364945c0583309667d13ca3d93a')

# MP4 里两个自定义 uuid box 的标识
INIT_BOX_UUID = bytes.fromhex('c7c75df0fdd951e98fc22971e4acf8d2')
SEGMENT_BOX_UUID = bytes.fromhex('3b42129256f35f75923663b69a1f52b2')

# key 的第一段，和 session/start 的 profile 对应
KEY_PREFIX = 'qbz-1'

# 每个帧表项的固定长度：长度 4 + 未知 2 + flags 2 + IV 8
_FRAME_ENTRY_SIZE = 16


def _b64url_decode(text):
    """base64url -> bytes。Qobuz 的字段不带 '=' 填充，这里补上。"""
    if not isinstance(text, str) or not text:
        raise DecryptError(f'base64url 字段为空或类型错误：{text!r}')
    try:
        return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))
    except (ValueError, TypeError) as exc:
        raise DecryptError(f'base64url 解码失败：{text[:24]!r}...（{exc}）') from exc


def _hkdf_sha256(ikm, salt, info, length):
    """RFC 5869 的 HKDF-SHA256（只实现项目需要的 derive 部分）。"""
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm, block, counter = b'', b'', 1
    while len(okm) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        okm += block
        counter += 1
    return okm[:length]


def _pkcs7_unpad(data):
    """去掉 PKCS#7 填充；填充非法说明密钥或 IV 不对。"""
    if not data:
        raise DecryptError('AES-CBC 解密结果为空，session key 可能不正确')
    pad = data[-1]
    if not 1 <= pad <= 16 or data[-pad:] != bytes([pad]) * pad:
        raise DecryptError(f'PKCS#7 填充非法（末字节 {pad}），session key 或 key 字段不正确')
    return data[:-pad]


def _read_boxes(data):
    """遍历顶层 MP4 box，返回 [(起点, 长度, 类型, 头长度), ...]。"""
    boxes, pos, total = [], 0, len(data)
    while pos + 8 <= total:
        size = int.from_bytes(data[pos:pos + 4], 'big')
        box_type = bytes(data[pos + 4:pos + 8])
        header = 8
        if size == 1:  # 64 位长度
            if pos + 16 > total:
                break
            size = int.from_bytes(data[pos + 8:pos + 16], 'big')
            header = 16
        elif size == 0:  # 一直到文件末尾
            size = total - pos
        if size < header:
            break
        boxes.append((pos, size, box_type, header))
        pos += size
    return boxes


def _find_uuid_box(data, uuid):
    for start, size, box_type, header in _read_boxes(data):
        if box_type == b'uuid' and bytes(data[start + 8:start + 24]) == uuid:
            return start, size, header
    return None


class FileUrlDecryptor:
    """负责 file/url 这一路的密钥派生、解包和逐帧解密。"""

    def __init__(self, session_infos):
        if AES is None:
            raise DecryptError('缺少 pycryptodome，请先执行：pip install pycryptodome')

        # infos 形如 "<base64url salt>.<base64url info>"
        if not isinstance(session_infos, str) or '.' not in session_infos:
            raise DecryptError(f'session infos 格式不正确：{session_infos!r}')
        salt_b64, info_b64 = session_infos.split('.', 1)
        self.session_key = _hkdf_sha256(
            SESSION_IKM, _b64url_decode(salt_b64), _b64url_decode(info_b64), 16
        )

    def unwrap_key(self, key):
        """把响应里的 key 解包成 16 字节 AES-CTR 内容密钥。"""
        if not isinstance(key, str):
            raise DecryptError(f'key 字段类型错误：{type(key).__name__}')
        parts = key.split('.')
        if len(parts) != 3 or parts[0] != KEY_PREFIX:
            raise DecryptError(f'key 结构不是 {KEY_PREFIX}.<密钥>.<IV>：{key[:16]!r}...')

        wrapped = _b64url_decode(parts[1])
        iv = _b64url_decode(parts[2])
        if len(iv) != 16:
            raise DecryptError(f'key 的 IV 长度应为 16 字节，实际 {len(iv)}')
        if not wrapped or len(wrapped) % 16:
            raise DecryptError(f'被包裹的密钥长度不合法：{len(wrapped)} 字节')

        plain = AES.new(self.session_key, AES.MODE_CBC, iv).decrypt(wrapped)
        content_key = _pkcs7_unpad(plain)
        if len(content_key) != 16:
            raise DecryptError(f'解包后的内容密钥应为 16 字节，实际 {len(content_key)}')
        return content_key

    def parse_init_segment(self, data):
        """解析 s=0 的 init box，返回音轨参数、FLAC 头和分段表。"""
        found = _find_uuid_box(data, INIT_BOX_UUID)
        if not found:
            raise DecryptError('第 0 段里没有找到 init box（uuid=c7c75df0...）')
        start, size, _ = found

        p = start + 28  # box 头 24 字节 + 4 字节重复长度
        try:
            track_id = int.from_bytes(data[p:p + 4], 'big'); p += 4
            file_id = int.from_bytes(data[p:p + 4], 'big'); p += 4
            sample_rate = int.from_bytes(data[p:p + 4], 'big'); p += 4
            bits_depth = data[p]; p += 1
            channels = data[p]; p += 1
            p += 2  # 2 字节保留
            samples_count = int.from_bytes(data[p:p + 6], 'big'); p += 6

            header_len = int.from_bytes(data[p:p + 2], 'big'); p += 2
            flac_header = bytes(data[p:p + header_len]); p += header_len

            key_id_len = data[p]; p += 1
            key_id = bytes(data[p:p + key_id_len]).hex(); p += key_id_len

            segment_count = int.from_bytes(data[p:p + 2], 'big'); p += 2
            segments = []
            for _ in range(segment_count):
                length = int.from_bytes(data[p:p + 4], 'big'); p += 4
                seg_samples = int.from_bytes(data[p:p + 4], 'big'); p += 4
                segments.append((length, seg_samples))
        except IndexError as exc:
            raise DecryptError('init box 长度不足，分段结构可能已变化') from exc

        if p > start + size:
            raise DecryptError(f'init box 解析越界：已读到 {p}，box 结束于 {start + size}')

        return {
            'track_id': track_id,
            'file_id': file_id,
            'sample_rate': sample_rate,
            'bits_depth': bits_depth,
            'channels': channels,
            'samples_count': samples_count,
            'flac_header': flac_header,
            'key_id': key_id,
            'segments': segments,
        }

    def decrypt_segment(self, data, content_key):
        """解密一个媒体分段，返回 (解密后的 bytes, 统计信息)。"""
        found = _find_uuid_box(data, SEGMENT_BOX_UUID)
        if not found:
            raise DecryptError('媒体分段里没有找到 segment box（uuid=3b421292...）')
        start, size, _ = found

        buf = bytearray(data)
        try:
            data_offset = start + int.from_bytes(buf[start + 28:start + 32], 'big')
            iv_len = buf[start + 32]
            frame_count = int.from_bytes(buf[start + 33:start + 36], 'big')
        except IndexError as exc:
            raise DecryptError('segment box 头部长度不足') from exc

        if not 1 <= iv_len <= 15:
            raise DecryptError(f'帧 IV 长度异常：{iv_len}（应在 1-15 之间）')

        p = start + 36
        cursor = data_offset
        encrypted = plain = 0

        for _ in range(frame_count):
            if p + 8 + iv_len > len(buf) or cursor + 4 > len(buf):
                raise DecryptError('帧表或帧数据越界，分段结构可能已变化')
            length = int.from_bytes(buf[p:p + 4], 'big')
            p += 6  # 跳过 2 字节未知字段
            flags = int.from_bytes(buf[p:p + 2], 'big')
            p += 2
            iv = bytes(buf[p:p + iv_len])
            p += iv_len

            if cursor + length > len(buf):
                raise DecryptError(f'帧数据越过文件末尾：offset={cursor}, length={length}')

            if flags:
                # 计数器 = IV 后补零到 16 字节；nonce 为 8 字节时 pycryptodome
                # 自动使用 8 字节大端计数器，正好对应 WebCrypto 的 length=64
                buf[cursor:cursor + length] = AES.new(
                    content_key, AES.MODE_CTR, nonce=iv, initial_value=0
                ).decrypt(bytes(buf[cursor:cursor + length]))
                encrypted += 1
            else:
                plain += 1
            cursor += length

        return bytes(buf), {
            'frames': frame_count,
            'encrypted': encrypted,
            'plain': plain,
            'data_end': cursor,
        }

    @staticmethod
    def extract_mdat(data):
        """取出分段里 mdat 的负载（不含 8 字节 box 头）。"""
        for start, size, box_type, header in _read_boxes(data):
            if box_type == b'mdat':
                return bytes(data[start + header:start + size])
        raise DecryptError('分段里没有找到 mdat')


def decrypt_track(segments, session_infos, key):
    """一次性解密整条音轨（分段已在内存里时使用）。

    segments: {0: bytes, 1: bytes, ...}
    返回: (flac_bytes, init_info, stats)
    """
    decryptor = FileUrlDecryptor(session_infos)
    content_key = decryptor.unwrap_key(key)
    init_info = decryptor.parse_init_segment(segments[0])

    stats = {'frames': 0, 'encrypted': 0, 'plain': 0}
    parts = [init_info['flac_header']]
    for index in range(1, len(segments)):
        decrypted, seg_stats = decryptor.decrypt_segment(segments[index], content_key)
        for name in stats:
            stats[name] += seg_stats[name]
        parts.append(decryptor.extract_mdat(decrypted))
    return b''.join(parts), init_info, stats
