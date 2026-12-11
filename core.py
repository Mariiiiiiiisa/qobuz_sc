import re
import sys
import time
import random
import json
import logging

from data import DataGet
from downloader import Downloader
from settings import load_settings
from exceptions import (
    AlbumDataError,
    ApiResponseError,
    AuthError,
    DownloadError,
    FavoriteError,
    MetadataError,
    NetworkError,
    NotFoundError,
    QobuzError,
    RateLimitError,
    ServerError,
    TrackDataError,
    TrackDownloadError
)

# 主程序，负责调度各个模块

logging.basicConfig(level=logging.INFO,
                    stream=sys.stdout,
                    format='%(asctime)s - %(levelname)s: %(message)s')

# 单曲最多尝试次数（重试逻辑用）
_MAX_ATTEMPTS = 3


def ask_input(prompt):
    # === 原始实现（保留备查）：直接 input()，在管道 / 计划任务等非交互环境里
    # 会抛 EOFError，且是一整屏裸栈 ===
    # return input(prompt)
    # === 修改后 ===
    try:
        return input(prompt)
    except EOFError as exc:
        logging.info('输入流已结束，程序退出')
        raise SystemExit(0) from exc


class Core:
    def __init__(self, model):
        self.setting = load_settings()
        # self.client = pymongo.MongoClient('mongodb://localhost:27017')  # mongodb端口预留
        # self.db = self.client['qobuz']
        # self.collection = self.db['track']
        self.last_request_time = 0
        self.format_id = self.setting['format_id']
        self.min_interval = self.setting['min_interval']  # 休眠间隔
        self.downloader = Downloader()
        self.track_datas = dict()  # 负责存储音轨元数据，它的数据结构是{"cover": str, "album_title": str, "tracks": list, "album_id": str}
        self.user_auth_token = self.token_select(model)
        self.data_get = DataGet(user_auth_token=self.user_auth_token)

    def token_select(self, model):  # 选择账号token
        if model == 'a':
            return self.setting.get('user_auth_token')
        elif model == 'b':
            if not self.setting.get('another_user_auth_token'):
                raise AuthError('another_user_auth_token取值为空，请在config.cfg文件中补全该参数后重新运行此文件')
            else:
                return self.setting.get('another_user_auth_token')

    def wait_interval(self):
        now = time.time()
        sleep_time = self.min_interval - (now - self.last_request_time)
        if sleep_time > 0:
            logging.info(f"休眠 {sleep_time}秒")
            time.sleep(sleep_time)
        self.last_request_time = time.time()

    def album_data(self, album_url):
        logging.info('开始获取专辑数据')
        album_id = None
        try:
            pattern = re.compile(r'/album/(?P<album_id>[^/?#]+)')
            match = pattern.search(album_url)
            if not match:
                # === 原始实现（保留备查）：logging.exception 在没有异常上下文的地方调用，
                # 只会打印 "NoneType: None"；而且用 NotImplementedError 表示业务错误，类型不对 ===
                # logging.exception('专辑id匹配失败')
                # raise NotImplementedError('专辑id匹配失败')
                # === 修改后 ===
                raise AlbumDataError(f'无法从链接中解析专辑 ID：{album_url}')
            album_id = match.group('album_id')
            self.track_datas['album_id'] = album_id
            data = self.data_get.get_album_data(album_id)  # 返回的是json对象
            return data
        except AlbumDataError:
            logging.error('获取专辑信息失败，album_id=%s', album_id)
            raise
        except QobuzError as exc:
            # === 原始实现（保留备查）：except 只接了 AlbumDataError，
            # 但 data_get 根本不会抛这个类型，HTTP / 网络异常会以原始形式冒到用户面前 ===
            # except AlbumDataError:
            #     logging.exception(f'获取专辑信息失败，album_id为{album_id}')
            #     raise
            # === 修改后：把底层异常统一转成 AlbumDataError，并带上 album_id ===
            raise AlbumDataError(f'获取专辑信息失败（album_id={album_id}）：{exc}') from exc

    def favorite_data(self):
        logging.info('开始获取收藏曲目')
        data = self.data_get.get_favorite_data()
        return data

    def call_album_data(self, data):
        logging.info('开始解析专辑数据')
        # === 原始实现（保留备查）：data.get('image').get('large') 在 image 为 None 时抛 AttributeError，
        # data.get('tracks').get('items') 同理，报错信息完全看不出是哪个字段缺了 ===
        # cover = data.get('image').get('large')  # 获取封面地址
        # self.track_datas['cover'] = cover
        # title = data.get('title')  # 返回专辑标题
        # self.track_datas['album_title'] = title
        # track_items = data.get('tracks').get('items')  # 返回专辑中的所有音轨信息
        # return track_items
        # === 修改后 ===
        if not isinstance(data, dict):
            raise AlbumDataError(f'专辑数据结构异常：{type(data).__name__}')

        image = data.get('image') or {}
        cover = image.get('large') if isinstance(image, dict) else None  # 获取封面地址
        if not cover:
            logging.warning('专辑没有封面，将跳过封面写入')
        self.track_datas['cover'] = cover

        title = data.get('title')  # 返回专辑标题
        if not title:
            raise AlbumDataError(f'专辑缺少标题字段，album_id={self.track_datas.get("album_id")}')
        self.track_datas['album_title'] = title

        try:
            self.track_datas['genre'] = data.get('genres_list')[0]  # 类型
        except (IndexError, TypeError) as esc:
            logging.error(f'歌曲类型数据异常: {esc}')

        tracks = data.get('tracks') or {}
        track_items = tracks.get('items') if isinstance(tracks, dict) else None  # 返回专辑中的所有音轨信息
        if not track_items:
            raise AlbumDataError(f'专辑没有曲目数据，album_id={self.track_datas.get("album_id")}')
        return track_items

    def file_url(self, track_id, format_id):
        logging.info('开始获取音频文件信息')
        data = self.data_get.get_file_url(track_id=track_id, format_id=format_id)
        return data

    def track_file_url(self, track_id, format_id):
        logging.info('开始获取音频文件信息')
        data = self.data_get.track_get_file_url(track_id=track_id, format_id=format_id)
        return data

    def download_by_file_url(self, track_data):
        """走 file/url 端点下载单曲（加密 fMP4，需要 qobuz_decrypt 解密）。
        主线目前仍是 track/getFileUrl + download_music；这个方法用于需要 file/url 的场景，
        也方便单独验证 qbz-1 加密链路。
        """
        track_id = (track_data or {}).get('track_id')
        if track_id is None:
            raise TrackDataError('download_by_file_url 缺少 track_id')
        file_data = self.data_get.get_file_url(track_id=track_id, format_id=self.format_id)
        return self.downloader.download_track(
            track_data=track_data,
            file_data=file_data,
            session_infos=self.data_get.session_infos,
        )


