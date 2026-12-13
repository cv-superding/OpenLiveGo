# OpenLive · Go 版

Windows：在项目根目录双击 `OpenLive-Go.bat`，用本机 SAPI 声音和固定台词试播，不登录、不推流、不调用模型。看到“形象就绪”后发送弹幕；若提示允许声音，点击预览中的按钮。`Ctrl+C` 退出服务。`Pet-Go.bat` 单独运行桌宠。原版入口仍可用，但不要同时占用同一端口。

两个程序需要保留项目素材目录，不是脱离素材的单文件发行包。已有 `build` 下的 EXE 时无需 Python 或 Go。仅有源码时安装 Go 1.25+，首次构建需要 Go 模块缓存或可访问的模块代理。**修改源码后运行 `Build-Go.bat` 重建**，先关闭本项目正在运行的 EXE。脚本只在自身进程内清除错误的 GOROOT 并使用本机工具链。

## 常用命令（项目根目录，PowerShell）

```powershell
.\Build-Go.bat
.\OpenLive-Go.bat -offline -open -port 8766    # 测试音，绕开已有端口
.\build\openlive.exe -offline -tts windows -open
.\build\openlive-pet.exe -size 288
```

带参数调用 `OpenLive-Go.bat` 时，参数完全取代双击默认值。控制台默认 `http://127.0.0.1:8765/`，预览 `/overlay/preview/?avatar`，健康检查 `/health`，实际端口以启动输出为准。仅允许本机访问。无法播放中文时检查 Windows 语音包；仅测试画面可选 `-tts tone`。

读取 `dafeiyu-vtuber/config.yaml`，然后应用 `-config 文件.yml`、`launcher_settings.json` 中的端口和布局、最后是 `-port`。模型和语音字段来自 `dafeiyu-vtuber/.env`，不要覆盖已有文件。角色卡 `dafeiyu-vtuber/memory/角色卡.md` 下次在线回复时重读。`system` 网络使用 Go 环境代理，`direct` 直连。

**真实模型彩排会产生 API 费用**。配置 `DEEPSEEK_HOST_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_HOST_MODEL` 或 `DEEPSEEK_ENDPOINTS` 后，显式运行 `.\build\openlive.exe -dry-run -tts windows -open`。外部端点要求 HTTPS；本机可用 HTTP。`-tts elevenlabs` 还需要 `ELEVENLABS_API_KEY` 和 `ELEVENLABS_VOICE_ID`。`-max-speeches N` 限制发到播放器的条数，不是花费上限。原 .env 选择 edge 时，Windows 彩排改用 SAPI，并非 Edge 云端服务。

## OBS 和输入

控制室“下载 OBS 场景”只导出 JSON；在 OBS 备份当前集合，再手动导入，检查画布、游戏捕获窗口和声音路由。端口或画布变更后重新导出。浏览器和 OBS 只选一个形象播放器，要在 OBS 出声请关闭已抢先就绪的预览。曲库文件放在 `dafeiyu-vtuber/music/`。

启用 `-stdin` 后每行读取一条 UTF-8 JSON，结束输入不会关闭控制台。示例：

```jsonl
{"kind":"danmaku","id":"m1","uid":"123","name":"小蓝","text":"晚上好"}
{"kind":"delete","ids":["m1"]}
```

## 本地事件与只读游戏

Go 版接收**已经标准化的本机事件**，不是输入房间号直接登录。先启动你有权使用的采集器，确认它能提供下面的 JSON，再把示例端口、路径换成实际值。`-platform` 和 `-bridge` 必须一起指定，单个连接只对应一个来源。

```powershell
.\build\openlive.exe -offline -open -platform bilibili -bridge ws://127.0.0.1:19001/events
.\build\openlive.exe -offline -open -platform douyin -bridge ws://127.0.0.1:19002/events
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
.\build\openlive.exe -offline -game ets2 -game-url demo -open
```

实际接入时把 `demo` 换成可读的本机 HTTP JSON 完整地址，如 `http://127.0.0.1:25555/api/ets2/telemetry`（以本机桥接服务为准）。只读 GET，不自动安装 Mod、不控制游戏。卡车读取 `game.connected`、`game.gameName`（ETS2 或 ATS）、`truck.speed` 及可选暂停、燃油提醒；Minecraft 读取 `players.online/max` 或 `response.players.online/max`，不直连游戏端口。示例标记为“示例”，不计为真实在线。数据格式可对照 `plugins/builtin/game-*/fixtures/`。

