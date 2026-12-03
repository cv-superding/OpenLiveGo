# 杀戮尖塔 2 游戏插件

游戏侧需要 STS2-Agent Mod。主播程序只读 `/health`、`/state`、`/decisions` 和 `/events/stream`，不操作游戏。安装插件后，在启动器「插件市场」启用，再在「游戏」页选择「杀戮尖塔 2」并填写数据地址。

## 宿主路径契约

- 新宿主的 `host.game_api.GameContext` 提供绝对路径 `host_root: Path`、`settings_path: Path`。后者是**启动器配置**，可以不是默认文件名。
- `Sts2Game` 保存独立、不可变的 `modinstall.HostPaths`，逐次传给 Mod 工具；创建另一实例或调用启动器 configure 不会改变已有实例的路径。
- `modinstall.resolve_paths(*, host_root=None, settings_path=None)` 返回路径对象；`status(*, paths=None)`、`install(*, paths=None)` 接受它。
- 启动器动态加载 `modinstall.py` 或 `modconfig.py` 后，应调用该模块的 `configure(host_root=BASE, settings_path=launcher_paths.CONFIG_PATH)`。两模块共用配置，无参入口仍可用；`modconfig.read(*, paths=None)`、`write(payload, *, paths=None)` 接受相同路径对象。
- 旧 ctx 没有这两个字段时，仅采用显式 configure 或**已经加载**的 `launcher_paths.BASE/CONFIG_PATH`；不会导入搜索到的同名模块，不从插件层级、市场目录或当前工作目录猜宿主。没有可靠路径时，检测/安装明确报告需要 `host_root`、`settings_path`，但不阻止游戏读取适配器创建。只提供一个字段或相对路径同样视为未配置。

游戏目录从传入启动器配置的 `paths.game` 读取；相对游戏路径以明确的 `host_root` 为基准。没有配置时只检查宿主下的 `Slay the Spire 2`。已选择的路径失效时不会静默改用另一份游戏，也不会扫描 Steam、注册表或运行游戏定位。

## Mod 安装与完整性（1.0.3）

插件市场包不携带游戏侧资源。两个入口严格分开；启动器现有按钮仍调用旧入口，本轮不改 launcher/UI/Agent，不自动切换为完整安装。

### 旧入口：只更新 DLL

`install(*, paths=None)` 的默认契约不变。DLL 来源固定为 `<host_root>/STS2-Agent-dafeiyu/STS2AIAgent/bin/Release/net9.0/STS2AIAgent.dll`。

游戏的 `mods/` 中必须已存在 `STS2AIAgent.pck` 和 `mod_manifest.json`（兼容旧名 `mod_id.json`）。该入口只更新 DLL，保留现有 PCK/清单；缺少编译 DLL、PCK 或清单时返回 `ok=False`，`missing_files` 列出绝对路径、`missing_static` 列出缺失静态文件。清单两种文件名都缺失时，报告标准名 `mod_manifest.json`。不会自动补齐未知资源、下载或生成占位清单。

`status(*, paths=None)` 仍是旧 DLL 更新状态：`installed` 仅在目标 DLL、PCK、清单都存在时为真；`up_to_date` 还要求与构建 DLL 的 SHA-256 一致。DLL 一样但缺 PCK/清单时，不会假报“已经最新”；这不表示 PCK/清单已经通过完整包校验。

旧更新覆盖 DLL 前备份为 `STS2AIAgent.dll.bak`，先复制到临时文件并校验，再替换目标。不会改游戏本体或存档。

### 显式入口：首次完整安装 / 更新配套资源

部署脚本显式调用 **`full_install(*, paths=None) -> dict`**。推荐逐次传入路径对象，避免依赖全局 configure；没有任意 `package_dir` 参数，也不从市场 ZIP 或网络寻找资源。

