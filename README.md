# Qobuz-sc

一个基于 Python 的命令行工具，用于下载来自qobuz的无损和hires流媒体资源。

> 本项目仅用于个人学习与技术研究。使用前请自行确认所在地区的法律法规及 Qobuz 服务条款，因使用本工具产生的任何后果由使用者自行承担。

---

## 功能

- 下载单张专辑的整张或指定曲目
- 下载账号收藏中的专辑与单曲（支持当前账号直接下载，或用另一会员账号下载当前账号的收藏）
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

```bash
git clone https://github.com/Mariiiiiiiisa/qobuz_sc.git
cd qobuz_sc
pip install -r requirements.txt   # 或手动 pip install requests mutagen pycryptodome
```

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
; 用户认证必填（自有账号）：模式 1、模式 2 的收藏读写使用，仅支持 play.qobuz.com 网页端 token
user_auth_token =
; 模式 b 使用的令牌：单独 URL 下载和模式 2 的另一账号下载使用；
; 若留空，模式 b 自动回退使用上面的 user_auth_token（此时按模式 a 处理）
another_user_auth_token =
; 仅模式 b 且 another_user_auth_token 非空时生效：当该 token 来源于 telegram 时，需同时填写配套的 app_id 和 secrets（app_secret）；
; 若该 token 来源于 play.qobuz.com 网页端，两者都留空即可（程序自动回退使用 bundle.js 的网页凭据）
app_id =
secrets =

