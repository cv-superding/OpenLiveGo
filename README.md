# DaFeiYu-Live · 大肥鱼直播助手

一个可扩展的中文 AI 虚拟主播直播助手：核心负责弹幕、语音、形象、OBS 画面和插件运行时；具体游戏以插件安装。默认配置是《杀戮尖塔 2》，外加一只会动的桌面宠物。

她自己打牌、自己解说、自己回弹幕 —— 对观众来说就是一个人。

<img src="assets/chibi/chibi_base.png" width="200" align="right" alt="大肥鱼形象">

**她怎么运作**：游戏里装一个 Mod 负责出牌，Mod 每次出手前先问主播程序"这步值得说吗"。
值得说，她说完 Mod 才出牌，声音和画面对得上；不值得，立刻放行。
两边各用各的 DeepSeek key、各跑各的进程，靠本机 HTTP 接口（`127.0.0.1:8765`）配合。

<br clear="right">

---

## 仓库里有什么

| 目录 | 是什么 | 语言 |
|---|---|---|
| [`dafeiyu-vtuber/`](dafeiyu-vtuber/) | **主播程序本体** —— 想台词、合成语音、读弹幕、驱动 OBS 形象 | Python |
| [`STS2-Agent-dafeiyu/`](STS2-Agent-dafeiyu/) | **游戏内 Mod 的补丁分支** —— 整回合规划、先说后打、观众引导 | C# / .NET |
| `pet.py` + `pet.bat` | **桌面宠物** —— 透明窗口，15 个 AI 视频动作 + 15 个程序动作 | Python / PyQt6 |
| `launcher.py` + `launcher_ui/` | **图形启动器** —— 环境自检、插件市场、OBS 预览、一键起播 | Python / pywebview |
| `plugins/` | **插件** —— 游戏适配器、互动插件、人设扩展包 | Python |
| `assets/` | 形象定稿、提示词、动作素材说明 | — |
| `tools/` | 素材处理脚本 | Python |

三块可以分开用：只想看直播效果就跑 `dafeiyu-vtuber`，只想桌面上有个小人就双击 `pet.bat`，
嫌命令行麻烦就用 `launcher.py`。

---

## 快速开始

### 前置条件

- Windows 10 / 11，**Python 3.12**
- **OBS Studio 30+**
- 想直播的游戏（默认示例是 Steam 版《杀戮尖塔 2》，需安装对应游戏插件）
- 两把 **DeepSeek** key（打牌一把、说话一把；用同一把也能跑，但费用和限额会算在一起）
- **ElevenLabs** key + 一个中文音色 voice ID
- 一个 B 站小号，用来读弹幕（扫码登录，Cookie 只存本机）

### 方式一：图形启动器

双击根目录最新打包的 `DaFeiYu-Live.exe`。

源码运行时双击 `启动大肥鱼直播助手.bat`（会优先选择能正常加载 pywebview 的 Python 3.13）；也可以手动运行：

```bat
py -3.13 launcher.py
```

> 不要用 Anaconda 的 `python launcher.py`：它的 `pythonnet/clr_loader` 可能损坏，会报 `module 'clr_loader' has no attribute 'Runtime'`。

首次打开环境页点 **「一键配齐环境」**：会创建/修复 `.venv`、安装依赖，并按需安装当前选中的游戏插件，显示每一步的状态和实时进度；不播游戏可以取消勾选游戏插件。OBS 场景仍需在「OBS 预设」页单独生成（生成前先退出 OBS）。