```python
paths = modinstall.resolve_paths(host_root=host_root, settings_path=settings_path)
result = modinstall.full_install(paths=paths)
if not result['ok']:
    raise RuntimeError(result['message'])
```

`host_root` / `settings_path` 必须是绝对路径。目标仍从启动器配置的 `paths.game` 选定；配置不存在或没有 game 字段时，只检查宿主下的 `Slay the Spire 2`。已有配置损坏、读取失败或 game 字段非法时拒绝，不回退到另一份游戏，不写配置。调用方需串行部署，避免与其他安装器或构建任务并发写入。

唯一资源来源为 `<host_root>/STS2-Agent-dafeiyu/build/mods/STS2AIAgent/` 下的三件套：

- `STS2AIAgent.dll`：SHA-256 必须与宿主 `STS2AIAgent/bin/Release/net9.0/STS2AIAgent.dll` 一致。
- `mod_id.json`：必须与宿主 `STS2AIAgent/mod_id.json` 内容一致，id 固定为 `STS2AIAgent`，版本必须有效且与宿主 `STS2AIAgent/mod_manifest.json` 一致。
- `STS2AIAgent.pck`：只读校验真实 Godot 4 V2/V3 头、目录偏移/范围、条目 MD5 和唯一的内部 `res://mod_manifest.json`；内部清单必须与宿主源清单内容一致，`pck_name` 固定为 `STS2AIAgent`。加密、稀疏、删除条目、损坏或不支持的格式均拒绝。

这是固定宿主构建输出与源清单的一致性检查，不是第三方包签名认证，也不执行 DLL/Godot 来验证加载。需要三件套、Release DLL 及两份源清单全部存在；任一缺失时返回 `ok=False` 和绝对路径 `missing_files`，不新建目标 mods。

允许干净目标首次安装；已有同名资源时，仅在 `mod_id.json` 的 STS2AIAgent id/version 可确认时更新配套资源。已有未知、损坏或归属不明的 `mod_id.json`，或有 DLL/PCK 却无归属清单时，拒绝覆盖。只管理三件套；`mod_manifest.json`、其他 Mod 的文件/清单和子目录原样保留，不把任意其他清单改写成 STS2AIAgent。

写入前及暂存后检查游戏进程；游戏运行中、tasklist 超时/失败/无法执行时均拒绝。源构建路径、目标 mods 与三件套拒绝 symlink/junction 逃逸，在暂存和提交边界再次核对。所有新资源先放入随机 `.sts2-full-*/stage/` 并校验 SHA-256，所有将被覆盖的旧文件先复制到同事务的 `backup/` 并逐一校验，再逐文件 `os.replace` 原子替换并复核目标哈希。

- 成功返回 `ok=True, action='full_installed'`，含 `version`、完整 SHA-256 字典 `sha256`；覆盖旧资源时 `backup` 是保留的唯一备份目录绝对路径，干净首次安装则为 `None`。
- 三件套都一致时返回 `action='current'`，不新建暂存/备份，不更改目标时间戳；既有备份保留。
- 捕获到暂存/备份/替换失败时恢复旧文件、移除本次新增文件并清理事务。恢复/清理本身失败时返回 `rollback_failed=True`、`recovery_dir` 和具体错误，保留尚可恢复的备份，不假报成功。此前成功安装保留的备份目录不会被复用或覆盖。

原子性单位是**单个文件**，异常处理负责多文件回滚；不是断电/解释器被终止时的持久化事务，也不承诺跨进程锁。异常中断后应先检查遗留的 `.sts2-full-*` 与其备份再重试。本入口不下载、不生成清单、不启动游戏；真实客户端加载及资源运行兼容性留待实际部署验证。

## Mod 配置

Mod 自己的配置仍是 `%APPDATA%/STS2AIAgent/settings.json`，**不是**宿主的 `settings_path` / `launcher_settings.json`。`modconfig` 和 `modinstall` 使用同一个进程检查入口；配置读写保留已有字段、掩码返回 API Key，采用临时文件替换，运行游戏时拒写。空 API Key 表示保留，清空需传 `clearApiKey: true`。

