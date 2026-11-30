# DaFeiYu-Live · 大肥鱼直播助手

一个可扩展的中文 AI 虚拟主播直播助手：核心负责弹幕、语音、形象、OBS 画面和插件运行时；具体游戏、互动、人设、启动器主题及启动预设由插件提供，桌面宠物可以独立使用。

<img src="assets/chibi/chibi_base.png" width="200" align="right" alt="大肥鱼形象">

《杀戮尖塔 2》的自动打牌和“先说后打”由游戏内 Mod 完成，主播程序通过本机 HTTP 接口配合解说。其他游戏适配器读取状态或服务端信息，不能把它们理解成同样的自动游玩功能。打牌侧和主播侧的模型配置、费用与进程相互独立。

<br clear="right">

## 仓库里有什么

| 目录 | 是什么 | 语言 |
|---|---|---|
| [`dafeiyu-vtuber/`](dafeiyu-vtuber/) | 主播程序：想台词、合成语音、读弹幕、驱动 OBS 形象 | Python |
| [`STS2-Agent-dafeiyu/`](STS2-Agent-dafeiyu/) | 游戏内 Mod 补丁分支：整回合规划、先说后打、观众引导 | C# / .NET |
| `pet.py` + `pet.bat` | 桌面宠物：透明窗口、素材与程序动作 | Python / PyQt6 |
| `launcher.py` + `launcher_ui/` | 图形启动器：环境自检、插件市场、设置、OBS 与预览 | Python / pywebview |
| [`plugins/`](plugins/) | 内置插件源码和 catalog；安装副本与启用状态另行保存 | Python / JSON / Markdown |
| `assets/`、`tools/` | 形象、动作素材说明与处理脚本 | — / Python |

只播聊天不需要启用游戏适配器；桌面宠物也不依赖主播或游戏进程。

## 快速开始

### 前置条件

- Windows 10 / 11；后端使用 Python 3.12，源码启动器脚本会优先寻找能加载 pywebview 的 Python 3.13。
- 真实画面链路需要 OBS Studio；真实游戏读取还需要对应游戏及下文列出的外部桥接/服务端。
- 在线主播按实际选择配置兼容模型端点、语音引擎和直播平台；Edge TTS 与 ElevenLabs 的配置要求不同。
- STS2 自动打牌侧单独配置模型；不是所有游戏都要求两套模型凭据。

### 方式一：图形启动器

使用与你取得的项目版本相配套的 `DaFeiYu-Live.exe`。源码模式可双击 `启动大肥鱼直播助手.bat`，或在已配置 pywebview 的解释器中运行：

```bat
py -3.13 launcher.py
```

环境页「一键配齐环境」负责创建/修复后端 `.venv` 和基础/当前平台依赖；插件安装在「插件市场」进行，插件额外依赖及游戏工具按对应入口单独配置。**主播进程启动时不自动安装或启用缺失游戏插件**。

OBS 预设页提供横屏、弹幕在右、全屏、极简、竖屏等布局和可视化编辑。保存、生成场景、打开 OBS、打开预览分别有对应动作及检查；生成场景前应先退出 OBS。网络、端口、模型、语音和人格卡在各自设置页维护。

插件市场支持搜索、类型筛选、已安装/可更新筛选、README 和安装版本/候选版本兼容性展示。Python、游戏、人设的运行变更通常在重启主播程序后生效；主题和启动预设由启动器消费，不要求主播重启。

### 私有市场的本地安装入口