有效游戏状态下，弹幕以「建议：」开头可进入临时建议列表。`GET /api/guidance` 只返回建议，不执行指令。`POST /api/narrate` 需要同源 `Origin` 和 JSON；普通模式返回 `said`，`overlap` 模式还需 `action_id`、`run_id` 和正数 `start_budget_ms`，只有选中的播放端确认起播才返回 `started`。用 `cancel` 和相同两项 ID 可撤销未起播请求。

## 控制室 → 工具与设置

| 面板 | 操作和边界 |
|---|---|
| 内置插件 | 先安装，再启用。5 个互动、3 个只读游戏、2 个人设、4 个主题、3 个启动预设。安装只登记内置项，不加载 Python 代码；记录在 `dafeiyu-vtuber/runtime/go-plugins.json`。互动在开始彩排后生效；游戏可点“演示”，命令行指定来源时不能切换演示。 |
| 启动预设 | 主题、人设、预设各自互斥。人设用于在线回复。启用预设后用 `-preset` 启动，按预设打开独立预览或仅运行服务，`-open` 优先打开控制室。不会自动启动 OBS、联网计费或开播。 |
| 画面素材 | 把 PNG/JPEG（≤20 MiB）、MP4/WebM（≤128 MiB）放在 `dafeiyu-vtuber/overlay/media/` 直属目录，刷新后选择位置和时长，0 秒表示常驻。点击“展示”或“隐藏素材”，需打开形象页。 |
| 场次记忆 | 默认关闭。加 `-memory` 后点击“开始彩排”，再点击“结束彩排”结算；直接退出不结算。按标识摘要计数，不保存原始 UID、昵称或弹幕正文。时长达到 `diary.min_minutes`（默认 30）才写统计日记。数据在 `dafeiyu-vtuber/runtime/go-memory/`，不覆盖旧版记忆。清除需先结束场次并确认，无法撤销。 |
| 运行设置 | 编辑端口、代理、画面布局、游戏延迟和 OBS 路径。只保存改过的字段，**与 Python 版共用** `launcher_settings.json`。修改前备份已有文件至 `dafeiyu-vtuber/runtime/launcher_settings.json.bak`；检测到并发修改时先重新读取。保存或恢复后重启生效，OBS 路径仅保存。 |
| 环境检查 | 只查本地文件及配置状态，不显示密钥。添加 `-allow-update-check` 后仍需点击并确认，才会通过本机已登录的 `gh` 查询项目最新发布。比较的是原仓库基线 `v1.7.8`，不是 Go 发行版本。不会下载或安装。 |

**生成素材可能计费。** 本地展示不需要密钥。在线手动生成需要同时配置模型和 `AGNES_API_KEY`，可选 `AGNES_BASE_URL`、`AGNES_IMAGE_MODEL`、`AGNES_VIDEO_MODEL`。只有显式指定 `-dry-run -paid-media` 且配置有效才开放生成；控制室提交前再次确认，生成成功即展示。一次只处理一个任务，图片、视频分别冷却 150、300 秒；取消等待不保证取消上游计费。不自动接受观众生成请求。

## 验证范围与回退

- **本机已验证**：Windows amd64 构建、中文含空格路径启动、控制室和原叠层、模拟弹幕、字幕与播放回执、SAPI 中文 WAV、内置目录、备份及重启读取、本地图片展示。OBS 仅验证导出结构和地址，桌宠仅验证编译和自动化用例。
- **仅本地样例或模拟**：B 站/抖音事件桥接，三款游戏数据，模型切换、ElevenLabs、Agnes 和版本查询。没有使用真实直播间、付费接口或实际推流。
- **未替代的原版能力**：平台授权直连、私有插件市场及第三方 Python 插件、长期文字印象和自动总结/发布、Edge 云语音、完整桌面启动器与自动升级。需要这些功能时先停止 Go 服务，再用原 `启动OpenLive.bat` 或 `pet.bat`；切换前备份共享设置和自己的数据。

## 开发自检

```powershell
$env:GOROOT=$null; $env:GOTOOLCHAIN='local'
go test -count=1 ./...
go vet ./...
go mod verify
# 以下为可选专项验证，前端用例使用 Node.js 24，无需 npm install
node --test internal/live/uitest/subtitle.test.mjs
node --check internal/live/ui/console.js
node --check internal/live/ui/studio.js
$env:OPENLIVE_TEST_SAPI='1'
go test -count=1 -v ./internal/winvoice -run '^TestLocalSAPI$'
Remove-Item Env:OPENLIVE_TEST_SAPI
```

`go test -race ./...` 另需开启 cgo 并安装可用的 C 编译器，正常构建不需要。只想运行程序时，以上自检均不是启动前置步骤。

[完整迁移清单和外部验收条件](superpowers/plans/2026-12-13-openlive-go.md)。
