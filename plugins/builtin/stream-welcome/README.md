# 开播轻问候

可独立安装的 Python API 1 插件，仅声明 `speak` 权限，无额外依赖。

## 行为

- 收到 `on_stream_start` 后，使用 `time.monotonic()` 计时；30 秒后在下一次宿主 `on_tick` 提交一句欢迎话题。
- 每场至多成功入队一次；重复 start（包括不同 source）不重置会话。跨场保留 5 分钟成功入队冷却，避免反复开关直播刷屏。
- 欢迎窗口为开播后 180 秒，截止边界即过期；延迟 tick 或冷却超过窗口就放弃，不补播。
- 不含弹幕事件处理，因此没有消息 ID 缓存需求；会话去重和每次尝试唯一的 scheduler key 分别处理重复开播和队列重试。
- 宿主已有自己的开场白；这是可选的延后补充问候，而非替换开场白。若内容重复，可单独停用本插件。

## 调度、失败与过期

复用宿主 `setup(ctx)` 返回钩子及 `ctx.offer`，不创建任务、线程、循环计时器或新调度器。priority=65，低于现有开场/游戏紧急话题优先级。

`offer=False` 或抛异常时不提交“本场已入队”和成功冷却，候选保留至原始截止时间；每次尝试相隔至少 30 秒，异常交给宿主隔离及记录。每次尝试使用新 key，因为宿主可能先记录 key 再返回队列拒绝。TTL 是 `min(45 秒, 原始窗口剩余时间)`，重试不延长有效期。

`offer=True` 仅表示已入队，不代表已播放。之后被驱逐或过期不会重新提交，以免重复讲话。下播立即停止新提交并清除本地会话；已入宿主队列的话题只能依赖 TTL，当前 speak-only 契约不支持主动撤回。重启不保留状态；恢复中的直播没有 start 钩子时保持安静，不猜测开播时刻。多个插件的总播放节奏仍由宿主 scheduler 控制。

安装、导入、setup 不提交话题，不运行外部命令、不访问网络、不读写配置/文件，也不访问 status/memory/scheduler 原始对象。只有用户启用并收到开播事件后才工作。

## 测试与安装

从市场根目录执行（测试使用固定时钟，不连接直播间、不调用模型）：

```bash
python -I -B -m unittest discover -s tests -p test_stream_utilities.py -v
python -I -B -m unittest discover -s tests -v
python -I -B tools/build_catalog.py --check
```

可设置 `DAFEIYU_HOST_ROOT` 为宿主仓库绝对路径，额外运行真实 PluginContext/PluginManager/Scheduler 队列契约测试。未设置时只跳过三个宿主集成测试。

通过市场已有 `--build --output-dir <临时目录>` 生成本地 catalog 和 ZIP 后，按宿主现有市场安装流程安装并手动启用、重启；本插件不自动安装或启用。无 GUI 配置；修改源码常量需要按市场不可变发布规则提升版本。

## 来源与许可证

实现独立编写，未复制第三方实现、未引入第三方库或 GPL 代码。新插件采用 [MIT](LICENSE)。以下仅为设计参考，原项目许可证和版权仍归原作者：

- [TwitchIO 冷却窗口/令牌设计](https://github.com/TwitchIO/TwitchIO/blob/7f38e6ef18f4f93b6de53dba17dceff82d791f21/twitchio/ext/commands/cooldowns.py)，[MIT 原文](https://github.com/TwitchIO/TwitchIO/blob/7f38e6ef18f4f93b6de53dba17dceff82d791f21/LICENSE)，Copyright (c) 2017 - Present TwitchIO, PythonistaGuild。
- [cachetools 有界 TTLCache / 单调时钟 / 过期清理](https://github.com/tkem/cachetools/blob/f281fbf9b3d403586327ef559dba546b114bda2d/src/cachetools/__init__.py)，[MIT 原文](https://github.com/tkem/cachetools/blob/f281fbf9b3d403586327ef559dba546b114bda2d/LICENSE)，Copyright (c) 2014-2026 Thomas Kemmer。

不宣称跨进程 exactly-once 或已播放回执；真实直播及语音播放验收未执行。
