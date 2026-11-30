# 杀戮尖塔 2 游戏插件

游戏侧需要 STS2-Agent Mod。主播程序只读 `/health`、`/state`、`/decisions` 和 `/events/stream`，不操作游戏。安装插件后，在启动器「插件市场」启用，再在「游戏」页选择「杀戮尖塔 2」并填写数据地址。

## 宿主路径契约

- 新宿主的 `host.game_api.GameContext` 提供绝对路径 `host_root: Path`、`settings_path: Path`。后者是**启动器配置**，可以不是默认文件名。
- `Sts2Game` 保存独立、不可变的 `modinstall.HostPaths`，逐次传给 Mod 工具；创建另一实例或调用启动器 configure 不会改变已有实例的路径。
- `modinstall.resolve_paths(*, host_root=None, settings_path=None)` 返回路径对象；`status(*, paths=None)`、`install(*, paths=None)` 接受它。
- 启动器动态加载 `modinstall.py` 或 `modconfig.py` 后，应调用该模块的 `configure(host_root=BASE, settings_path=launcher_paths.CONFIG_PATH)`。两模块共用配置，无参入口仍可用；`modconfig.read(*, paths=None)`、`write(payload, *, paths=None)` 接受相同路径对象。
- 旧 ctx 没有这两个字段时，仅采用显式 configure 或**已经加载**的 `launcher_paths.BASE/CONFIG_PATH`；不会导入搜索到的同名模块，不从插件层级、市场目录或当前工作目录猜宿主。没有可靠路径时，检测/安装明确报告需要 `host_root`、`settings_path`，但不阻止游戏读取适配器创建。只提供一个字段或相对路径同样视为未配置。

游戏目录从传入启动器配置的 `paths.game` 读取；相对游戏路径以明确的 `host_root` 为基准。没有配置时只检查宿主下的 `Slay the Spire 2`。已选择的路径失效时不会静默改用另一份游戏，也不会扫描 Steam、注册表或运行游戏定位。

## Mod 安装与完整性

DLL 来源固定为 `<host_root>/STS2-Agent-dafeiyu/STS2AIAgent/bin/Release/net9.0/STS2AIAgent.dll`。插件市场包不携带这些游戏侧资源。

游戏的 `mods/` 中必须已存在 `STS2AIAgent.pck` 和 `mod_manifest.json`（兼容旧名 `mod_id.json`）。工具只更新 DLL，保留现有 PCK/清单；缺少编译 DLL、PCK 或清单时返回 `ok=False`，`missing_files` 列出绝对路径、`missing_static` 列出缺失静态文件。清单两种文件名都缺失时，报告标准名 `mod_manifest.json`。不会下载未知资源或生成占位清单。

`installed` 仅在目标 DLL、PCK、清单都存在时为真；`up_to_date` 还要求与构建 DLL 的 SHA-256 一致。DLL 一样但缺 PCK/清单时，不会假报“已经最新”。

游戏运行中、tasklist 超时/失败/无法执行时均拒绝安装和配置写入。安装检查 mods 及 DLL/备份/临时目标边界，拒绝逃出目录的链接；覆盖前备份为 `STS2AIAgent.dll.bak`，先复制到临时文件并校验，再替换目标。不会改游戏本体或存档。

## Mod 配置

Mod 自己的配置仍是 `%APPDATA%/STS2AIAgent/settings.json`，**不是**宿主的 `settings_path` / `launcher_settings.json`。`modconfig` 和 `modinstall` 使用同一个进程检查入口；配置读写保留已有字段、掩码返回 API Key，采用临时文件替换，运行游戏时拒写。空 API Key 表示保留，清空需传 `clearApiKey: true`。

## 1.0.2 状态与诊断

协议核对：[公开上游 API](https://github.com/CharTyr/STS2-Agent/blob/main/docs/api.md)、[Router 源码](https://github.com/CharTyr/STS2-Agent/blob/main/STS2AIAgent/Server/Router.cs)，并与本项目 `STS2-Agent-dafeiyu` 本地 fork 的 Router、GameEventService、DecisionLog 对照。HTTP 成功信封为 `{ok:true,request_id,data}`；`/health` 的 `service` 固定为 `sts2-ai-agent`。`/state` 没有可信的采样时间戳，因此本插件的新鲜度仅代表**本机收到快照后的单调时钟时长**，不声称游戏线程仍在推进。

- 保留只读白名单 `/health`、`/state`、`/decisions`、`/events/stream`、`/data/monsters`、禁止重定向、服务身份校验及原有决策 ID 去重/播报策略。没有扩充控制端点，不改变游戏 Agent 的真实行动策略。
- 通用 `game_diagnostics` 由 `GameRuntime` 持有，reader 不覆盖其中的 kind、adapter/reader 状态或 task 字段；适配器同步 `diagnostics(reader)` 仅返回受限的 online/stale/connection_error/pending 状态和 stale 布尔值。`hub.status.sts2_diagnostics` 提供独立 `http`、`sse`、`fresh`、`age_seconds` 和 `freshness_basis=local_receive_time`。HTTP 的 `health/state/decisions/monsters` 分别标记；`updated_at` 是最近成功快照的本机 Unix 时间，`last_error` 只含异常类型，不输出服务端响应体/密钥。
- SSE 提供连接、EOF、错误、取消状态，以及连接时间、最近完整事件时间和最近收到数据/心跳注释的本机时间。SSE 注释心跳约 15 秒，不是游戏数据更新；健康的 SSE 不会使失败的 `/state` 重新变成在线。SSE 错误也不覆盖最近成功的 HTTP 快照。
- 快照读取失败立即清空可见 game 投影与 topics 的旧局面/地图，停止旧状态 filler，移除未开始的普通游戏话题；不取消先说后打 gate、不修改已执行决策。重复快照和同进程断线重连保留原去重记忆，避免重复触发开战/开局；进程变化重置进程内 ID，决策调度键额外带进程与局标识。
- 超过 `max(15秒, 2 × game.snapshot_seconds)` 未收新快照，brief/filler 不再使用该局面。诊断年龄在下一次 HTTP/SSE 活动时刷新，不是独立 UI 计时器。可选日志/怪物资料失败不会将有效 `/state` 误判为离线；可选容器错误降级为空，缺少关键 screen 或非法状态根则失效。
- SSE 开始/重连沿用 `/health` 身份检查，收到 stream_ready/session_started 等事件仍只触发合并快照；上游没有历史事件补发，event_id 跳号不当作丢包证据。无有效新快照时事件只作为刷新提示，不借旧局面解说未知事件。
- `game.py`、`modconfig.py`、`modinstall.py` 按插件来源路径/内容隔离导入，不再通过 `sys.path` 或通用模块名借到另一已安装副本的旧实现。旧启动器显式 configure 仅在对应同一个源码路径时沿用。

本轮没有新增依赖；继续使用宿主已有 `aiohttp`。测试只运行本机回环假服务、临时插件/配置文件，不连接真实游戏。实际 STS2 客户端、Mod 进程/安装和真实先说后打链路：**未实测**。公开上游和本地 fork 可能后续变化，以上是本轮核对的契约，不是兼容所有版本的声明。主项目和市场版本均为 **1.0.2**，保留已有 1.0.1 不可变包。

## 隔离测试

在市场仓库根目录运行 `python -B -m unittest discover -s tests -p test_market_plugins.py`。测试只使用临时游戏/构建/APPDATA/启动器配置与模拟 tasklist；不连接 Mod、不运行 probe、不启动游戏、不下载资源、不读取或修改真实 APPDATA/启动器配置。