[download]
; 下载路径必填，例如 F://music//
path =
; 下载曲目的质量必填，27是默认最高音质
format_id = 27
; 最小下载间隔必填，单位秒
min_interval = 30
```

### 字段说明

| 字段                                | 必填  | 说明                                                                                                                                                                                               |
| --------------------------------- | --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `account.user_auth_token`         | 是   | 自有账号令牌（模式 a）可以是非会员账号，用于模式 1 和模式 2 的收藏读写；**仅支持 `play.qobuz.com` 网页端 token；获取方式见下文                                                                                                                 |
| `account.email` / `password`      | 否   | 当前版本未使用，保留字段                                                                                                                                                                                     |
| `account.mongodb_address`         | 否   | 当前版本未使用，预留字段                                                                                                                                                                                     |
| `download.path`                   | 是   | 下载根目录，专辑会在此目录下建同名子文件夹                                                                                                                                                                            |
| `download.format_id`              | 是   | 音质 ID，见下表                                                                                                                                                                                        |
| `download.min_interval`           | 是   | 两次下载之间的最小间隔（秒），建议不低于 30                                                                                                                                                                          |
| `account.another_user_auth_token` | 否   | 模式b 使用的会员令牌，作用于**单独 URL 下载**和**模式 2 的另一账号下载**，如果会员账号的token来源于网页，可以只填写token，不需要填写app_id和secrets。如果不来源于网页，需要填写app_id和secrets；留空时模式 b 回退使用 `user_auth_token` 并按模式 a 处理（此时 `app_id` / `secrets` 不生效） |
| `account.app_id`                  | 否   | 仅模式 b 且 `another_user_auth_token` 非空时使用；该 token 来源于 telegram 时与 `secrets` 一起填配套的纯数字 app_id；两者都留空则回退 bundle.js 网页凭据                                                                               |
| `account.secrets`                 | 否   | 仅模式 b 且 `another_user_auth_token` 非空时使用；与 `account.app_id` 配套的 app_secret，需同时填写或同时留空（只填一个会报 `ConfigError`）                                                                                       |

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

单独 URL 下载走的是**模式 b（`Core(model='b')`）**：优先使用 `account.another_user_auth_token`；如果 `another_user_auth_token` 留空，会自动回退使用 `user_auth_token` 并按模式 a 的 bundle 网页凭据请求，此时`user_auth_token`需为会员账号才可以正常下载。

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
- 输入非法编号会提示重新输入；重新输入时直接回车可取消本次选曲

下载结束后，下载失败或元数据异常的曲目会通过 `favorite/create` 加入**当前下载账号**（即模式 b 实际使用的 token 对应账号）的收藏，避免漏歌。

下载完成后，程序会询问是否继续：

```
下载完成，是否继续下载。是请输入专辑链接，否则任意键退出
```

输入新的专辑链接可继续，输入其他任意内容退出。

### 2. 下载收藏（当前账号）

输入 `1`，程序使用模式 a（`Core(model='a')`）操作**自有会员账号**，因此 `account.user_auth_token` 必须是 `play.qobuz.com` 网页端 token。程序会：

1. 拉取当前账号收藏的专辑 ID 列表与单曲 ID 列表
2. 逐张专辑下载全部曲目，完成后**删除该专辑收藏**；下载失败或元数据异常的曲目会以单曲形式重新加入收藏，避免漏歌
3. 收藏单曲逐首下载，**只有成功才删除收藏**，失败则保留
4. 单张专辑或单首曲目在下载、重新收藏、删除收藏环节出现接口异常时，只记录错误日志并跳过该条，不会中断后续收藏的处理

如果介意收藏被删除，请不要使用该模式，改为输入专辑链接手动下载。

### 3. 从其他账号下载收藏

输入 `2`，程序会读取当前自有账号（`account.user_auth_token`）收藏的专辑/单曲，并用 `account.another_user_auth_token` 对应的会员账号下载到同一个 `download.path`。

模式 2 中：

- **当前账号（`core1`）走模式 a**：使用 `user_auth_token` + bundle.js 的网页凭据，只支持 `play.qobuz.com` 网页端 token；负责读取收藏列表、把失败曲目重新收藏、删除已处理的收藏。
- **下载账号（`core2`）走模式 b**：
  - `another_user_auth_token` 非空，且 `app_id` / `secrets` 都填写：使用自定义凭据，`profile` 固定为 `qbz-1`，不抓取 `bundle.js`；
  - `another_user_auth_token` 非空，且 `app_id` / `secrets` 都留空：回退使用 `bundle.js` 的网页凭据（适用于普通网页端 token）；
  - `another_user_auth_token` 非空，但 `app_id` / `secrets` 只填一个：报 `ConfigError`（配置不完整）；
  - `another_user_auth_token` 留空：回退使用 `user_auth_token` 并按模式 a 处理（此时即使填了 `app_id` / `secrets` 也不会使用，模式 2 相当于用同一个自有账号下载并删除其收藏，请谨慎使用）。

流程与模式 1 类似：收藏列表读取、失败曲目重新收藏、删除收藏作用于 `user_auth_token` 对应的当前账号；专辑/曲目音频元数据获取和音频下载由模式 b 的账号完成。单张专辑或单曲处理失败同样只跳过该条、继续后续收藏。需要注意的是：不建议账号之间进行跨区下载，例如：美区账号去下载日区账号的歌曲，如果该曲目在美区不存在会 404 报错。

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
  │    └─ DataGet.__init__(model)
  │         ├─ 模式 a：创建 Bundle()（请求 /login、下载并解析 bundle.js，提取 app_id/secrets/profile）
  │         ├─ 模式 b：按 select_token('b') 选择凭据（仅在需要 bundle 凭据时才创建 Bundle）
  │         │    ├─ another_user_auth_token 非空 + app_id/secrets 都填：用配置凭据，profile='qbz-1'，不抓 bundle
  │         │    ├─ another_user_auth_token 非空 + app_id/secrets 都空：用 Bundle 网页凭据
  │         │    ├─ another_user_auth_token 非空 + 只填一个：抛 ConfigError
  │         │    └─ another_user_auth_token 为空：回退模式 a（用 user_auth_token + Bundle 网页凭据）
  │         └─ cfg_setup()                 逐个 secret 调用 session/start 测试并选出可用项
  │                                      （仅 400 且报签名错误判 secret 无效；401/403 保留 secret；
  │                                        非 JSON 响应抛 ApiResponseError；网络/5xx/429 直接上抛）
  │
  ├─ main(text)
  │    ├─ 输入 URL（Core('b')）：album_data -> call_core -> 选择曲目 -> run_download
  │    │    ├─ album/get 按 total/offset 自动分页合并全部曲目
  │    │    ├─ call_download(track_data)
  │    │    │    ├─ 检查 streamable
  │    │    │    ├─ 最多 3 次：track/getFileUrl + downloader.download_music
  │    │    │    │   （网络/5xx/下载失败/429 重试，429 优先按 Retry-After 等待；鉴权/404 等直接失败）
  │    │    │    └─ 失败抛 TrackDownloadError，由 run_download 收集 failed_tracks
  │    │    └─ 失败/异常曲目 create_track 加入“当前下载账号”（模式 b token）的收藏
  │    │
  │    ├─ 输入 1：自有账号收藏（Core('a')，user_auth_token 须为网页 token）
  │    │    ├─ 专辑：整张下载 -> delete_album；失败曲目 create_track 重新收藏
  │    │    └─ 单曲：成功 -> delete_track；失败保留
  │    │    （单条收藏后续流程异常仅跳过该条，继续处理后续收藏）
  │    │
  │    └─ 输入 2：读取自有账号收藏并用模式 b 账号下载
  │         ├─ core1 = Core('a')：读取 user_auth_token 的收藏；失败曲目 create_track、删除收藏都在 core1 上执行
  │         └─ core2 = Core('b')：用 another_user_auth_token（或回退账号）获取元数据并下载音频
  │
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
- `download.format_id`
- `download.min_interval`

### 报 `ConfigError: 模式2 配置不完整`

`account.app_id` 和 `account.secrets` 必须同时填写或同时留空。只填其中一个时程序会报缺少哪一项；如果不想用自定义凭据，把两项都留空即可回退 bundle.js 网页凭据（前提是 `another_user_auth_token` 已填且为网页端 token）。

### 模式 1 / 模式 2 读取收藏时报 `AuthError`（HTTP 401）

模式 1 的 `core1` 和模式 2 读取收藏的 `core1` 都固定走**模式 a**（bundle.js 网页凭据，`app_id=798273057`），`account.user_auth_token` **必须是 `https://play.qobuz.com` 网页端登录后获取的 token**。