### 执行层（1.0.4）

启动器设置页新增独立的「执行层」组，读写 Mod 的 `jev*` 字段：

- `jevBaseUrl` / `jevModel` / `jevProtocol`（`systemone` 或 `chat`）/ `jevApiKey` / `jevConfidenceThreshold` / `dualLayerSoloEnabled` / `dualLayerCoopEnabled`。
- 两个预设按钮走同一个写入口的 `jevPreset`：`local` 写 `http://127.0.0.1:9931` + `local` + `systemone` 并清空 key（llama-server 无鉴权），`hosted` 写 `https://api.typesafe.ai` + `jev-latest`。清空 key 需要显式 `clearJevApiKey: true`，否则空值仍表示「不修改」。
- 这条路径**只**写 `jev*` / `dualLayer*`。规划与对话模型（`endpoints[0]`、`models[0]`、`conversationModelId`、`playModelId`）完全不动，切换执行层不会改变「谁来规划」。
- 读接口新增 `jev` 与 `jevDefaults` 两个字段；`jev.apiKeySet` 只报有没有，`jev.apiKeyTail` 只给末四位。
- 协议值不是 `systemone`/`chat` 时返回 `ok=False` 且不落盘；置信度写前夹到 `0..1`。

Mod 侧对应改动：`HasJevConfigured()` 只要求 `JevBaseUrl`（本地模型无 key），`JevClient`/`JevChatClient` 在 key 为空时不发 `Authorization` 头。游戏内设置页有「使用本地 Laya」按钮，一次填好地址、模型、协议并清 key。

#### 本地 Laya 的实测边界（2026-12-02，Laya-Q8_0，llama-server `-ngl 99 -c 1024 -fa on -t 1`）

已实测，不是推断：

- **协议通**：`POST /v1/systemone` 接受 Mod 决策器的真实载荷（`state` + `choice`/`score` 两个问题），返回 `choice`/`probabilities`/`confidence` 与 `score`/`legend`，`output_tokens: 0`。`PASS Jev.LiveLocalModel` 就是这条链路的回归（需 `STS2_JEV_LIVE_URL` 才跑）。
- **单次延迟**：约 45–120 ms，比托管服务（约 600 ms）快一个数量级。
- **判断质量不足**：8 个固定战斗/地图/奖励局面里对 4 个。两处系统性错误：
  - 致死算术算不出来。直接问「玩家 10 血、来袭 12 伤害、无格挡，会不会死？」，它答 `noul=0.056`（即「不会死」）；把血量换成 8、伤害换成 15 仍然答「不会死」。它按措辞判断，不按数字。
  - 选项顺序与动词主导。同一局面把三个选项任意排列 6 次，每次都选 `play_card:0->0`（Strike）；把描述改成 `dies`/`survives` 也仍然选 Strike。轮转取平均（AnyJev 的 L0 读数方式）也纠不回来（0.427 vs 0.307）。
  - 它**会**读 `criteria` 文本（把两条描述对调，选择跟着翻转），但幅度远小于动词先验。`instructions` 的措辞完全没有影响（结构化对象、纯字符串、空串三种结果一致）。
