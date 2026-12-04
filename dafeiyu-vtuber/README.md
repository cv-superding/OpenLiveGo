# DaFeiYu-Live 主播程序

DaFeiYu-Live 的中文 AI 虚拟主播核心：自己解说、自己回弹幕、驱动 OBS 形象和画面。默认配置是《杀戮尖塔 2》，具体游戏由游戏插件提供——核心仓库不再内置游戏读取逻辑。

- **打牌**：游戏里装 [STS2-Agent](https://github.com/CharTyr/STS2-Agent) Mod（我们的补丁版见下文），用一把 DeepSeek key 决策出牌。
- **说话**：本仓库的主播程序用另一把 DeepSeek key 想台词，ElevenLabs 合成语音，OBS 浏览器源显示形象、字幕、弹幕和状态卡。

两边各用各的 key、各跑各的进程，靠本机 HTTP 接口配合。

## 演示

[![实机演示（点开看带声音的版本）](docs/media/demo.gif)](https://fayer-0610.github.io/dafeiyu-vtuber/)

实机录屏剪成 22 秒，依次是：回合开头说打算，整回合连着出牌；叫昵称回弹幕；斩杀前先喊再出手；打完战斗领奖励。GIF 没有声音，**[点这里看带声音的版本](https://fayer-0610.github.io/dafeiyu-vtuber/)**（或直接下载 [demo.mp4](docs/media/demo.mp4)）。

## 表情

<p>
<img src="docs/media/expressions.gif" alt="14 种表情轮播" width="220" align="left">
<img src="docs/media/expressions.jpg" alt="14 种表情一览" width="560">
</p>
<br clear="left">

自研 WebGL 网格形象，14 种表情：日常、开心、兴奋、惊讶、难过、生气、害羞、得意、疑惑、哭哭、鼓脸、星星眼、晕乎乎、吐舌眨眼。口型跟着实际音频走，会自己眨眼，头发和饰品有物理摆动；台词的情绪决定表情。

## 特点

- **边说边打**：开启 Mod 的 `narrationOverlapEnabled` 后，收到播放器起播回执即继续动作，不等整句结束。主播程序按句合成，播放当前句时预合成下一句，最多两句在途；换局、取消或起播超时会取消未播内容。保留原先说后打模式，主播程序未开时不影响游戏。
- **免费中文语音**：设置 `TTS_PROVIDER=edge`、`EDGE_TTS_VOICE=zh-CN-XiaoxiaoNeural` 可用 Edge 在线朗读，无需语音 API Key。有形象页时由浏览器播放；`audio.local_playback: true` 可在没有形象页时使用 Windows 本地播放器。起播依据浏览器 `playing` 或 WPF 播放位置前进，不把进程启动当成起播；不代表已测量物理扬声器输出。
- **整回合规划**（Mod 补丁）：战斗中 AI 一次想好整回合的出牌顺序，后面几张不再调用模型；抽到新牌、弹出选择、目标死亡时把原计划交回去修改，而不是从零想。
- **观众引导打法**：她回弹幕时顺便判断这是不是打法主意，是就挂到“观众建议板”上。打牌的 AI 在最近的衔接点看到建议，自己权衡要不要听（类似 Codex 的“引导”，不是排队执行的指令）；它采纳或拒绝谁的建议，她出手前会点名说一句。
- **像人一样聊天**：回弹幕时叫出对方昵称；有心情、有直播间气氛；认得回头客；下播后写日记、整理熟人印象和直播间的梗，可选自动发一条 B站动态。
- **台词节奏**：牌局台词一句、20 字以内；每回合开头说打算，保命和斩杀再说一句；画面已经过去的台词直接丢掉不念。
- **安全边界**：只监听本机；弹幕、昵称、记忆都当作数据不当指令；密钥只放在 `.env`；不发弹幕。

## 架构

```text
观众弹幕 ──► 主播程序（本仓库，Python）──► DeepSeek（台词，key B）──► ElevenLabs ──► OBS 形象/字幕
                │  ▲
   观众建议板 ──┘  │ 状态、事件、决策记录；出手前 POST /api/narrate 等她说完
                ▼  │
           STS2-Agent Mod（C#，游戏内）──► DeepSeek（出牌，key A）──► 杀戮尖塔2
```

更完整的说明见 [docs/双API架构核查-2026-10-26.md](docs/双API架构核查-2026-10-26.md)。

## 需要准备

- Windows 10/11，Python 3.12，OBS Studio 30+。
- Steam 版《杀戮尖塔2》，并装好 STS2-Agent Mod（建议用下面的补丁版）。
- 两把 DeepSeek API key（打牌一把、说话一把；用同一把也能跑，但费用和限额会算在一起）。
- ElevenLabs API key 和一个中文音色的 voice ID。
- 一个 B站小号，用来读弹幕（扫码登录，Cookie 只存在本机 `.env`）。

## 游戏插件

游戏读取/解说逻辑以插件形式提供，放在 `plugins/builtin/`，在启动器「插件市场」安装：

- `game-sts2`：杀戮尖塔 2，读取 STS2-Agent 的只读状态/SSE，带 Mod 安装和模型配置工具。
- `game-sdv`：星露谷物语，轮询 NagiBridge-Remix 的本地状态。

安装并启用后重启主播程序，启动器侧边栏会出现「游戏」页；在里面选择当前游戏、查看插件状态、填写数据地址，并按需配置游戏目录和 Mod。启动时如果 `games.json` 选中的游戏有内置插件但尚未安装，会自动补装一次以兼容旧配置。

官方插件源码/市场仓库：[DaFeiYu-Live-Plugin-market](https://github.com/cv-superding/DaFeiYu-Live-Plugin-market)（目前 Private）。

## 快速开始

1. 复制 `.env.example` 为 `.env`，填好 DeepSeek、ElevenLabs 的 key 和 `BILI_ROOM_ID`（直播间房间号）。
2. 双击 `login_bilibili.bat`，用 B站小号扫码登录。
3. 关掉 OBS，运行 `python scripts/make_obs.py`，生成 OBS 配置文件、场景和 `obs.bat`。
4. 开游戏，在 Mod 面板打开自动游玩。要启用先说后打和观众引导，在 `%APPDATA%\STS2AIAgent\narrator.txt` 里写一行 `http://127.0.0.1:8765/api/narrate`。
5. 双击 `start.bat` 启动主播程序（第一次会自动建 `.venv` 装依赖），再双击 `obs.bat` 开 OBS，然后在 B站开播、OBS 推流。

不花钱试运行：`start.bat --offline`。真实游戏 + 手动发测试弹幕：`start.bat --manual-chat --live-game`，然后在桌面启动器的「控制台 → 测试互动」里发。

网页控制台已取消，操作都在桌面启动器「大肥鱼直播助手」里：概览与链路状态、测试弹幕/进场/送礼/点赞、形象切换与动作、AI 图片/视频生成与生成历史、点歌台、观众建议板、人格卡、模型端点/语音/直播间/游戏 Mod/网络代理、环境自检。主播程序只保留 OBS 用的 overlay 页面（stage / danmaku / subtitle / status / avatar / music）。

启动器的「环境」页可以安装/修复 Python 依赖（进度条 + 实时日志）、设置代理模式/地址/端口、生成 OBS 场景、打开 OBS、B站扫码登录；「控制台」可以停止/重启主播程序；「OBS 预设」页提供标准横屏/弹幕在右/游戏全屏/极简/竖屏 9:16 五套布局，带可视化布局预览：拖动移动、拖右下角缩放，状态卡/字幕/形象/点歌台等常用组件可单独调，也支持自定义画布尺寸和画面源开关，一键生成场景（生成前先退出 OBS）。「插件市场」支持安装/启停/卸载插件和加载远程插件源：游戏插件、整点报时、打卡回应、人设扩展包；插件会以本机权限运行，只装可信来源，启停后重启主播程序生效。

观众弹幕点单：图片「帮我画 鲸鱼娘」，视频「生成视频：鲸鱼娘」，视频可在描述前加「竖屏」「横屏」「9:16」「16:9」；点歌「点歌 歌名」，音频放在 `music/` 文件夹，音量和队列在启动器「控制台 → 点歌台」管理。

游戏读取逻辑不在核心，而是由游戏插件提供；启动器「插件市场」安装游戏插件后，在「游戏」页选择对应游戏并填写数据地址。配置项、OBS 来源、费用控制、测试方法等都在 [docs/详细说明.md](docs/详细说明.md)。

## Mod 补丁

整回合规划、先说后打、观众引导和药水栏满时不卡住，都是对 STS2-Agent 的补丁，按上游的 AGPL-3.0 公开在：

**https://github.com/FAYER-0610/STS2-Agent/tree/dafeiyu-live**

需要自己编译 DLL 并替换创意工坊里的 `STS2AIAgent.dll`（替换前关掉游戏；创意工坊更新会覆盖补丁）。不装补丁也能用，只是没有先说后打、整回合规划和观众引导。

## 测试

```bat
.venv\Scripts\python.exe -m unittest discover -s tests
```

## 许可

- 本仓库的代码和文档：[MIT](LICENSE)。
- 分句并行合成/顺序送播适配自 [Open-LLM-VTuber 的 TTSTaskManager](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber/blob/992309c0aa19845960228f880013d4685fde93b5/src/open_llm_vtuber/conversations/tts_manager.py)；Windows WPF 播放生命周期适配自 [sts2-coach](https://github.com/proto-git/sts2-coach/blob/81ec2d9ec52bd99d0e2ae5c91ce9ebaca159fab2/src/main/tts.ts)。两者均保留 MIT 许可及版权，见 `third_party/`；未复制 Live2D 模型或整套应用。位置起播回执、有限预合成和动作取消是本地适配，不是上游已有功能。
- 形象素材 `overlay/avatar/packs/whale-maid/`、`overlay/avatar/packs/dsh-whale/`：**CC BY-NC-SA 4.0，仅限非商业使用**，署名见各目录的 `ATTRIBUTION.md`。
  - 原型「溟月」：B站 @上善无形；女仆鲸鱼娘（大肥鱼）设计：B站 @ZipZipPipe；dsh-whale 动画来自 [dsh-pet](https://github.com/PC2005-cloud/dsh-pet)。
  - 这是社区二创形象，**不是 DeepSeek 官方形象**。原作者声明“不可以以任何形式商业化”，直播时请在直播间简介写明署名；想商用请换成自己的形象（改 `overlay/avatar/avatar.json` 的 `pack`）。
- `vendor/blivedm/`：MIT，Copyright (c) 2018 xfgryujk。
- STS2-Agent 补丁：AGPL-3.0，跟随上游。

本项目与 Mega Crit、DeepSeek、ElevenLabs、哔哩哔哩没有关联。
