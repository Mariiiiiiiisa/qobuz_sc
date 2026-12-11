# Qobuz-sc

一个基于 Python 的命令行工具，用于下载来自qobuz的无损和hires流媒体资源。

> 本项目仅用于个人学习与技术研究。使用前请自行确认所在地区的法律法规及 Qobuz 服务条款，因使用本工具产生的任何后果由使用者自行承担。

---

## 功能

- 下载单张专辑的整张或指定曲目
- 下载账号收藏中的专辑与单曲（支持当前账号 / 另一账号两种模式）
- 支持 FLAC / MP3，按 `format_id` 选择音质
- 自动写入标签与封面：FLAC 写标题、艺术家、专辑、音轨号、版权、日期、流派；MP3 写标题、艺术家、专辑与封面
- 支持 `file/url` 加密 fMP4 的本地解密（`qobuz_decrypt.py`）：FLAC 流还原为标准 `.flac`，其他格式保留完整 fMP4（`.m4a`）。同时file/url端口也作为备用下载路线。

---

## 环境要求

- Python 3.8+
- 一个有效的 Qobuz 会员账号，并在https://play.qobuz.com/discover中登录
- 需要代理，启动程序前确保代理启用

### 依赖

```bash
pip install requests mutagen pycryptodome
```

| 包              | 用途                                  |
| -------------- | ----------------------------------- |
| `requests`     | 所有 HTTP 请求                          |
| `mutagen`      | 写入 FLAC / MP3 元数据与封面                |
| `pycryptodome` | file/url 加密音频的 AES-CBC / AES-CTR 解密 |

---

## 安装

方法一：

```bash
git clone https://github.com/Mariiiiiiiisa/qobuz_sc.git
cd qobuz_sc
pip install -r requirements.txt   # 或手动 pip install requests mutagen pycryptodome
```

方法二（推荐）：

直接下载zip文件并解压到本地，然后安装vscode，在vscode中打开解压的文件夹。然后下载python并安装requests库、mutagen库和pycryptodome库(这一步不会可以去b站搜教程)点击左侧文件夹中的core.py文件，在左上角点击运行python文件。然后根据提示输入内容即可。

---

项目文件结构如下：

```text
.
├── bundle.py          # 抓取并解析 bundle.js，提取 app_id / secrets / profile
├── config.cfg         # 配置文件
├── core.py            # 主调度：输入解析、下载流程、收藏管理
├── data.py            # Qobuz API 调用与签名
├── downloader.py      # 音频文件下载
├── exceptions.py      # 自定义异常
├── metadata.py        # FLAC / MP3 元数据与封面写入
├── qobuz_decrypt.py   # file/url 加密音频的解密（HKDF + AES-CBC 解包 + AES-CTR）
├── requirements.txt   # 依赖清单
├── settings.py        # 读取 config.cfg
└── README.md
```

---

## 配置

编辑项目根目录的 `config.cfg`：

```ini
[account]
email =
password =
mongodb_address =
; 用户认证必填
user_auth_token =
; 另一账号令牌，输入 2 从其他账号下载收藏时必填
another_user_auth_token =

[download]
; 下载路径必填，例如 F://music//
path =
; 下载曲目的质量必填，27是默认最高音质
format_id = 27
; 最小下载间隔必填，单位秒
min_interval = 30
```

### 字段说明

| 字段                                | 必填  | 说明                            |
| --------------------------------- | --- | ----------------------------- |
| `account.user_auth_token`         | 是   | Qobuz 登录后的用户令牌，获取方式见下文        |
| `account.email` / `password`      | 否   | 当前版本未使用，保留字段                  |
| `account.mongodb_address`         | 否   | 当前版本未使用，预留字段                  |
| `download.path`                   | 是   | 下载根目录，专辑会在此目录下建同名子文件夹         |
| `download.format_id`              | 是   | 音质 ID，见下表                     |
| `download.min_interval`           | 是   | 两次下载之间的最小间隔（秒），建议不低于 30       |
| `account.another_user_auth_token` | 否   | 另一账号的用户令牌；输入 `2` 从其他账号下载收藏时必填 |