def run_download(core, model, **kwargs):
    # === 原始实现（保留备查）：kwargs['total_track_data'] 缺失时抛的是裸 KeyError ===
    # total_track_data = kwargs['total_track_data']
    # === 修改后 ===
    total_track_data = kwargs.get('total_track_data')
    if total_track_data is None:
        raise ValueError('run_download 缺少 total_track_data 参数')
    length = len(total_track_data)
    if model == 'album':  # 专辑下载模式
        logging.info('开始下载整张专辑')
        failed_tracks = []  # 循环内不能直接raise，否则循环会直接结束。这里直接收集曲目id列表，后续删除收藏只需要发起一次请求即可
        for track_data in total_track_data:
            logging.info(f"开始下载{track_data.get('track_title')}")
            try:
                call_download(core, track_data)
            except QobuzError:
                failed_tracks.append(track_data.get('track_id'))
            finally:
                core.wait_interval()
        # if failed_tracks:
            # raise TrackDownloadError('部分曲目下载失败', failed_tracks=failed_tracks)  # 循环结束后收集起来作为异常抛给上层
        return failed_tracks  # 所以我放弃用异常传数据，因为可能会不读到这个fail_tracks

    elif model == 'track':  # 单曲下载模式
        track_id = kwargs.get('track_id')
        if track_id is None:
            raise TrackDataError('run_download(track) 缺少 track_id 参数')
        track_data = None
        for data in total_track_data:
            if data.get('track_id') == track_id:  # 通过音轨id去匹配专辑中的音轨
                track_data = data
                break
        if track_data is None:
            raise TrackDataError(f'收藏的单曲 {track_id} 不在专辑曲目列表中，无法获取元数据')
        logging.info(f"开始下载单曲{track_data['track_title']}")
        failed_tracks = []
        try:
            call_download(core, track_data)
        except QobuzError:
            failed_tracks.append(track_id)
        finally:
            core.wait_interval()
        return failed_tracks

    elif model == 'tracks':  # 下载一首或多首曲目
        # === 原始实现（保留备查）：整个循环包在一个 try/except ValueError 里，
        # 任何一个数字写错都要重新递归一次 run_download，输入错几次就多几层调用栈 ===
        # try:
        #     track_choice = kwargs['track_choice']
        #     numbers = track_choice.split()  # 返回字符串列表
        #     for number in numbers:
        #         num = int(number)
        #         if 0 < num <= length:
        #             index = num - 1
        #             logging.info(f"开始下载单曲{total_track_data[index]['track_title']}")
        #             track_data = total_track_data[index]
        #             call_download(core, track_data)
        #             core.wait_interval()
        #         else:
        #             track_choice = input('输入值非法，请重新输入')
        #             return run_download(core=core, model='tracks', total_track_data=total_track_data, track_choice=track_choice)
        # except ValueError:
        #     track_choice = input('输入值非法，请重新输入')
        #     return run_download(core=core, model='tracks', total_track_data=total_track_data, track_choice=track_choice)
        # === 修改后：逐个数字校验，非法输入就地重问 ===
        track_choice = kwargs.get('track_choice') or ''
        numbers = track_choice.split()  # 返回字符串列表
        if not numbers:
            raise TrackDataError('没有选择任何曲目')
        failed_tracks = []
        for number in numbers:
            try:
                num = int(number)
            except ValueError:
                num = None
            if num is None or not (0 < num <= length):
                logging.warning('输入值非法：%r（应在 1-%d 之间）', number, length)
                retext = ask_input('输入值非法，请重新输入（多首用空格隔开，直接回车取消）：')
                if not retext.strip():
                    logging.info('已取消本次选曲')
                    return
                return run_download(core=core, model='tracks', total_track_data=total_track_data, track_choice=retext)
            index = num - 1
            logging.info(f"开始下载单曲{total_track_data[index]['track_title']}")
            try:
                call_download(core, total_track_data[index])
            except QobuzError:
                failed_tracks.append(total_track_data[index]['track_id'])
            finally:
                core.wait_interval()
        # if failed_tracks:
        #     raise TrackDownloadError('部分曲目下载失败', failed_tracks=failed_tracks)
        return failed_tracks


