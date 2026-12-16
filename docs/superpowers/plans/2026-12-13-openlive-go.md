# OpenLive 后续 Go 迁移 Implementation Plan

**Goal:** 在原项目里逐步用 Go 替换 Python 主播和桌宠，让没有 Python 的 Windows 电脑能独立彩排，并对真实接入给出可验证的边界。

**Architecture:** 保留现有叠层和素材，先固定 `cmd/openlive`、`cmd/pet` 入口。平台和游戏输入在 Go 适配层转换，复用 `internal/live` 的过滤、排队、单播放器与回执。独立模块先用本地数据验证，再逐个接入控制室。

**Tech Stack:** Go 1.25+、标准库、coder/websocket、yaml.v3、原生 HTML/CSS/JS、Windows SAPI。

**Spec:** 原版功能见 [项目说明](../../../README.md)、[桌宠说明](../../../PET-README.md)、[叠层协议](../../../dafeiyu-vtuber/docs/websocket.md)。

## Global Constraints

- 工作在 `refactor/go`；原 Python 入口、配置和素材保留。未获明确要求不提交、推送、发布或覆盖在用配置。
- 默认只监听回环地址、离线、无付费请求、不推流；控制室写操作要求同源 JSON。测试只使用临时目录、回环模拟服务与仓库自带样例。
- `[x]` 只代表该行验收通过。真实房间、第三方授权、实际游戏、OBS 和付费模型的外部验收单列，样例不能代替实测。
- 每项依次写失败用例、实现、运行专项测试、集成回归。遇到外部条件不足，保留待验项，继续其余本地工作。

## Review Focus

1. 从不同目录双击、含空格路径、旧 Go 环境变量、端口冲突：不改全局配置，不误开付费模式。
2. 断线后重复事件、跨平台同 ID、撤回：不重复播报，不误删，来源状态如实显示。
3. 画面变化、播放器掉线、上一场仍在生成：不读过期解说或跨场内容。
4. 写入中断、用户手改配置、隐私：保留原文件，日志和响应不含密钥或未过滤的消息。
5. 插件损坏、媒体任务失败、缺少外部客户端：降级但不阻塞主队列，不执行未知代码。

## 0. 现有基线

- [x] 原版保留；Go 主播、桌宠、控制室、模型、语音、点歌、OBS 集合导出已有实现。上轮通过 9 包测试、静态检查及离线模拟弹幕浏览器复测。

## 1. 交付 Windows 入口

- [x] `Build-Go.bat` 生成两个 EXE，`OpenLive-Go.bat`、`Pet-Go.bat` 分别启动主播和桌宠。保留 `启动OpenLive.bat` 和 `pet.bat`。有 EXE 时优先使用，源码变更后需手动重建。
- [x] `README.md` 链接到 [Go 使用说明](../../GO.md)。已用本地缓存离线构建、跨目录调用帮助、验证含空格中文路径启动和 `/health`。

## 2. 平台输入

- [x] `internal/platform` 接收本机采集器已标准化的事件；回环服务验证断流重连、取消和大整数。`cmd/openlive` 需显式指定 `-platform` 和 `-bridge`，保留 `-stdin`。
- [x] `internal/live/queue.go` 按来源隔离事件 ID 和用户配额，验证去重、数字及字符串混合撤回、同名和改名。控制室标注本地桥接。专项：`go test ./internal/platform ./internal/live ./cmd/openlive`。
- [ ] 未实现：B 站、抖音的原始平台协议转换、授权直连和实房验证。需要明确授权方式和测试房间，不能将桥接标成直连。

## 3. 只读游戏接入

- [x] `internal/game` 用 `plugins/builtin/game-*/fixtures` 核对 ETS2、ATS、Minecraft 状态。只读本机 HTTP JSON，示例不标成在线，断流时清空状态；不直接连接 Minecraft 游戏端口。
- [x] `internal/live`、`internal/brain` 已接入短解说和过期检查；验证 `/api/guidance`、`/api/narrate` 的起播、取消、超时及掉线行为。专项：`go test ./internal/game ./internal/live ./internal/brain`。
- [ ] 外部：逐款连接真实遥测或用户指定的合法数据源，与 OBS 状态卡核对。

