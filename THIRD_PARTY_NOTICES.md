# OpenLive 第三方代码与素材授权

根目录 [MIT 许可证](LICENSE) 适用于 OpenLive 有权授权的自有代码与文档，包括 Go 主程序、桌面启动器和桌宠的自有代码。它不取代原作者或第三方的许可，也不对整个目录、安装包、模型输出或素材作统一授权。复制或分发时请随附相关版权声明和许可原文。

## 已包含或适配的代码

| 组件 | 来源与许可 | 范围 |
|---|---|---|
| 大肥鱼主播后端 | © 2026 FAYER-0610 · [MIT](dafeiyu-vtuber/LICENSE) | 原代码和文档，按原文保留例外 |
| blivedm 1.1.7 | © 2018 xfgryujk · [MIT](dafeiyu-vtuber/vendor/BLIVEDM-LICENSE) · [版本与变更](dafeiyu-vtuber/vendor/NOTICE.txt) | Python B 站适配 |
| [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber/tree/992309c0aa19845960228f880013d4685fde93b5) | © 2025 Yi-Ting Chiu · [MIT](dafeiyu-vtuber/third_party/Open-LLM-VTuber/LICENSE) | 原项目记录的 TTS 分句、并行合成与顺序送播适配；不含上游 Live2D 样例模型 |
| [sts2-coach](https://github.com/proto-git/sts2-coach/tree/81ec2d9ec52bd99d0e2ae5c91ce9ebaca159fab2) | © 2026 Dan Ross · [MIT](dafeiyu-vtuber/third_party/sts2-coach/LICENSE) | 原项目记录的 Windows WPF 语音播放生命周期适配 |
| DouyinLiveWebFetcher | [GNU AGPL v3 原文](dafeiyu-vtuber/vendor/douyin_live/LICENSE) | `dafeiyu-vtuber/vendor/douyin_live/`，不是 MIT 代码 |

[Python 抖音宿主](dafeiyu-vtuber/host/douyin.py) 直接导入并继承上述 AGPL 组件，并非仅调用独立外部服务。分发组合程序前应核实适用范围、许可、修改说明和对应源码要求。若修改后的受覆盖程序支持用户远程网络交互，还需按 AGPL 第 13 条向这些用户提供获取对应源码的途径。不要把组合程序仅按 MIT 分发。`douyin_pb` 生成代码涉及多个上游来源，重新发布前还需核实协议源文件和授权。Go 主程序不导入此 Python 组件。

## 形象、音视频和其他素材

- [whale-maid 署名](dafeiyu-vtuber/overlay/avatar/packs/whale-maid/ATTRIBUTION.md) 与 [dsh-whale 署名](dafeiyu-vtuber/overlay/avatar/packs/dsh-whale/ATTRIBUTION.md)：依各包声明，按 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) 署名、非商业性使用、相同方式共享。商业直播或商业发行需另获许可或更换素材。保留原作者、来源和修改说明。dsh-pet 的 [MIT 许可](dafeiyu-vtuber/overlay/avatar/packs/dsh-whale/LICENSE-dsh-pet-code.txt) 仅涉及其代码，不授权角色形象。
- `dafeiyu-half`、`dafeiyu-orig` 的 `commercialUse` 是包内使用声明，不代表可以 MIT 再授权。桌宠、图标、立绘、截图、示例动图、提示词、音乐等未单独明确授权的内容，不因在此仓库、文档或 EXE 中出现就获得再分发许可。请核对每项来源、授权和用途，或在分发前替换、移除；包括嵌入 EXE 的图标与启动器图片。

## 插件、依赖和外部程序

- 内置的 17 个插件包均在清单声明 `license: MIT` 并随包提供 `LICENSE`，例如 [theme-default](plugins/builtin/theme-default/LICENSE)。其中互动与数据包保留 `DaFeiYu-Live contributors` 的版权声明，游戏适配器、报时、打卡和两个人设包由 `cv-superding and OpenLiveGo contributors` 声明；外部 Funbit 遥测服务与 mcstatus 参考库未随客户端插件打包，仍按各自许可处理。
- 可选 [LiveGo 0.0.20](https://github.com/gwuhaolin/livego/releases/tag/0.0.20) 是独立程序，© 2017 吴浩麟 · [MIT](https://github.com/gwuhaolin/livego/blob/07f9f327d8a841a20fb82089a08a7fcc75fa2e32/LICENSE)。中转适配器不改变上游授权。分发上游程序时保留随包的 LICENSE，并核对其依赖许可。
- 内嵌 WebAssembly 引擎 [wazero v1.12.0](https://github.com/tetratelabs/wazero/tree/v1.12.0) 使用 [Apache-2.0](licenses/wazero-LICENSE)；其运行时随 Go 主程序链接，不改变自有代码的 MIT 许可。保留上游许可，WASM 沙箱不是操作系统进程隔离或完整安全审计。
- [Go 模块](go.mod)、[图标工具](tools/winicon/go.mod)、Python 依赖及 WebView2、OBS 等运行环境各有许可。发布二进制或捆绑环境时需按实际版本随附所需声明、许可和适用的源码，不要将依赖视为根 MIT 的一部分。外部平台、模型和语音服务另受各自条款约束。