如果在这里填入 telegram 来源的 token（例如绑定 `app_id=312369995` 的新 token），会在 `favorite/getUserFavoriteIds` 或 `session/start` 返回 401。这是设计上的区分：自有账号收藏读写只支持网页端 token；telegram token 请填在 `another_user_auth_token` 并配好 `app_id` / `secrets`（可用于单独 URL 下载或模式 2 的下载账号）。

### 报 `InvalidSecretError`

**bundle 凭据（模式 a，或模式 b 回退 bundle）：** `尝试了 N 个 secret 全部无效` 说明从 `bundle.js` 提取的 secret 全部因签名错误（HTTP 400 且报 `request_sig` 错误）被拒绝，通常原因是：

1. Qobuz 前端代码结构变更，正则不再匹配或 secret 解码失效 → 需要更新 `bundle.py` 中的正则/解析逻辑
2. 代理/风控返回了非 JSON 页面：现在会**直接抛出 `ApiResponseError`** 而不是 `InvalidSecretError`，看到 `ApiResponseError` 时请优先检查代理是否可用、能否正常访问 `https://play.qobuz.com/discover`

**模式 2（自定义凭据）：** 报 `模式2 自定义凭据校验失败` 说明 `session/start` 因签名错误被拒绝，通常原因是 `account.app_id`、`account.secrets` 与 `another_user_auth_token` 不配套（例如 token 来源于 telegram，但填了网页客户端的 app_id），或 secret 已失效。若模式 2 的 `app_id`、`secrets` 都留空，则会回退 bundle.js 凭据，失败时按上面的 bundle 排查方式处理。

> 注意：`session/start` 返回 401/403 只代表账号 token 被拒绝（例如当前账号是非会员），只要不是 400（签名/secret 错误），程序会保留该 secret 继续执行，不会再把所有 secret 误判为无效。模式 2 中当前账号只负责收藏读写，音频下载由模式 b 的账号完成。

### 所有曲目都下载失败

常见原因：

