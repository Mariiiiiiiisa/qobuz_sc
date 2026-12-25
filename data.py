import time
import json
import hashlib

import logging
import requests
from urllib.parse import urljoin

from bundle import Bundle
from settings import load_settings

from exceptions import (
    ApiResponseError,
    AuthError,
    ConfigError,
    HttpError,
    InvalidSecretError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    ServerError,
)
# 这个文件主要获取访问各端口的载荷参数

_BASE_URL = "https://play.qobuz.com"

# 统一超时（秒）：(连接超时, 读取超时)。
# 原代码所有请求都没有 timeout，代理卡住时进程会永久挂起。

logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s - %(levelname)s: %(message)s')


def check_response(response, endpoint):
    """把 HTTP 状态码翻译成项目内的异常。

    原代码统一用 response.raise_for_status()，抛出来的是 requests.HTTPError，
    和项目自己的异常体系对不上，调用方想区分“token 过期”“触发风控”“服务端 5xx”全做不到。
    """
    status = response.status_code
    if status < 400:
        return

    try:
        body = response.text[:300]
    except Exception:
        # 极端情况下读取响应体也可能失败（连接被重置等），不能让错误处理本身再抛异常
        body = ''

    if status in (401, 403):
        raise AuthError(
            f'{endpoint} 鉴权失败（HTTP {status}）：user_auth_token 可能已过期，或账号会员权限不足。{body}'
        )
    if status == 404:
        raise NotFoundError(f'{endpoint} 资源不存在（HTTP 404）：{body}')
    if status == 429:
        retry_after = response.headers.get('Retry-After')
        try:
            retry_after = int(retry_after) if retry_after else None
        except (TypeError, ValueError):
            retry_after = None
        raise RateLimitError(f'{endpoint} 请求过于频繁（HTTP 429）：{body}', retry_after=retry_after)
    if 500 <= status < 600:
        raise ServerError(f'{endpoint} 服务端错误（HTTP {status}），可稍后重试：{body}')
    raise HttpError(f'{endpoint} 请求失败（HTTP {status}）：{body}')