### format_id 取值

| format_id | 音质                        |
| --------- | ------------------------- |
| 5         | MP3 320 kbps              |
| 6         | FLAC 16 bit / 44.1 kHz    |
| 7         | FLAC 24 bit / 96 kHz      |
| 27        | FLAC 24 bit / 192 kHz（最高） |

> 上表是“请求音质”。实际返回的音质取决于账号权限和专辑本身的最高音质，可能被降级。例如请求 27，实际可能拿到 24 bit / 48 kHz；程序会打印“检测到音质降级”，并以响应里的位深/采样率为准（`track/getFileUrl` 用 `bit_depth`，`file/url` 用 `bits_depth`）。

### 如何获取 user_auth_token

1. 浏览器打开 `https://play.qobuz.com` 并登录qobuz会员账号。

2. 打开开发者工具（F12）→ Network 面板。

3. 刷新页面，找到任意发往 `login` 的请求。

4. 点击login在请求头里找到 `X-User-Auth-Token`，复制其值填入 `config.cfg`。

---

## 使用

```bash
python core.py
```

或者在vscode中选择core.py文件然后运行该文件。

启动后根据提示输入：

```text
如果要单独下载，请输入URL；
如果要下载收藏曲目，请输入1；
如果要从其他账号下载收藏曲目，请输入2；
```

### 1. 单独下载专辑

输入专辑链接，例如：

```text
https://play.qobuz.com/album/xxxxxxxxxxxxx
```

程序会：

1. 解析 `album_id`
2. 获取专辑元数据并打印曲目列表
3. 提示输入要下载的曲目编号

```text
请输入想要下载的曲目，取值范围在1-N，多首曲目请输入空格隔开，如果要下载整张专辑，请直接回车执行
```

- 直接回车：下载整张专辑
- 输入 `1 3 5`：只下载第 1、3、5 首
- 输入 `1`：只下载第 1 首

下载完成后，程序会询问是否继续：

```
下载完成，是否继续下载。是请输入专辑链接，否则任意键退出
```

输入新的专辑链接可继续，输入其他任意内容退出。

### 2. 下载收藏（当前账号）

输入 `1`，程序会：

1. 拉取当前账号收藏的专辑 ID 列表与单曲 ID 列表
2. 逐张专辑下载全部曲目，完成后**删除该专辑收藏**；下载失败或元数据异常的曲目会以单曲形式重新加入收藏，避免漏歌
3. 收藏单曲逐首下载，**只有成功才删除收藏**，失败则保留

如果介意收藏被删除，请不要使用该模式，改为输入专辑链接手动下载。

### 3. 从其他账号下载收藏

输入 `2`，程序会读取 `account.another_user_auth_token` 对应账号的收藏，并下载到同一个 `download.path`。

流程与模式 1 相同，区别是：收藏列表读取、失败曲目重新收藏、删除收藏都作用于**另一个账号**；音频下载仍使用当前账号的 token。需要注意的是：不建议账号之间进行跨区下载，例如：美区账号去下载日区账号的歌曲，如果该曲目在美区不存在会404报错。

### 输出目录结构

```text
<download.path>/
└── <专辑名>/
    ├── <曲名>.flac
    └── <曲名>.mp3
```

文件名会自动清理 Windows 不允许的字符（`<>:"/\|?*` 等）。`file/url` 路径下，如果返回的不是 FLAC，会保留完整 fMP4 并写成 `.m4a`。

---

## 工作流程

