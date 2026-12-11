import re

import base64
import binascii
import logging
import requests
from urllib.parse import urljoin
from collections import OrderedDict

from settings import load_settings

from exceptions import BundleFetchError, BundleParseError

# 这个文件的主要目的是获取appid和secrets

logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s - %(levelname)s: %(message)s')

_BASE_URL = "https://play.qobuz.com"

# 统一超时（秒）：(连接超时, 读取超时)。
# 原代码的 requests.get 完全没有 timeout，网络半死不活时会永久卡住。
_HTTP_TIMEOUT = (10, 30)

# 这个模板用于匹配时区以及种子字符串
_SEED_TIMEZONE_REGEX = re.compile(
    r'[a-z]\.initialSeed\("(?P<seed>[\w=]+)",window\.utimezone\.(?P<timezone>[a-z]+)\)'
)

# 这个模板用于抓取extras的字符串，用来平凑secrets
_INFO_EXTRAS_REGEX = r'name:"\w+/(?P<timezone>{timezones})",info:"(?P<info>[\w=]+)",extras:"(?P<extras>[\w=]+)"'

# 这个模板用于获取获取app_id和appSecret
_APP_ID_REGEX = re.compile(
    r'production:{api:{appId:"(?P<app_id>\d{9})",appSecret:"\w{32}"'
)

'''
匹配结果如下：
c={
    integration:{
        api:{appId:"377257687",appSecret:"f686f063cb0841079d48495d4dea7cf2"},
        braze:u,
        extra:l
        },
    nightly:{
        api:{appId:"377257687",appSecret:"05a4851e74ee47fda346f50cfdfc4f09"},
        braze:u,
        extra:l
        },
    recette:{
        api:{appId:"724307056",appSecret:"05a4851e74ee47fda346f50cfdfc4f09"},
        braze:u,
        extra:l
        },
    beta:{
        api:{
        appId:"XXXXX",appSecret:"XXXXX"},braze:u,extra:l},
        production:{api:{appId:"798273057",appSecret:"05a4851e74ee47fda346f50cfdfc4f09"},
        braze:o(o({},u),{},{apiKey:"b464b6f4-ee64-4efe-91b5-5b43f8932bed"}),
        extra:l
        }
    }
}
'''

# 这个模板用于获取bundle.js的文件地址，因为bundle.js文件会更新，所以需要模板来匹配地址
_BUNDLE_URL_REGEX = re.compile(
    r'<script src="(/resources/\d+\.\d+\.\d+-[a-z]\d{3}/bundle\.js)"></script>'
)

_SESSION_PROFILE_REGEX = re.compile(
    r'profile\s*:\s*["\'](?P<profile>[^"\']+)["\']'
)


def fetch_text(url, description):
    """带超时 + 状态码检查的 GET。

    原代码直接 requests.get(...)，既没有 timeout 也没有 raise_for_status：
    - 网络卡住时进程会永久挂起；
    - 返回 404 / 502 时会把错误页当成 bundle.js 去匹配正则，最后报“解析失败”，误导排查方向。
    """
    try:
        response = requests.get(url, timeout=_HTTP_TIMEOUT)
        response.raise_for_status()
        return response
    except requests.exceptions.Timeout as exc:
        raise BundleFetchError(f'{description}超时（{url}），请检查网络或代理') from exc
    except requests.exceptions.RequestException as exc:
        raise BundleFetchError(f'{description}失败（{url}）：{exc}') from exc