- **置信度偏低**：战斗帧 `confidence` 0.06–0.30，地图 0.17–0.21，奖励 0.27–0.53。托管服务默认阈值 0.35 会让战斗帧**全部**退回 LLM，表现为「执行层开了但从不生效」。因此 `local` 预设把 `jevConfidenceThreshold` 一起降到 **0.2**。
- **更正（2026-12-03）：置信度不能当安全门。** 同一局面、同一选项，只改描述措辞就让 `confidence` 在 0.135–0.616 之间变化；其中最高的一次（0.68）选的正是必死的 `end_turn`，而低置信度的读数选了格挡。所以 per-id 概率测的是 prompt 形状，不是这步会不会死。参考 `shoemoney/jev-the-spire2`（`spire-demo/learning/lethal-gate.mjs`）改用**算术致死门**：只有当所选选项**自身算术说明会死**、且另有选项**算术说明能活**时才换；两边都必须“陈述”，`unknown` 永不推断；全死局面只排最不惨的死法，差距小于 2 HP 视为噪声不动。`LethalGate.cs` / `SurvivalOutcome.cs` 实现，回归 `LethalGate.*`。
- **更正：真实帧的算术此前从未生效。** `CombatOutcomes` 只读 `player.hp`（字符串）、敌人 `i`/`alive`，而实机帧是 `current_hp`（数字）、`index`/`is_alive`；并且 `MatchInt` 要求描述带 `[N费]` 前缀，而实机帧没有 `line` 字段，描述只剩中文卡名。三者叠加使每一处算术注释在真机上都是空操作。现在 `ReadCardLine` 用 `resolved_rules_text` + `energy_cost` 合成 `名称 [N费]：规则`，字段名两种拼写都接受。实测同一帧 10 个选项产出 6 条判定，`end_turn` 被判 `Dies hpLoss=18`，格挡为 `hpLoss=15`。
- **更正：Laya 会读取 `state`**。2026-12-03 的安全/致死对照把评分从 0.540 改为 3.920；早先“忽略 state”的结论错误。空 state 会让 danger 固定在 1.599168，造成无局面依据的决策。问题/选项头预算仅 192 token，长 playbook 后面的策略被截断；`LocalJevContext` 现在保留有界真实局面、短问题，动作使用短标签后再映射回合法原始 ID。评分响应状态不代表算术正确：完整 C# 请求在另一组局面上曾把安全 2.448 评得比致死 1.993 更危险，该质量失败不算通过。

#### 真实对局暴露的三个阻塞问题（已修）

第一次在真机跑自动游玩时，选完角色就停了：连续 3 次决策失败，界面只显示
`ArgumentException: The value cannot be an empty string. (Parameter 'oldValue')`。

1. **空 Key 让日志脱敏抛异常。** 放开「Key 可选」之后，`text.Replace(_apiKey, ...)` 在 Key 为空时抛
   `ArgumentException`。它发生在**打印失败原因**的路径上，所以把真正的错误盖住了，看起来像决策器坏了。
   `JevClient.SafeText` / `JevChatClient.SafeText` 现在在 Key 为空时直接返回原文。
   回归：`Jev.BlankKeyFailureClassified`、`Jev.BlankKeyAnswerParses`。

2. **真实战斗帧塞不进上下文。** 这是决策失败的真正原因：
   ```
   input (2638 tokens) is too large to process. increase the physical batch size (current batch size: 512)
   ```
   Laya 走 decision-model 路径时 llama-server 会进入 embedding 模式，日志明确写
   `embeddings enabled: setting n_batch = n_ubatch = 512`——`-b 2048` 被忽略，把 `-ub` 提到 2048 也只能到 2048，
   而真实战斗帧的 compact view 是 2638 token。

   早期用 `omitState` 规避溢出的方案丢失了真实局面，现已由 `compactLocalState` 有界投影替代。
   仅回环 `systemone` 使用该投影；托管 Jev 和 OpenAI 兼容 chat 保持完整 state。完整实机投影仍需实测，不能拿空 state 的低耗时当作提速验收。

   顺带说明：不要把 batch 无限往上加。Q8_0 权重约 420 MB，4 GB 显卡上 2048 已吃掉大半余量，
   而减少请求是免费的。