def call_download(core, track_data):
    # === 原始实现（保留备查）：track_data 为 None 时没有提示，直接 TypeError ===
    # track_data['album_title'] = core.track_datas['album_title']
    # === 修改后 ===
    if track_data is None:
        raise TrackDataError('要下载的曲目数据为空')
    track_data['album_title'] = core.track_datas['album_title']
    track_data['cover'] = core.track_datas.get('cover')
    track_data['genre'] = core.track_datas.get('genre')
    track_id = track_data['track_id']
    if not track_data['streamable']:
        logging.info(f"该曲目{track_data['track_title']}不可下载")
        raise TrackDownloadError(f'该曲目不可下载', track_id=track_id)
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            file_data = core.track_file_url(track_id=track_id, format_id=core.format_id)
            core.downloader.download_music(file_data=file_data, track_data=track_data)
            break
        except (NetworkError, ServerError, DownloadError) as exc:
            if attempt < _MAX_ATTEMPTS:
                wait = 3 ** attempt + random.uniform(2, 5)
                logging.warning(f'第{attempt}次下载失败（{exc}），{wait:.1f} 秒后重试')
                time.sleep(wait)
                continue
            raise TrackDownloadError(f'第{attempt}次下载失败，已放弃该曲目：{exc}') from exc
        except Exception as exc:  # 泛异常兜底
            logging.error('出现未知异常', exc_info=True)
            raise TrackDownloadError(f'出现未知异常{exc}') from exc