class Bundle:
    def __init__(self):
        logging.info('获取登录页')
        # === 原始实现（保留备查）：没有 timeout，也没有检查状态码 ===
        # response = requests.get(urljoin(_BASE_URL, '/login'))
        # === 修改后 ===
        response = fetch_text(urljoin(_BASE_URL, '/login'), '请求 Qobuz 登录页')

        # 获取bundle的href
        bundle_url_match = _BUNDLE_URL_REGEX.search(response.text)  # 如果匹配成功就是这样的：<re.Match object; span=(5936, 5991), match='<script src="/resources/8.2.0-b034/bundle.js"></s>
        if not bundle_url_match:
            # 原始写法用 NotImplementedError 表示业务错误，类型不对
            # raise NotImplementedError('bundle.js地址匹配失败')
            raise BundleParseError(
                'bundle.js 地址匹配失败：Qobuz 前端结构可能已变化，需要更新 _BUNDLE_URL_REGEX'
            )

        bundle_href = bundle_url_match.group(1)  # /resources/8.2.0-b034/bundle.js

        # 获取bundle.js文件
        # === 原始实现（保留备查）：同样没有 timeout / 状态检查 ===
        # bundle_response = requests.get(urljoin(_BASE_URL, bundle_href))
        # self.bundle = bundle_response.text
        # === 修改后 ===
        bundle_response = fetch_text(urljoin(_BASE_URL, bundle_href), '下载 bundle.js')
        self.bundle = bundle_response.text

    def get_app_id(self):
        logging.info('获取appID')
        match = _APP_ID_REGEX.search(self.bundle)
        if not match:
            # 原始写法：raise NotImplementedError('appID匹配失败')
            raise BundleParseError('appID 匹配失败：bundle.js 中的 production appId 格式可能已变化')
        return match.group("app_id")

    def get_secrets(self):
        logging.info('获取secrets')
        seed_match = _SEED_TIMEZONE_REGEX.finditer(self.bundle)

        secrets = OrderedDict()
        for match in seed_match:
            seed, timezone = match.group('seed', 'timezone')
            secrets[timezone] = seed

        # === 原始实现（保留备查）：secrets 少于 2 个时，keypairs[1] 会直接抛 IndexError ===
        # keypairs = list(secrets.items())
        # secrets.move_to_end(keypairs[1][0], last=False)  # 交换字典前两个元素的位置
        # === 修改后 ===
        if len(secrets) < 2:
            raise BundleParseError(
                f'seed 只匹配到 {len(secrets)} 个（至少需要 2 个），bundle.js 结构可能已变化'
            )
        keypairs = list(secrets.items())
        secrets.move_to_end(keypairs[1][0], last=False)  # 交换字典前两个元素的位置

        info_extras_regex = _INFO_EXTRAS_REGEX.format(
            timezones="|".join([timezone.capitalize() for timezone in secrets])
        )
        '''
         info_extras_regex = name:"\w+/(?P<timezone>Abidjan|London|Berlin)",info:"(?P<info>[\w=]+)",extras:"(?P<extras>[\w=]+)"
         这里是在构造正则的匹配模板，大致含义是：
         name字段提取出一个timezone,只允许是Abidjan、London、Berlin三者其一。这三者是在seed_matches这个对象获取的
         info提取info内容
         extras提取extras内容
        '''

        info_extras_matches = re.finditer(info_extras_regex, self.bundle)
        for match in info_extras_matches:
            timezone, info, extras = match.group("timezone", "info", "extras")
            key = timezone.lower()
            # 原始写法直接 secrets[key] 取值，key 不存在时抛 KeyError，且没有上下文信息
            if key not in secrets:
                logging.warning('info/extras 中的时区 %s 在 seed 里不存在，已跳过', timezone)
                continue
            secrets[key] = [secrets[key], info, extras]  # 这里在做密文拼接，将三个seed拼到一个列表里面，方便后续编码

        # === 原始实现（保留备查）：解码失败抛的是 binascii.Error / UnicodeDecodeError，
        # 调用方分不清是“结构变了”还是“网络返回了错页” ===
        # for secret_pair in secrets:
        #     secrets[secret_pair] = base64.standard_b64decode(
        #         "".join(secrets[secret_pair])[:-44]
        #     ).decode("utf-8")
        # === 修改后：逐个解码，失败时带上时区信息；用 list() 复制，避免遍历时修改字典 ===
        for secret_pair in list(secrets):
            raw = secrets[secret_pair]
            if not isinstance(raw, list):
                # 该时区没匹配到 info/extras，拼出来的只是 seed 字符串本身，解码结果一定是垃圾
                logging.warning('secret（%s）缺少 info/extras 片段，已跳过', secret_pair)
                del secrets[secret_pair]
                continue
            try:
                decoded = base64.standard_b64decode("".join(raw)[:-44]).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError, TypeError) as exc:
                raise BundleParseError(f'secret（{secret_pair}）base64 解码失败：{exc}') from exc
            secrets[secret_pair] = decoded

        if not secrets:
            raise BundleParseError('所有 secret 都缺少 info/extras 片段，bundle.js 结构可能已变化')
        return secrets  # 是一个类似字典的对象

    def get_profile(self):
        logging.info('开始获取profile')
        pro_match = _SESSION_PROFILE_REGEX.search(self.bundle)
        if not pro_match:
            # 原始写法：raise NotImplementedError('profile获取失败')
            raise BundleParseError('profile 获取失败：bundle.js 中找不到 profile 字段，正则可能需要更新')
        return pro_match.group("profile")