- 代理未生效：本工具没有单独的 proxy 配置项，毕竟访问Qobuz网站本身就需要自己配置好代理，因此这里不做另外的代理设置。`requests` 会读取系统代理或 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量；确认终端里的代理可用，且能访问 `https://play.qobuz.com`
- 账号无权限：`user_auth_token` 过期（`AuthError`）或会员过期
- 接口结构变化：看日志里的具体异常，是 `NetworkError`、`AuthError` 还是 `ApiResponseError`

### 程序在某首歌上卡住很久

`call_download()` 对可重试错误（网络错误 `NetworkError`、服务端 5xx `ServerError`、下载/写标签失败 `DownloadError`、限流 `RateLimitError`）最多尝试 3 次：

- 普通可重试错误前两次失败后分别等待 `3 + random(2, 5)` 秒和 `9 + random(2, 5)` 秒，合计约 16–22 秒，属正常重试，不是卡死；
- 遇到 429 限流时，如果响应带 `Retry-After`，会优先按该秒数等待（可能更长）；
- 401/403（`AuthError`）、404（`NotFoundError`）等鉴权或资源错误**不会重试**，直接记为该曲目下载失败并加入失败列表（日志会标明异常类型，不会误报成“未知异常”）。

### file/url 下载报 `DownloadError: 解密失败`

常见原因：

- `session_infos` 和 `file/url` 响应不配对：每次 `get_file_url()` 都会重新生成 `infos`，必须使用同一次调用返回的 `data_get.session_infos`
- 缺少 `pycryptodome`：按上面的依赖说明安装
- Qobuz 更换了固定 IKM 或 MP4 box 结构：需要更新 `qobuz_decrypt.py` 顶部的常量或字段偏移

---

## 已知限制

- **依赖 Qobuz 私有 API 与前端 bundle**：Qobuz 更新前端或调整接口后，`bundle.py` 的正则和 `data.py` 的端点可能失效。
- **file/url 解密依赖固定常量**：`qobuz_decrypt.py` 里的 `SESSION_IKM`、两个 uuid box 标识和字段偏移都来自当前版本的 bundle.js；Qobuz 一旦调整，解密会明确失败（`DownloadError: 解密失败`，括号内是 `DecryptError` 的具体原因）。
- **音质可能被降级**：`format_id` 只是请求值，实际返回取决于账号权限和专辑最高音质；程序以响应里的位深/采样率为准（`track/getFileUrl` 是 `bit_depth`，`file/url` 是 `bits_depth`），并结合曲目/响应里的 `restrictions` 打印降级提示。
- **模式 a 仅支持网页端 token**：模式 1 和模式 2 的自有账号收藏读写走模式 a，只支持 `play.qobuz.com` 网页端 token；telegram token 只能用于模式 b（单独 URL 下载或模式 2 的下载账号）。
- **单独 URL 下载的失败曲目收藏到下载账号**：单独 URL 下载走模式 b，失败或元数据异常的曲目会加入模式 b 实际使用 token 对应账号的收藏；若 `another_user_auth_token` 留空，模式 b 回退用 `user_auth_token`，此时两者是同一账号。
- **`email` / `password` 未使用**：当前认证完全依赖 token，请勿在公开仓库提交含真实 token 的 `config.cfg`。
- **不支持并发下载**：所有请求串行执行，通过 `min_interval` 控制频率。请勿将 `min_interval` 设为 0，以免触发风控。
- **代理通过环境变量生效**：`requests` 会读取系统代理或 `HTTP_PROXY` / `HTTPS_PROXY`，项目没有单独的 proxy 配置项；启动前请确认终端里的代理可用。

---

## 致谢

本项目特别致谢 vitiko98 的项目 [*qobuz-dl*](https://github.com/vitiko98/qobuz-dl)，本项目的签名构造在很大程度上依赖前者的探索。

本项目的`file/url` 加密音频的 AES-CBC / AES-CTR 解密代码由DeepSeek V4.1 Flash 提供。

---

## 保命声明（

脚本小子的粪作，写着玩。

---

## 免责声明

本项目仅供学习 Python 网络请求、正则解析、文件下载与元数据处理等技术使用。请勿用于商业用途或大规模抓取。使用者应自行确保其行为符合 Qobuz 服务条款及所在地区法律法规。项目作者不对因使用本项目造成的任何账号封禁、数据丢失或法律纠纷承担责任。
