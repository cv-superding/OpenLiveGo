# Minecraft Java 服务端状态

只读 Minecraft Java **1.7+ 服务端状态**，不是玩家客户端适配或游戏代理。

## 可读取与边界

- TCP Server List Ping（SLP）：可达性、延迟、MOTD、版本、在线人数/容量。
- UDP basic Query：默认关闭；仅明确配置启用且服务端已经设置 `enable-query=true` 时使用，只返回人数。不会请求 full stat 玩家名单。
- 不读取/推断玩家坐标、背包、生命值、世界事件或当前游戏行为，不登录、不开放 RCON、不发送游戏控制。
- 人数、版本和 MOTD 是服务端自报信息；玩家 sample、favicon、点击/悬浮事件及 Query 世界名/IP 等不进入输出。MOTD 仅作为已清洗、HTML 转义的不可信公告；不执行、不自动播报其中的指令。
- 状态成功但 Pong 缺失时仍保留服务端可达状态，延迟为未知；Query 失败不覆盖已成功的 SLP 结果。超时/网络失败不等于已经证明服务端关机，旧人数等字段会清空。

## 依赖选择与来源

已核对成熟上游 [py-mine/mcstatus](https://github.com/py-mine/mcstatus)、[官方 JavaServer API](https://mcstatus.readthedocs.io/en/stable/api/basic/) 及其 [Apache License 2.0 原文](https://github.com/py-mine/mcstatus/blob/main/LICENSE)。`JavaServer.status()` 提供状态与延迟；`query()` 需要服务端开启 Query。

本轮主项目 requirements 和测试解释器均未提供 mcstatus，因此按约定使用 **Python 标准库独立实现 SLP/basic Query**，没有新增依赖、没有隐式 pip 安装、没有复制或打包 mcstatus 源码。Apache-2.0 是上游 mcstatus 库的许可证；本插件自身代码和文档采用 MIT 许可证（见包内 LICENSE）。若将来改为分发上游代码，应另附其许可证并保留相关版权/NOTICE。

协议资料：[SLP](https://minecraft.wiki/w/Java_Edition_protocol/Server_List_Ping)、[Query](https://minecraft.wiki/w/Query)。mcstatus 文档核对版本为 15.0.1；本插件不依赖该版本。

## 接入

插件入口 `create_game(ctx)` 返回真实 `host.game_api.GameAdapter` 子类，kind 为 `minecraft`，capabilities 为空。安装/启用后，在现有游戏配置中选择该 kind 和服务端地址；本轮不修改共享 catalog、启动器或 UI，内置清单的展示入口由集成方处理。reader 仅在 `snapshots()` 轮询，`stream()` 不建立第二条轮询或伪造 SSE。

默认地址为 `http://127.0.0.1:25565`。现有市场契约要求 HTTP(S) 地址，所以这里的 `http://` **仅是主机/端口标签，实际发送 Minecraft TCP/UDP，而不是 HTTP**。也支持 `localhost:25565` 和 `minecraft://[::1]:25565`（使用支持原样保存这些格式的配置入口）。拒绝凭证、路径、查询串、HTTPS 和 RCON 地址；不支持 DNS SRV 自动发现，使用真实主机和端口。

可在现有 YAML 的 `game` 下追加这些插件自有参数，不需要修改共享默认配置：

```yaml
game:
  enabled: true
  minecraft_timeout_seconds: 3       # 每次完整 SLP/Query 的总超时，0.05..10 秒
  minecraft_poll_seconds: 10         # 每次读取结束后的间隔，2..3600 秒
  minecraft_topic_gap_seconds: 30    # 0..3600 秒；延迟抖动不生成重复话题
  minecraft_query_enabled: false    # 仅 YAML 布尔 true 开启；字符串 "true" 不开启
  # minecraft_query_port: 25565     # 开启时默认沿用 SLP 端口；可以显式指定
```

Query 还必须在**服务端**手动设置 `enable-query=true` 和匹配的 `query.port`，并开放对应 UDP。插件不读取或修改服务端配置，不能自动判断防火墙/超时是否由 Query 未启用造成；只有操作者确认服务端已启用后才将插件开关设为 true。开启时 SLP 和 Query 顺序执行，单轮最坏约两倍 timeout，再等待 poll 间隔。

## 离线演示与显式探测

在本插件目录中运行，`--demo` 无需主程序、无需依赖和网络：

```console
python -I -B minecraft_status.py --demo
```

使用随包 `fixtures/status.json`，输出同时含 `state.demo=true` 与 `projection.demo=true`；这些不是实测数据。`GameAdapter.demo_state()` 使用相同 fixture，并在话题中标明“离线演示”。

仅在显式要求读取服务端时使用：

```console
python -I -B minecraft_status.py --address localhost:25565
```

## 验证与未实测项

双端 `tests/test_minecraft.py` 覆盖真实回环 TCP/UDP fixture、分片响应、坏 VarInt/JSON/包长、超时/取消、Pong 校验、恶意 MOTD、Query 默认关闭/会话匹配/坏 challenge、差异话题去重和 GameAdapter 实契约。市场测试还在新临时目录构建两次 ZIP，核对确定性/哈希，并解包执行离线 demo；不覆盖已发布包。

真实外部 Minecraft 服务端、实际游戏客户端及服务端 Query 配置：**未实测**。不支持 Bedrock、1.7 以前的 legacy ping、TLS、代理或 SRV 自动发现。网络响应限制为 SLP 64 KiB、Query 16 KiB，文本有深度/节点/长度上限；过大或不支持的 MOTD 组件会被忽略。MOTD 清洗是保守的格式与指令过滤，不代表能够信任服务器内容。