```
core.py
  ├─ Core.__init__('a'|'b')
  │    ├─ settings.load_settings()         读取 config.cfg
  │    ├─ Downloader()                     读取下载目录
  │    └─ DataGet.__init__
  │         ├─ Bundle.__init__             请求 /login，匹配 bundle.js 地址，下载 bundle.js
  │         ├─ Bundle.get_app_id()         正则匹配 app_id
  │         ├─ Bundle.get_secrets()        匹配 seed / info / extras，base64 解码
  │         ├─ Bundle.get_profile()        匹配 profile
  │         └─ cfg_setup()                 逐个 secret 调用 session/start 测试，选出有效的
  │
  ├─ main(text)
  │    ├─ 输入 URL：album_data -> call_core -> 选择曲目 -> run_download
  │    │    └─ call_download(track_data)
  │    │         ├─ 检查 streamable
  │    │         ├─ 最多 3 次：track/getFileUrl + downloader.download_music
  │    │         └─ 失败抛 TrackDownloadError，由 run_download 收集 failed_tracks
  │    │
  │    ├─ 输入 1：当前账号收藏
  │    │    ├─ 专辑：整张下载 -> delete_album；失败曲目 create_track 重新收藏
  │    │    └─ 单曲：成功 -> delete_track；失败保留
  │    │
  │    └─ 输入 2：另一账号收藏（account.another_user_auth_token）
  │         └─ 流程同 1，收藏操作作用于另一账号
  │
  ├─ 失败曲目统一 create_track 重新收藏
  └─ wait_interval()                        两次下载之间休眠 min_interval
```

可选的 `file/url` 加密链路：

```
Core.download_by_file_url(track_data)
  ├─ data_get.get_file_url()              session/start -> file/url
  └─ downloader.download_track()
       ├─ qobuz_decrypt.FileUrlDecryptor  HKDF 派生 session key -> 解包 content key
       ├─ 下载 s=0..n_segments
       └─ 逐帧 AES-CTR -> 拼 FLAC（非 FLAC 保留 fMP4）-> 写标签
```

---

## file/url 加密音频（qobuz_decrypt.py）

`track/getFileUrl` 返回的是可直接下载的裸 FLAC/MP3；`file/url` 返回的是**加密 fMP4 分段**（响应里的 `key` 以 `qbz-1.` 开头）。项目已内置解密模块，链路如下：

1. `session/start` 返回 `infos`（`<base64url salt>.<base64url info>`），用 HKDF-SHA256 派生 16 字节 session key；
2. `file/url` 的 `key` 形如 `qbz-1.<被包裹密钥>.<IV>`，用 session key 做 AES-CBC 解包，得到 16 字节内容密钥；
3. `s=0` 是 init 块（含 `fLaC` 头和分段表），`s=1..n_segments` 是媒体段；
4. 媒体段每帧带 IV（本例 8 字节），用 AES-CTR 逐帧解密；计数器 = IV 后补零到 16 字节（8 字节 IV + 8 字节大端计数器），`flags=0` 的帧本身是明文，原样保留；
5. `fLaC` 头 + 各段 `mdat` 负载按顺序拼接，就是标准 `.flac`。

用法：

```python
file_data = core.data_get.get_file_url(track_id, core.format_id)
core.downloader.download_track(
    track_data=track_data,
    file_data=file_data,
    session_infos=core.data_get.session_infos,  # 必须与本次 file/url 配对
)
```

或直接调用 `Core.download_by_file_url(track_data)`，内部完成取流、解密、拼装和打标签。

主线下载仍走 `track/getFileUrl`；`file/url` 是备选链路，适合单独验证解密或按需调用。

实测走`file/url`链路和`track/getFileUrl`链路音质上无区别。

---

## 常见问题

### 启动时报 `ConfigError: 配置文件不存在：...`

`settings.py` 会按“本文件所在目录”解析相对路径，从任意目录运行都能找到 `config.cfg`。如果仍然报错，检查文件是否真的在项目根目录、文件名是否为 `config.cfg`。

### 报 `ConfigError: config.cfg 缺少必填字段` / `字段类型错误`

以下字段不能为空：

