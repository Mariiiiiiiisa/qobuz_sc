# 项目自定义异常体系
# 设计原则：所有对外抛出的异常都继承 QobuzError，调用方可以先按具体类型处理，
# 最后再用 `except QobuzError` 兜底，这样不会漏掉任何一种失败，也不会把
# requests / mutagen 的原始异常裸露到用户面前。


class QobuzError(Exception):
    """项目内所有自定义异常的基类"""
    def __init__(self, message: str = "", **content):
        super().__init__(message)
        self.message = message
        self.content = content

    def __str__(self):
        if not self.content:
            return self.message
        return f"{self.message} | {self.content}"


class ConfigError(QobuzError):
    """配置文件缺失、格式错误，或必填项为空/类型不对"""
    pass


class BundleFetchError(QobuzError):
    """网络层失败：拿不到 Qobuz 登录页或 bundle.js"""
    pass


class BundleParseError(QobuzError):
    """解析层失败：bundle.js 内容变了，正则匹配不到 / 解码失败"""
    pass


# === 原始实现（保留备查） ===
# class InvalidSecretError(Exception):
#     pass
# === 修改后：继承 QobuzError，便于统一捕获 ===
class InvalidSecretError(QobuzError):
    """从 bundle.js 提取的 secret 全部测试失败"""
    pass


class ApiError(QobuzError):
    """Qobuz API 调用失败的基类"""
    pass


class NetworkError(ApiError):
    """连接失败 / 超时 / DNS 解析失败。

    retryable 用来告诉调用方：这类错误值得重试吗？
    """

    def __init__(self, message, retryable=True):
        super().__init__(message)
        self.retryable = retryable


class HttpError(ApiError):
    """其它未被单独归类的 HTTP 状态码错误"""
    pass


class AuthError(ApiError):
    """401 / 403：token 失效、会员过期、没有权限"""
    pass


class NotFoundError(ApiError):
    """404：资源不存在（比如专辑没收藏、id 写错）"""
    pass


class RateLimitError(ApiError):
    """429：触发风控 / 请求过于频繁"""

    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class ServerError(ApiError):
    """5xx：Qobuz 服务端错误"""
    pass


class ApiResponseError(ApiError):
    """返回内容不是合法 JSON，或结构里缺少必需字段"""
    pass


# === 原始实现（保留备查） ===
# class AlbumDataError(Exception):
#     pass
# === 修改后 ===
class AlbumDataError(QobuzError):
    """专辑元数据获取或解析失败"""
    pass


class TrackDataError(QobuzError):
    """单曲元数据缺失、不可用，或找不到对应曲目"""
    pass


class TrackDownloadError(QobuzError):
    """曲目下载过程中出现的错误，用来捕获track_id"""
    pass


# === 原始实现（保留备查） ===
# class FavoriteError(Exception):
#     pass
# === 修改后 ===
class FavoriteError(QobuzError):
    """收藏 / 取消收藏操作失败"""
    pass


class DownloadError(QobuzError):
    """音频文件下载、落盘或清理失败"""
    pass


class MetadataError(QobuzError):
    """写入标签 / 内嵌封面失败"""
    pass


# === 新增：file/url 解密相关的错误 ===
class DecryptError(QobuzError):
    """file/url 加密音频的解密失败（密钥派生、key 解包、分段结构或填充不合法）"""
    pass