def meta_data(data):
    # === 原始实现（保留备查）：曲目数据不是字典时 data.get 直接 AttributeError；
    # 缺 id 时会在后面的下载流程里才以奇怪的报错暴露 ===
    # track_data = dict()
    # track_data['track_title'] = data.get('title')  # 音轨标题
    # track_data['track_id'] = data.get('id')  # 音轨id
    # === 修改后 ===
    if not isinstance(data, dict):
        raise TrackDataError(f'曲目数据不是字典：{type(data).__name__}')
    track_id = data.get('id')
    if track_id is None:
        raise TrackDataError('曲目数据缺少 id 字段，无法定位音频地址')

    track_data = dict()
    track_data['track_title'] = data.get('title') or 'Unknown Title'  # 音轨标题
    track_data['track_id'] = track_id  # 音轨id
    try:
        performer = data.get('performer').get('name')
    except AttributeError:
        performer = data.get('performers')
    track_data['performer'] = performer  # 作者
    track_data['track_number'] = data.get('track_number')  # 音轨号

    track_data['date'] = data.get('release_date_stream')  # 流媒体的发布日期

    track_data['copyright'] = data.get('copyright')  # 获取版权标识
    track_data['version'] = data.get('version')

    track_data['streamable'] = data.get('streamable')  # 返回布尔值，是否可流式下载

    return track_data


def colored(text, color):  # 设置输出颜色
    colors = {"red": "31", "green": "32", "yellow": "33",
              "blue": "34", "purple": "35", "cyan": "36", "bold": "1"}
    code = colors.get(color, "0")
    return f"\033[{code}m{text}\033[0m"


def is_url(text):  # 检验输入是否为url字符串
    # === 原始实现（保留备查）：text 为 None 时 URL_RE.match 抛 TypeError ===
    # URL_RE = re.compile(...)
    # return bool(URL_RE.match(text))
    # === 修改后 ===
    if not isinstance(text, str):
        return False
    URL_RE = re.compile(
        r'^https?://'  # 协议
        r'(?:(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})'  # 域名
        r'(?::\d{1,5})?'  # 可选端口
        r'(?:/\S*)?$'  # 可选路径
    )
    return bool(URL_RE.match(text))


def call_core(core, album_data):
    track_items = core.call_album_data(album_data)  # 返回专辑中的所有音轨数据，包括id等信息

    logging.info('开始解析元数据')
    total_track_data = []
    data_error_track = []
    for index in range(len(track_items)):
        try:
            result_data = meta_data(track_items[index])
            total_track_data.append(result_data)
            print(colored(f"曲目{index + 1}: {result_data['track_title']}", 'yellow'))
        except TrackDataError as exc:
            logging.error('数据异常，跳过该曲目 %s', exc)
            try:
                data_error_track.append(track_items[index].get('id'))
            except (ValueError, AttributeError):
                raise TrackDataError('音轨id匹配失败，音轨数据异常')
            continue
        except Exception as esc:
            logging.error('出现未知异常： %s', esc)
            continue
    core.track_datas['tracks'] = total_track_data
    return total_track_data, data_error_track


