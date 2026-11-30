"""游戏插件接口：核心只认适配器，不认具体游戏。

游戏插件清单（plugin.json）的 `game` 段示例：
    {"kind": "sts2", "name": "杀戮尖塔 2", "defaultBaseUrl": "http://127.0.0.1:8080",
     "capabilities": ["mod"]}
插件入口暴露 `create_game(ctx)`，返回 GameAdapter 子类；核心负责：
  - 读取 games.json 里选中的 kind
  - 用适配器创建 topics（供 worker 拿 brief/filler）
  - 用适配器创建 reader（snapshots/stream 两个常驻任务）
  - 把 navigate/Mod 能力按需暴露给 Web 接口
"""
from __future__ import annotations

from pathlib import Path

from .config import ROOT


class SilentTopics:
    """没有游戏插件或游戏插件不提供话题时的空实现。"""

    hook = None
    guidance = None

    def update(self, state):
        return None

    def event(self, kind, envelope):
        return None

    def brief(self):
        return None

    def filler(self):
        return None

    async def narrate(self, payload):
        return False


class GameContext:
    def __init__(self, *, plugin, config, session, base_url, hub, scheduler, safety, guidance, life,
                 host_root=None, settings_path=None):
        self.plugin = plugin
        self.config = config
        self.session = session
        self.base_url = base_url
        self.hub = hub
        self.scheduler = scheduler
        self.safety = safety
        self.guidance = guidance
        self.life = life
        # Launcher assets live one level above dafeiyu-vtuber, independent of
        # where this installed plugin was copied or the process working directory.
        self.host_root = Path(host_root) if host_root is not None else ROOT.parent
        self.settings_path = (Path(settings_path) if settings_path is not None
                              else self.host_root / 'launcher_settings.json')


class GameAdapter:
    """游戏插件返回的运行时适配器。子类至少实现 create_reader。"""

    kind = ''
    name = ''
    default_base_url = ''
    capabilities = ()

    def __init__(self, ctx: GameContext):
        self.ctx = ctx

    @property
    def config(self):
        return self.ctx.config

    @property
    def session(self):
        return self.ctx.session

    @property
    def hub(self):
        return self.ctx.hub

    @property
    def scheduler(self):
        return self.ctx.scheduler

    @property
    def safety(self):
        return self.ctx.safety

    def create_topics(self):
        return SilentTopics()

    def create_reader(self, topics):
        return None

    def demo_state(self, cycle, chat=True):
        """离线演示用；返回 {'state': ..., 'projection': ...} 或 None。"""
        return None

    def on_event(self, kind, data):
        return None

    # 可选能力：游戏插件自行实现后，核心的 Mod 接口才会开放。
    def mod_status(self):
        raise NotImplementedError

    def install_mod(self):
        raise NotImplementedError

    def mod_config_read(self):
        raise NotImplementedError

    def mod_config_write(self, payload):
        raise NotImplementedError
