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

import asyncio
import inspect
import logging
import math
from pathlib import Path

from .config import ROOT

log = logging.getLogger('host.game_api')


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

    def diagnostics(self, reader=None):
        """Optional synchronous, read-only health metadata; host filters all fields.

        Return a dict or None. Never probe a network/process or load dependencies
        here. Empty results fall back to a reader.diagnostics dict when present.
        Reader task existence is not proof of an established game connection.
        """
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


# Closed enums, not arbitrary plugin strings: URLs, exception bodies and objects
# must never be copied to the launcher under an apparently harmless field name.
_HEALTH_STATES = frozenset({
    'pending', 'online', 'offline', 'paused', 'stale', 'disconnected', 'unavailable',
    'config_error', 'timeout', 'protocol_error', 'unsupported', 'disabled', 'demo',
    'missing_dependency', 'connection_error', 'invalid_response', 'ok', 'error',
})
_HEALTH_REASONS = _HEALTH_STATES | {'frozen', 'wrong_game', 'unknown_game', 'game_disconnected'}


def _health_fields(raw):
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, allowed in (('status', _HEALTH_STATES), ('reason', _HEALTH_REASONS),
                         ('query_status', _HEALTH_STATES)):
        value = raw.get(key)
        if type(value) is str and value in allowed:
            result[key] = value
    for key in ('online', 'demo', 'stale', 'query_enabled'):
        if type(raw.get(key)) is bool:
            result[key] = raw[key]
    for key in ('latency_ms', 'players_online', 'players_max'):
        value = raw.get(key)
        if (type(value) in (int, float) and 0 <= value <= 1_000_000_000
                and math.isfinite(value) and (key == 'latency_ms' or type(value) is int)):
            result[key] = value
    return result


class GameRuntime:
    """Selected-game lifecycle only; no installation, polling or game decisions.

    The installed manifest and the manager's loaded game registry must both agree
    before a factory is called. Global, per-game and plugin enablement all gate
    demo/topics/readers. Offline mode always wins over --live-game.
    """

    def __init__(self, ctx, active_game, installed, kinds, *, dry_run=False,
                 live_game=False, offline=False):
        self.ctx, self.hub = ctx, ctx.hub
        self.kind = str(active_game.get('kind') or '')[:64]
        self.name = str(active_game.get('name') or '')[:80]
        rows = [row for row in installed if isinstance(row, dict)
                and isinstance(row.get('manifest'), dict)
                and row['manifest'].get('type') == 'game'
                and isinstance(row['manifest'].get('game'), dict)
                and row['manifest']['game'].get('kind', row['manifest'].get('id')) == self.kind]
        self.installed = bool(rows)
        self.enabled = (ctx.config.get('enabled', True) is True
                        and active_game.get('enabled', True) is True
                        and any(row.get('enabled') is True for row in rows))
        configured = (ctx.config.get('enabled', True) is True
                      and active_game.get('enabled', True) is True)
        self.adapter_status = ('disabled' if not configured or (rows and not self.enabled)
                               else 'not-installed' if not rows else 'ready')
        self.error = ''
        if self.adapter_status == 'ready' and self.kind not in kinds:
            self.adapter_status, self.error = 'create-failed', 'adapter-load-failed'
        self.dry_run = bool(dry_run or offline)
        self.live_game = bool(live_game and not offline)
        self.adapter, self.reader = None, None
        self.topics = SilentTopics()
        self._started = False
        self._tasks = {}
        self._reader_failed = False
        self._demo = False

    def mark_demo(self):
        self._demo = True

    def _failed(self, code):
        self.error = code
        log.warning('Game %s: %s', self.kind, code)

    def prepare(self):
        if self.adapter_status != 'ready' or self.adapter is not None:
            return
        try:
            self.adapter = self.ctx.plugin.create_game(self.kind, self.ctx)
            if self.adapter is None:
                raise ValueError('No adapter')
        except Exception as exc:
            self.adapter = None
            self.adapter_status = 'create-failed'
            self._failed('missing-dependency' if isinstance(exc, ImportError) else 'adapter-create-failed')
            return
        try:
            topics = self.adapter.create_topics()
            if not all(callable(getattr(topics, name, None))
                       for name in ('update', 'event', 'brief', 'filler', 'narrate')):
                raise ValueError('Invalid topics contract')
            self.topics = topics
        except Exception:
            self.adapter_status = 'create-failed'
            self.adapter = None
            self._failed('topics-create-failed')

    def diagnostics(self):
        status = self.hub.status
        projection = status.get('game')
        result = _health_fields(projection)
        raw = None
        try:
            diagnostic = getattr(self.adapter, 'diagnostics', None)
            if callable(diagnostic):
                raw = diagnostic(self.reader)
                if inspect.iscoroutine(raw):
                    raw.close()  # This optional hook is synchronous; do not leak an unawaited coroutine.
                    raw = None
        except Exception:
            pass  # Optional metadata cannot take down the actual reader.
        if not isinstance(raw, dict) or not raw:
            try:
                raw = getattr(self.reader, 'diagnostics', None)
            except Exception:
                raw = None
        result.update(_health_fields(raw))
        # Runtime-owned fields are not overridable by plugin diagnostics.
        result.update(kind=self.kind, name=self.name, installed=self.installed, enabled=self.enabled,
                      online=status.get('game_online') is True, demo=self._demo, adapter_status=self.adapter_status,
                      reader_status=('failed' if self._reader_failed else
                                     'running' if self._tasks else 'not-started'),
                      reader_tasks=sorted(self._tasks), error=self.error)
        return result

    async def publish(self):
        await self.hub.status_update(game_diagnostics=self.diagnostics())

    async def _run_reader(self, name, method):
        try:
            result = method()
            if inspect.isawaitable(result):
                await result
            elif result is not None:
                raise TypeError('Expected reader coroutine')
        except Exception:
            self._reader_failed = True
            self._failed('reader-task-failed')
        finally:
            self._tasks.pop(name, None)
            # Completion of a no-op stream must not be reported as SSE connectivity.
            await self.hub.status_update(**{('game_online' if name == 'snapshots' else 'game_stream'): False})
            await self.publish()

    async def _monitor(self):
        # Health metadata only; adapters retain sole ownership of network polling.
        while self._tasks:
            await asyncio.sleep(5)
            await self.publish()

    async def start(self, group):
        if self._started:
            return []
        self._started = True
        if self.adapter is None or (self.dry_run and not self.live_game):
            await self.publish()
            return []
        try:
            self.reader = self.adapter.create_reader(self.topics)
            methods = [(name, getattr(self.reader, name, None)) for name in ('snapshots', 'stream')]
            methods = [(name, method) for name, method in methods if callable(method)]
        except Exception as exc:
            self._reader_failed = True
            self._failed('missing-dependency' if isinstance(exc, ImportError) else 'reader-create-failed')
            await self.publish()
            return []
        for name, method in methods:
            self._tasks[name] = group.create_task(self._run_reader(name, method))
        tasks = list(self._tasks.values())
        if tasks:
            tasks.append(group.create_task(self._monitor()))
        await self.publish()
        return tasks