[DaFeiYu-Live-Plugin-market](https://github.com/cv-superding/DaFeiYu-Live-Plugin-market) 可保持私有。取得有访问权限的市场 checkout 或本地构建产物后，在启动器「插件市场 → 高级 → 选择本地市场」选择 **`catalog.json` 所在目录**，再在列表中安装、启用/停用或更新。

本地源读取 catalog 中的 `package` 相对 ZIP 路径和 `sha256`，安装时校验包；无需公开仓库，不使用手工复制到 `plugins/installed/` 的方式。源码中新出现的包不代表已有对应发布 ZIP；以实际 catalog 和包文件为准。维护者可按市场说明显式构建到新的临时目录，再选那个目录联调。

`plugins/catalog.json` 只索引实际存在的 builtin 源码目录；**可发现不等于已安装，已启用不等于运行中已加载**。本机安装副本、state、settings 和旧 ZIP 不由文档或源码 catalog 迁移。

### 打包与源码更新

`DaFeiYu-Live.spec` 以 `launcher.py` 为入口，并把 `launcher_ui/` 打进 exe。修改启动器 Python、导入的启动器模块或 UI 后，已有打包 exe 不会自动读取这些源码改动，需要重新构建并替换对应 exe：

```bat
py -3.13 -m PyInstaller DaFeiYu-Live.spec
```

外置 `dafeiyu-vtuber/` 和插件运行文件需另行配套更新。源码运行与打包运行的资源加载位置不同，不能笼统说“改 UI/Python 无需重新打包”。

### 方式二：命令行

先按启动器配置后端环境，并通过插件市场安装需要的插件。以下是用户手动操作示例，本轮未执行真实启动、扫码登录或 OBS 操作：

```bat
cd dafeiyu-vtuber
copy .env.example .env          rem 只在尚未配置时创建，按选定模型/语音/平台填写
login_bilibili.bat              rem 使用 B 站时按需扫码登录
python scripts\make_obs.py      rem 按需生成场景，先退出 OBS
start.bat --offline            rem 固定文本/测试音，不调用付费模型或真实游戏 reader
```

`start.bat` 依赖已存在的 `.venv`；缺失时先配置环境，不把启动过程当作插件安装器。`--dry-run` 会使用合成聊天/游戏但仍可调用真实付费模型，**不是** `--offline` 的同义词；`--live-game` 是显式真实游戏读取，不属于离线 demo。`--offline` 优先禁止真实 reader，即使还传了 `--live-game`。

STS2 需要“先说后打/观众引导”时，按该游戏插件说明配置 Mod 与主播地址。其他适配器按各自 README 配置数据源，不共用 STS2 Mod 工具。

### 桌面宠物与素材

```bat
pet.bat
```

透明窗口、动作素材生成和处理见 [PET-README.md](PET-README.md)。游戏本体、SDK、虚拟环境和生成视频不随源码提供；静态形象 `assets/chibi/chibi_base.png` 在库中，动作视频需自行准备。素材归一化脚本是 `tools/normalize_actions.py`，不应把缺少素材误认为插件安装失败。

## 当前插件

内置目录共 **19 包**：5 游戏、3 新直播互动、4 主题、3 启动预设，另有整点报时、打卡回应和 2 个人设扩展。主 catalog 按真实目录索引，不为不存在的包创建空条目。

### 5 个游戏适配器

| ID | 范围 | 数据源/限制 |
|---|---|---|
| `game-sts2` | 杀戮尖塔 2 状态、SSE、解说与 Mod 工具 | 对应 STS2 Mod；自动游玩由 Mod 负责 |
| `game-sdv` | 星露谷时间、地点、明确天气标志与简报 | NagiBridge-Remix 本机 HTTP；HHMM 时间不当分钟；数字天气枚举不猜测 |
| `game-ets2` | 欧卡 2 遥测状态与变化话题 | 外置 Funbit telemetry；校验 `gameName=ETS2` |
| `game-ats` | 美卡遥测状态与变化话题 | 同一 Funbit `/api/ets2/telemetry` 端点；校验 `gameName=ATS` |
| `game-minecraft` | Java 服务端可达性、延迟、版本和人数 | TCP SLP；UDP basic Query 默认关闭，不读取玩家名单 |

三层门禁：`config['game']['enabled']`、当前游戏配置的 `enabled`、已安装插件的 enabled。安装有效、适配器能创建和 reader 连通是不同状态；游戏页显示安装/启用、适配器/reader、数据年龄、离线/超时/过期/配置错误等受限诊断。任务存在不能作为真实连接成功的证据。

离线游戏 demo 使用合成 fixture/内存数据，标记演示而非在线状态，不创建真实游戏 reader、不连接真实服务。不是每个状态字段都在所有桥接版本存在，缺失时退化，不编造状态。

### 3 个直播互动包

| ID | 行为 |
|---|---|
| `stream-welcome` | 收到开播事件后延后轻问候 |
| `chat-milestones` | 对有效弹幕消息 ID 限时去重，达到条数阈值后提出话题，不统计为人数 |
| `break-reminder` | 从开播事件起按单调时钟提出休息提醒，不把宿主运行时长当直播时长 |

三包仅声明 `speak` 权限、无额外依赖，复用宿主调度/TTL/去重/节流，不新建 scheduler。成功入队不等于已播放；真实直播事件和语音播放验收未执行。

### 4 主题、3 启动预设

- 主题：`theme-default`（默认浅色）、`theme-dark`（深色）、`theme-forest`（森林绿）、`theme-high-contrast`（高对比度）。仅受限颜色 token；主题预览/应用不重建 Settings、模型/语音和人格草稿，已选主题不可用时回退默认。
- `startup-preview`：离线主播 + 本机画面预览，不打开 OBS。
- `startup-live-preview`：正式主播 + OBS + 本机画面预览；不是自动推流确认。
- `startup-radio`：正式主播模式，不打开 OBS/画面预览；实际模型、平台与游戏开关仍按用户现有配置，不会由预设改写。

7 个数据包由启动器读取，**不进入主播 PluginManager，不 import 包内 Python，不触发 pip**。安装/构建不执行预设；用户执行前必须预览固定步骤并明确确认。确认 token 一次性消费、有效期 5 分钟；取消、到期、payload/设置变化或模式冲突需重新确认。JSON 不允许命令、shell、脚本、任意参数或 URL，失败后停止后续步骤，已启动程序保留。

## 外部依赖与许可证

| 部分 | 边界 |
|---|---|
| 主播 `dafeiyu-vtuber/` | MIT，以目录许可为准 |
| `STS2-Agent-dafeiyu/` | AGPL-3.0，沿用上游 |
| ETS2/ATS 外部 [Funbit server](https://github.com/Funbit/ets2-telemetry-server/blob/master/LICENSE) | GNU GPL v3；用户自行取得/配置，客户端不下载、捆绑或安装服务端/遥测 DLL |
| SDV 外部 [NagiBridge-Remix](https://github.com/pendel001/NagiBridge-Remix/blob/master/LICENSE) | **PolyForm Noncommercial 1.0.0，不可默认商业使用**；商业直播、收费或再分发 Mod 的用途须另行取得相符上游许可 |
| Minecraft 参考 [mcstatus](https://github.com/py-mine/mcstatus/blob/main/LICENSE) | Apache-2.0 是外部参考库许可；当前客户端为标准库协议实现，不隐式安装或分发该库 |
| 新直播/主题/启动包 | 各自附 MIT LICENSE；不改变外部依赖许可 |
| 启动器、桌面宠物 | 沿用项目原许可说明，未在本轮重新授权 |

Minecraft 适配器面向 Java 当前 SLP/basic Query，不支持 Bedrock、1.7 前 legacy ping、TLS、代理和 SRV 自动发现。Query 还需服务端已手动启用并开放 UDP；客户端不写服务端配置。MOTD/人数是服务端自报数据，MOTD 不作为指令执行。

## 测试与未验证边界

在已配置的后端环境中运行定向测试：

```bat
cd dafeiyu-vtuber
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_builtin_catalog_integrity.py -v
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_game_core_integration.py -v
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_launcher_data_plugins.py -v
```

配对检查可用 `DAFEIYU_MARKET_ROOT` 指定市场 checkout。测试在临时目录安装/启停数据包，验证全部内置可发现、catalog 不等于安装启用、数据包不进主播/pip，以及本轮新集成包的主/市场资产字节一致；不读取或修改实际 installed/state/settings。

fixture、mock HTTP、固定时钟、回环 TCP/UDP 和离线 DOM 验证不能代替真实游戏或直播验收。真实 Funbit/ETS2/ATS、NagiBridge/SDV、外部 Minecraft/Query、OBS GUI、主播进程、直播平台及语音播放端到端验收：**本轮未执行**。文档和 catalog 更新不代表新包已经发布或上述环境实测成功。平台网络、素材播放和 Mod 兼容性还取决于目标环境。

## 更多文档

| 文档 | 内容 |
|---|---|
| [plugins/README.md](plugins/README.md) | 插件类型、安装、内置目录与开发契约 |
| [市场 PLUGINS.md](https://github.com/cv-superding/DaFeiYu-Live-Plugin-market/blob/main/PLUGINS.md) | 市场清单、包格式、数据 schema 和版本规则 |
| [dafeiyu-vtuber/README.md](dafeiyu-vtuber/README.md) | 主播程序说明 |
| [PET-README.md](PET-README.md) | 宠物素材和动作 |
| [STS2-Agent-dafeiyu/README.md](STS2-Agent-dafeiyu/README.md) | Mod 上游说明 |
