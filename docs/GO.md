# OpenLiveGo · 直播助手使用说明

[主项目](https://github.com/cv-superding/OpenLiveGo) · [插件市场（MIT）](https://github.com/cv-superding/OpenLiveGo-plugin-market) · [LiveGo 本机中转](../plugins/go/livego/README.md)

## Windows 使用 ZIP（普通用户）

**下载 Windows 使用 ZIP → 解压 → 双击 `OpenLiveGo.exe`。** 离线彩排无需 Go、Python 或任何 BAT，也不需要单独的桌宠 EXE；桌宠是历史可选开发能力，不是直播必要组件。Windows x64 仍需 [Microsoft Edge WebView2 运行时](https://developer.microsoft.com/microsoft-edge/webview2/)。

1. 从 [Releases 发布页](https://github.com/cv-superding/OpenLiveGo/releases)下载新版发布提供的 **`OpenLiveGo-windows-amd64.zip`**。若尚未提供该文件，请等待新版；`OpenLiveGo-source.zip` 和 GitHub 的 `Source code (zip)` 仅供开发，不是普通安装包。
2. 完整解压到可写的新目录，进入 `OpenLiveGo/`，双击唯一的启动程序 **`OpenLiveGo.exe`**，默认显示「环境」。`launcher_ui` 随 EXE 打包；打开窗口时不启动主播、不占用直播端口，也不打开外部浏览器。
3. 点「本地预览」启动离线主播并进入「控制台」。无需模型密钥或房间号，使用本机 SAPI 和固定台词，不登录、不推流、不调用模型。端口被占用时，在「环境 → 网络与端口」更改并保存后重试。
4. 要看画面、听声音，点「打开形象预览」才会打开浏览器，也可在 OBS 中加载形象页。形象就位后，用「测试互动」发送模拟弹幕。「开始彩排」只开始本地场次。
5. 「停止主播程序」保留启动器窗口；关闭窗口会停止它启动的主播并释放端口。仅关闭形象预览不会停止主播。

**单启动程序不等于单物理文件。** 使用包已配齐 `dafeiyu-vtuber/config.yaml`、`dafeiyu-vtuber/overlay/`、`plugins/` 及随包图标、许可声明等资源，请保持完整目录，不要删资源、单独移动 EXE，或再与源码包、桌宠 BAT/EXE 拼装。Windows 使用包保留原图标和启动页品牌素材，依各自原有授权，不因根目录 MIT 许可证而统一重新授权；默认叠层仍使用 MIT「泡泡鱼」示例。个人资料与本机配置仍不随包分发，使用包也不代表已配齐平台、OBS 和在线服务。

<a id="常用命令项目根目录powershell"></a>
## 常用命令（可选，Windows 使用包根目录，PowerShell）

以下命令从解压后的 `OpenLiveGo/` 执行，不是首次启动前置步骤；源码构建与历史兼容入口另见下方开发说明。

```powershell
.\OpenLiveGo.exe -offline -tts tone -open -port 8766    # 测试音，绕开已有端口
.\OpenLiveGo.exe -offline -tts windows -open
```

带命令行参数时，使用 `-desktop` 保留桌面窗口，例如 `.\OpenLiveGo.exe -desktop -root . -tts tone`。不带 `-desktop` 的命令行参数启动独立服务，`-open` 显式打开网页版，按 `Ctrl+C` 停止命令行服务。网页版控制台默认 `http://127.0.0.1:8765/`，预览 `/overlay/preview/?avatar`，健康检查 `/health`，实际端口以启动输出为准。仅允许本机访问。无法播放中文时检查 Windows 语音包；仅测试画面可选 `-tts tone`。

先读取 `dafeiyu-vtuber/config.yaml`，再依次应用 `-config 文件.yml`、`launcher_settings.json` 中的端口和布局，最后应用 `-port`。Go 和 Python 启动器共用项目根目录的 `launcher_settings.json`。首次运行使用默认设置，保存路径、网络或布局时会自动创建这个本机文件。Git 会忽略它，换电脑前请单独备份。模型和语音字段来自 `dafeiyu-vtuber/.env`，不要覆盖已有文件。角色卡 `dafeiyu-vtuber/memory/角色卡.md` 下次在线回复时重读。`system` 网络使用 Go 环境代理，`direct` 直连。

**真实模型彩排会产生 API 费用**。配置 `DEEPSEEK_HOST_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_HOST_MODEL` 或 `DEEPSEEK_ENDPOINTS` 后，显式运行 `.\OpenLiveGo.exe -dry-run -tts windows -open`。外部端点要求 HTTPS；本机可用 HTTP。`-tts elevenlabs` 还需要 `ELEVENLABS_API_KEY` 和 `ELEVENLABS_VOICE_ID`。`-max-speeches N` 限制发到播放器的条数，不是花费上限。`-tts edge` 使用微软在线神经语音，需要联网、Python 3.10+ 和已安装的 `edge-tts`；可通过 `EDGE_TTS_VOICE` 选择晓晓（`zh-CN-XiaoxiaoNeural`）或晓伊（`zh-CN-XiaoyiNeural`），`EDGE_TTS_RATE` 调整语速，`EDGE_TTS_PROXY` 指定回环 HTTP 代理，`EDGE_TTS_PYTHON` 指定绝对 Python 路径。它会把台词发送到在线语音服务，不能当作离线引擎，也不会在失败时回退到 Windows SAPI。

## OBS 和输入

桌面版「OBS 预设 → 保存并导出场景」将 JSON 写入 `dafeiyu-vtuber/runtime/OpenLive.json`，不会改写 OBS 的配置目录。「只保存布局」不更新导出文件。网页版也可选「下载 OBS 场景」。先在 OBS 备份当前集合，再手动导入，检查画布、游戏捕获窗口和声音路由。端口或画布变更后重新导出。浏览器和 OBS 只选一个形象播放器，要在 OBS 出声请关闭已抢先就绪的预览。曲库文件放在 `dafeiyu-vtuber/music/`。

### LiveGo 本机中转（Windows x64，可选）

1. 在桌面版「插件市场」安装并启用 **LiveGo 本机中转**，点击「管理中转」进入「OBS 预设」。安装与启用只改变插件状态，不下载组件，也不启动服务。
2. 点「下载组件」，启动器会获取并校验 GitHub 官方 LiveGo `0.0.20`。若下载失败，可从[官方发行页](https://github.com/gwuhaolin/livego/releases/tag/0.0.20)下载 `livego_0.0.20_windows_amd64.tar.gz`，原样放入 `dafeiyu-vtuber/runtime/livego/`，再点「刷新」。不需要解压。
3. 点「启动中转」。在 OBS「设置 → 直播」选「自定义」，服务器填写 `rtmp://127.0.0.1:1935/live`，推流码使用界面显示的**本次推流码**。重启中转后需要在 OBS 更新推流码，不要填写直播平台密钥。
4. 确认 OBS 目标为 `127.0.0.1` 再开始推流。显示「正在接收」后，可把 HTTP-FLV（`7001`）或 HLS（`7002`）地址复制到兼容播放器。HLS 要等首批分片生成。推荐 H.264 + AAC、关键帧间隔 2 秒。
5. 在 OBS 停止推流，再点「停止中转」。停用、卸载或关掉启动器也会停止该窗口启动的中转，已下载的压缩包会保留。

LiveGo 不依赖 AI 主播进程，也不会自动修改 OBS、开始推流或把流转发到平台。三项服务和临时管理端口都只监听 `127.0.0.1`；端口已被占用时不会接管已有进程。播放地址可由本机其他程序访问。见[插件说明](../plugins/go/livego/README.md)。

### 命令行输入

启用 `-stdin` 后每行读取一条 UTF-8 JSON，结束输入不会关闭控制台。

```jsonl
{"kind":"danmaku","id":"m1","uid":"123","name":"小蓝","text":"晚上好"}
{"kind":"delete","ids":["m1"]}
```

## 本地事件与只读游戏

Go 版接收**已经标准化的本机事件**，不是输入房间号直接登录。先启动你有权使用的采集器，确认它能提供下面的 JSON，再把示例端口、路径换成实际值。`-platform` 和 `-bridge` 必须一起指定，单个连接只对应一个来源。

```powershell
.\OpenLiveGo.exe -offline -open -platform bilibili -bridge ws://127.0.0.1:19001/events
.\OpenLiveGo.exe -offline -open -platform douyin -bridge ws://127.0.0.1:19002/events
```

- 上述命令任选一条。使用回环 IP 和显式端口，不带账号、查询参数或令牌。每个 WebSocket 文本帧一条 JSON，最大 64 KiB；空闲时建议每 30 秒发送 `{"kind":"heartbeat"}`。90 秒未收到消息会重新连接，重试间隔最长 30 秒。“已连接”指的是采集器，不表示直播间或 OBS 已就绪。
- 观众事件支持 `danmaku`、`sc`、`enter`、`gift`、`follow`、`like`，采集器需提供非空 `text`。`live` 和 `offline` 分别开始和结束本地场次，`delete` 携带 `ids`。`-stdin` 可在每行指定 `source` 为 `bilibili` 或 `douyin`；桥接连接则使用命令行指定的来源。
- 同一来源的 `id` 用于去重和撤回，`uid` 用于用户限额及场次统计。推荐使用字符串表示大整数和带前导零的编号，勿自行加平台前缀。撤回时使用原始编号和相同来源。仅播完的回复进入模型历史；撤回会移除对应记录，切场清空模型历史。已发送给服务商的内容和已发生的费用不能撤销。

```jsonl
{"source":"douyin","kind":"danmaku","id":"0022","uid":"987","name":"小蓝","text":"建议：下个路口休息"}
{"source":"douyin","kind":"delete","ids":["0022"]}
```

游戏示例无需游戏本体，`ets2` 可换为 `ats` 或 `minecraft`：

```powershell
.\OpenLiveGo.exe -offline -game ets2 -game-url demo -open
```

实际接入时把 `demo` 换成可读的本机 HTTP JSON 完整地址，如 `http://127.0.0.1:25555/api/ets2/telemetry`（以本机桥接服务为准）。只读 GET，不自动安装 Mod、不控制游戏。卡车读取 `game.connected`、`game.gameName`（ETS2 或 ATS）、`truck.speed` 及可选暂停、燃油提醒；Minecraft 读取 `players.online/max` 或 `response.players.online/max`，不直连游戏端口。示例标记为“示例”，不计为真实在线。数据格式可对照源码仓库中的 `plugins/builtin/game-*/fixtures/`（开发样例，不保证随 Windows 使用包提供）。

有效游戏状态下，弹幕以「建议：」开头可进入临时建议列表。`GET /api/guidance` 只返回建议，不执行指令。`POST /api/narrate` 需要同源 `Origin` 和 JSON；普通模式返回 `said`，`overlap` 模式还需 `action_id`、`run_id` 和正数 `start_budget_ms`，只有选中的播放端确认起播才返回 `started`。用 `cancel` 和相同两项 ID 可撤销未起播请求。

### 从桌面「游戏」页进行联动彩排

先到「设置」保存模型和语音配置 → 在「游戏」单独确认「启动 AI 联动模式」（可能联网计费，服务模式 `dry-run` 不等于离线）→ 自行启动游戏和独立 adapter，核对当前 profile 与数据地址 → 另行确认「开始联动彩排」→ 等新鲜数据后检查解说，或按提示确认一次手动解说验证。离线模式不调用真实 AI，`demo` 数据也不代表游戏已连接。

按「实际场次 → 插件实际加载 → 数据新鲜度 → 生成 → 播放」查看卡点，核对公开角色位置、更新时间与最近解说；配置在折叠区。无可靠实时手牌或敌人意图时不猜测，诊断仅展示经白名单筛选的公开摘要，不返回私有结构化游戏上下文。本页不启动 adapter、不执行插件 Python、不自动打牌或平台开播；启动 AI 也不启用付费素材、更新检查或记忆。保存配置/启动AI不代表接通真实游戏，须核对实际数据与播放回执。

## 桌面启动器和网页版的区别

想制作或安装动态插件请先看 [Go 动态插件说明](GO_PLUGINS.md)。独立市场的[制作指南与示例](https://github.com/cv-superding/OpenLiveGo-plugin-market/blob/main/PLUGIN_DEVELOPMENT.md)同时说明 Python 与 Go 两种契约；Go 宿主可安装新 ID，不执行包内 `plugin.py`。

- 桌面端使用原来的「环境、控制台、游戏、OBS 预设、插件市场、设置」六页。设置页可编辑本地模型配置和角色卡；密钥留空表示保留，变更端点地址须重新填写密钥。已保存的在线配置不会让离线预览自动计费。
- 桌面端插件市场既管理内置项，也支持 HTTPS/本地市场、ZIP 导入、授权、配置、热重载、更新与回滚。WASM 安装后默认停用，需按摘要授权能力后才能启用；界面分别显示启用、实际加载状态和已加载版本。网页控制室共用同一套控制接口，但禁止 LiveGo 与本机路径操作。游戏插件安装并启用后，在「游戏」添加配置，选择 `demo` 或本机 HTTP JSON 完整地址，保存后重启主播。桌面启动预设只提供查看和选择，命令行 `-preset` 才会读取其预览选项。
- 在线模型彩排可在桌面「游戏」单独确认「启动 AI 联动模式」，也可显式使用命令行 `-dry-run`。默认启动仍离线；重启在线主播必须再次明确确认，不自动切模式。付费素材生成或版本查询仍须各自显式指定对应的命令行选项，不随 AI 模式启用。以下「工具与设置」指 `-open` 打开的网页控制室。

## 网页控制室 → 工具与设置

| 面板 | 操作和边界 |
|---|---|
| 插件市场 | 先安装，WASM 再授权，然后启用。内置 5 个互动、3 个只读游戏、2 个人设、4 个主题、3 个启动预设；也可读取 HTTPS 市场或导入 ≤24 MiB 的 ZIP。记录在 `dafeiyu-vtuber/runtime/go-plugins.json`。WASM 默认不能访问文件、密钥或网络；安装不会启用，摘要校验不等于作者认证。互动在开始彩排后生效；游戏可点“演示”，命令行指定来源时不能切换演示。 |
| 启动预设 | 主题、人设、预设各自互斥。人设用于在线回复。启用预设后用 `-preset` 启动，按预设打开独立预览或仅运行服务，`-open` 优先打开控制室。不会自动启动 OBS、联网计费或开播。 |
| 画面素材 | 把 PNG/JPEG（≤20 MiB）、MP4/WebM（≤128 MiB）放在 `dafeiyu-vtuber/overlay/media/` 直属目录，刷新后选择位置和时长，0 秒表示常驻。点击“展示”或“隐藏素材”，需打开形象页。 |
| 场次记忆 | 默认关闭。加 `-memory` 后点击“开始彩排”，再点击“结束彩排”结算；直接退出不结算。按标识摘要计数，不保存原始 UID、昵称或弹幕正文。时长达到 `diary.min_minutes`（默认 30）才写统计日记。数据在 `dafeiyu-vtuber/runtime/go-memory/`，不覆盖旧版记忆。清除需先结束场次并确认，无法撤销。 |
| 运行设置 | 编辑端口、代理、画面布局、游戏延迟和 OBS 路径。只保存改过的字段，**与 Python 版共用** `launcher_settings.json`。修改前备份已有文件至 `dafeiyu-vtuber/runtime/launcher_settings.json.bak`；检测到并发修改时先重新读取。保存或恢复后重启生效，OBS 路径仅保存。 |
| 环境检查 | 只查本地文件及配置状态，不显示密钥。添加 `-allow-update-check` 后仍需点击并确认，才会通过本机已登录的 `gh` 查询项目最新发布。比较的是原仓库基线 `v1.7.8`，不是 Go 发行版本。不会下载或安装。 |

**生成素材可能计费。** 本地展示不需要密钥。在线手动生成需要同时配置模型和 `AGNES_API_KEY`，可选 `AGNES_BASE_URL`、`AGNES_IMAGE_MODEL`、`AGNES_VIDEO_MODEL`。只有显式指定 `-dry-run -paid-media` 且配置有效才开放生成；控制室提交前再次确认，生成成功即展示。一次只处理一个任务，图片、视频分别冷却 150、300 秒；取消等待不保证取消上游计费。不自动接受观众生成请求。

## 验证范围与回退

以下为既有源码与桌面能力的验证记录，不代表新版 Windows ZIP 已发布，也不替代真实推流验收。

- **本机已验证**：Windows amd64 构建、原版图标、从中文含空格路径双击打开独立窗口、六页导航、离线彩排和模拟弹幕、保存房间号、安装和启用内置游戏插件、导出竖屏 OBS 场景，以及关闭窗口后的端口释放。另测过网页控制室和原叠层、字幕与播放回执、SAPI 中文 WAV、备份及重启读取、本地图片展示。OBS 未实测导入和推流，桌宠仅验证构建、图标和自动化用例。
- **LiveGo 本机中转**已在 Windows x64 的独立启动器中验证安装、启用、下载、启停、推流码显示与离开页面后清空、关闭窗口后端口释放。另用 FFmpeg 向本机中转推送合成画面和声音，FFprobe 确认 HTTP-FLV 和 HLS 均包含 H.264 视频和 AAC 音频。没有使用 OBS 实际推流或连接直播平台。
- B 站和抖音事件桥接、三款游戏数据、模型切换、ElevenLabs、Agnes 和版本查询仅用本地样例或模拟验证，未使用真实直播间或付费接口。
- **未替代的原版能力**：平台授权直连、执行第三方 Python 插件、长期文字印象和自动总结/发布、OBS 自动启动和导入、在线连通性测试与自动升级。Go 版已支持动态数据包与 WASM 插件，也支持显式配置的 Edge 在线神经语音，但不是 Python 插件运行时。需要原 Python 插件时先停止 Go 服务、备份共享设置与个人数据，再按 [主仓库 README 中的历史 Python 开发/兼容说明](https://github.com/cv-superding/OpenLiveGo#preparation)操作；这些入口不属于 Windows 使用 ZIP。

## 源码开发与历史兼容入口

以下仅用于开发，不是普通 Windows 使用 ZIP 的安装步骤。在独立源码目录准备 [Go 1.25+](https://go.dev/dl/)，首次构建需要 Go 模块缓存或可访问的模块代理。**修改源码或图标后，先关闭该目录启动的程序再重建**，并保留正在使用的旧副本。

```powershell
.\tools\windows\Build-Go.bat
.\OpenLiveGo.exe
# 历史可选桌宠，仅供开发兼容；不属于直播启动流程
.\tools\windows\Build-Go.bat --with-pet
.\legacy\desktop-pet\Pet-Go.bat -size 288
```

`tools/windows/Build-Go.bat` 默认只构建项目根目录的 `OpenLiveGo.exe`；只有显式传入 `--with-pet` 才额外构建 `build/legacy/desktop-pet/OpenLiveGo-pet.exe`。构建仍通过 `tools/winicon` 将 `app-icon.ico` 编译为共用的 Windows 资源；全新检出时直接执行 `go build` 会跳过图标生成。普通 Windows 使用 ZIP 只保留一个直播启动程序，不要求分发或运行桌宠。

源码构建后只从根目录 `OpenLiveGo.exe` 启动；构建脚本位于 `tools/windows/`，历史 Python 启动器及其 spec/BAT 位于 `legacy/python-launcher/`，桌宠入口与[说明](../legacy/desktop-pet/README.md)位于 `legacy/desktop-pet/`。根目录不保留旧 BAT、Python 或 spec 转发入口，不要将历史入口与源码及 EXE 拼成普通安装包。旧名称 EXE 不会随源码更新自动替换；先关闭旧窗口，再运行新程序。主播 EXE 会先在自身目录、再在 `build` 的上一级查找资源，最后尝试当前工作目录；桌宠批处理会将工作目录切到项目根。直接运行嵌套目录中的桌宠 EXE 时，请显式用 `-root` 指定项目根；显式 `-root` 始终优先，包括 `-root .`。主播需要 `dafeiyu-vtuber/config.yaml` 和叠层，历史桌宠需要 `assets/chibi/chibi_base.png`。

## 打包 Windows 使用 ZIP（维护者）

**仅供维护者，在完整 Git 源码检出的根目录执行。** 打包器复用源码导出器，按已提交的 `HEAD` 导出和构建，不包含暂存区或工作区改动；开发改动需先按自己的流程提交后才会进入包。独立的 `OpenLiveGo-source.zip` 不保证收录 `export_go_source.py` 或 `package_windows.py`，不能把解压源码 ZIP 当作此命令的运行环境。维护者需准备 Git、本机 Go 1.25+、Python 3.10+、支持 WebP 的 Pillow，且 Go 依赖已缓存；打包不代下依赖或工具链。普通用户不需要查看或执行本节。

```powershell
python -I -B -X utf8 tools/package_windows.py --output build/windows-new/OpenLiveGo-windows-amd64.zip
```

输出必须使用新的 ZIP 路径；目标文件已存在时会报错而不覆盖，示例路径已有文件时请换新目录，不改旧制品。产物解压根目录为 `OpenLiveGo/`，唯一启动程序为根目录的 `OpenLiveGo.exe`，配置、叠层、插件和许可声明等资源随包保留。Windows 使用包按同一已提交 `HEAD` 的精确白名单保留原图标和启动页品牌素材，依各自原有授权，不因根目录 MIT 许可证而统一重新授权；默认叠层仍使用 MIT「泡泡鱼」示例，运行配置仍使用全新示例，不混入个人资料或本机 `.env`、`runtime`。独立 Go 源码包继续采用导出器的示例净化行为，与 Windows 品牌保留分开。该命令仅本地打包，不上传、不发布、不改旧发布资产。

## 导出独立 Go 源码包

**以下 ZIP 仅供开发，不是 Windows 使用安装包。** 在完整仓库的根目录运行以下命令。导出工具需要 Git、Python 3.10+ 和支持 WebP 的 Pillow。构建和运行导出包只需前文列出的 Go 和 Windows 环境。

```powershell
python -I tools/test_export_go_source.py -v
python -I tools/export_go_source.py build/OpenLiveGo-source.zip
```

工具只从当前 `HEAD` 读取清单中的源码和许可，忽略暂存区及工作区的修改。新增文件需要在 `tools/export_go_source.py` 中检查并更新清单。输出路径已存在时会中止，请换用新文件名。命令会打印提交号和 ZIP 的 SHA256。使用相同提交、导出脚本、Python、Pillow、WebP 和压缩库版本复验时，两次导出应逐字节相同。

ZIP 内的 `OpenLiveGo/` 使用新的本机配置和「泡泡鱼」示例形象。它保留 Go 版的 18 个桌面插件和相关版权声明，八个 `plugin.py` 仅含兼容目录校验用的注释。包内没有原 Python 宿主、第三方采集器、原形象素材、LiveGo 程序、Git 历史或本机运行数据。原工作目录的图标、立绘和设置不会被替换。

分发前请复核归档内的文件和授权说明，尤其是已提交源码中新增的配置或素材。在新目录解压，进入 `OpenLiveGo` 运行 `Build-Go.bat --with-pet` 显式构建直播和嵌套 legacy 桌宠产物，再设置 `$env:OPENLIVE_TEST_BUILD='1'` 运行下方 Go 测试以检查两个 EXE 的图标。导出工具仅写本地文件，不会上传内容或更改仓库可见性。

## 开发自检

```powershell
$env:GOROOT=$null; $env:GOTOOLCHAIN='local'
go test -count=1 ./...
go vet ./...
go mod verify
# 以下为可选专项验证，前端用例使用 Node.js 24，无需 npm install
node --test internal/desktop/launcher.test.mjs internal/live/uitest/subtitle.test.mjs
node --check internal/live/ui/console.js
node --check internal/live/ui/studio.js
$env:OPENLIVE_TEST_SAPI='1'
go test -count=1 -v ./internal/winvoice -run '^TestLocalSAPI$'
Remove-Item Env:OPENLIVE_TEST_SAPI
```

`go test -race ./...` 另需开启 cgo 并安装可用的 C 编译器，正常构建不需要。只想运行程序时，以上自检均不是启动前置步骤。

[完整迁移清单和外部验收条件](superpowers/plans/2026-12-13-openlive-go.md)。