## 4. 直播记忆

- [x] `internal/memory` 已在临时目录验证跨场统计、去重、撤回重放、文件损坏和版本冲突。仅在 `-memory` 下写入 `runtime/go-memory/`，不覆盖原版 Markdown。
- [x] 熟客称呼、最近一场达到时长门槛的统计日记及确认清除已接入。专项：`go test ./internal/memory ./internal/live`。
- [ ] 尚未迁移长期文字印象、模型自动总结与动态发布；后者需单独授权。

## 5. 插件与预设

- [x] `internal/plugins` 核对 17 项内置清单：5 个互动、2 个人设、4 个主题、3 个启动预设、3 个游戏。验证启用状态持久化、损坏隔离和同类互斥。
- [x] 控制室接入安装、启用、停用、移除和游戏样例演示。安装只登记本地内置项，预设仅控制是否打开独立预览和显示 OBS 提示。专项：`go test ./internal/plugins ./internal/live ./cmd/openlive`。
- [ ] 公开市场及第三方 Python 插件未迁移到 Go 进程，远程更新与回滚仍以原版启动器为准。

## 6. 图片和视频

- [x] `internal/media` 和 `internal/live` 接通本地素材列表、显示、隐藏与位置；验证目录、支持的类型和文件大小。浏览器在隔离副本展示了测试图片。
- [x] 用回环模拟服务测试生成、轮询、取消、超时与冷却。只有显式启用 `-dry-run -paid-media` 才允许手动生成。专项：`go test ./internal/media ./internal/live`。
- [ ] 外部：得到费用授权后再检查真实生成结果与 OBS 显示。未开启弹幕自动生成。

## 7. 设置和更新

- [x] `internal/config`、`internal/live/ui` 提供端口、网络、OBS 路径和布局设置，以及角色卡、模型配置状态。验证脱敏、写入冲突、备份恢复和重启提示。
- [x] `go test ./internal/config ./internal/live` 和控制室页面检查通过。版本比较使用模拟结果；真实查询需要 `-allow-update-check` 和二次确认，不会下载或安装。
- [ ] 尚未迁移完整桌面启动器、在线服务配置编辑和自动升级。真实公开仓库版本查询尚未执行。

## 8. 回归与切换

- [x] `go test -count=1 ./...`、`go vet ./...`、`go mod verify`、Go 格式及前端脚本语法检查通过。Windows amd64 / Go 1.27.1，额外开启 `OPENLIVE_TEST_SAPI=1` 时，14 包通过，149 个顶层测试通过，6 项条件跳过（5 项链接相关、1 项非 Windows 桩），无失败。SAPI 把“你好”合成为 60,204 字节 WAV。
- [x] 播放完成后才写入模型历史；撤回移除对应条目并中止已复制旧历史的进行中请求，切场清空上下文。撤回、备用端点、起播及用户限额等关键用例乱序复测通过。测试不再加载项目的 `.env`。
- [x] 使用 Node.js 24 运行 `node --test internal/live/uitest/subtitle.test.mjs`，3 项通过。覆盖起播前结束、断线以及旧回执迟到，避免字幕延迟重现。
- [x] `Build-Go.bat` 重建主播、桌宠。浏览器已在隔离副本查看插件、自检、场次记忆、素材并将端口从 18765 保存为 18766；最终 EXE 在新端口启动，核对 `/health`、17 项清单、OBS URL、WAV、`subtitle_go`、播毕回执和 `idle`。此轮播放端用 WebSocket 模拟。端口冲突提示验证通过，临时服务已退出。
- [x] [使用说明](../../GO.md) 已区分实测、模拟和未迁移项。未替换旧入口，未提交、推送或发布。
- [ ] 环境限制：`go test -race ./...` 需要 cgo，启用后本机缺少 `gcc`；需在具备 C 工具链的环境补跑。链接相关用例需要可创建符号链接的账户。
- [ ] 外部：核对实际 OBS 导入与音轨、桌宠多屏交互、真实模型和语音、平台断线恢复及长时间运行。通过并得到用户确认后，再考虑更换默认入口、移除 Python 或发布。
