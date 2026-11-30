# 直播休息提醒

可独立安装的 Python API 1 插件，仅声明 `speak` 权限，无额外依赖。

## 行为

- 从 `on_stream_start` 起使用 `time.monotonic()` 计时，每 45 分钟由下一次宿主 `on_tick` 提交一句喝水、远眺或活动提醒，不做医疗建议。
- 时区、系统时间和 `on_tick(now)` 的墙钟变化不影响持续时长。重复 start 不重置；下播结束会话，下一场从零计时。
- 只考虑当前 45 分钟时段；边界后 180 秒内可提交，截止边界即过期。跳过的时段不追赶，不连续补播多条。
- 成功入队后保留 30 分钟通知冷却，不因队列拒绝或异常消耗通知额度。
- 没有弹幕事件处理，无需消息 ID 缓存；会话/时段去重与每次尝试独立 key 防止重复提醒和拒绝后的 key 冲突。

## 调度、失败与过期

复用宿主 `setup(ctx)` 返回钩子及 `ctx.offer`，不创建任务、线程或新调度器。priority=70，低优先级，不主动打断当前播放。

`offer=False` 或抛异常时不提交成功时段及冷却；下一次尝试至少等待 30 秒，并使用新 key，避免宿主拒绝后仍保留 key 的去重行为阻止重试。异常交由宿主隔离并记录。TTL 是 `min(60 秒, 原始时段宽限窗口剩余时间)`，重试不刷新截止时间。常驻状态为固定几个标量，不积攒提醒列表。

`offer=True` 仅表示入队；之后被驱逐、未播放或过期均不重新入队。下播停止新提交；已经在宿主队列中的话题依赖 TTL 到期，speak-only API 不支持撤回。多个插件总播放频率仍由宿主 scheduler 限制。

仅在收到本次 start 钩子后计时；重启不恢复计时，无 start 的直播恢复保持安静，不把宿主程序运行时间算作直播时长。安装、导入和 setup 无外部操作；不执行外部命令、不请求网络、不读写文件/配置、不访问 status/memory 或原始 scheduler。

## 测试与安装

从市场根目录执行：

```bash
python -I -B -m unittest discover -s tests -p test_stream_utilities.py -v
python -I -B -m unittest discover -s tests -v
python -I -B tools/build_catalog.py --check
```

固定时钟覆盖 45 分钟边界、迟到 tick、拒绝/异常、新 key、原始 TTL、重复 start 和下播。设置 `DAFEIYU_HOST_ROOT` 为宿主仓库绝对路径可额外运行三个真实宿主队列/运行时测试；未设置仅跳过这三项。

按市场现有 `--build --output-dir <临时目录>` 流程生成本地 catalog/ZIP，手动安装、启用后重启主播程序。不自动安装或启用，无 GUI 配置；修改源码常量须按市场规则提升版本。

## 来源与许可证

本实现独立编写，未复制第三方实现或 GPL 代码、未引入第三方库，新插件采用 [MIT](LICENSE)。仅参考以下项目设计，并保留原许可证及版权归属链接：

- [TwitchIO 冷却窗口/令牌设计](https://github.com/TwitchIO/TwitchIO/blob/7f38e6ef18f4f93b6de53dba17dceff82d791f21/twitchio/ext/commands/cooldowns.py)，[MIT](https://github.com/TwitchIO/TwitchIO/blob/7f38e6ef18f4f93b6de53dba17dceff82d791f21/LICENSE)，Copyright (c) 2017 - Present TwitchIO, PythonistaGuild。
- [cachetools 单调时钟 / 有界 TTL / 过期清理](https://github.com/tkem/cachetools/blob/f281fbf9b3d403586327ef559dba546b114bda2d/src/cachetools/__init__.py)，[MIT](https://github.com/tkem/cachetools/blob/f281fbf9b3d403586327ef559dba546b114bda2d/LICENSE)，Copyright (c) 2014-2026 Thomas Kemmer。

不宣称已播放或跨重启 exactly-once；真实直播及语音播放验收未执行。
