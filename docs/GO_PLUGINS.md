# Go 版插件扩展：当前能力与贡献步骤

[Go 使用说明](GO.md) · [插件目录说明](../plugins/README.md) · [独立市场制作指南](https://github.com/cv-superding/OpenLiveGo-plugin-market/blob/main/PLUGIN_DEVELOPMENT.md)

本文面向希望扩展 **Go 宿主**的贡献者。独立市场的 Python 插件制作方法另见上方链接，不能把两种宿主的“安装”理解为相同的代码加载机制。

## 1. 先说明目前的真实能力

- Go 桌面启动器提供 18 个内置项，网页控制室管理其中 17 个；LiveGo 由桌面端独立管理。
- `internal/plugins/catalog.go` 的 `builtins` 是固定 ID 和类型注册表。`Manager.Load()` 只读取已登记目录，不扫描任意第三方清单。
- `install` 只登记 Go 插件状态，不下载市场 ZIP、不复制 Python 安装树，也不执行包内脚本。安装后仍须单独启用。
- `python` / `game` 类型沿用既有清单元数据，但 Go 仅检查固定的 `plugin.py` 常规文件是否存在，**不会执行它**。对应互动和游戏逻辑由 Go 实现。
- 不存在通用的 `go` / DLL / EXE 插件入口，也没有实现 Go 标准库 `plugin.Open`、任意命令或任意 npm 包的动态加载。
- 独立市场已 MIT 开源，不代表任意新包在 Go 版已兼容。新增数据包 ID 也需注册并重新构建。

LiveGo 是已审核的特殊适配器：宿主只下载固定版本、核对固定 SHA256、绑定回环端口并管理进程生命周期。不能照它的清单填一个别的可执行文件来启动。

## 2. 扩展点与代码位置

| 需求 | 当前实现与修改入口 |
|---|---|
| 新增内置 ID / 校验清单 | [`internal/plugins/catalog.go`](../internal/plugins/catalog.go) 的 `builtins`、`BuiltinDir()` 和 `plugin.validate()` |
| 安装、启用与同类互斥 | [`internal/plugins/manager.go`](../internal/plugins/manager.go)、[`state.go`](../internal/plugins/state.go) |
| 人设、主题和启动预设的数据 | [`internal/plugins/data.go`](../internal/plugins/data.go)；读取和选择逻辑在 manager 中 |
| 弹幕、计时和场次互动 | [`internal/plugins/hooks.go`](../internal/plugins/hooks.go)；在真实事件中调用的桥接位于 [`internal/live/plugins.go`](../internal/live/plugins.go) |
| 游戏状态解析 | [`internal/game/game.go`](../internal/game/game.go)；桌面 kind 校验在 [`internal/desktop/games.go`](../internal/desktop/games.go) |
| 桌面插件详情、主题与预设操作 | [`internal/desktop/extensions.go`](../internal/desktop/extensions.go) |
| 网页插件 API 与演示操作 | [`internal/live/plugins.go`](../internal/live/plugins.go)；LiveGo 在此明确拒绝 |
| 对外 Go 源码包 | [`tools/export_go_source.py`](../tools/export_go_source.py) 的显式源码和插件白名单 |

不要为新增一个包就放开任意路径、任意入口、网络目标或进程执行权限。通过新增明确的宿主能力来扩展，保持现有隔离和同源边界。

## 3. 最短贡献路径：新增一个主题

这是一条**源码贡献流程**，不是用户运行时热安装教程。建议先做数据插件，再做互动和外部连接。

1. 在自己的主项目开发分支创建 `plugins/builtin/theme-my-theme/`，提供 `plugin.json`、`theme.json`、`README.md`、`LICENSE`。可参考市场的 [theme-sample 示例](https://github.com/cv-superding/OpenLiveGo-plugin-market/tree/main/examples/theme-sample)和现有 [theme-default](../plugins/builtin/theme-default/)。改 ID、名称、公开作者与说明，保留适用版权。
2. 在 `internal/plugins/catalog.go` 的 `builtins` 增加 `"theme-my-theme": "theme"`。`BuiltinDir()` 会映射到固定的 builtin 目录，不需要在运行设置中增加路径。
3. 清单显式使用整数 `apiVersion: 1`、SemVer、`type: "theme"`、`file: "theme.json"`、`license: "MIT"`。不要给数据包添加 `entry`、权限或启动命令。
4. `theme.json` 必须提供整数 `schema: 1` 和**完整 24 个颜色 token**。Go 当前校验与 Python 的缺省补全行为不同：仅复制部分颜色不会通过 Go 校验。用 `#rrggbb`，正文与背景保持至少 4.5 的对比度。
5. 给新 ID 的读取、安装后默认停用、启用、互斥、坏数据和路径边界增加测试。已有 `TestCatalog` 的类型计数和测试 fixture 显式列出内置 ID，新增正式内置项后需要更新这些断言；不能只改计数来掩盖校验失败。
6. 检查桌面主题操作和网页控制室的选择流程，在无真实设置的独立目录验证。两者的主题表现和操作边界以现有使用说明为准。
7. 如果同时交付 Python 版内置包，在 `plugins/catalog.json` 加入对应 `id`、`builtin: true`、版本，并对齐市场源码；**这份索引不是 Go 的注册表**。只改 catalog 不会使 Go 识别新 ID。
8. 如果要让导出的 Go 源码包携带此项，同步 exporter 的插件白名单、读取文件和相应测试。导出只读已提交 `HEAD`，不会自动拾取工作区新增文件。
9. 运行测试后用 `Build-Go.bat` 重建 `build\OpenLiveGo.exe`，在新窗口安装、启用。旧 EXE 不会自动获得新逻辑。

人设/预设同理：新增固定 ID，提供固定名 `persona.md` / `startup.json`，遵守读取约束。Go 启动预设必须写齐 `schema`、`hostMode`、`openObs`、`openPreview`；不要假定 Python 的可选字段缺省行为也适用。桌面预设目前提供查看和选择，命令行 `-preset` 才消费其预览选项，不会自动推流。

## 4. 新增互动逻辑

仅新增一个 `type: "python"` 清单不会产生 Go 行为。除注册和元数据外，还需要：

- 在 `internal/plugins/hooks.go` 的场次/计时/弹幕入口实现明确的 Go 逻辑，并检查对应 ID 已启用、场次已开始等条件。
- 使用现有候选回调 `func(string, int, time.Duration) bool`，为候选设置有限优先级和 TTL。返回 true 仅表示接受，不能报告为已播放。
- 使用单调时间或由调用者传入的时间进行冷却测试；限制重复事件、缓存大小和失败重试。不要在回调中启动无限 goroutine、阻塞网络请求或读取 `.env`。
- 如果行为依赖事件撤回、停用、切场和未播放任务，检查 `internal/live/plugins.go` 及相应队列取消路径。不能用新的候选绕过既有安全过滤、播放器确认、费用开关或用户限额。
- 仿照 `hooks_test.go`、`hooks` 所在包的其他测试和 `internal/live/plugins_test.go` 编写临时目录与固定时间用例；离线场次结束后不得继续提供候选。

UI 上不应暗示 Python 已安装或新脚本已执行。新增正式内置项后，桌面/网页数量断言、说明和导出范围也须一并核对。

## 5. 游戏与平台数据：优先复用标准事件桥接

已有协议能表达需求时，可制作自己的**独立本机数据提供程序**：

- 平台事件按 [Go 事件桥接说明](GO.md#本地事件与只读游戏)提供标准 JSON，用户显式用 `-platform` 与 `-bridge` 连接回环 WebSocket，或以 `-stdin` 提供 JSON 行。这是协议集成，不是动态执行市场插件。
- 当前三款游戏可使用 `demo` 或带端口的本机 HTTP JSON 完整地址；Go Minecraft 读取人数，不直接连接 Java SLP。请参考现有 fixtures，不要把 Python Minecraft 的 TCP 查询文档当成 Go 行为。
- 如果新增全新 game kind，需要审查 `internal/game/game.go` 的 kind 限制与投影、`internal/desktop/games.go` 的允许种类、清单游戏字段校验及命令行说明；提供独立 demo 与 reader 测试。
- 外部数据只读、有限大小和超时，拒绝重定向、账号密码及不允许的目标。昵称、弹幕、MOTD、服务端错误均为不可信数据，不转为指令、路径或程序参数。

游戏 Mod、桥接程序和第三方服务仍由用户另行安装、启动和授权。清单不得自动运行下载内容、打开真实直播或调用收费接口。

## 6. 测试与构建

在主项目根目录运行（PowerShell，Go 1.25+）：

```powershell
$env:GOROOT=$null
$env:GOTOOLCHAIN='local'
go test -count=1 ./internal/plugins ./internal/game ./internal/desktop ./internal/live ./cmd/openlive
go test -count=1 ./...
go vet ./...
node --test internal/desktop/launcher.test.mjs internal/live/uitest/subtitle.test.mjs
.\Build-Go.bat
$env:OPENLIVE_TEST_BUILD='1'
go test -count=1 ./internal/startup -run '^TestBuiltIcons$'
Remove-Item Env:OPENLIVE_TEST_BUILD
```

Go 依赖需已有模块缓存或允许访问的模块代理；不要修改系统级环境变量。测试应使用临时目录、合成事件、本机回环服务，不读取开发者的真实 `.env`、配置、Cookie、记忆或安装状态。

修改 exporter 后，先提交必要的源码和许可，再运行：

```powershell
python -I -B tools/test_export_go_source.py -v
python -I -B tools/export_go_source.py build/OpenLiveGo-my-plugin-source.zip
```

导出需要 Git、Python 与支持 WebP 的 Pillow；输出文件名必须不存在。测试只读 `HEAD` 的约束不能为了“让新文件通过”而移除。

## 7. 提交检查清单

- [ ] 明确兼容 Go、Python 或二者；README 不暗示未经实现的动态加载。
- [ ] 新 ID、类型、固定数据名、版本和许可正确；上游署名不丢失。
- [ ] 安装/启用/运行分别验证；损坏插件不影响邻居，离线与 demo 不冒充在线。
- [ ] 取消、撤回、停用、切场、关闭进程等生命周期有覆盖；不自动执行任意程序。
- [ ] 本机路径/权限/同源/网络边界未放宽；未自动连接真实平台、OBS 或收费模型。
- [ ] 桌面与网页行为差异、计数测试、文档和 exporter 白名单同步核对。
- [ ] 如同时在独立市场发布，复用市场的不可变 ZIP、SHA256、双构建与 CI 流程。

## 与参考项目的区别

[magpie-community/plugins](https://github.com/magpie-community/plugins)具备按类型示例、隔离试用、自动校验及注册表发布流程，值得借鉴开发者体验。但它的 provider/tools/pages/agents 与 `package.json` 入口不是本项目的宿主 API。

本次补齐的是制作说明与离线示例，**没有声称 Go 动态插件 SDK 已实现**。通用第三方 Go 扩展仍需另行设计版本协商、能力授权、进程生命周期和安全边界，不能靠 README 宣布兼容。
