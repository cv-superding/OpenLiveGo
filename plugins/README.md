# OpenLiveGo 插件

要制作插件：先读市场的[从零制作指南](https://github.com/cv-superding/OpenLiveGo-plugin-market/blob/main/PLUGIN_DEVELOPMENT.md)与[可复制示例](https://github.com/cv-superding/OpenLiveGo-plugin-market/tree/main/examples)。下文的目录安装与 Python 钩子属于 Python 宿主契约；Go 版可发现和运行动态数据包及 WASM 插件，但不执行 Python 入口。Go 动态能力与作者 ABI 请看 [Go 扩展说明](../docs/GO_PLUGINS.md)。

插件由桌面启动器管理。内置插件源码位于 `plugins/builtin/`，由 `plugins/catalog.json` 索引；用户安装副本位于运行目录的 `plugins/installed/`，启用状态位于 `plugins/state.json`。后两者是本机运行数据，不手工维护、不入源码 catalog。

## 本地与公开市场安装

克隆 [OpenLiveGo-plugin-market](https://github.com/cv-superding/OpenLiveGo-plugin-market) 或取得本地构建产物后，在启动器「插件市场」高级区域选择 `catalog.json` 所在目录。启动器按 `package` 相对路径取得 ZIP 并校验 `sha256`，再执行安装，不要手工复制源码到 `plugins/installed/`。源码目录与发布 catalog/ZIP 分开维护；缺少对应包时，维护者可显式构建到新的临时目录，再选择该目录联调，不能仅凭源码目录声称新包已发布。

catalog 只是候选清单；条目存在不代表已安装、已启用或已被主播加载。请通过启动器或市场 API 执行启用/停用、卸载和回滚，不以手工覆盖安装目录代替这些操作。启动器数据包（`theme` / `startup`）由启动器直接读取，不进入主播 PluginManager，不安装 Python/pip 依赖，也不要求主播重启。

## 当前分类

- **3 个游戏**：`game-ets2`、`game-ats`、`game-minecraft`。
- **3 个直播互动包**：`stream-welcome`、`chat-milestones`、`break-reminder`。
- **4 个主题包**：`theme-default`、`theme-dark`、`theme-forest`、`theme-high-contrast`。
- **3 个启动预设**：`startup-preview`、`startup-live-preview`、`startup-radio`。
- 既有通用报时、打卡和人设扩展包仍可按清单使用。

游戏插件需要同时满足全局、当前游戏和插件安装副本三层 enabled 门禁。启动器的游戏页显示安装、启用、适配器、reader 和诊断状态；`demo` 只表示插件提供了离线合成状态，不代表真实游戏已连接。

## 清单格式

`plugin.json` 示例（可选字段按插件类型与需要填写）：

```json
{
  "id": "my-plugin",
  "name": "我的插件",
  "version": "1.0.0",
  "apiVersion": 1,
  "author": "你的名字",
  "description": "一句话说明",
  "type": "python",
  "entry": "plugin.py",
  "tags": ["互动"],
  "homepage": "https://example.com",
  "repository": "https://github.com/you/your-plugin",
  "license": "MIT",
  "readmeFile": "README.md"
}
```

`repository`、`homepage`、README 和许可证用于详情展示。路径必须是包内相对 POSIX 路径；构建会拒绝路径穿越、符号链接、重复 ID/game kind、非法类型/API/入口和被排除的开发文件。

可选图标：`game` / `python` / `persona` / `theme` / `startup` 均可声明 `icon`，但值只能是字符串固定相对文件名 `"icon.png"`，引用包根目录随包提供的 PNG 常规文件，不接受 URL、其他路径或符号链接/junction。文件须为有效 PNG，大小 ≤ **128 KiB（131,072 字节）**，尺寸 ≤ **512 × 512 像素**。

图标缺省、缺失或无效不阻塞插件本身，启动器仅回退为文本首字。启动器使用 market API 返回且经过宿主专用图标校验的 `icon_data`（`data:image/png;base64,...`）渲染，不得直接把 manifest 的 `icon` 路径作为 URL。市场构建与宿主读取的 `catalog.json` 总大小（含 `icon_data`）均不得超过 **2,000,000 字节**。

支持的主播插件类型：

- `python`：`entry` 指向 Python 钩子，由主播程序加载。
- `persona`：`file` 指向 Markdown，人设内容由主播程序读取。
- `game`：`entry` 暴露 `create_game(ctx)`；`game` 段声明 `kind`、名称、默认地址和能力。

当前插件 API 为 `1`。显式 `apiVersion` 应为整数 `1`，不是字符串或布尔值；旧清单未声明时按兼容默认值 `1` 处理，不兼容候选仍可展示但不得安装/加载。版本使用 SemVer；发布内容变更应提升版本，不覆盖同 ID/版本的不可变包。

Python 插件可选 `permissions` 仅接受不重复的 `speak`、`memory`、`status`。缺省保留可信旧插件的完整 ctx 兼容语义；显式空数组会限制能力，不能自动补齐。权限声明不是进程级沙箱。

## Python 钩子

钩子可以同步或 async，`ctx` 是最后一个参数：

```python
def on_tick(now, ctx): ...
def on_danmaku(item, ctx): ...
def on_stream_start(source, ctx): ...
def on_stream_end(source, ctx): ...
def on_game_event(kind, data, ctx): ...
def on_speech(text, ctx): ...
```

也可由 `setup(ctx)` 返回上述钩子映射，为每次加载建立独立状态。`ctx.offer(...)` 向宿主调度器提交话题，返回是否入队；`ctx.log(...)` 写日志；具有相应能力时可访问 `ctx.status` / `ctx.memory`。插件抛异常或异步钩子超时会被隔离并记录，不应输出密钥或原始用户配置。具体签名与约束以宿主 `host/plugins.py` 为准。

## 启动器数据包

`theme` 和 `startup` 只能是受限 JSON 数据包：

- 必须有 `schema: 1`，不得有重复字段、入口、依赖、权限或任意脚本字段。
- 文件白名单可包含已声明的包根 `icon.png`，但不放宽 `entry`、依赖或执行权限的禁令。
- 主题只允许固定颜色 token，并校验文字对比度。
- 启动预设只允许 `hostMode`（`none`/`preview`/`live`）、`openObs` 和 `openPreview`。
- 启动预设不接受 command、args、shell、script、URL 等任意命令字段。
- 启动器生成固定步骤计划后等待一次性确认；确认 token 五分钟有效，内容/设置变化、运行模式冲突或取消都会使旧确认失效。

这些 JSON 不会被主播进程 import，不会进入 Python plugin hook，不会触发 pip，不会自动启动外部命令。启动预设执行的步骤由启动器固定实现，并在失败时停止后续步骤；已启动的程序不会被预设自动关闭。

## 游戏适配器与诊断

```json
{
  "type": "game",
  "entry": "plugin.py",
  "game": {
    "kind": "my-game",
    "name": "我的游戏",
    "defaultBaseUrl": "http://127.0.0.1:9000",
    "capabilities": []
  }
}
```

`create_game(ctx)` 返回 `host.game_api.GameAdapter`。核心按三层 enabled 门禁创建适配器，再调用 `create_topics()`、`create_reader(topics)`；reader 任务和适配器都可以提供受限诊断字段。诊断只接受闭合状态枚举、布尔值和有限数值，不能把 URL、异常正文、任意对象或命令传到启动器。

适配器提供离线演示时，`demo_state()` 返回 `state` 与 `projection`，且不得创建网络连接或真实进程；不支持演示时可返回 `None`。fixture/demo 是合成验证；真实游戏客户端、外部服务和 OBS 端到端测试必须单独执行，不能写成“已实测成功”。

## 直播互动包

直播互动包通过 `setup(ctx)` 提供 speak-only 钩子，并复用宿主 scheduler 的 TTL、去重和节流。安装、导入和 setup 不联网、不执行外部命令、不读写配置；只有用户启用并收到对应直播事件后才会提交话题。`offer=True` 只代表入队，不代表已经播放；真实直播/语音播放验收须另行执行。

## 远程或本地 catalog

```json
{
  "schema": 1,
  "plugins": [
    {
      "id": "my-remote-plugin",
      "name": "远程插件",
      "version": "1.0.0",
      "apiVersion": 1,
      "type": "python",
      "package": "dist/my-remote-plugin/1.0.0/<sha256>.zip",
      "download": "https://example.com/dist/my-remote-plugin/1.0.0/<sha256>.zip",
      "sha256": "<64位小写十六进制 SHA-256>"
    }
  ]
}
```

市场构建使用不可变 `dist/<id>/<version>/<sha256>.zip`。本地市场和远程市场都按 package、download 与 sha256 校验 ZIP；不会把源码目录直接当作安装副本。catalog 中的 builtin 条目只代表主项目当前真实存在的内置目录。

## 外部依赖与许可边界

- ETS2/ATS 使用外部 Funbit/ets2-telemetry-server，外部项目为 **GNU GPL v3**；本插件不复制或打包该服务。
- Minecraft 当前使用标准库实现 SLP/basic Query；参考的 mcstatus 为 Apache-2.0，不是本插件的隐式依赖。
- 各插件自身许可证以其 manifest/README/LICENSE 为准。适配器安装不改变外部游戏、服务端、Mod 或上游项目的许可。

## 验证边界

市场 `build_catalog.py --check` 和各测试只做清单、路径、fixture、隔离读写及离线行为验证；不会自动启动主播、游戏、OBS 或外部服务。没有真实服务端、外部 telemetry、Minecraft Query、OBS 或直播间的测试，必须明确标记为未执行。