3. **`omitState` 把 `state` 整个删掉，网关直接 400。** 上面第 2 条修完之后，每步仍然要 ~20 秒。
   `%APPDATA%/STS2AIAgent/decisions.jsonl` 的 491 条记录说明了原因：457 条 `agent_loop`、
   31 条 `jev_attempt=true`（调了 Jev 但被置信度门槛拒掉），只有 **1** 条真正由 Jev 决策。
   回环网关对**缺少** `state` 键的请求返回
   ```
   HTTP 400: {"error":{"code":400,"message":"\"state\" must be provided","type":"invalid_request_error"}}
   ```
   实测三种写法：缺键 → 400，`state=null` → 400，`state={}` → 200。
   也就是说「不读 state」不等于「可以不发 state」——每一次决策都在这里失败、退回 LLM，
   而 Laya 本身答同一个请求只要 68–180 ms。

   此前空对象方案只修复 HTTP 400，没有保证决策质量。现在键仍保留，但内容改为有界真实局面。
   旧的 0.155s 探测既不是完整 C# 请求，也未执行游戏动作，不能用它宣称端到端提速 150 倍。
   回归：`Jev.OmitStateKeepsTheKey`、`LocalJev.RealStateReachesModel`、`LocalJev.StateIsBounded`、
   `LocalJev.ShortWireIdsRoundTrip`。live 质量比较是显式 opt-in，不把未执行项显示成实测。

   部署必须先确认游戏退出，保留时间戳备份再原子替换；不绕过安装器的运行中保护。

#### 2026-12-03 稳定性补充

