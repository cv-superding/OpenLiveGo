# OpenLiveGo · DaFeiYu-Live 旧版 Python 主播程序

本文介绍 Python 宿主。使用 Go 桌面版请先阅读[主项目首页](../README.md)和 [Go 版使用说明](../docs/GO.md)。

DaFeiYu-Live 的中文 AI 虚拟主播核心：自己解说、自己回弹幕、驱动 OBS 形象和画面。具体游戏由游戏插件提供——核心仓库不内置游戏读取逻辑。

- **说话**：主播程序用一把 DeepSeek key 想台词，ElevenLabs 合成语音，OBS 浏览器源显示形象、字幕、弹幕和状态卡。
- **游戏**：游戏插件按自己的数据地址只读游戏状态，主播只做解说，不操作游戏。

## 表情

<p>
<img src="docs/media/expressions.gif" alt="14 种表情轮播" width="220" align="left">
<img src="docs/media/expressions.jpg" alt="14 种表情一览" width="560">
</p>
<br clear="left">

自研 WebGL 网格形象，14 种表情：日常、开心、兴奋、惊讶、难过、生气、害羞、得意、疑惑、哭哭、鼓脸、星星眼、晕乎乎、吐舌眨眼。口型跟着实际音频走，会自己眨眼，头发和饰品有物理摆动；台词的情绪决定表情。

## 特点

- **免费中文语音**：设置 `TTS_PROVIDER=edge`、`EDGE_TTS_VOICE=zh-CN-XiaoxiaoNeural` 可用 Edge 在线朗读，无需语音 API Key。有形象页时由浏览器播放；`audio.local_playback: true` 可在没有形象页时使用 Windows 本地播放器。起播依据浏览器 `playing` 或 WPF 播放位置前进，不把进程启动当成起播；不代表已测量物理扬声器输出。
- **像人一样聊天**：回弹幕时叫出对方昵称；有心情、有直播间气氛；认得回头客；下播后写日记、整理熟人印象和直播间的梗，可选自动发一条 B站动态。
- **游戏解说节奏**：游戏解说台词一句、20 字以内；每分钟最多/最少几句有独立限额；画面已经过去的台词直接丢掉不念。
- **先说后打（可选）**：游戏插件或游戏内 Mod 出手前可以 `POST /api/narrate` 问一句，值得说的那步等她说完再放行，不值得说的立刻放行。主播程序没开或形象页没开时立刻放行，不会卡住游戏；这个接口只收本机程序发来的 JSON，浏览器跨站请求一律 403。
- **观众建议板（可选）**：她回弹幕时听出的打法主意会挂到“观众建议板”（`GET /api/guidance`，只读、仅本机），游戏插件或 Mod 决策前可以自己读取参考；建议只是参考，不是排队执行的指令。
- **安全边界**：只监听本机；弹幕、昵称、记忆都当作数据不当指令；密钥只放在 `.env`；不发弹幕。

## 架构

```text
观众弹幕 ──► 主播程序（本仓库，Python）──► DeepSeek（台词）──► ElevenLabs ──► OBS 形象/字幕/状态卡
                │  ▲
                │  └── 游戏插件（只读状态与事件；可选 POST /api/narrate、GET /api/guidance）
                ▼
           游戏 / 外部数据源（遥测服务、服务端、桥接…由插件决定）
```

## 需要准备

- Windows 10/11，Python 3.12，OBS Studio 30+。
- 一把 DeepSeek API key（台词）和 ElevenLabs API key + 一个中文音色的 voice ID。
- 一个 B站小号，用来读弹幕（扫码登录，Cookie 只存在本机 `.env`）。
- 想接游戏时：对应的游戏插件，以及它要求的外部数据源。

## 游戏插件

游戏读取/解说逻辑以插件形式提供，放在 `plugins/builtin/`，在启动器「插件市场」安装：

- `game-ets2`：欧洲卡车模拟 2，读取独立 Funbit 遥测服务的本地状态。
- `game-ats`：美国卡车模拟，同一个遥测服务，单独校验 ATS 身份。
- `game-minecraft`：Minecraft Java 1.7+ 服务端，用 TCP Server List Ping 读可达性、版本、MOTD 和人数。

安装并启用后重启主播程序，启动器侧边栏会出现「游戏」页；在里面选择当前游戏、查看插件状态、填写数据地址。

