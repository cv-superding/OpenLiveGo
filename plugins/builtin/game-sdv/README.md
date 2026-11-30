# 星露谷物语游戏插件

需要自行安装 NagiBridge-Remix Mod。默认桥接地址是 `http://localhost:7842`；部分构建的 HttpListener 只注册 `localhost`，使用 `127.0.0.1` 可能被拒绝。插件仅接受本机 HTTP 地址，不接受账号密码、路径、查询或远程地址。

## 只读与生命周期

- 核心启动 `snapshots()` 常驻任务，立即读取并持续轮询 `/state`；不再返回一份被核心丢弃的快照。没有 SSE，也不提供第二个 `stream()` 轮询任务；`game_stream` 始终为 false。
- 轮询任务复用自行管理的直连会话（`trust_env=False`），取消时关闭，不关闭宿主传入的会话。只允许 GET `/state` 和单独诊断使用的 `/status`，禁止重定向；不访问写接口，也不传 `consume_events=true`。
- 断线、超时、非 200、错误 JSON、超过 1 MiB 的响应或错误顶层结构触发重试；断线时清空 UI 的实时地点等字段。未进入存档和缺字段不会猜测状态。
- 独立 `SdvTopics` 提供星露谷简报、冷却去重的观察话题及 filler；不复用杀戮尖塔事件，不操作角色。自定义地点、菜单、事件等文本先完整安全检查，再去标记/控制字符、压行和截短。
- 简报及投影中的数据年龄是**自本机收到最新成功响应起的单调时钟秒数**，不是上游生成时间。断线或过期后不将旧字段作为当前状态提供，不生成 filler。

插件读取 `config['game']` 中可选项（不写用户配置）：`sdv_poll_seconds` 默认 4 秒、`reconnect_seconds` 默认 4 秒、`sdv_gap_seconds` 默认 90 秒、`sdv_stale_seconds` 默认 30 秒、`topic_ttl_seconds` 默认 15 秒（不超过过期阈值）。非法、非有限或非正值使用默认值。

## 时间与天气依据

- [桥接源码 `HandleState`](https://github.com/pendel001/NagiBridge-Remix/blob/master/ModEntry.cs) 直接赋值 `time.timeOfDay = Game1.timeOfDay`；同一对象提供 `dayOfMonth`、`season` 和 `isRaining/isSnowing/isLightning/isGreenRain`。
- [SMAPI `TimeChangedEventArgs`](https://github.com/Pathoschild/SMAPI/blob/develop/src/SMAPI/Events/TimeChangedEventArgs.cs) 明确说明 24 小时表示法，如 `1600` 为 16:00、睡前次日 2 点为 `2600`。因此 `650` 显示 6:50，`1450` 显示 14:50，`2400/2600` 保留显示 24:00/26:00；不是把数字当分钟，也不按 24 小时取模。非整数、非法分钟和超过 2600 的值不显示。
- 天气只据上述**严格布尔 true** 标志显示绿雨、雷雨、雪、雨；标志缺失或仅有数字 `weather` 时留空，不猜晴天、节日或数字枚举。不同版本的完整 schema 未覆盖，旧版缺少标志会自然降级。
- 测试夹具只使用上述已核验字段和插件原有 `player.money/stamina`、`location.name`、`activeMenu`、`recent_events[].content` 路径；不是整份真实游戏抓包。未知字段一律不投影，尚未实测的版本兼容性不作保证。

## 离线演示

`demo_state(cycle, chat=True)` 是纯内存夹具构造，不创建 reader/HTTP 会话，也不访问网络。状态标记 `_sdv_demo`，投影标记 `demo=true`、`screen=DEMO`，话题明确写“离线演示”；不是实际存档或真实在线状态。`chat=False` 使用固定场景。宿主的离线 dry-run 不启动真实 reader；显式 live-game 模式属于真实读取，不是离线演示。

## 上游许可边界

[NagiBridge-Remix LICENSE](https://github.com/pendel001/NagiBridge-Remix/blob/master/LICENSE) 为 **PolyForm Noncommercial License 1.0.0**，其中允许目的写明 “Any noncommercial purpose is a permitted purpose”。**不可默认商业使用**，尤其不能把本插件的可安装状态理解为商业直播、收费或再分发桥接模组的许可。商业场景需另行取得与实际用途相符的上游许可。

本插件仅通过本地 HTTP 读取状态，不复制、下载、安装或打包 NagiBridge-Remix；适配器与外部桥接模组的许可边界彼此独立。
