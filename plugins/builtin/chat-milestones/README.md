# 弹幕互动里程碑

可独立安装的 Python API 1 插件，仅声明 `speak` 权限，无额外依赖。

## 统计语义与去重

- 从 `on_stream_start` 开始统计 `kind=danmaku`、有非空文本及有效消息 `id` 的事件。阈值为 25 / 100 / 250 / 500 / 1000 条；达到 1000 后不继续累计。
- 统计的是限时去重后的弹幕条数，不是人数、点赞、关注、礼物或消费；不在提示词中加入观众昵称、ID 或弹幕原文。没有 ID 的事件直接忽略，不猜测身份或合成不可靠 ID。
- 接受字符串或整数 ID（包括 0，不含 bool），转换为去首尾空格字符串，最多 256 字符；非法结构不计数。
- ID 使用 `time.monotonic()` 的 600 秒固定 TTL，重复投递不刷新期限；到期边界可重新计数。缓存最多 4096 个 ID，满载时丢弃新事件而不驱逐仍有效 ID，宁可少计也保留重复保护。回收在事件和 tick 时执行。
- 缓存仅存消息 ID 与到期时间，不存观众或文本；重复 start 不清除缓存/计数，下播清除，新场重置。跨进程或超过 TTL 的重投递不保证去重；这是轻量互动指标，不是审计统计。

## 通知、失败与过期

弹幕钩子只计数，提交话题仅发生在宿主 `on_tick`，不随每条弹幕 offer。跨过多个阈值时只保留最新一条候选，原阈值不补播；最多一个待提交候选，无额外发送队列或定时任务。

通知成功入队冷却 300 秒，跨场保留；候选有效期从达到该阈值时算起 120 秒，截止边界即过期，过期后未来阈值仍可触发。冷却期间未过期的最新候选可以等待，过期则放弃，不突发追赶。priority=75；话题 TTL 为 `min(60 秒, 原始候选窗口剩余时间)`。

收到消息后提交的“已计数/ID 已见”与通知的“已入队”是两个状态。offer 返回 False 或抛异常不会回滚已经真实接收的消息，也不会再次计数同一 ID；但保留有效通知候选、不消耗成功冷却。至少 30 秒后使用新 key 重试，因为宿主可能在拒绝前已记录旧 key。异常上交宿主隔离记录，不静默吞掉。

`offer=True` 仅表示入队，不等于已播放；之后驱逐/过期不自动重入队。下播清除未提交候选；已入宿主队列的话题由 TTL 控制，当前 speak-only API 没有撤回入口。多个插件总播放节奏复用宿主 scheduler。

`setup(ctx)` 为每次加载建立独立状态，不访问原始 scheduler/status/memory。安装、导入、setup 不联网、不执行外部命令、不读写配置或文件；需要用户手动启用及真实 start 钩子才工作，重启恢复且没有 start 时保持安静。

## 测试与安装

从市场根目录执行：

```bash
python -I -B -m unittest discover -s tests -p test_stream_utilities.py -v
python -I -B -m unittest discover -s tests -v
python -I -B tools/build_catalog.py --check
```

固定时钟验证 ID 重投递、TTL 边界、不刷新重复 ID、无 ID/非法事件、缓存满载、成功冷却、突发合并、拒绝/异常与下播。设置 `DAFEIYU_HOST_ROOT` 为宿主仓库绝对路径可额外运行三个真实宿主队列/运行时测试；未设置仅跳过这三项。

通过现有 builder `--build --output-dir <临时目录>` 生成本地 catalog/ZIP，再按宿主已有市场流程手动安装、启用并重启。无额外依赖或 GUI 配置；修改源码常量须提升市场发布版本。未自动安装或启用，真实直播及语音播放验收未执行。

## 来源与许可证

独立实现，仅参考设计，未复制第三方代码、未引入第三方库或 GPL 实现。新插件采用 [MIT](LICENSE)，参考项目原许可证及版权归属保留如下：

- [TwitchIO 冷却窗口/令牌设计](https://github.com/TwitchIO/TwitchIO/blob/7f38e6ef18f4f93b6de53dba17dceff82d791f21/twitchio/ext/commands/cooldowns.py)，[MIT](https://github.com/TwitchIO/TwitchIO/blob/7f38e6ef18f4f93b6de53dba17dceff82d791f21/LICENSE)，Copyright (c) 2017 - Present TwitchIO, PythonistaGuild。
- [cachetools TTLCache 有界过期缓存设计](https://github.com/tkem/cachetools/blob/f281fbf9b3d403586327ef559dba546b114bda2d/src/cachetools/__init__.py)，[MIT](https://github.com/tkem/cachetools/blob/f281fbf9b3d403586327ef559dba546b114bda2d/LICENSE)，Copyright (c) 2014-2026 Thomas Kemmer。参考其 maxsize/TTL/单调时钟思想；本插件采用满载拒收而非 LRU 驱逐，以优先保留去重保护。