- 参考 [Alex 的玩家阶段候选门](https://github.com/alexmeckes/jev-the-spire/blob/8bab787b7e2a135d86d674007a4a8fa80b4a9c3c/spire-demo/actions.mjs) 和 [Shoemoney 的空候选等待](https://github.com/shoemoney/jev-the-spire2/blob/f1f393045717044b19272736c7f9d1a255ca1167/spire-demo/server.mjs)，保留本机已有动作就绪检查，并在新鲜 Jev 快照明确不可操作时等待，不付费请求慢模型。
- 退出/弃局不进入 Jev 候选；置信度 1 的单选项不等于安全。回退日志增加原因、尝试动作/置信度、Jev 耗时和真实分阶段时间，不再根据日志间隔猜瓶颈。
- 战斗后果只给“若现在结束回合”的已知意图估算：计入玩家与敌人格挡，缺失意图数值不按 0 处理，未知/条件/多段效果不伪造精确结果。这不是完整模拟器，也不是通关保证。

结论：本地 Laya 可用作**低延迟草稿**，但不足以在致死局面独立决策。默认把它当执行层、置信度 0.2 时，它会在它「有把握」的局面出手，其余仍由规划模型接管。要真正替代托管 Jev，需要更高质量的检查点（如 bf16 满血权重）或按 AnyJev 的做法做旋转读数+标签先验校准；本轮未做。

## 1.0.3 状态与诊断（承接 1.0.2）

协议核对：[公开上游 API](https://github.com/CharTyr/STS2-Agent/blob/main/docs/api.md)、[Router 源码](https://github.com/CharTyr/STS2-Agent/blob/main/STS2AIAgent/Server/Router.cs)，并与本项目 `STS2-Agent-dafeiyu` 本地 fork 的 Router、GameEventService、DecisionLog 对照。HTTP 成功信封为 `{ok:true,request_id,data}`；`/health` 的 `service` 固定为 `sts2-ai-agent`。`/state` 没有可信的采样时间戳，因此本插件的新鲜度仅代表**本机收到快照后的单调时钟时长**，不声称游戏线程仍在推进。

- 保留只读白名单 `/health`、`/state`、`/decisions`、`/events/stream`、`/data/monsters`、禁止重定向、服务身份校验及原有决策 ID 去重/播报策略。没有扩充控制端点，不改变游戏 Agent 的真实行动策略。
- 通用 `game_diagnostics` 由 `GameRuntime` 持有，reader 不覆盖其中的 kind、adapter/reader 状态或 task 字段；适配器同步 `diagnostics(reader)` 仅返回受限的 online/stale/connection_error/pending 状态和 stale 布尔值。`hub.status.sts2_diagnostics` 提供独立 `http`、`sse`、`fresh`、`age_seconds` 和 `freshness_basis=local_receive_time`。HTTP 的 `health/state/decisions/monsters` 分别标记；`updated_at` 是最近成功快照的本机 Unix 时间，`last_error` 只含异常类型，不输出服务端响应体/密钥。
- SSE 提供连接、EOF、错误、取消状态，以及连接时间、最近完整事件时间和最近收到数据/心跳注释的本机时间。SSE 注释心跳约 15 秒，不是游戏数据更新；健康的 SSE 不会使失败的 `/state` 重新变成在线。SSE 错误也不覆盖最近成功的 HTTP 快照。
- 快照读取失败立即清空可见 game 投影与 topics 的旧局面/地图，停止旧状态 filler，移除未开始的普通游戏话题；不取消先说后打 gate、不修改已执行决策。重复快照和同进程断线重连保留原去重记忆，避免重复触发开战/开局；进程变化重置进程内 ID，决策调度键额外带进程与局标识。
- 超过 `max(15秒, 2 × game.snapshot_seconds)` 未收新快照，brief/filler 不再使用该局面。诊断年龄在下一次 HTTP/SSE 活动时刷新，不是独立 UI 计时器。可选日志/怪物资料失败不会将有效 `/state` 误判为离线；可选容器错误降级为空，缺少关键 screen 或非法状态根则失效。
- SSE 开始/重连沿用 `/health` 身份检查，收到 stream_ready/session_started 等事件仍只触发合并快照；上游没有历史事件补发，event_id 跳号不当作丢包证据。无有效新快照时事件只作为刷新提示，不借旧局面解说未知事件。
- `game.py`、`modconfig.py`、`modinstall.py` 按插件来源路径/内容隔离导入，不再通过 `sys.path` 或通用模块名借到另一已安装副本的旧实现。旧启动器显式 configure 仅在对应同一个源码路径时沿用。

本轮没有新增依赖；继续使用宿主已有 `aiohttp`。状态诊断沿用 1.0.2 已有能力；本轮只实现完整安装保护与临时文件测试，不重新声称验证真实 HTTP/SSE、客户端加载或先说后打链路。实际 STS2 客户端、Mod 进程/安装和真实先说后打链路：**未实测**。公开上游和本地 fork 可能后续变化，以上不是兼容所有版本的声明。

当前游戏插件源码 `plugin.json` 版本为 **1.0.4**，新增执行层配置组（见上）；1.0.3 是上一轮的 Mod 安装与诊断能力，1.0.1 / 1.0.2 属历史版本及不可变市场包边界，本轮不改写任何市场 ZIP、不发布新包、不修改用户安装目录；源码变更不表示已安装的旧工具自动拥有新入口。插件版本与 STS2 Agent 资源版本是两个独立版本体系，完整安装的 `version` 来自经过一致性校验的 Agent 清单，不强制为 1.0.4。

## 隔离测试

市场仓库既有测试可在其根目录运行 `python -B -m unittest discover -s tests -p test_market_plugins.py`。本轮宿主安装回归在工作树 `dafeiyu-vtuber/` 运行（Git Bash）：

```bash
PYTHONPATH=tests 'F:/Code/Qoder-CN-Project/dafeiyu-live/dafeiyu-vtuber/.venv/Scripts/python.exe' -B -m unittest test_launcher_mod_install -v
```

所有游戏/构建/配置/PCK 夹具均在临时目录，tasklist 由隔离替身提供；不连接 Mod、不运行真实 probe、不启动游戏、不读取或修改真实游戏目录或用户配置。Windows 无符号链接权限时相应用例明确跳过，目录 junction 用例仍执行。此命令只覆盖指定安装测试文件，全量测试由主线另行执行。