def main(text):
    if is_url(text):  # 判断为url，单独下载
        logging.info('开始单独下载')
        core1 = Core(model='a')
        album_data = core1.album_data(text)
        total_track_data, data_error_track = call_core(core=core1, album_data=album_data)
        # 所有曲目都被跳过时，后面让用户输入曲目编号会得到空列表，提前拦住
        if not total_track_data:
            raise AlbumDataError('专辑里没有可用的曲目数据')
        model_choice = ask_input(
            f'请输入想要下载的曲目，取值范围在1-{len(total_track_data)}，多首曲目请输入空格隔开，如果要下载整张专辑，请直接回车执行'
        )
        if not model_choice.strip():
            model = 'album'
            failed_tracks = run_download(core1, model, total_track_data=total_track_data)
            total_failed_track = failed_tracks+data_error_track
            if total_failed_track:
                for track_id in total_failed_track:
                    core1.data_get.create_track(track_id=track_id)
                logging.info('创建收藏成功')
            is_continue = ask_input('下载完成，是否继续下载。是请输入专辑链接，否则任意键退出')
            if is_url(is_continue.strip()):
                main(is_continue.strip())
            else:
                logging.info('程序结束')
        else:
            model = 'tracks'
            failed_tracks = run_download(core1, model, total_track_data=total_track_data, track_choice=model_choice)
            total_failed_track = failed_tracks+data_error_track
            if total_failed_track:
                for track_id in total_failed_track:
                    core1.data_get.create_track(track_id=track_id)
                logging.info('创建收藏成功')
            is_continue = ask_input('下载完成，是否继续下载。是请输入专辑链接，否则任意键退出')
            if is_url(is_continue.strip()):
                main(is_continue.strip())
            else:
                logging.info('程序结束')
    elif text == '1':  # 判断为数字1，从收藏曲目中下载
        logging.info('开始下载收藏曲目')
        core1 = Core(model='a')
        favorite_data = core1.favorite_data()  # 其实不只有album，还有track，但是track无法获取元数据，所以只能手动下载
        try:
            albums = favorite_data['albums']  # 每个专辑的id列表
            tracks = favorite_data['tracks']  # 返回收藏单曲列表
        except (TypeError, KeyError, AttributeError) as esc:
            raise FavoriteError(f'收藏列表数据异常{esc}')
        if albums:  # 存在收藏的专辑
            for album_id in albums:
                # 单张专辑失败不应该影响后面的专辑，这里逐张兜住
                try:
                    core1.track_datas['album_id'] = album_id
                    album_data = core1.data_get.get_album_data(album_id)
                    total_track_data, data_error_track = call_core(core=core1, album_data=album_data)
                    if not total_track_data:
                        continue
                except QobuzError as exc:
                    logging.error('跳过专辑 %s：%s', album_id, exc)
                    continue
                model = 'album'
                failed_tracks = run_download(core1, model, total_track_data=total_track_data)
                total_failed_track = failed_tracks+data_error_track
                if total_failed_track:
                    for track_id in total_failed_track:
                        core1.data_get.create_track(track_id=track_id)
                    logging.info('创建收藏成功')
                core1.data_get.delete_album(album_id=album_id)  # 这里无论成功与否都要删除专辑，因为失败的曲目会被创建收藏
                logging.info('删除专辑收藏成功')
        if tracks:
            try:
                get_list = core1.data_get.get_track_list(tracks_id=tracks)
            except QobuzError as exc:
                raise TrackDataError(f'获取收藏单曲的专辑信息失败：{exc}') from exc
            tracks_data = (get_list or {}).get('tracks')  # 获取所有音轨信息
            if not tracks_data:
                logging.warning('收藏单曲信息为空，跳过')
            for track_data in tracks_data or []:
                try:
                    album = track_data.get('album') or {}
                    album_id = album.get('id')
                    if not album_id:
                        raise TrackDataError(f'收藏单曲 {track_data.get("id")} 缺少所属专辑 id')
                    core1.track_datas['album_id'] = album_id
                    track_id = track_data.get('id')
                    album_data = core1.data_get.get_album_data(album_id)
                    total_track_data = call_core(core=core1, album_data=album_data)[0]
                    if not total_track_data:
                        continue
                except QobuzError as exc:
                    logging.error('跳过收藏单曲 %s：%s', track_data.get('id'), exc)
                    continue
                model = 'track'
                failed_tracks = run_download(core1, model, total_track_data=total_track_data, track_id=track_id)
                if not failed_tracks:
                    core1.data_get.delete_track(track_id=track_id)
                    logging.info('删除收藏成功')  # 这里成功就删除收藏，失败就不管，收藏还在
        else:
            logging.info('没有收藏曲目')
    elif text == '2':  # 判断为模式2，从其他账号读取收藏曲目
        logging.info('开始抓取其他账号的收藏曲目')
        core2 = Core(model='b')
        favorite_data = core2.favorite_data()  # 拿到其他账号的收藏数据，这里返回的是dict对象
        core1 = Core(model='a')
        try:
            albums = favorite_data.get('albums')  # 每个专辑的id列表
            tracks = favorite_data.get('tracks')  # 返回收藏单曲列表
        except (TypeError, KeyError, AttributeError) as esc:
            raise FavoriteError(f'收藏列表数据异常:{esc}')
        if albums:  # 存在收藏的专辑
            for album_id in albums:
                # 单张专辑失败不应该影响后面的专辑，这里逐张兜住
                try:
                    core1.track_datas['album_id'] = album_id
                    album_data = core1.data_get.get_album_data(album_id)
                    total_track_data, data_error_track = call_core(core=core1, album_data=album_data)
                    if not total_track_data:
                        continue
                except QobuzError as exc:
                    logging.error('跳过专辑 %s：%s', album_id, exc)
                    continue
                model = 'album'
                failed_tracks = run_download(core1, model, total_track_data=total_track_data)
                total_failed_track = failed_tracks+data_error_track
                if total_failed_track:
                    for track_id in total_failed_track:
                        core2.data_get.create_track(track_id=track_id)
                core2.data_get.delete_album(album_id=album_id)  # 这里无论成功与否都要删除专辑，因为失败的曲目会被创建收藏
                logging.info('删除专辑收藏成功')
        if tracks:
            try:
                get_list = core1.data_get.get_track_list(tracks_id=tracks)
            except QobuzError as exc:
                raise TrackDataError(f'获取收藏单曲的专辑信息失败：{exc}') from exc
            tracks_data = (get_list or {}).get('tracks')  # 获取所有音轨信息
            if not tracks_data:
                logging.warning('收藏单曲信息为空，跳过')
            for track_data in tracks_data or []:
                try:
                    album = track_data.get('album') or {}
                    album_id = album.get('id')
                    if not album_id:
                        raise TrackDataError(f'收藏单曲 {track_data.get("id")} 缺少所属专辑 id')
                    core1.track_datas['album_id'] = album_id
                    track_id = track_data.get('id')
                    album_data = core1.data_get.get_album_data(album_id)
                    total_track_data = call_core(core=core1, album_data=album_data)[0]
                    if not total_track_data:
                        continue
                except QobuzError as exc:
                    logging.error('跳过收藏单曲 %s：%s', track_data.get('id'), exc)
                    continue
                model = 'track'
                failed_tracks = run_download(core1, model, total_track_data=total_track_data, track_id=track_id)
                if not failed_tracks:
                    core2.data_get.delete_track(track_id=track_id)
                    logging.info('删除收藏成功')  # 这里成功就删除收藏，失败就不管，收藏还在
        else:
            logging.info('没有收藏曲目')
    else:
        logging.info('输入无效，请重试')
        retext = ask_input(
        '如果要单独下载，请输入URL；\n如果要下载收藏曲目，请输入1；\n如果要从其他账号下载收藏曲目，请输入2；\n'
    )
        main(retext)


def run():
    """统一入口：把项目内异常转成一行日志，避免用户看到一整屏 traceback"""
    try:
        main(ask_input(
            '如果要单独下载，请输入URL；\n如果要下载收藏曲目，请输入1；\n如果要从其他账号下载收藏曲目，请输入2；\n'
        ))
    except QobuzError as exc:
        # 预期内的业务失败：只打印原因，不打调用栈
        logging.error('%s', exc)
        return 1
    except KeyboardInterrupt:
        logging.info('用户中断，程序退出')
        return 130
    except Exception:
        # 预期外的异常说明是代码 bug，保留完整栈方便排查
        logging.error('出现未预期的错误（这是代码 bug，不是操作问题）', exc_info=True)
        return 2
    return 0


if __name__ == '__main__':
    # === 原始实现（保留备查）：异常一路往上抛，用户看到的是 traceback ===
    # main(input(
    #     '如果要单独下载，请输入URL；\n如果要下载收藏曲目，请输入1；\n'
    # ))
    # === 修改后 ===
    sys.exit(run())