左边环境自检（Python / 依赖 / 游戏目录 / Mod 版本 / 主播程序），右边内嵌控制台。
环境页可以安装/修复依赖（带进度条和实时日志）、设置代理模式与端口、生成 OBS 场景、
打开 OBS、B站扫码登录；控制台可以停止/重启主播程序。侧边栏「OBS 预设」提供标准横屏、
弹幕在右、游戏全屏、极简和 **竖屏直播 9:16（1080×1920）** 五套布局，带可视化预览：
拖动色块调整位置、拖右下角缩放，常用组件（状态卡/弹幕/字幕/形象/点歌台）都能单独摆，
也可以自定义画布尺寸；应用后重启主播程序即可生效。
观众弹幕可以点图、点视频（「帮我画 …」「生成视频：…」，视频可在描述前加「竖屏/横屏」），
也可以「点歌 歌名」；把音频放进 `dafeiyu-vtuber/music/`，OBS 点歌台源负责播放。
侧边栏「插件市场」可以安装/启停/卸载插件（游戏插件、整点报时、打卡回应、人设扩展包）；游戏插件单独维护在 [DaFeiYu-Live-Plugin-market](https://github.com/cv-superding/DaFeiYu-Live-Plugin-market)，
也支持加载远程插件源；插件以本机权限运行，安装前请确认来源，启停后重启主播程序生效。
插件格式和远程源写法见 [plugins/README.md](plugins/README.md)。缺什么点一下装，Mod 有更新会提示。

> 启动器**刻意不打包项目代码**：运行时按 exe 所在目录找同级的 `dafeiyu-vtuber`，
> 所以改完 Python 代码不用重新打包。要自己出 exe 用 `DaFeiYu-Live.spec`（PyInstaller）：
`py -3.13 -m PyInstaller DaFeiYu-Live.spec`。

### 方式二：命令行

```bat
cd dafeiyu-vtuber
copy .env.example .env          rem 填 DeepSeek / ElevenLabs key 和 BILI_ROOM_ID
login_bilibili.bat              rem 扫码登录 B 站小号
python scripts\make_obs.py      rem 生成 OBS 场景配置（先关掉 OBS）
start.bat                       rem 第一次会自动建 .venv 装依赖
obs.bat                         rem 开 OBS，然后去 B 站开播
```

Mod 那侧：开游戏，在 Mod 面板打开自动游玩。要启用**先说后打**和**观众引导**，
在 `%APPDATA%\STS2AIAgent\narrator.txt` 里写一行：

```
http://127.0.0.1:8765/api/narrate
```

### 不花钱试运行

```bat
start.bat --offline                    rem 纯离线，不调 API
start.bat --manual-chat --live-game    rem 真游戏 + 启动器里手动发测试弹幕
```

控制台：桌面启动器内的「控制台」页（开播就绪判断、在线人数、最近动态、观众建议板、
测试弹幕/进场/送礼/点赞、形象切换、AI 素材与生成历史、点歌台）；模型端点、语音试听、
直播间、网络、人格卡在「设置」页。网页控制台已取消，主播程序只提供 OBS 用的 overlay 页面。

### 桌面宠物

```bat
pet.bat
```

透明无边框，按住拖动，右键出菜单。形象和动作的生成流水线见 [PET-README.md](PET-README.md)。

---

## 未纳入版本控制的资产

仓库只有 48MB，因为大头都排除了。`git clone` 下来**能跑主播程序，但宠物的动作视频需要自己生成**。

| 内容 | 本地体积 | 说明 |
|---|---|---|
| `Slay the Spire 2/` | 2.9 GB | 游戏本体，版权原因不入库 |
| `.dotnet/` | 695 MB | 手工装的 .NET SDK，编译 Mod 用 |
| `assets/frames2/` | 430 MB | 动作帧序列，可由下方脚本重新生成 |
| `assets/raw_videos/` | 49 MB | VideoGen 原始输出（绿幕） |
| `assets/actions/` | 53 MB | 抠像后的动作素材 |
| `assets/webm_pet/` | 1.3 MB | 宠物用的 VP9 alpha 视频 |
| `.venv/`、`_preview/`、`outputs/`、`dist-launcher/` | — | 环境与构建产物 |

重新生成动作素材：

```bat
python tools\normalize_actions.py
```

形象定稿 `assets/chibi/chibi_base.png` **在库里**，它是某个动作视频的首帧 —— 这样静态图和动画切换时不会跳色跳比例，
原因写在 [PET-README.md](PET-README.md) 里。

---

## 插件与游戏

- 核心仓库不包含具体游戏读取逻辑；游戏插件通过 `plugin.json` 的 `game` 段声明 `kind`、默认地址和能力，入口暴露 `create_game(ctx)`。
- 内置游戏插件在 `plugins/builtin/`，可在启动器「插件市场」安装；启动时如果当前 `games.json` 选中的是内置游戏，会自动补装一次以兼容旧配置。
- 官方插件源码/更新源：[DaFeiYu-Live-Plugin-market](https://github.com/cv-superding/DaFeiYu-Live-Plugin-market)（目前 Private）。
- 内置整点报时、打卡回应、人设扩展包仍是通用插件；游戏插件与普通插件使用同一套安装/启停/卸载流程。
- 安装并启用游戏插件后，启动器侧边栏才会出现「游戏」页；里面可以选择当前游戏、查看插件状态、配置数据地址/游戏目录/Mod，并直接进入运行环境配置。
- 插件市场支持搜索、类型筛选、只看已安装，以及插件详情：README、版本、作者、来源、GitHub/主页跳转和安装/更新操作。

## 已知限制

- **弹幕平台**：B 站稳定可用；抖音走的是 vendored `DouyinLiveWebFetcher`，会被风控，需要直连不能走代理。
- **宠物动作**：15 个"程序动作"是几何变换（旋转、缩放、透明度），手臂不会真的抬起来。
  真肢体动作得用 AI 生成绿幕视频再抠像，需要额外的视频生成额度。
- **形象渲染**：VP9 alpha 视频用 headless 浏览器抓不到（出空白），只能在 OBS 里看。
- **Mod 首次加载**：游戏内会弹一次 Mod 警告，必须**人工点确认**，没有持久化字段可以绕过。
- **Mod 补丁会被覆盖**：创意工坊更新 `STS2AIAgent.dll` 时补丁丢失，需要重新编译替换（替换前关游戏）。

---

## 测试

```bat
cd dafeiyu-vtuber
.venv\Scripts\python.exe -m unittest discover -s tests
```

基线 174 条全过。离线冒烟：

```bat
.venv\Scripts\python.exe -m host.app --offline
curl --noproxy "*" http://127.0.0.1:8765/health
```

> 本机若设了 `http_proxy`，测本机端口必须加 `--noproxy "*"`，否则 502。

---

## 文档

| 文档 | 内容 |
|---|---|
| [dafeiyu-vtuber/README.md](dafeiyu-vtuber/README.md) | 主播程序完整说明：架构、特点、演示 |
| [dafeiyu-vtuber/docs/详细说明.md](dafeiyu-vtuber/docs/详细说明.md) | 配置项、OBS 来源、费用控制、调试方法 |
| [dafeiyu-vtuber/docs/双API架构核查-2026-10-26.md](dafeiyu-vtuber/docs/双API架构核查-2026-10-26.md) | 打牌/说话双 key 的调用链核对 |
| [PET-README.md](PET-README.md) | 宠物形象定稿过程、抠图参数、动作清单 |
| [STS2-Agent-dafeiyu/README.md](STS2-Agent-dafeiyu/README.md) | Mod 本体的说明（上游） |

---

## 许可

| 部分 | 许可 |
|---|---|
| `dafeiyu-vtuber/` | **MIT** © FAYER-0610 |
| `STS2-Agent-dafeiyu/` | **AGPL-3.0**（沿用上游） |
| 启动器、桌面宠物 | 仅供参考学习 |

Mod 补丁在上游仓库的 `dafeiyu-live` 分支：<https://github.com/FAYER-0610/STS2-Agent/tree/dafeiyu-live>