class DataGet:
    def __init__(self, model):
        self.setting = load_settings()
        self.model = model  # === 新增：记录模式，用于区分报错文案 / 是否需要抓取 bundle ===
        self.email = self.setting['email']
        self.password = self.setting['password']
        self.format_id = self.setting['format_id']
        self.bundle = Bundle() if model != 'b' else None
        self.credentials_source = None  # === 新增：记录凭据来源（config / bundle），用于按来源给出报错提示 ===
        self.app_id = None
        self.secrets = None
        self.profile = None
        self.user_auth_token = None  # 由于技术原因，目前该对象只能手动获取
        self.select_token(model)
        self.time_out = (10, 60)
        self.session = requests.session()
        self.api_port = 'https://www.qobuz.com/api.json/0.2/'
        self.sec = None  # secrets里面的参数还需要测试，这里先设None占位

        # === 新增：file/url 解密需要 session/start 返回的 infos（HKDF 的 salt/info） ===
        self.session_infos = None
        self.session.headers.update(
            {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36',
                'X-App-Id': self.app_id,
                "Content-Type": "application/json;charset=UTF-8",
                'X-User-Auth-Token': self.user_auth_token,
                'Referer': 'https://play.qobuz.com/',
                'Origin': 'https://play.qobuz.com/',
            }
        )  # 更新请求头
        self.cfg_setup()  # 筛选出有效secret

    def select_token(self, model):
        if model == 'a':
            # === 新增：从模式 b 回退到模式 a 时 self.bundle 可能尚未创建 ===
            if self.bundle is None:
                self.bundle = Bundle()
            self.user_auth_token = self.setting.get('user_auth_token')
            self.app_id = self.bundle.get_app_id()
            self.secrets = self.bundle.get_secrets()
            self.profile = self.bundle.get_profile()
            self.credentials_source = 'bundle'

        elif model == 'b':
            # token = self.setting.get('another_user_auth_token', '').strip()  # 原写法：值为 None 时 .strip() 报错
            token = (self.setting.get('another_user_auth_token') or '').strip()
            if token:
                app_id = (self.setting.get('app_id') or '').strip()
                secret = (self.setting.get('secrets') or '').strip()
                if not app_id and not secret:
                    self.user_auth_token = token
                    if self.bundle is None:
                        self.bundle = Bundle()
                    self.app_id = self.bundle.get_app_id()
                    self.secrets = self.bundle.get_secrets()
                    self.profile = self.bundle.get_profile()
                    self.credentials_source = 'bundle'
                    return
                if not app_id or not secret:
                    missing = []
                    if not app_id:
                        missing.append('account.app_id')
                    if not secret:
                        missing.append('account.secrets')
                    raise ConfigError(
                        f'模式2 配置不完整：{"、".join(missing)}；'
                        f'app_id 和 secrets 必须同时填写（两者都留空则回退使用 bundle.js 的网页凭据）'
                    )
                if not app_id.isdigit():
                    raise ConfigError(f'config.cfg 字段非法：account.app_id={app_id!r}（应为纯数字的 Qobuz app_id）')
                self.user_auth_token = token
                self.app_id = str(app_id)
                self.secrets = {'config': secret}
                self.profile = 'qbz-1'
                self.credentials_source = 'config'
            if not token:
                self.select_token(model='a')

    def api_call(self, endpoint, model, **kwargs):
        if endpoint == 'session/start':
            unix = int(time.time())
            self.session.headers.update({"Content-Type": "application/json;charset=UTF-8"})
            r_sig = 'sessionstartprofile{}{}{}'.format(self.profile, unix, self.sec)
            r_sig_hashed = hashlib.md5(r_sig.encode('utf-8')).hexdigest()
            params = {
                'profile': self.profile,
                'request_ts': unix,
                'request_sig': r_sig_hashed
            }
            data = None
        elif endpoint == 'album/get':
            self.session.headers.update({"Content-Type": "application/json;charset=UTF-8"})
            params = {
                'album_id': kwargs.get('album_id'),
                # 'offset': 0,  # 原始实现：固定从 0 开始，超过 limit 的曲目无法分页
                'offset': kwargs.get('offset', 0),  # 修改后：支持传入分页偏移量
                'limit': 150,
                'extras': 'track_ids,albumsFromSameArtist'
            }
            data = None
        elif endpoint == 'track/getList':
            self.session.headers.update({"Content-Type": "application/json;charset=UTF-8"})
            params = {
                'tracks_id': [kwargs.get('track_id')]
            }
            data = None
        elif endpoint == 'file/url':  # 这个端口目前弃用
            unix = int(time.time())
            self.session.headers.update({"Content-Type": "application/json;charset=UTF-8"})
            r_sig = 'fileurlformat_id{}intentstreamtrack_id{}{}{}'.format(kwargs.get('format_id'), kwargs.get('track_id'), unix, self.sec)
            r_sig_hashed = hashlib.md5(r_sig.encode('utf-8')).hexdigest()
            params = {
                'track_id': kwargs.get('track_id'),
                'format_id': kwargs.get('format_id'),  # 这个format_id的值是字符串类型
                'intent': 'stream',
                'request_ts': unix,
                'request_sig': r_sig_hashed
            }
            data = None
        elif endpoint == 'track/getFileUrl':
            unix = int(time.time())
            self.session.headers.update({"Content-Type": "application/json;charset=UTF-8"})
            r_sig = 'trackgetFileUrlformat_id{}intentstreamtrack_id{}{}{}'.format(kwargs.get('format_id'), kwargs.get('track_id'), unix, self.sec)
            r_sig_hashed = hashlib.md5(r_sig.encode('utf-8')).hexdigest()
            params = {
                'track_id': kwargs.get('track_id'),
                'format_id': kwargs.get('format_id'),  # 这个format_id的值是字符串类型
                'intent': 'stream',
                'request_ts': unix,
                'request_sig': r_sig_hashed
            }
            data = None
        elif endpoint == 'favorite/getUserFavoriteIds':  # 抓取账号的favorite内容
            params = None
            data = None

        elif endpoint == 'favorite/delete':  # 从收藏当中删除专辑
            self.session.headers.update({"Content-Type": "application/json;charset=UTF-8"})
            params = {
                'track_ids': kwargs.get('track_id', None),
                'album_ids': kwargs.get('album_id', None),
                'artist_ids': None,
                'label_ids': None,
                'award_ids': None
            }
            data = None
        elif endpoint == 'favorite/create':  # 将音轨添加为收藏
            self.session.headers.update({"Content-Type": "application/json;charset=UTF-8"})
            params = {
                'track_ids': kwargs['track_id'],
                'album_ids': None,
                'artist_ids': None,
                'label_ids': None,
                'award_ids': None
            }
            data = None
        elif endpoint == 'meta/getList':  # 获取收藏音轨的专辑信息
            # 注意请求头中的Content-Type，意味着服务器需要什么类型的数据。这里说明表单数据需要json文本，因此data不能裸传，需要包成json对象
            self.session.headers.update({'Content-Type': 'text/plain;charset=UTF-8'})
            data = json.dumps({
                'tracks_id': kwargs.get('tracks_id', []),
                'albums_id': [],
                'artists_id': [],
                'playlists_id': [],
                'labels_id': [],
                'awards_id': []
            })
            params = None
        else:
            params = kwargs
            data = kwargs
        logging.info('开始请求，请求端口 %s', endpoint)
        try:
            if model == 'post':
                # 这里注意params和data的差异：params可以理解为在url这个头上做文章，而data是身体，传递的是表单数据
                response = self.session.post(
                    urljoin(self.api_port, endpoint), params=params, data=data, timeout=self.time_out
                )
            elif model == 'get':
                response = self.session.get(
                    urljoin(self.api_port, endpoint), params=params, timeout=self.time_out
                )
            else:
                # 原代码这里什么都不做，函数会隐式返回 None，调用方拿到 None 之后才在别处报 TypeError
                raise ValueError(f'不支持的请求方法：{model}（应为 get 或 post）')
        except requests.exceptions.Timeout as exc:
            raise NetworkError(f'{endpoint} 请求超时，请检查网络/代理是否可用', retryable=True) from exc
        except requests.exceptions.ConnectionError as exc:
            raise NetworkError(f'{endpoint} 连接失败，请检查网络/代理：{exc}', retryable=True) from exc
        except requests.exceptions.RequestException as exc:
            raise NetworkError(f'{endpoint} 请求异常：{exc}', retryable=False) from exc

        check_response(response, endpoint)

        try:
            return response.json()
        except ValueError as exc:
            # requests>=2.27 的 JSONDecodeError 是 ValueError 的子类，这里一网打尽
            raise ApiResponseError(
                f'{endpoint} 返回的不是合法 JSON（HTTP {response.status_code}），'
                f'可能是代理返回了拦截页：{response.text[:200]!r}'
            ) from exc

    def get_session_start(self):
        result = self.api_call(endpoint='session/start', model='post')  # 返回json
        # === 原始实现（保留备查）：直接 result.get('session_id')，
        # 接口没返回 session_id 时会把 None 塞进请求头，后续请求全部莫名 401 ===
        # self.session.headers.update({'X-Session-id': result.get('session_id')})
        # === 修改后 ===
        session_id = (result or {}).get('session_id')
        if not session_id:
            raise ApiResponseError('session/start 响应里没有 session_id')
        self.session.headers.update({'X-Session-id': session_id})

        # === 新增：保存 infos，供 qobuz_decrypt.FileUrlDecryptor 派生 session key ===
        # infos 形如 "<base64url salt>.<base64url info>"，每次 session/start 都会变，
        # 所以必须和紧随其后的 file/url 响应配对使用。
        self.session_infos = (result or {}).get('infos')
        if not self.session_infos:
            raise ApiResponseError('session/start 响应里没有 infos，无法解密 file/url 音频')
        return result

    def get_album_data(self, album_id):
        # === 原始实现（保留备查）：只取第一页（limit=150），曲目超过 150 首的专辑会漏歌 ===
        # return self.api_call(endpoint='album/get', model='get', album_id=album_id)
        # === 修改后：如果 tracks.total 大于已返回数量，自动按 offset 拉取剩余曲目并合并 ===
        first_page = self.api_call(endpoint='album/get', model='get', album_id=album_id, offset=0)
        tracks = (first_page or {}).get('tracks')
        if not isinstance(tracks, dict) or not isinstance(tracks.get('items'), list):
            return first_page
        items = list(tracks['items'])
        total = tracks.get('total')
        offset = len(items)
        while isinstance(total, int) and offset < total and items:
            page_data = self.api_call(endpoint='album/get', model='get', album_id=album_id, offset=offset)
            page_tracks = (page_data or {}).get('tracks') or {}
            page_items = page_tracks.get('items') or []
            if not page_items:
                logging.warning('专辑 %s 分页返回为空，停止拉取（已获取 %d/%s 首）', album_id, len(items), total)
                break
            items.extend(page_items)
            offset = len(items)
        tracks['items'] = items
        tracks['offset'] = 0
        return first_page

    def get_meta_data(self, track_id):
        return self.api_call(endpoint='track/getList', model='post', track_id=track_id)

    def get_file_url(self, track_id, format_id):
        # === 修改后：解密逻辑已补齐，见 qobuz_decrypt.py；下载见 Downloader.download_track ===
        # 注意：file/url 返回的是加密 fMP4，必须配合 session/start 的 infos 才能解密，
        # 因此这里先 get_session_start()，并把 infos 存到 self.session_infos。
        self.get_session_start()
        return self.api_call(endpoint='file/url', model='get', track_id=track_id, format_id=format_id)

    def track_get_file_url(self, track_id, format_id):
        return self.api_call(endpoint='track/getFileUrl', model='get', track_id=track_id, format_id=format_id)

    def get_favorite_data(self):
        return self.api_call(endpoint='favorite/getUserFavoriteIds', model='get')

    def delete_album(self, album_id):
        return self.api_call(endpoint='favorite/delete', model='post', album_id=album_id)

    def delete_track(self, track_id):
        return self.api_call(endpoint='favorite/delete', model='post', track_id=track_id)

    def create_track(self, track_id):
        return self.api_call(endpoint='favorite/create', model='post', track_id=track_id)

    def get_track_list(self, tracks_id):
        return self.api_call(endpoint='meta/getList', model='post', tracks_id=tracks_id)

    # secrets要过这个测试例子进行筛选
    def test_secret(self):
        # === 原始实现（保留备查）：用 except Exception 把所有异常都当成“secret 无效”，
        # 于是代理挂了也会被记成“无效 secret”，最后报错方向完全错；
        # 而且 return logging.info(...) 返回的是 None，可读性很差 ===
        # try:
        #     self.api_call(endpoint="session/start", model='post')
        #     return True
        # except Exception:
        #     return logging.info('无效secret')
        # === 修改后：只有鉴权类错误才判定“secret 无效”，网络问题直接上抛 ===
        try:
            self.api_call(endpoint="session/start", model='post')
            return True
        # === 原始实现（保留备查）：把 401/403（AuthError）和 400（HttpError）都当成 secret 无效 ===
        # except (AuthError, HttpError):
        #     # 401/403/400：这类响应对应的才是“这个 secret 不对”
        #     logging.info('无效secret（session/start 被拒绝）')
        #     return False
        # === 修改后：400（HttpError）才是 request_sig/secret 错误；
        # 401/403（AuthError）说明签名已经通过，只是账号 token 被拒绝（非会员账号、token 过期、
        # token 与 app_id 不匹配等），不能据此判定 secret 无效，
        # 否则非会员账号会把所有 secret 全部误判掉，导致程序无法继续执行 ===
        except AuthError as exc:
            logging.warning('session/start 签名已通过但账号鉴权失败，保留当前 secret：%s', exc)
            return True
        except HttpError as exc:
            # === 修改后：只有 body 明确是 request_sig 校验失败的 400 才判定 secret 无效；
            # 其它 400（例如账号状态 / 会员限制等原因）不能说明 secret 错误，保留当前 secret ===
            # logging.info('无效secret（session/start 被拒绝：%s）', exc)
            # return False
            if 'signature' in str(exc).lower():
                logging.info('无效secret（session/start 签名被拒绝：%s）', exc)
                return False
            logging.warning('session/start 返回非签名类 400，保留当前 secret：%s', exc)
            return True
        except ApiResponseError as exc:
            # 返回的不是 JSON，通常是代理/风控返回了 HTML 拦截页，这种情况继续试其它 secret 也没用
            # === 原始实现（保留备查）：返回 False 会让上层误报为 InvalidSecretError，提示去改 bundle 正则 ===
            # logging.warning('session/start 返回内容异常：%s', exc)
            # return False
            # === 修改后：非 JSON 属于响应/代理异常，直接上抛真实原因 ===
            raise
        except (NetworkError, ServerError, RateLimitError):
            # 网络/服务端问题不能说明 secret 无效，继续遍历只会白白多发几次请求
            raise

    def cfg_setup(self):
        # === 原始实现（保留备查）：循环每次覆盖 self.sec，全部 secret 都无效时 self.sec
        # 仍然不是 None，所以 `if self.sec is None` 永远不成立，InvalidSecretError 几乎不会触发；
        # 另外 `if not secret` 检查的是 key（时区名）而不是 value ===
        # for secret in self.secrets:
        #     # Falsy secrets
        #     self.sec = self.secrets.get(secret)
        #     if not secret:
        #         continue
        #
        #     if self.test_secret():  # 如果成功直接break
        #         break
        #
        # if self.sec is None:
        #     raise InvalidSecretError('没有有效secret，请重试程序')
        # === 修改后：显式记录“是否找到可用 secret” ===
        valid = False
        tried = 0
        for name, value in self.secrets.items():
            if not value:
                logging.debug('跳过空 secret：%s', name)
                continue
            tried += 1
            self.sec = value
            if self.test_secret():  # 如果成功直接break
                valid = True
                logging.info('使用 secret：%s', name)
                break

        if not valid:
            self.sec = None
            # === 原始实现（保留备查）：不管模式 a 还是模式 b，都把失败归因到 bundle.js 结构变化 ===
            # raise InvalidSecretError(
            #     f'尝试了 {tried} 个 secret 全部无效：'
            #     f'请先确认代理可用；若代理正常，说明 bundle.js 结构已变化，需要更新 bundle.py 里的正则'
            # )
            # === 修改后：按模式及凭据来源给出对应提示 ===
            if self.model == 'b' and self.credentials_source == 'config':
                raise InvalidSecretError(
                    f'模式2 自定义凭据校验失败（尝试了 {tried} 个 secret）：session/start 被拒绝。'
                    f'请确认 account.app_id、account.secrets 与 another_user_auth_token 是否配套，'
                    f'以及 token 是否已过期'
                )
            raise InvalidSecretError(
                f'尝试了 {tried} 个 secret 全部无效：'
                f'请先确认代理可用；若代理正常，说明 bundle.js 结构已变化，需要更新 bundle.py 里的正则'
            )
