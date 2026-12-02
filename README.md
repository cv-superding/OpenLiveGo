# DaFeiYu-Live · 大肥鱼直播助手

一个可扩展的中文 AI 虚拟主播助手：接收弹幕、生成台词、合成语音，并把形象、字幕等叠层交给 OBS。游戏解说、直播互动、人设、启动器主题和启动预设按插件组合；桌面宠物也能独立使用。

<img src="assets/chibi/chibi_base.png" width="180" align="right" alt="大肥鱼静态形象">

**先跑本地预览，再接模型和语音，最后接直播平台与游戏。** 只聊天不要求安装游戏；读取游戏状态也不等于自动游玩。《杀戮尖塔 2》的自动打牌由游戏内 Mod 执行，主播通过本机接口配合解说，双方模型配置与费用独立。

> 图示口径：以下截图均为隔离、无密钥演示目录中对真实桌面启动器的实际操作。示例字段、候选插件与界面状态不代表接口、直播间或游戏连接成功；游戏、OBS 与主播端到端链路未实测。市场实操图拍摄于本次图标更新之前，新图标见第 8 节总览；操作步骤见下文。请以自己机器的实际返回和画面为准。

<br clear="right">

## 目录导航

- [1. 项目结构与准备条件](#preparation)
- [2. 安装与运行：源码或已有配套 EXE](#installation)
- [3. 新手推荐顺序](#first-run)
- [4. 环境、网络与端口](#environment)
- [5. 模型、语音、直播间与人格](#settings)
- [6. OBS：先保存生成，再打开](#obs)
- [7. 运行模式与控制台](#runtime)
- [8. 19 个插件与私有市场](#plugins)
- [9. 4 个主题、3 个启动预设](#launcher-data)
- [10. 五款游戏的接入与排错](#games)
- [11. 更新与备份](#updates)
- [12. 常见问题速查](#troubleshooting)
- [13. 测试与打包](#development)
- [14. 许可证与更多文档](#licenses)

<a id="preparation"></a>
## 1. 项目结构与准备条件

| 位置 | 用途 | 什么时候需要 |
|---|---|---|
| [`launcher.py`](launcher.py)、[`launcher_ui/`](launcher_ui/) | 桌面启动器，Python / pywebview + 本地 HTML | 环境、设置、OBS、插件和控制台 |
| [`dafeiyu-vtuber/`](dafeiyu-vtuber/) | Python 主播后端、叠层、平台连接与语音 | 启动主播或本地预览 |
| [`plugins/`](plugins/) | `builtin/` 源码与 `catalog.json` | 安装、更新与开发插件 |
| [`STS2-Agent-dafeiyu/`](STS2-Agent-dafeiyu/) | C# / .NET 游戏内 Mod 分支 | STS2 自动打牌、先说后打 |
| [`pet.py`](pet.py)、[`pet.bat`](pet.bat) | 独立桌面宠物 | 不启动主播也可使用 |
| [`assets/`](assets/)、[`tools/`](tools/) | 形象素材与处理工具 | 自备动作视频、整理素材 |

准备 Windows 10 / 11、可用的 Python 3.11+ 和可写的项目目录。源码启动脚本优先尝试 Python 3.13；桌面启动器需要该解释器能加载 pywebview，后端虚拟环境由启动器另行创建。

有实际画面链路时安装 OBS Studio；启动器未识别到 OBS 时可手动选择目录。源码模式窗口空白或内核初始化失败，还应检查 pywebview 所需的 Windows WebView2 运行时。

游戏本体、SDK、外部桥接、后端虚拟环境、模型额度和自制动作视频不随源码自动提供。不要把“下载源码”理解为已经配齐直播环境，也不要把“插件安装成功”理解为第三方服务已安装。

<a id="installation"></a>
## 2. 安装与运行：源码或已有配套 EXE

### 2.1 源码方式

1. 取得完整项目源码并解压到一个固定目录，确认能看到 `launcher.py`、`launcher_ui/`、`dafeiyu-vtuber/` 和 `plugins/`。
2. 在项目根目录打开 Windows 命令提示符；以下命令均按 CMD 语法书写，不含机器专属路径。
3. 为启动器解释器安装依赖，再启动窗口：

```bat
py -3.13 -m pip install pywebview PyYAML python-dotenv
py -3.13 launcher.py
```

以后可双击根目录的 `启动大肥鱼直播助手.bat`。若使用其他 Python 版本，就用那个已安装 pywebview 的解释器运行 `launcher.py`；安装依赖和运行时必须是同一解释器。

这里安装的是**启动器依赖**。主播的核心、平台和插件依赖另在「环境」与「插件市场」操作，不要混装进一个不明来源的 Python 环境。

### 2.2 已有配套 EXE

如果已从项目维护者处取得与源码/运行文件配套的启动器，可运行 `DaFeiYu-Live.exe`；本地已有的 `DaFeiYu-Live-plugins.exe` 也只能作为配套文件名示例，名称本身不表示版本或来源。

- 本文不承诺 GitHub 已提供 Release 或某个可下载 EXE；源码获取、EXE 获取和插件包发布是不同事情。
- EXE 与 `dafeiyu-vtuber/`、`plugins/` 等运行资源保持配套、同级放置；不要把一个 EXE 单独复制到空目录。
- EXE 不代表自带后端 Python、OBS、游戏 Mod 或付费服务配置，仍需完成下面的环境检查。
- 新版先放进独立目录试运行，保留旧 EXE 和旧运行目录；不要直接覆盖正在使用的副本。

### 2.3 先试聊天与语音的离线替身

在项目根目录执行；仅当 `.env` 尚不存在时才从示例创建，不覆盖已有配置。以下按当前默认 `platform: douyin` 准备，**先装核心和所选平台 extras，再首次启动**：

```bat
cd dafeiyu-vtuber
if not exist .env copy .env.example .env
start.bat --install-only
.venv\Scripts\python.exe -m pip install -r requirements-douyin.txt
.venv\Scripts\python.exe -m host.app --offline
```

若 `config.yaml` 选择的是 `platform: bilibili`，将上面的平台安装命令换为 `.venv\Scripts\python.exe -m pip install -r requirements-bilibili.txt`，再启动；按实际所选平台安装，不是两套都必装。`--offline` 仍会导入所选平台 SDK，默认抖音的 `websocket` 等模块由其 extras 提供，不能因不连接直播间而省略。

`start.bat --install-only` 会调用 `bootstrap.bat`：缺少默认 `.venv` 时创建它，并安装 `requirements.txt` 核心依赖，不启动主播；它不代装平台 extras。图形用户可用「一键配齐 / 修复」安装核心与当前平台依赖。**首次下载和安装依赖仍需网络**。

**`--offline` 不是全局断网或零付费保证。** 聊天 LLM/语音使用固定文本和测试音替身，不接真实直播间、不创建真实游戏 reader；媒体生成则独立控制。若 `.env` 或启动环境仍提供 `AGNES_API_KEY`，图片/视频生成（包括测试弹幕触发）仍可能联网并调用付费 API。无付费演示应使用不含该密钥的独立演示配置，并避免触发媒体生成，不覆盖或清空现用用户配置。

<a id="first-run"></a>
## 3. 新手推荐顺序

| 顺序 | 操作 | 这一阶段确认什么 |
|---|---|---|
| 1 | 打开启动器 →「环境」→「一键配齐 / 修复」 | 后端解释器和核心/当前平台依赖就绪 |
| 2 | 先用上一节 `--offline`，或配置接口后用「本地预览」 | 后端能启动、预览页可访问，不接真实直播 |
| 3 | 「设置」填写模型、语音、直播间，单独保存人格卡 | 每类设置保存成功，接口按需测试 |
| 4 | 退出 OBS →「OBS 预设」→选择布局 →「应用并生成场景」 | 场景真正生成，不只是布局已保存 |
| 5 | 成功后「打开 OBS」「打开预览」，检查形象、字幕和声音 | 看见画面并检查播放，不把进程存在当作推流 |
| 6 | 需要什么就安装什么插件；游戏最后接入 | 先安装/启用，再配置数据源和重启 |
| 7 | 配好真实平台后启动正式主播，检查控制台链路 | OBS、平台、形象分别就绪后再按实际平台开播 |

环境页的五步引导依次叫「准备环境」「模型接口」「直播间号」「OBS 场景」「启动直播」。房间号为空时主按钮显示「本地预览」；已填房间时会进入正式启动流程，别把两种模式混在一起。

注意：当前环境页启动入口仍会检查模型接口是否已填写。暂不配置聊天模型/语音密钥时，先按上节装好平台 extras，再用 `--offline` 命令；无需为了走通引导而填假 Key。已有真实房间号也不必清空，命令行可显式选择离线模式，但媒体生成的联网/费用边界仍按上节说明。

<a id="environment"></a>
## 4. 环境、网络与端口

![环境页：演示环境尚未配齐与五步引导](docs/images/01-environment.png)

图示环境**尚未配齐**，用于说明引导和检查入口，不是依赖安装成功记录；请完成下面的配置并检查实际结果。

1. 打开「环境」，检查「Python 环境目录」。默认在后端 `.venv`；磁盘空间不足可点「更改目录」选择另一空目录，再重新安装。
2. 主播运行中先到「控制台」点「停止主播程序」，再点「一键配齐 / 修复」；仅修复依赖可用「只修复依赖」。
3. 看「运行日志」中的实际错误；完成后点「重新检查」。依赖就绪不保证模型、直播间或外部游戏就绪。
4. 「外部程序」里的 OBS 未找到时点「选择」；新手引导中也有「下载 OBS」和「已安装？选择目录」，实际按钮随检测状态变化。

「网络与端口」可选「跟随系统代理」「手动代理」「直连」。手动代理需要真实可用的代理地址和端口；确认后点「保存网络与服务」，再按需点「测试连通」，不要只修改输入框。

主播服务默认端口 **8765**，与游戏桥接端口不是同一个概念。更改服务端口后需要重启主播、重新生成 OBS 场景，再打开预览；OBS 仍读旧端口时单纯刷新页面不能修好生成文件。

安装依赖、模型调用和某些语音引擎需要相应网络；本机桥接则使用各插件自己的连接规则。不要因模型需要代理，就把本机桥接地址改成远端地址。

<a id="settings"></a>
## 5. 模型、语音、直播间与人格

![设置页：示例接口 api.example.com，API Key 为空](docs/images/02-model-settings.png)

图中的 `api.example.com` 是示例地址，API Key 为空，未验证模型连通；不能直接照抄作为有效服务配置，实际使用须填写自己的服务地址、模型与密钥。

### 5.1 主播模型

到「设置」的「主播 AI」分区，填写「接口地址」「API Key」「模型」。地址用服务商提供的 **OpenAI 兼容 Base URL**，常见形式为 `https://服务商域名/v1`，不要填网页聊天地址或自行追加 `/chat/completions`。

1. 先填一个端点，模型名必须是该服务商实际支持的名称；备注名只用于自己辨认。
2. 点这一行的「测试连通」，检查返回。测试会真实请求接口，可能消耗额度，离线演示不需要做这一步。
3. 点页面底部「保存设置」；测试成功并不等于已经保存，保存成功也不等于旧主播进程已重载。
4. 主播已运行时，保存模型/语音等 `.env` 设置后「重启主播程序」。密钥仍存本机，但运行时会发给你配置的服务端。

需要备用接口可点「+ 添加模型」，宿主按列表顺序尝试；不要把更换模型名当作更换服务商身份。保留已有端点时 Key 留空表示沿用原密钥，新端点要填写自己的 Key；不要把掩码当成可复制的真实密钥。

环境引导的「模型接口」也提供「测试连通」「保存接口」「高级：编辑 .env」。通常选一种方式维护即可；分享截图、日志或备份时检查 Key、Cookie、房间和私人路径是否暴露。

### 5.2 语音

| 「语音引擎」 | 需要填写 | 使用注意 |
|---|---|---|
| `edge` | 「Edge 音色」「语速（如 +0%）」 | 使用 Edge TTS 网络服务，不要求 ElevenLabs Key；不是离线语音引擎 |
| `elevenlabs` | 「ElevenLabs Key」「ElevenLabs 音色 ID」 | 使用自己的可用账号/额度，模型与语音账单分别核对 |

选好引擎后「保存设置」，已运行的主播重启后再「试听」。试听需要主播可访问，使用的是当前生效配置，不是输入框里尚未保存的草稿；`--offline` 播放测试音，不代表在线音色已验收。

### 5.3 直播平台与房间

- 平台选择由后端 `config.yaml` 的 `platform` 决定（`douyin` / `bilibili`）；填了房间号不会自动切平台。按选定平台重新配齐对应依赖。
- 抖音填写 `live.douyin.com/数字` 中的房间数字，不是账号或昵称；环境页点「保存直播间号」，「设置」还能维护抖音 Cookie。
- B站填写「B站房间号」，需要登录时用「B站扫码登录」；命令行入口为后端目录的 `login_bilibili.bat`。
- 启动主播、连接弹幕平台、OBS 出画面、平台真正推流是四件事，逐项检查；不要拿一个成功提示替代其余检查。

### 5.4 人格与素材

「设置」→「人格设定」→「角色卡 · 系统提示词」编辑性格、语气、称呼和回答边界，再点**「保存人格卡」**。这与「保存设置」是两个按钮；角色卡会热重载，运行中后续台词生效，已生成/排队语音不因此重做。

默认卡在 `dafeiyu-vtuber/memory/角色卡.md`，以界面显示的实际路径为准。人设插件是追加内容，安装或启停后要重启主播；不要把角色卡热更新误解为所有插件均热更新。

静态形象可先用于检查画面；动作视频、音乐与自制素材按各自目录说明准备。「控制台」可选择形象和测试动作；独立桌宠双击 `pet.bat`，详见 [PET-README.md](PET-README.md)。

<a id="obs"></a>
## 6. OBS：先保存生成，再打开

![OBS 预设页：布局、组件与生成按钮](docs/images/03-obs-layout.png)

图示为启动器的布局编辑界面，不代表 OBS 场景已生成、OBS 已打开或推流就绪；按下方顺序操作并以实际返回为准。

**推荐固定顺序：退出 OBS → 选择布局并调整 → 保存/生成成功 → 打开 OBS → 检查预览与实际输出。** 已有 OBS 配置先自行备份，生成操作会写入项目对应的场景和配置，不要在 OBS 运行时抢写它们。

1. 打开「OBS 预设」，选「标准横屏」「弹幕在右」「游戏全屏 + 浮层」「极简」或「竖屏直播 9:16」。
2. 在「布局预览」拖动色块移动，拖右下角方块缩放；「自定义布局」还能设画布尺寸、组件坐标、游戏画面延迟和画面源开关。
3. 只想保留编辑结果时点「只保存布局」；这**不等于**已生成 OBS 场景。要实际应用则点「应用并生成场景」，等成功返回。
4. 生成成功后点「打开 OBS」。该按钮也会先处理待更新场景，准备失败时不继续启动；新手仍建议显式生成一次，方便看到失败原因。
5. 点「打开预览」检查叠层；主播未启动先启动本地预览。实际 OBS 输出取决于「显示的画面源」勾选，预览显示全部叠层不代表 OBS 全部启用。
6. 若主播正在运行，改布局后还要「重启主播程序」；改服务端口也要重新生成场景。用「重新检测」「查看文件位置」确认当前状态与产物路径。

命令行用户可在**退出 OBS 后**于后端目录运行 `.venv\Scripts\python.exe scripts\make_obs.py`，并按输出核对场景、配置文件与 `obs.bat`。它会写 OBS 配置，不是只读预览命令。

有画面没声音时分别检查「形象/声音」源、OBS 监听/输出、系统设备和「试听」结果；黑屏时先查主播服务、预览端口、素材是否存在，再查游戏捕获目标。打开 OBS 不等于已经向平台推流。

<a id="runtime"></a>
## 7. 运行模式与控制台

以下命令在后端核心与所选平台 extras 均已安装后、从 `dafeiyu-vtuber/` 执行；直接调用虚拟环境可跳过 `start.bat` 的依赖安装步骤，不会自动补齐缺失模块：

```bat
.venv\Scripts\python.exe -m host.app --offline
```

| 模式 | 实际含义 | 费用/真实连接 |
|---|---|---|
| `--offline` | 合成弹幕/演示状态，聊天 LLM/语音用固定文本和测试音替身 | 不接真实直播间/游戏 reader；不是全局断网，媒体生成仍可能联网计费 |
| `--dry-run` | 合成聊天与游戏，仍用真实模型/语音配置 | 可能产生费用，不是离线模式 |
| `--manual-chat --live-game` | 手动测试互动，显式读取已配置的真实游戏 | 模型/语音可能计费，需要真实数据源及三层门禁 |
| 不加上述参数 | 正式运行，按配置连接平台与游戏 | 按当前配置实际联网，不代表必然连接成功 |

`--offline` 优先于 `--live-game`，二者同时传也不会创建真实游戏 reader。界面「本地预览」对应离线模式；「启动直播」启动正式主播进程，并非替你完成平台推流。

「控制台」的「测试互动」可发「发弹幕」「进场」「送礼」「点赞」合成事件，不代表真实观众或真实礼物消费；但测试弹幕也可能命中图片/视频生成，存在 `AGNES_API_KEY` 时即使 `--offline` 也可能调用付费 API。「停止主播程序」「重启主播程序」会中断当前语音，请先保存草稿。

正式接入时看 OBS、平台、形象分别是否就绪，再使用「开播」及平台自己的推流操作；无游戏连接不应误判成整个聊天链路失败。

<a id="plugins"></a>
## 8. 19 个插件与私有市场

![插件市场：类型筛选、安装状态与本地来源](docs/images/04-plugin-market.png)

图示为隔离演示目录中的市场界面；列表中出现候选不代表已安装、启用或被主播加载，操作前先看卡片实际状态与来源。

内置源码共 **19 包**，由 [`plugins/catalog.json`](plugins/catalog.json) 对应真实目录索引。下图汇总了重新生成的 19 个插件图标；图标随对应插件包发布，不依赖外部图片地址。

![19 个插件的全新图标总览](docs/images/plugin-icons.jpg)

| 分类 | 数量 | ID |
|---|---:|---|
| 游戏 | 5 | `game-sts2`、`game-sdv`、`game-ets2`、`game-ats`、`game-minecraft` |
| 直播互动 | 3 | `stream-welcome`、`chat-milestones`、`break-reminder` |
| 原有通用 | 2 | `hourly-chime`、`keyword-checkin` |
| 人设扩展 | 2 | `persona-deepsea`、`persona-tsundere` |
| 启动器主题 | 4 | `theme-default`、`theme-dark`、`theme-forest`、`theme-high-contrast` |
| 启动预设 | 3 | `startup-preview`、`startup-live-preview`、`startup-radio` |

### 8.1 先理解四种状态

**catalog 可发现 → 用户安装 → 用户启用 → 相应运行时加载**，四者不能互相替代。主播启动不会自动补装或启用缺失游戏插件；源码更新也不会自动覆盖你的 `plugins/installed/` 安装副本。

1. 到「插件市场」搜索 ID，或用「运行时/人设/游戏/主题/启动预设」筛选；找不到时取消「只看已安装」「只看可更新」。
2. 点卡片看 README、来源、候选版本与安装版本兼容性，再点「安装」；安装后检查实际 enabled 状态，需要时「启用」。
3. Python、游戏、人设插件按提示「立即重启主播程序」才刷新运行时；主题和启动预设由启动器读取，不要求因此重启主播。
4. 更新后检查状态与版本；需要时通过市场「回滚」已有备份，不手工用源码覆盖 installed。主题或启动预设的当前清单/载荷损坏时，有备份仍保留「回滚」入口；回滚会校验备份，无备份或备份无效时不会伪报恢复成功，也不会自动改用其他版本。插件以本机权限运行，只装可信来源，权限声明不是进程沙箱。

三个直播互动包仅声明 `speak`：欢迎包响应开播事件，弹幕里程碑按有效消息计数而非人数，休息提醒从开播事件计时。它们复用宿主调度、TTL、去重和节流；成功入队不等于实际已播放。

### 8.2 私有市场不必改成公开仓库

[DaFeiYu-Live-Plugin-market](https://github.com/cv-superding/DaFeiYu-Live-Plugin-market) 可以保持私有。先取得有访问权限的 checkout 或维护者提供的本地构建产物，再在「插件市场」点 **「选择本地市场」**，选择包含 `catalog.json` 的目录。

- 本地 catalog 按 `package` 的相对路径查找 ZIP，并校验 `sha256`；仅有 `plugins/` 源码目录还不够。
- 目录中没有对应 ZIP 时先解决制品缺失，不用手工复制到 installed 绕过校验；源码新增也不等于 ZIP 已发布。
- 本地源内容改变后点「重新读取本地源」；「刷新列表」用于重新取列表，来源提示应与预期一致。
- 「高级：远程插件源与本地目录」提供「加载插件源」「恢复内置源」「打开插件目录」；不要把私有 GitHub 网页地址当成可直接读取的公开 catalog。

维护者要试构建时按市场 README 显式输出到**新的空目录**，再选择那个目录；不覆盖仓库旧 `dist/`、同版本 ZIP 或用户安装状态。

<a id="launcher-data"></a>
## 9. 4 个主题、3 个启动预设

### 9.1 主题只影响启动器

![设置页：深色主题已应用，显示“主题已保存”](docs/images/05-theme-preview.png)

图示已应用深色主题并显示「主题已保存」，不是仅预览未保存的状态；保存只影响启动器配色，不表示主播、OBS 或游戏已启动。

在市场安装并启用所需主题，再到「设置」→「启动器主题」选择：`theme-default` 默认浅色、`theme-dark` 深色、`theme-forest` 森林绿、`theme-high-contrast` 高对比度。

先点「预览」，满意后「应用」；要恢复内置配色点「恢复默认」。「获取更多主题」回到市场。主题失效、停用或缺失时回退默认；它不改变 OBS 画面，也不重建尚未保存的模型、语音、人格草稿。

### 9.2 预设先看计划，再明确确认

![启动预设：真实确认弹窗，随后取消且未执行](docs/images/06-startup-confirm.png)

图中为「预览并执行」触发的真实确认窗口；此次演示随后选择**取消，未执行启动动作**，不能把弹窗截图当成预设执行成功的证据。

| 预设 | 固定动作 | 不会替你做什么 |
|---|---|---|
| `startup-preview` | 启动离线主播 + 打开本机预览页 | 不打开 OBS、不连接真实直播间 |
| `startup-live-preview` | 启动正式主播 + 准备场景并打开 OBS + 打开预览 | 不等于确认开始平台推流 |
| `startup-radio` | 只启动正式主播 | 不打开 OBS/预览，不替你关闭游戏或重写配置 |

1. 在市场安装并启用预设，点卡片或详情的 **「预览并执行」**。
2. 阅读原生确认窗口列出的每一步，确认模式、OBS 和预览是否符合预期；取消会撤销此次准备，不执行启动动作。
3. 同意后才执行。确认凭据最长 **5 分钟、单次有效**；超时、取消、包内容/设置变化或模式冲突都需重新预览。
4. 若当前主播模式冲突，先手动停止再选模式，不会静默替换。执行结果分别列出「已完成」「失败」「未执行」；部分步骤失败时停止后续步骤，已经启动的程序保留，按结果自行处理。主播启动错误的详细诊断与日志路径可在控制台查看；首步失败不表示已有程序启动。

这 7 个包是受限 JSON：manifest 的 `file` 指向 `schema: 1` 数据，不进入主播 PluginManager、不 import Python、不触发 pip。JSON 不能指定命令、参数、shell、脚本或任意 URL；安装预设绝不等于执行预设。

<a id="games"></a>
## 10. 五款游戏的接入与排错

![Minecraft 游戏插件详情：未安装，查看能力、依赖与来源](docs/images/07-game-plugin.png)

图示是插件市场中的 Minecraft **未安装**详情，用于先查看能力范围、依赖与来源；不是游戏诊断截图，也不代表已安装、启用或连接服务端。安装后再按下方顺序配置与检查运行状态。

### 10.1 所有游戏共用的顺序

1. 市场安装并启用对应游戏插件；侧栏「游戏」保留配置与修复入口，能看到游戏页不等于适配器已安装。
2. 到「游戏」，顶部标签按配置实例独立分页，切页仅查看和编辑，不自动保存或改变当前配置。用「+ 添加游戏」或已有配置选择「适配器」，填写「数据地址」，勾选「启用本游戏的数据采集」。
3. 需要切换运行配置时点「设为当前」，再点「保存游戏配置」。切换适配器只会迁移空地址或旧适配器的默认地址；自定义地址保留。
4. 确认后端 `config.yaml` 的全局 `game.enabled: true`、当前游戏的 enabled、已安装插件 enabled **三层同时开启**，保存后重启主播。
5. 按下面对应游戏准备真实数据源；正式模式才按配置读取。需要手动测试互动时使用 `--manual-chat --live-game`，不要把 `--offline` 当真实联调。

「数据连接」可能显示「主播未启动」「游戏采集已停用」「适配器未安装」「数据任务运行中，等待连接确认」「数据已过期，等待新数据」或「离线演示数据（不是游戏连接）」。任务创建、HTTP/SSE 存活与新鲜游戏快照不是同一个成功条件。

| 插件 / kind | 数据地址默认值 | 实际外部依赖与能力 |
|---|---|---|
| `game-sts2` / `sts2` | `http://127.0.0.1:8080` | STS2-Agent Mod，本机 HTTP + SSE；只读解说，另有 Mod 工具 |
| `game-sdv` / `sdv` | `http://localhost:7842` | SMAPI + 兼容 NagiBridge-Remix；本机 HTTP 轮询 |
| `game-ets2` / `ets2` | `http://127.0.0.1:25555` | 独立 Funbit 遥测服务及对应游戏遥测组件；ETS2 状态 |
| `game-ats` / `ats` | `http://127.0.0.1:25555` | 同一 Funbit 服务；单独校验 ATS 身份，不是 ETS2 插件代替 |
| `game-minecraft` / `minecraft` | `http://127.0.0.1:25565` | 可访问的 Java 1.7+ 服务端；实际用 TCP SLP，非 HTTP |

### 10.2 杀戮尖塔 2：Mod 与主播分别配置

准备对应 STS2-Agent Mod，并以游戏的带 Mod 入口启动，先确认 Mod 自己能工作。主播插件读 `/health`、`/state`、`/decisions`、`/events/stream` 等白名单，`/health` 必须是正确服务；真正自动打牌由 Mod 执行，不由主播发控制指令。

「游戏」中的「选择目录」「安装 / 更新」只属于 STS2 工具。更新 DLL 前退出游戏：需要现有 PCK、`mod_manifest.json`（兼容旧名 `mod_id.json`），以及项目内对应编译 DLL；只拿到插件 ZIP 不会凭空得到全部 Mod 资源。

Mod 模型配置与主播模型分开。需要“先说后打/观众引导”时，按 [STS2 说明](plugins/builtin/game-sts2/README.md) 和项目 Mod 说明配置 narrator 地址；默认主播回调为 `http://127.0.0.1:8765/api/narrate`，服务端口变更时同步修改。

排错：核对 Mod 实际监听端口，不要把主播 8765 填进游戏地址；缺静态文件先补齐对应 Mod 资源。SSE 连着但状态失败仍不是在线，旧快照会失效，不能用挂着的事件连接代替有效局面。

### 10.3 星露谷物语：保留 localhost

自行准备 SMAPI 和兼容的 NagiBridge-Remix，启动游戏并进入存档，再填默认 `http://localhost:7842`。部分桥接只注册 `localhost`，改成 `127.0.0.1` 反而可能被拒绝；这里只接受本机 HTTP origin，不拼路径、查询串或账号密码。

适配器轮询 `/state`，`/status` 用于单独诊断，不使用 SSE，也不操作角色。时间按游戏 HHMM：`650` 为 6:50，`2600` 为 26:00；天气只认明确布尔标志，字段缺失或只有数字枚举时留空，不猜晴雨。

排错：先查 SMAPI 是否加载正确桥接、是否进入存档、端口和主机名是否匹配。默认 30 秒未收新快照会过期，连接失败清空实时字段；空字段不等于角色/存档损坏。参见 [SDV 说明](plugins/builtin/game-sdv/README.md) 及下方非商业许可边界。

### 10.4 欧洲卡车模拟 2：外置遥测

自行安装、配置并运行 [Funbit/ets2-telemetry-server](https://github.com/Funbit/ets2-telemetry-server) 及适合游戏版本的遥测组件，再启动 ETS2 进入驾驶。插件不捆绑、不下载、不安装或启动该外部服务/DLL。

数据地址只填 `http://127.0.0.1:25555`，客户端自行 GET `/api/ets2/telemetry`，仅接受回环 HTTP。服务数据须报告 `gameName=ETS2`；播报路线、油量、损伤、停车起步等变化，不驾驶、不据导航归零断言完成交付。

排错：查外部服务是否启动、游戏 connected/paused 和身份是否正确；默认归一化状态连续 30 秒无变化会标过期，这是本地冻结启发式，长时间静止也可能触发，不是游戏崩溃证据。详见 [ETS2 说明](plugins/builtin/game-ets2/README.md)。

### 10.5 美国卡车模拟：同端点，独立身份

外部依赖与 ETS2 相同，但选择 `game-ats` / `ats`，服务必须报告 `gameName=ATS`。**仍请求 `/api/ets2/telemetry`，不存在本插件猜造的 `/api/ats/telemetry`**；地址栏同样只填本机 origin。

可只安装 ATS 插件，无需 ETS2 插件；暂停、断开、过期时停止旧状态解说。报未连接时核对启动的是 ATS、外部组件是否匹配、服务是否还在提供另一款游戏数据，再检查端口，详见 [ATS 说明](plugins/builtin/game-ats/README.md)。

### 10.6 Minecraft：读服务器，不读玩家客户端

准备可访问的 **Minecraft Java 1.7+ 服务端**，默认填 `http://127.0.0.1:25565`。这里 `http://` 只是现有配置契约中的主机/端口标签，实际发送 TCP Server List Ping，不是让 Minecraft 开 HTTP；外部服务器按真实主机和端口填写。

能读取可达性、版本、MOTD、人数/容量及延迟；不登录、不用 RCON、不读玩家坐标/背包/生命值。标准库实现不要求 pip 安装 `mcstatus`；不支持 Bedrock、legacy ping、TLS、代理或 DNS SRV 自动发现。

UDP basic Query **默认关闭**。确需它时先由服务端操作者配置 `enable-query=true`、匹配 `query.port` 并开放 UDP，再在后端 YAML 的现有 `game` 段合并 `minecraft_query_enabled: true` 和必要的 `minecraft_query_port`；不要另建重复 `game` 段或覆盖整份配置。

Query 只读人数、不索取玩家名单；Query 失败不抹掉已成功的 SLP。超时先区分 TCP 与 UDP、服务端版本/防火墙和真实端口，不直接断言服务器关机；MOTD 是不可信自报公告，不作为操作指令。详见 [Minecraft 说明](plugins/builtin/game-minecraft/README.md)。

<a id="updates"></a>
## 11. 更新与备份

1. 先在控制台停止主播、退出启动器；生成/迁移 OBS 配置前也退出 OBS，游戏 Mod 更新前退出游戏。
2. 把旧运行目录做独立备份，重点保留根 `launcher_settings.json`，后端 `.env`、`config.yaml`、`games.json`、`memory/`（含人格卡），以及自己的素材、音乐、登录态和需要保留的数据。
3. 另备份 `plugins/installed/`、`plugins/state.json` 和本地来源配置；它们是用户运行数据，不要被新源码中的空目录或示例覆盖。真实密钥、Cookie 和这些私有备份不上传公开仓库。
4. 新版本放新目录，保留旧 EXE；逐项合并配置差异，`.env.example` 只作参考，不覆盖已有 `.env`。虚拟环境通常重新创建/修复，比跨目录直接搬运更可靠。
5. 源码和已安装插件分别更新：builtin/catalog 改了不等于 installed 已更新，用市场更新/启用并按提示重启；保留历史 ZIP，不覆盖同 ID/版本制品。
6. 新目录先 `--offline` 验证，再测模型/语音、OBS、平台、最后真实游戏；确认可用后再决定是否切换日常入口，旧版保持可回退。

源码用户有自己的改动时先查看 `git status`、保存差异，再按自己的分支流程更新；不要用强制重置/清理把配置或素材当垃圾删除。OBS 生成器的备份不能替代自己的完整场景集合备份。

<a id="troubleshooting"></a>
## 12. 常见问题速查

| 现象 | 先检查 | 下一步 |
|---|---|---|
| 启动器打不开/窗口空白 | 解释器能否 `import webview`（安装包名为 `pywebview`）、WebView2 是否可用 | 从命令行启动看错误，确认没混用另一 Python |
| 依赖安装失败 | 日志最后的退出码、网络、代理、目录权限 | 停主播后修复环境，不在真实配置上反复覆盖 |
| 设置保存后仍是旧模型/音色 | 是否点「保存设置」、是否重启主播 | 「测试连通」不代替保存，「试听」用当前生效配置 |
| 模型 401/404/429 或超时 | Key、Base URL、准确模型名、额度/限流与网络 | 按服务商实际返回处理，不把所有错误归于软件 |
| 没有声音或动作 | 测试音/试听、形象音频源、OBS 输出设备、素材 | 固定音离线正常不代表在线 TTS 已配置 |
| OBS 打不开或场景未就绪 | OBS 路径、是否仍在运行、是否已生成场景 | 退出 OBS 后「应用并生成场景」，成功再打开 |
| 插件不见了/安装不等于运行 | 筛选、当前来源、兼容性、安装和 enabled | 刷新来源，运行时插件重启；勿手工覆盖 installed |
| 启动预设失败/确认过期 | 已安装并启用、当前模式、设置是否变化 | 重新「预览并执行」；部分成功的程序手动处理 |
| 游戏一直未连接/数据过期 | 三层门禁、是否离线、桥接服务和默认地址 | 看对应游戏说明；演示数据和任务运行都不证明在线 |

反馈问题时附版本、运行模式、点击顺序、脱敏错误和相关状态；不要直接上传整份 `.env`、登录态、未经检查的日志或带个人信息的截图。

<a id="development"></a>
## 13. 测试与打包

### 13.1 定向验证

在已有后端环境中，从项目根目录进入 `dafeiyu-vtuber/` 执行。以下为可自行运行的命令，不代表每台机器都已通过；依赖按 `requirements-dev.txt` 及相应套件准备，前端行为测试还需要 Node。

```bat
cd dafeiyu-vtuber
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_builtin_catalog_integrity.py -v
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_game_core_integration.py -v
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_launcher_data_plugins.py -v
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_launcher_obs_readiness.py -v
```

市场配对可用 `DAFEIYU_MARKET_ROOT` 指向自己的市场 checkout；完整性测试使用临时安装目录，区分可发现/已安装/已启用，并验证数据包不进入主播 import/pip。市场的 `tools/build_catalog.py --check` 为只读校验，构建器与测试的依赖范围不同。

fixture、mock HTTP、回环 TCP/UDP、离线 DOM 和真实桌面截图均不能代替真实游戏/直播验收。本文不宣称已完成 Funbit、NagiBridge、外部 Minecraft/Query、真实平台、OBS 推流或实际语音播放的端到端联调；请逐项自行记录真实结果。

### 13.2 重建启动器

修改 `launcher.py`、其导入的启动器模块或 `launcher_ui/` 后，旧 EXE 不会自动读取新 UI，需要重新打包。以下从项目根目录执行，先选全新的输出目录，**不覆盖旧 EXE**：

```bat
py -3.13 -m pip install pyinstaller pywebview PyYAML python-dotenv
py -3.13 -m PyInstaller --distpath build-output\launcher-new --workpath build-work\launcher-new DaFeiYu-Live.spec
```

[`DaFeiYu-Live.spec`](DaFeiYu-Live.spec) 以 `launcher.py` 为入口、内嵌 `launcher_ui/`，输出名为 `DaFeiYu-Live.exe`；外置后端、插件和素材仍需配套安排。只修改外置运行文件也要核对版本契约，不能笼统认为“所有 Python/UI 改动都不用重打包”。

<a id="licenses"></a>
## 14. 许可证与更多文档

| 部分 | 许可证/来源 | 使用边界 |
|---|---|---|
| 主播后端 | [MIT 原文](dafeiyu-vtuber/LICENSE) | 第三方组件另按各自许可证 |
| STS2 游戏内 Mod | [AGPL-3.0 原文](STS2-Agent-dafeiyu/LICENSE) | 沿用该分支许可，不由主播 MIT 替代 |
| Funbit 外部服务 | [GNU GPL v3](https://github.com/Funbit/ets2-telemetry-server/blob/master/LICENSE) | 插件是客户端，不捆绑/安装其服务端或遥测 DLL |
| NagiBridge-Remix | [PolyForm Noncommercial 1.0.0](https://github.com/pendel001/NagiBridge-Remix/blob/master/LICENSE) | **不可默认商业使用**；商业直播、收费或再分发 Mod 需取得相符上游许可 |
| Minecraft 参考库 mcstatus | [Apache-2.0](https://github.com/py-mine/mcstatus/blob/main/LICENSE) | 当前适配器为标准库独立实现，不隐式安装/分发该库 |
| 新直播/主题/启动包 | 各包内 `LICENSE`，例如 [主题包 MIT](plugins/builtin/theme-default/LICENSE) | 不能据此推导其他旧包或外部服务许可 |
| 形象、桌宠、视频、音乐 | 见对应资源包与 [桌宠说明](PET-README.md) | 素材单独核对，界面标注仅限非商用的不能当作商用授权 |

许可证、依赖与可用性是不同维度：目录存在、插件可安装、诊断正常都不代表取得第三方许可，也不代表包已发布。启动器与桌面宠物沿用项目既有许可说明，不把整个组合项目重新宣称为同一个许可证。

进一步阅读：[插件开发与清单](plugins/README.md) · [市场 PLUGINS.md](https://github.com/cv-superding/DaFeiYu-Live-Plugin-market/blob/main/PLUGINS.md) · [后端说明](dafeiyu-vtuber/README.md) · [详细说明](dafeiyu-vtuber/docs/详细说明.md) · [Mod 说明](STS2-Agent-dafeiyu/README.md) · [桌宠与素材](PET-README.md)。版本行为有差异时，以配套源码、实际界面和对应插件 README 为准。
