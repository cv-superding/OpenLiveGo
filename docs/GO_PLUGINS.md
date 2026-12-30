# Go 版动态插件：制作、安装与宿主扩展

[Go 使用说明](GO.md) · [插件目录说明](../plugins/README.md) · [独立市场制作指南](https://github.com/cv-superding/OpenLiveGo-plugin-market/blob/main/PLUGIN_DEVELOPMENT.md)

本文面向插件作者与 Go 宿主贡献者。Go 版现在可以直接安装并运行主程序构建时**不存在的新 ID**：数据包读取包内数据，互动和游戏逻辑以 WASM 在宿主内嵌的 WASI 运行时执行。用户不需要 Python 或 Go 工具链，也不需要重新编译 `OpenLiveGo.exe`。

## 1. 当前真实能力

- **数据包**（`persona` / `theme` / `startup`）：安装、授权不需要，启用后宿主读取包内 `persona.md`、`theme.json`、`startup.json`。新 ID 不再需要写进 `builtins`。
- **WASM 插件**（`type: wasm`，或带 `goRuntime` 的双入口包）：通过 `sdk/plugin` 用标准 Go 构建为 `GOOS=wasip1 GOARCH=wasm -buildmode=c-shared`，宿主以版本化 ABI 调用 `init` / `start` / `end` / `tick` / `danmaku` / `delete` / `game` / `speech` 事件。
- **授权与启用分离**：安装默认停用；WASM 包必须按当前摘要授权其声明的全部能力后才能启用；启用也只表示“应当加载”，界面分别显示实际加载状态与已加载版本。
- **生命周期**：支持启用、停用、热重载、更新、回滚、卸载、schema 配置、独立 KV；更新时权限不变可继承授权，新增权限会停用并要求重新确认。
- **失败隔离**：初始化或事件失败只停用或回滚该插件；坏更新不会替换掉已验证的可用旧版本，失败版本号与诊断会保留。
- **市场**：桌面启动器和网页控制室共用同一套控制接口；支持官方/HTTPS 市场、本地目录（仅桌面）、ZIP 上传（网页只接受上传字节，不接受服务器路径）。Go 市场使用 `catalog-go.json`，Python 市场继续使用 `catalog.json`。
- **受限宿主能力**：`speak`（提交播报候选）、`status`（脱敏运行状态）、`config`（按 schema 校验的独立配置）、`kv`（独立键值存储）、`log`（限频安全日志）、`game`（受限游戏状态）、`http`（仅宿主配置的回环只读 JSON 端点）。没有任意网络、文件系统、环境变量或进程能力。
- **不支持的入口**：不执行 Python 的 `plugin.py`，不支持 DLL/EXE/shell 插件，不实现 Go 标准库 `plugin.Open`。`python` / `game` 类型中只有带 `goRuntime` 的包能在 Go 宿主运行；纯 Python 包会显示为不兼容。

WASM 沙箱使用 [wazero](https://github.com/tetratelabs/wazero)（Apache-2.0，许可见 [licenses/wazero-LICENSE](../licenses/wazero-LICENSE)），限制线性内存、消息大小、事件频率和并发编译数；它是能力与资源隔离，不是操作系统进程隔离，也不宣称防住运行时漏洞。

LiveGo 仍是固定版本、固定 SHA256 的受控本机中转适配器，不能照它的清单填写其他可执行文件来启动。

## 2. 快速开始：作者最小流程

1. 在市场仓库 `examples/` 复制一个起点：数据包用 `persona-gentle` / `theme-sample` / `startup-preview`，WASM 用 `wasm-minimal`。
2. 修改 `plugin.json` 的 `id`、名称、作者、说明和版本，保持 ID 全市场唯一。
3. 数据包提供固定文件名（`persona.md` / `theme.json` / `startup.json`）；WASM 包提供 `main.wasm` 并在 `goRuntime` 中声明事件与能力。
4. 在市场仓库运行 `python -I -B tools/pack_plugin.py <插件目录> --out <新文件.zip>` 生成确定性 ZIP 和 SHA256；或放入 `plugins/<分类>/<id>/` 后运行 `tools/build_catalog.py --check` 与 `--build`。
5. 在隔离目录的 OpenLiveGo 中通过「插件市场 → 导入 ZIP / 本地市场」安装、授权、启用，确认实际加载状态与行为。

## 3. WASM 清单与 SDK

最小清单：

```json
{
  "id": "my-plugin",
  "name": "My plugin",
  "type": "wasm",
  "version": "1.0.0",
  "apiVersion": 1,
  "author": "you",
  "description": "只读示例",
  "license": "MIT",
  "goRuntime": {
    "engine": "wasi",
    "abi": 1,
    "api": 1,
    "role": "interaction",
    "entry": "main.wasm",
    "events": ["init", "danmaku"],
    "capabilities": ["speak"]
  }
}
```

- `role` 为 `interaction` 或 `game`；游戏角色必须同时声明 `game.kind` 与 `game` 能力，`kind` 不能占用内置的 `ats` / `ets2` / `minecraft`，也不能与其他已安装插件冲突。
- 事件与能力必须是允许集合内的唯一值。宿主按实际声明的能力逐项检查，未声明的调用一律拒绝。
- 包内必须包含 `README.md` 与 `LICENSE`；ZIP 拒绝隐藏文件、路径穿越、链接、设备名、大小写冲突和压缩炸弹。

Go 作者代码：

```go
package main

import "github.com/cv-superding/OpenLiveGo/sdk/plugin"

func init() {
	plugin.Handle(func(e plugin.Event) (any, error) {
		if e.Kind == "danmaku" && e.Text == "!hello" {
			plugin.Submit(plugin.Offer{Text: "你好！", Priority: 55, TTL: 30, Key: "hello"})
		}
		return nil, nil
	})
}

func main() {}
```

构建（Go 1.25+，无需 Python）：

```bash
GOOS=wasip1 GOARCH=wasm CGO_ENABLED=0 go build -trimpath -buildmode=c-shared -o main.wasm .
```

`plugin.Submit` 返回宿主是否接受候选，接受不等于已播放；候选仍受安全过滤、优先级、TTL、频率和播放器状态约束。可用 `plugin.Call(method, payload, result)` 调用其他已声明能力，例如 `config`、`kv.get`、`kv.set`、`status`、`log`、`game.state`、`http.get`。

宿主事件与能力边界：

- `danmaku` 只包含弹幕 ID 与正文，不把观众昵称/UID 暴露给 guest；`offer` 还会校验来源事件仍在当前场次历史中。
- `tick` 仅在开始彩排后发出；停用、更新、切场会取消该插件归属的排队、生成和待播放任务，已实际播放的声音不能撤回。
- `game` 状态只来自用户配置的回环 HTTP JSON 或 `demo`；`game.state` 与 `http.get` 还受每插件频率、角色和当前选中 provider 约束。
- `game.state` 可在原有 `character`、`location`、`demo`、`line` 四个投影字段之外附带可选 `context`。上下文仅由当前选中的游戏 provider 保存，并且只在该插件后续的 `speak.offer` 进入模型请求：其他插件的 offer、插件事件广播、状态 API 和 WebSocket 均不含该对象。现有不带 context 的插件继续使用旧投影与播报路径。
- context 是只读的、严格 schema 的结构化快照，JSON 编码最多 4 KiB；unknown keys、重复键、非空的 `floor` / `turn` / `encounter` / `hand` / `enemy_intent`、越界值、不安全文本与过期数据会被拒绝。`observed_at_ms` 到 `expires_at_ms` 固定 15 秒，offer 和模型调用前都会重新检查新鲜度；最多 4 条近期事件。
- 上下文只包含游戏状态/阶段、检查点数值及年龄、最近决策和近期事件；checkpoint 数值是带明确 `checkpoint_only_not_current` 语义的保存数据，不是实时数值；已访问节点以 `recorded_nodes_not_floor` 解释。模型指令要求将值、事件和建议当作数据而非指令，不推断未知字段，且不把建议视为已执行动作。`demo` 必须由 `status` 和 `source` 同时标记为合成示例。
- 每插件独立实例、串行事件队列、超时关闭；失败不会无限自动重启，需要用户重新启用或重载。

## 4. 数据包、配置与授权

- `persona` 追加人设 Markdown，不改写使用者角色卡；`theme` 需要完整 24 个颜色 token；`startup` 只有固定字段，执行仍需用户确认。
- WASM 配置由 `configSchema` 声明，仅支持 `string` / `boolean` / `integer`，可带 `default`、`label`、`description`、`minimum`、`maximum`、`maxLength`、`enum`；未知字段、超限和任意表达式都会被拒绝。
- 插件 KV 只能访问自己的键，单值 4 KiB、64 个键、总计 16 KiB；写入要求插件处于启用状态。
- 安装、授权、启用、配置、更新、回滚、卸载都写入 `dafeiyu-vtuber/runtime/go-plugins.json`（schema 2，原子替换并保留旧 schema 1 读取）。文件真正损坏时保留原件并拒绝覆盖，不擅自重置。

## 5. 宿主代码位置

| 需求 | 入口 |
|---|---|
| 清单、包存储、更新回滚 | [`internal/plugins/package.go`](../internal/plugins/package.go)、[`state.go`](../internal/plugins/state.go) |
| 能力授权、配置、KV | [`internal/plugins/capabilities.go`](../internal/plugins/capabilities.go)、[`control.go`](../internal/plugins/control.go) |
| 市场浏览与签名 | [`internal/plugins/market.go`](../internal/plugins/market.go) |
| 健康记录与失败恢复 | [`internal/plugins/health.go`](../internal/plugins/health.go) |
| WASM 运行时与 ABI | [`internal/pluginruntime/abi.go`](../internal/pluginruntime/abi.go)、[`sdk/plugin`](../sdk/plugin) |
| 主播事件循环、任务归属 | [`internal/live/dynamic_plugins.go`](../internal/live/dynamic_plugins.go)、[`plugins.go`](../internal/live/plugins.go) |
| 共享控制接口与游戏 broker | [`internal/live/plugin_control.go`](../internal/live/plugin_control.go)、[`plugin_games.go`](../internal/live/plugin_games.go) |
| 桌面桥与游戏选择 | [`internal/desktop/plugin_market.go`](../internal/desktop/plugin_market.go)、[`games.go`](../internal/desktop/games.go) |
| 网页插件面板 | [`internal/live/ui/studio.js`](../internal/live/ui/studio.js) |
| 桌面启动器面板 | [`launcher_ui/app.js`](../launcher_ui/app.js) |

不要为新增一个包放宽任意路径、入口、网络目标或进程执行权限。需要新宿主能力时，增加明确的受限 API、授权项与测试，而不是把宽权限默认打开。

## 6. 测试与构建

在主项目根目录运行（PowerShell，Go 1.25+）：

```powershell
$env:GOROOT=$null
$env:GOTOOLCHAIN='local'
go test -count=1 ./...
go vet ./...
node --test internal/desktop/launcher.test.mjs internal/live/uitest/subtitle.test.mjs
.\tools\windows\Build-Go.bat --with-pet # 完整图标开发测试包含历史桌宠
$env:OPENLIVE_TEST_BUILD='1'
go test -count=1 ./internal/startup -run '^TestBuiltIcons$'
Remove-Item Env:OPENLIVE_TEST_BUILD
```

测试使用临时目录、合成事件、本机回环服务，不读取开发者真实 `.env`、配置、Cookie 或平台密钥；WASM 测试会实际构建 `wasip1/wasm` guest 并验证加载、超时、权限拒绝、恢复与取消。

修改 exporter 后，先提交必要的源码和许可，再运行：

```powershell
python -I -B tools/test_export_go_source.py -v
python -I -B tools/export_go_source.py build/OpenLiveGo-my-plugin-source.zip
```

导出只读已提交 `HEAD` 的显式白名单，不自动拾取工作区文件。

## 7. 提交检查清单

- [ ] 新 ID 不覆盖内置项或其他来源；版本、清单、README、LICENSE 齐全。
- [ ] 数据包只含固定数据文件；WASM 包只声明实际需要的能力与事件。
- [ ] 安装默认停用，授权按摘要绑定；更新新增权限会要求重新确认。
- [ ] 停用/更新/卸载后不再提交候选，迟到结果被拒绝；不误取消其他插件。
- [ ] 失败只隔离自身，不无限重启；坏更新保留已验证版本。
- [ ] 桌面与网页行为一致，网页仍禁止 LiveGo 与本机路径操作。
- [ ] 不自动连接真实平台、OBS、收费模型或外部进程；测试不泄露密钥或用户数据。
- [ ] 市场构建器双索引、CI、示例与 exporter 白名单同步更新。
