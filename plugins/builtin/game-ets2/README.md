# 欧洲卡车模拟 2 只读遥测插件

复用主项目 `GameAdapter` / `GameContext`，不读取或操作游戏进程，不发送驾驶、安装或配置指令。可以单独安装，无须 ATS 插件。

## 用户可选的外部依赖与许可证

- 外部服务为 [Funbit/ets2-telemetry-server](https://github.com/Funbit/ets2-telemetry-server)。
- [官方 LICENSE](https://github.com/Funbit/ets2-telemetry-server/blob/master/LICENSE) 为 **GNU GPL v3（GitHub SPDX: GPL-3.0）**。
- 外部 server 及其 DLL 的源码、二进制、上游测试 JSON 均不随本插件分发。本插件仅独立实现 HTTP 客户端，不复制 server 代码，不自动下载、安装、启动 server 或游戏 Mod。
- 用户需要实时遥测时，自行选择和配置外部服务；离线 fixture/demo 不需要它。外部 GPL 许可与本插件客户端是不同的许可边界；本插件客户端代码和文档采用 MIT 许可证（见包内 LICENSE），不包含外部服务端代码或二进制。

## 已核实的 API（2026-12-01 网络核实）

唯一请求：`GET http://127.0.0.1:25555/api/ets2/telemetry`。

- [官方 README](https://github.com/Funbit/ets2-telemetry-server/blob/master/Readme.md) 给出 `GET http://localhost:25555/api/ets2/telemetry`。
- [实际服务端 controller 路径](https://github.com/Funbit/ets2-telemetry-server/blob/master/source/Funbit.Ets.Telemetry.Server/Controllers/Ets2TelemetryController.cs)：`RoutePrefix("api")`、`Route("ets2/telemetry")`、`HttpGet`；源码也支持 POST，但本插件永不使用。
- [Startup.cs](https://github.com/Funbit/ets2-telemetry-server/blob/master/source/Funbit.Ets.Telemetry.Server/Startup.cs) 使用 `MapHttpAttributeRoutes()`。
- [Telemetry.md](https://github.com/Funbit/ets2-telemetry-server/blob/master/Telemetry.md) 明确 `game.gameName` 是 `ETS2`、`ATS` 或 null。**本插件只接受 ETS2**；ATS 也使用同一路径，由另一个适配器校验 ATS，不能猜造 `/api/ats/telemetry`。

消费字段：`game.connected/paused/gameName/time`，`truck.make/model/speed/engineRpm/fuel/fuelCapacity/fuelWarningOn/wearEngine/wearTransmission/wearCabin/wearChassis/wearWheels`，`job.sourceCity/destinationCity`，`trailer.attached/name`，`navigation.estimatedDistance/speedLimit`。速度 km/h（倒车可为负），导航距离米转 km，燃油升转百分比，损伤取有效部件最大值（0–1）。未知字段不向主项目透传。

仅允许无账号密码的回环 HTTP origin（127.0.0.1、localhost、::1），不接受路径、查询、片段。独立无系统代理、无 cookie 会话，不继承主会话认证；禁止重定向；仅接收 200 application/json；不解压响应；128 KiB 流式体积上限；总请求最多 5 秒。错误仅公布固定原因，不泄露 URL、响应或配置。

## 状态与差异话题

- `online`：正确游戏且未暂停；默认每 2 秒读取一次。`game_stream=false`，不伪造 SSE。
- `paused`：只报告暂停、清空动态指标与积压遥测话题，不以暂停时冻结误判过期。
- `disconnected`：服务不可达、HTTP/JSON 无效、游戏断开、名称缺失或为其他游戏；立即清空指标和本插件排队话题。
- `stale`：活跃状态的**白名单归一化数据（含游戏时间）连续 30 秒完全相同**，清空指标并停止解说。官方 API 无壁钟采样时间；这是保守的本地冻结启发式，非服务端时间戳判断，长时间静止可能触发。变化后恢复。

初次读取与恢复只建立基线。仅对路线变化、低油量新出现、损伤增加、停车/起步、导航进入最后一公里、超过导航限速等差异播报。默认 30 秒话题间隔、最长 15 秒 TTL；暂停/断开/过期不产生 filler。不据导航归零推断完成交付，不据损伤变化推断事故原因。显示和话题文本经过主项目 Safety。

`GameContext.config` 可提供 `telemetry_poll_seconds`（0.25–30）、`telemetry_timeout_seconds`（0.1–5）、`telemetry_stale_seconds`（5–300）、`telemetry_topic_gap_seconds`（1–300）；非法值回退默认，不修改共享配置文件。

## 离线验证

`fixtures/telemetry.json` 是依照文档独立编写的**合成 API 子集**，不是实机录制或上游 fixture。`adapter.demo_state(cycle)` 不发网络请求，state/projection 都标注 `demo=true`，投影画面为 `DEMO`。主程序的既有离线演示契约可直接调用；未运行外部 server 或真实游戏验证。

主项目根目录执行：

```sh
python -B -m pytest -q -p no:cacheprovider dafeiyu-vtuber/tests/tests_game_ets2_ats.py
```

市场仓库根目录执行：

```sh
python -B -m pytest -q -p no:cacheprovider tests/tests_game_ets2_ats.py
```

市场测试需要同级 `OpenLiveGo/dafeiyu-vtuber` 提供主项目运行时，或用 `DAFEIYU_HOST_ROOT` 指向含 `host/` 的目录；插件运行时本就由主项目提供 `host` 与 `aiohttp`。

## 本轮集成边界

本轮仅新增独占插件目录和定向测试，不修改共享 `game_api.py/app.py/launcher/UI`、市场 builder 或仓库级 catalog。若当前核心只从 `plugins/catalog.json` 发现内置插件，目录存在还不等于已进入列表，需集成负责人登记；可用现有本地来源安装机制安装整个目录，启用后重启并选中 kind `ets2`。

使用市场新版 builder 的 `python -B tools/build_catalog.py --check` 只读校验清单；实际构建仅允许 `--build --output-dir <临时 test output>`，不覆盖仓库的 `dist/` 与 `catalog.json`。若其他插件已有同版本内容冲突，交由其负责人处理，本插件不修改其他插件。发布目录索引与下载包由市场集成负责人统一生成。
