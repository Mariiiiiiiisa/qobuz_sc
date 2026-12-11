import re
import os
import shutil
import tempfile

import requests
import logging

import metadata
from qobuz_decrypt import FileUrlDecryptor
from settings import load_settings

from exceptions import DecryptError, DownloadError, MetadataError

# 负责下载音频文件

# 统一超时（秒）：(连接超时, 读取超时)。原代码只有 FLAC 分支写了 timeout，其它地方都没有


def remove_partial(path):
    """删除半截文件。

    原代码失败时会把写了一半的文件直接留在目标路径上，下次运行不会重下，
    播放器里就是一首坏歌。这里统一清理。
    """
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        logging.warning('清理临时文件失败：%s', path)


class Downloader:
    def __init__(self):
        setting = load_settings()
        self.path = setting['path']  # 下载路径
        self.timeout = (10, 60)
        self.chunk_size = 1024 * 1024

    def download_track(self, track_data, file_data, session_infos=None):  # 这里是file/url的下载函数
        """走 file/url 端点下载加密 fMP4，解密后落盘为标准 FLAC。

        session_infos 来自 DataGet.session_infos（即 session/start 返回的 infos），
        必须和本次 file/url 响应配对，否则 HKDF 派生出的 session key 解不开 key。
        """
        logging.info('开始检测音轨')
        # === 修改后：下载 -> 解包 key -> 逐帧 AES-CTR -> 拼 FLAC ===
        if not session_infos:
            raise DownloadError(
                '缺少 session/start 的 infos，无法解密 file/url 音频；'
                '请先调用 DataGet.get_file_url()，再传入 DataGet.session_infos'
            )
        if not isinstance(file_data, dict):
            raise DownloadError(f'file/url 响应结构异常：{type(file_data).__name__}')

        url = file_data.get('url_template')
        key = file_data.get('key')
        n_segments = file_data.get('n_segments')

        if not url or '$SEGMENT$' not in url:
            raise DownloadError(f'接口没有返回合法的分段地址模板（track={track_data.get("track_title")}）')
        if not key:
            raise DownloadError('接口没有返回解密用的 key 字段')
        try:
            n_segments = int(n_segments)
        except (TypeError, ValueError) as exc:
            raise DownloadError(f'无法解析分段数量 n_segments={n_segments!r}') from exc
        if n_segments <= 0:
            raise DownloadError(f'分段数量非法：{n_segments}')

        sampling_rate = file_data.get('sampling_rate')  # 实际采样率
        bits_depth = file_data.get('bits_depth')  # 实际位深
        if track_data.get('restrictions') or file_data.get('restrictions'):
            logging.info(f"检测到音质降级，实际音质为{bits_depth}-Bit, {sampling_rate}Hz")
        else:
            logging.info(f"检测为最高音质，{bits_depth}-Bit, {sampling_rate}Hz")

        track_title = modify_title(track_data.get('track_title'), track_data)
        album_title = safe_name(track_data.get('album_title')) or 'Unknown Album'
        dir_path = os.path.join(self.path, album_title)
        try:
            os.makedirs(dir_path, exist_ok=True)
        except OSError as exc:
            raise DownloadError(f'创建专辑目录失败：{dir_path}（{exc}）') from exc

        # file/url 的音频是 fMP4 封装，真实格式以 init box 里的头为准
        # 分段和临时文件都放在专辑目录下的隐藏临时目录，成功后整体删除
        tmp_dir = tempfile.mkdtemp(prefix='.qobuz_fileurl_', dir=dir_path)
        path = None
        part_path = None
        try:
            # 1) 下载 s=0..n_segments（s=0 是 init 块，1..n 是媒体段）
            for index in range(0, n_segments + 1):
                seg_path = os.path.join(tmp_dir, f's{index:02d}.bin')
                segment_url = url.replace('$SEGMENT$', str(index))
                self.download_to_file(segment_url, seg_path)
            logging.info('分段下载完成，共 %d 段', n_segments + 1)

            # 2) 派生 session key、解包 content key
            decryptor = FileUrlDecryptor(session_infos)
            content_key = decryptor.unwrap_key(key)

            with open(os.path.join(tmp_dir, 's00.bin'), 'rb') as file:
                init_data = file.read()
            init_info = decryptor.parse_init_segment(init_data)

            # 3) 一致性校验：防止 session 和 file/url 响应配错
            api_key_id = str(file_data.get('key_id') or '').replace('-', '').lower()
            if api_key_id and init_info['key_id'] and api_key_id != init_info['key_id']:
                raise DecryptError(
                    f'key_id 不一致：接口={api_key_id}，init box={init_info["key_id"]}'
                )
            if len(init_info['segments']) != n_segments:
                raise DecryptError(
                    f'分段表数量 {len(init_info["segments"])} 与 n_segments={n_segments} 不一致'
                )
            api_samples = file_data.get('n_samples')
            if api_samples is not None:
                try:
                    api_samples = int(api_samples)
                except (TypeError, ValueError):
                    api_samples = None
                if api_samples is not None and api_samples != init_info['samples_count']:
                    logging.warning(
                        '采样数不一致：接口=%s，init box=%s',
                        api_samples, init_info['samples_count']
                    )

            # 4) 真实格式：init box 的头以 "fLaC" 开头才还原成 .flac
            is_flac = init_info['flac_header'][:4] == b'fLaC'
            suffix = '.flac' if is_flac else '.m4a'
            path = os.path.join(dir_path, f'{track_title}{suffix}')
            part_path = f'{path}.part'

            # 5) 逐段解密并直接写入 .part
            stats = {'frames': 0, 'encrypted': 0, 'plain': 0}
            with open(part_path, 'wb') as out_file:
                if is_flac:
                    out_file.write(init_info['flac_header'])  # 460 字节的 fLaC 头
                else:
                    out_file.write(init_data)  # 非 FLAC 时保留完整 fMP4 头

                for index in range(1, n_segments + 1):
                    seg_path = os.path.join(tmp_dir, f's{index:02d}.bin')
                    with open(seg_path, 'rb') as file:
                        data = file.read()
                    decrypted, seg_stats = decryptor.decrypt_segment(data, content_key)
                    for name in stats:
                        stats[name] += seg_stats[name]
                    if is_flac:
                        out_file.write(decryptor.extract_mdat(decrypted))
                    else:
                        out_file.write(decrypted)

            os.replace(part_path, path)
            logging.info(
                '解密完成：共 %d 帧（加密 %d，明文 %d）',
                stats['frames'], stats['encrypted'], stats['plain']
            )
        except DecryptError as exc:
            remove_partial(part_path or '')
            raise DownloadError(f'解密失败：{path or track_title}（{exc}）') from exc
        except OSError as exc:
            remove_partial(part_path or '')
            raise DownloadError(f'写入文件失败：{path or track_title}（{exc}）') from exc
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        # 5) 写入标签
        if is_flac:
            try:
                metadata.tag_flac(track_data=track_data, track_path=path)
            except MetadataError as exc:
                remove_partial(path)
                raise DownloadError(f'写入元数据失败，已删除可能不完整的文件：{path}（{exc}）') from exc
        else:
            logging.warning('非 FLAC 的 file/url 音频暂不写入标签：%s', path)

        logging.info('音频文件下载完成：%s', path)
        return path

    def download_music(self, track_data, file_data):  # 这里是track/getFileUrl端口的下载函数
        logging.info('开始检测音轨')

        quality = file_data.get('format_id')

        sampling_rate = file_data.get('sampling_rate')  # 实际采样率
        bit_depth = file_data.get('bit_depth')  # 实际位深

        track_title = modify_title(track_data.get('track_title'), track_data)
        album_title = safe_name(track_data.get('album_title'))
        if not album_title:
            logging.warning('专辑名为空，统一放入 Unknown Album 目录')
            album_title = 'Unknown Album'

        dir_path = os.path.join(self.path, f"{album_title}")
        # 原始写法没考虑目录创建失败（盘符不存在、只读盘、无权限）
        try:
            os.makedirs(dir_path, exist_ok=True)
        except OSError as exc:
            raise DownloadError(f'创建专辑目录失败：{dir_path}（{exc}）') from exc

        restriction = track_data.get('restrictions')
        if restriction:
            logging.info(f"检测到音质降级，实际最高音质为{bit_depth}-Bit, {sampling_rate}kHz")
        else:
            logging.info(f"检测为最高音质，{bit_depth}-Bit, {sampling_rate}kHz")

        url = file_data.get('url')
        if not url:
            raise DownloadError(f'接口没有返回音频地址（track={track_data.get("track_title")}）')

        # === 原始实现（保留备查）：quality 为 None 时 `quality > 5` 直接抛 TypeError，
        # 而这个 TypeError 会被上层的 except Exception 当成“下载失败”重试 3 次 ===
        # if quality > 5:
        # === 修改后 ===
        try:
            is_flac = int(quality) > 5
        except (TypeError, ValueError) as exc:
            raise DownloadError(f'无法识别的 format_id：{quality!r}') from exc

        if is_flac:
            logging.info('音频格式为flac')
            path = os.path.join(dir_path, f"{track_title}.flac")
            # === 原始实现（保留备查）：没有 timeout，且直接写目标文件，中断会留下半截 flac ===
            # with open(path, 'wb') as file:
            #     response = requests.get(url, stream=True, timeout=(10, 20))
            #     response.raise_for_status()
            #     for chunk in response.iter_content(chunk_size=1024*1024):
            #         if chunk:
            #             file.write(chunk)
            #     logging.info('音频文件下载完成')
            # metadata.tag_flac(track_data=track_data, track_path=path)
            # === 修改后：原子写入 + 下载失败清理 ===
            self.download_to_file(url, path)
            logging.info('音频文件下载完成')

            # === 原始实现（保留备查）：打标签失败时抛出的是 mutagen 的原始异常 ===
            # === 修改后：转成 DownloadError，让上层按“下载失败”重试；文件已确认损坏，删除 ===
            try:
                metadata.tag_flac(track_data=track_data, track_path=path)
            except MetadataError as exc:
                remove_partial(path)
                raise DownloadError(f'写入元数据失败，已删除可能不完整的文件：{path}（{exc}）') from exc
        else:
            logging.info('音频格式为mp3')
            path = os.path.join(dir_path, f"{track_title}.mp3")
            # === 原始实现（保留备查）：这一支连 timeout 都没有，和 FLAC 分支不一致 ===
            # with open(path, 'wb') as file:
            #     response = requests.get(url, stream=True)
            #     response.raise_for_status()
            #     for chunk in response.iter_content(chunk_size=1024 * 1024):
            #         if chunk:
            #             file.write(chunk)
            # logging.info('音频文件下载完成')
            # metadata.tag_mp3(track_data=track_data, track_path=path)
            # === 修改后 ===
            self.download_to_file(url, path)
            logging.info('音频文件下载完成')
            try:
                metadata.tag_mp3(track_data=track_data, track_path=path)
            except MetadataError as exc:
                remove_partial(path)
                raise DownloadError(f'写入元数据失败，已删除可能不完整的文件：{path}（{exc}）') from exc

    def download_to_file(self, url, dest_path):
        """把 url 的内容下载到 dest_path。

        先写 dest_path + '.part'，全部写完后用 os.replace 原子改名；
        任何一步失败都会删除 .part，不会留下“看起来是成品”的半截文件。
        """
        tmp_path = f'{dest_path}.part'
        try:
            response = requests.get(url, stream=True, timeout=self.timeout)
            response.raise_for_status()
            with open(tmp_path, 'wb') as file:
                for chunk in response.iter_content(chunk_size=self.chunk_size):
                    if chunk:
                        file.write(chunk)
            os.replace(tmp_path, dest_path)
        except requests.exceptions.Timeout as exc:
            remove_partial(tmp_path)
            raise DownloadError(f'下载超时：{dest_path}') from exc
        except requests.exceptions.RequestException as exc:
            remove_partial(tmp_path)
            raise DownloadError(f'下载请求失败：{dest_path}（{exc}）') from exc
        except OSError as exc:
            remove_partial(tmp_path)
            raise DownloadError(f'写入文件失败：{dest_path}（{exc}）') from exc
        except Exception as exc:
            # 兜底：任何未预期异常都要保证临时文件被清掉，避免污染目录
            remove_partial(tmp_path)
            raise DownloadError(f'下载过程中出现未预期异常：{dest_path}（{exc!r}）') from exc


def modify_title(title, track_data):  # 修改文件名称
    illegal_chars = r'[<>:"/\\|?*\n\r\t]'
    if not isinstance(title, str) or not title.strip():
        logging.warning('曲名为空或类型异常（%r），使用占位名', title)
        title = 'Unknown Title'

    file_name = re.sub(illegal_chars, ' ', title)
    file_name = re.sub(r' {2,}', ' ', file_name).strip().rstrip('. ')  # 去掉多余空格和结尾的点（Windows 不允许）
    if not file_name:
        file_name = 'Unknown Title'

    version = track_data.get('version')
    if version and (version not in file_name):
        logging.info('检测到版本标识')
        version = re.sub(illegal_chars, ' ', str(version)).strip()
        return f"{file_name} ({version})"
    return file_name


def safe_name(name):
    if not isinstance(name, str):
        return ''
    return re.sub(r'[\\/:*?"<>|\r\n\t]', "-", name).strip().rstrip(". ")