官方插件源码/市场仓库：[OpenLiveGo-plugin-market](https://github.com/cv-superding/OpenLiveGo-plugin-market)（目前 Private）。

## 快速开始

1. 复制 `.env.example` 为 `.env`，填好 DeepSeek、ElevenLabs 的 key 和 `BILI_ROOM_ID`（直播间房间号）。
2. 双击 `login_bilibili.bat`，用 B站小号扫码登录。
3. 关掉 OBS，运行 `python scripts/make_obs.py`，生成 OBS 配置文件、场景和 `obs.bat`。游戏采集窗口在 `config.yaml` 的 `overlay.game_window` 里填（OBS 的 `标题:类名:exe`）；留空就在生成后到 OBS 里给“游戏采集”和“游戏声音”各选一次窗口。
4. 双击 `start.bat` 启动主播程序（第一次会自动建 `.venv` 装依赖），再双击 `obs.bat` 开 OBS，然后在 B站开播、OBS 推流。

不花钱试运行：`start.bat --offline`。真实游戏 + 手动发测试弹幕：`start.bat --manual-chat --live-game`，然后在桌面启动器的「控制台 → 测试互动」里发。

网页控制台已取消，操作都在桌面启动器「OpenLive」里：概览与链路状态、测试弹幕/进场/送礼/点赞、形象切换与动作、AI 图片/视频生成与生成历史、点歌台、观众建议板、人格卡、模型端点/语音/直播间/网络代理、环境自检。主播程序只保留 OBS 用的 overlay 页面（stage / danmaku / subtitle / status / avatar / music）。

启动器的「环境」页可以安装/修复 Python 依赖（进度条 + 实时日志）、设置代理模式/地址/端口、生成 OBS 场景、打开 OBS、B站扫码登录；「控制台」可以停止/重启主播程序；「OBS 预设」页提供标准横屏/弹幕在右/游戏全屏/极简/竖屏 9:16 五套布局，带可视化布局预览：拖动移动、拖右下角缩放，状态卡/字幕/形象/点歌台等常用组件可单独调，也支持自定义画布尺寸和画面源开关，一键生成场景（生成前先退出 OBS）。「插件市场」支持安装/启停/卸载插件和加载远程插件源：游戏插件、整点报时、打卡回应、人设扩展包；插件会以本机权限运行，只装可信来源，启停后重启主播程序生效。

观众弹幕点单：图片「帮我画 鲸鱼娘」，视频「生成视频：鲸鱼娘」，视频可在描述前加「竖屏」「横屏」「9:16」「16:9」；点歌「点歌 歌名」，音频放在 `music/` 文件夹，音量和队列在启动器「控制台 → 点歌台」管理。

游戏读取逻辑不在核心，而是由游戏插件提供；启动器「插件市场」安装游戏插件后，在「游戏」页选择对应游戏并填写数据地址。配置项、OBS 来源、费用控制、测试方法等都在 [docs/详细说明.md](docs/详细说明.md)。

## 测试

```bat
.venv\Scripts\python.exe -m unittest discover -s tests
```

## 许可

- 本目录原作者的代码和文档：[MIT](LICENSE)。第三方组件另计，尤其是 Python 抖音接入直接使用的 [AGPLv3 组件](vendor/douyin_live/LICENSE)；组合使用与分发见[第三方说明](../THIRD_PARTY_NOTICES.md)。
- 分句并行合成/顺序送播适配自 [Open-LLM-VTuber 的 TTSTaskManager](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber/blob/992309c0aa19845960228f880013d4685fde93b5/src/open_llm_vtuber/conversations/tts_manager.py)；Windows WPF 播放生命周期适配自 [sts2-coach](https://github.com/proto-git/sts2-coach/blob/81ec2d9ec52bd99d0e2ae5c91ce9ebaca159fab2/src/main/tts.ts)。两者均保留 MIT 许可及版权，见 `third_party/`；未复制 Live2D 模型或整套应用。位置起播回执、有限预合成和动作取消是本地适配，不是上游已有功能。
- 形象素材 `overlay/avatar/packs/whale-maid/`、`overlay/avatar/packs/dsh-whale/`：**CC BY-NC-SA 4.0，仅限非商业使用**，署名见各目录的 `ATTRIBUTION.md`。
  - 原型「溟月」：B站 @上善无形；女仆鲸鱼娘（大肥鱼）设计：B站 @ZipZipPipe；dsh-whale 动画来自 [dsh-pet](https://github.com/PC2005-cloud/dsh-pet)。
  - 这是社区二创形象，**不是 DeepSeek 官方形象**。原作者声明“不可以以任何形式商业化”，直播时请在直播间简介写明署名；想商用请换成自己的形象（改 `overlay/avatar/avatar.json` 的 `pack`）。
- `vendor/blivedm/`：MIT，Copyright (c) 2018 xfgryujk。

本项目与 DeepSeek、ElevenLabs、哔哩哔哩没有关联。