- `account.user_auth_token`
- `download.path`
- `download.format_id`（必须是整数）
- `download.min_interval`（必须是整数）

### 报 `InvalidSecretError: 尝试了 N 个 secret 全部无效`

说明从 `bundle.js` 提取的 secret 全部无效，通常原因：

1. Qobuz 前端代码结构变更，正则不再匹配 → 需要更新 `bundle.py` 中的正则
2. 网络请求被拦截或返回了非预期页面 → 检查代理是否可用，手动访问 `https://play.qobuz.com/discover` 是否能正常打开

### 所有曲目都下载失败

常见原因：

- 代理未生效：本工具没有单独的 proxy 配置项，毕竟访问Qobuz网站本身就需要自己配置好代理，因此这里不做另外的代理设置。`requests` 会读取系统代理或 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量；确认终端里的代理可用，且能访问 `https://play.qobuz.com`
- 账号无权限：`user_auth_token` 过期（`AuthError`）或会员过期
- 接口结构变化：看日志里的具体异常，是 `NetworkError`、`AuthError` 还是 `ApiResponseError`

### 程序在某首歌上卡住很久

`call_download()` 最多尝试 3 次；前两次失败后分别等待 `3 + random(2, 5)` 秒和 `9 + random(2, 5)` 秒，合计约 16-22 秒，属正常重试，不是卡死。

### file/url 下载报 `DownloadError: 解密失败`

常见原因：

- `session_infos` 和 `file/url` 响应不配对：每次 `get_file_url()` 都会重新生成 `infos`，必须使用同一次调用返回的 `data_get.session_infos`
- 缺少 `pycryptodome`：按上面的依赖说明安装
- Qobuz 更换了固定 IKM 或 MP4 box 结构：需要更新 `qobuz_decrypt.py` 顶部的常量或字段偏移

---

## 已知限制

- **依赖 Qobuz 私有 API 与前端 bundle**：Qobuz 更新前端或调整接口后，`bundle.py` 的正则和 `data.py` 的端点可能失效。
- **file/url 解密依赖固定常量**：`qobuz_decrypt.py` 里的 `SESSION_IKM`、两个 uuid box 标识和字段偏移都来自当前版本的 bundle.js；Qobuz 一旦调整，解密会明确失败（`DownloadError: 解密失败`，括号内是 `DecryptError` 的具体原因）。
- **音质可能被降级**：`format_id` 只是请求值，实际返回取决于账号权限和专辑最高音质；程序以响应里的位深/采样率为准（`track/getFileUrl` 是 `bit_depth`，`file/url` 是 `bits_depth`）。
- **`email` / `password` 未使用**：当前认证完全依赖 `user_auth_token`，请勿在公开仓库提交含真实 token 的 `config.cfg`。
- **不支持并发下载**：所有请求串行执行，通过 `min_interval` 控制频率。请勿将 `min_interval` 设为 0，以免触发风控。
- **代理通过环境变量生效**：`requests` 会读取系统代理或 `HTTP_PROXY` / `HTTPS_PROXY`，项目没有单独的 proxy 配置项；启动前请确认终端里的代理可用。

---

## 致谢

本项目特别致谢 vitiko98 的项目 [*qobuz-dl*](https://github.com/vitiko98/qobuz-dl)，本项目的签名构造在很大程度上依赖前者的探索。

本项目的`file/url` 加密音频的 AES-CBC / AES-CTR 解密代码由DeepSeek V4.1 Flash 提供。

---

## 保命声明（

脚本小子写的粪作，还望大佬海涵，轻点喷

---

## 免责声明

本项目仅供学习 Python 网络请求、正则解析、文件下载与元数据处理等技术使用。请勿用于商业用途或大规模抓取。使用者应自行确保其行为符合 Qobuz 服务条款及所在地区法律法规。项目作者不对因使用本项目造成的任何账号封禁、数据丢失或法律纠纷承担责任。
