"""插件运行时：加载已启用的插件，向直播流程提供安全钩子。

钩子签名（ctx 始终是最后一个参数）：
  on_tick(now, ctx)
  on_danmaku(item, ctx)
  on_stream_start(source, ctx)
  on_stream_end(source, ctx)
  on_game_event(kind, data, ctx)
  on_speech(text, ctx)

游戏插件（type=game）不挂这些钩子，而是暴露 create_game(ctx)；
核心按 games.json 的 kind 调用它。

钩子可以同步或 async；异常只会跳过这个插件，不影响直播主流程。async 钩子有超时上限。
插件仍以本机权限运行（不做 OS 沙箱）；声明了 permissions 的插件按能力门控，
只能用到授权过的上下文字段，市场界面会展示权限并提示来源和风险。
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import importlib.util
import inspect
import logging
from pathlib import Path

from . import plugin_market

log = logging.getLogger('host.plugins')

HOOK_NAMES = ('on_tick', 'on_danmaku', 'on_stream_start', 'on_stream_end', 'on_game_event', 'on_speech')
PERSONA_LIMIT = 8000
HOOK_TIMEOUT = 3.0


class PluginContext:
    """插件能摸到的东西。声明了 permissions 的插件进能力门控（沙箱-lite）：
    只暴露门控方法，原始 scheduler/hub 不给，memory/status 按权限放行。
    未声明 permissions 的老插件按本机可信代码对待，保持原样直接暴露。"""

    def __init__(self, manager, manifest):
        self.manager = manager
        self.manifest = manifest
        declared = manifest.get('permissions')
        self.restricted = isinstance(declared, list)
        self.permissions = {str(x) for x in declared} if self.restricted else set()
        self._scheduler = manager.scheduler
        self._hub = manager.hub
        self._memory = manager.memory

    def _allowed(self, permission):
        return not self.restricted or permission in self.permissions

    @property
    def scheduler(self):
        return None if self.restricted else self._scheduler

    @property
    def hub(self):
        return None if self.restricted else self._hub

    @property
    def memory(self):
        return self._memory if self._allowed('memory') else None

    def offer(self, text, kind='plugin', priority=55, key=None, ttl=None, gate=None, screen=None,
              reply_uid='', reply_names=(), reply_text=''):
        if not self._allowed('speak'):
            log.warning('Plugin %s offer denied (missing speak permission)', self.manifest.get('id', '?'))
            return False
        if self._scheduler is None or not str(text or '').strip():
            return False
        return self._scheduler.offer(
            str(text), kind, priority, key, ttl, gate, screen,
            reply_uid, tuple(reply_names or ()), reply_text,
        )

    def log(self, text):
        log.info('[plugin:%s] %s', self.manifest.get('id', '?'), str(text)[:300])

    @property
    def status(self):
        if not self._allowed('status'):
            return {}
        return getattr(self._hub, 'status', {}) if self._hub is not None else {}


class PluginManager:
    def __init__(self, scheduler=None, hub=None, memory=None, timeout=HOOK_TIMEOUT):
        self.scheduler, self.hub, self.memory = scheduler, hub, memory
        self.timeout = timeout
        self.plugins = []
        self.personas = []
        self.games = []
        self.tasks = set()

    # ---------- 加载 ----------

    def load(self):
        self.plugins, self.personas, self.games = [], [], []
        for item in plugin_market.enabled_plugins():
            manifest = item['manifest']
            folder = Path(item['path'])
            try:
                if manifest['type'] == 'python':
                    self._load_python(folder, manifest)
                elif manifest['type'] == 'persona':
                    path = (folder / manifest['file']).resolve()
                    if path.is_file():
                        text = path.read_text(encoding='utf-8-sig').strip()
                        if text:
                            self.personas.append(text[:PERSONA_LIMIT])
                elif manifest['type'] == 'game':
                    self._load_game(folder, manifest)
            except Exception as exc:  # 单个插件坏掉不能拖垮主播程序
                log.warning('Plugin %s load failed (%s)', manifest.get('id'), type(exc).__name__)
        loaded = [p['id'] for p in self.plugins] + [f'persona:{i}' for i, _ in enumerate(self.personas)]
        if self.games:
            loaded += [f'game:{g["manifest"].get("game", {}).get("kind", g["id"])}' for g in self.games]
        if loaded:
            log.info('Plugins loaded: %s', ', '.join(loaded))
        return self

    def _load_python(self, folder: Path, manifest: dict):
        entry = (folder / manifest['entry']).resolve()
        if not entry.is_relative_to(folder.resolve()) or not entry.is_file():
            raise ValueError('插件入口文件不合法')
        spec = importlib.util.spec_from_file_location(f'host_plugin_{manifest["id"].replace("-", "_")}', entry)
        if spec is None or spec.loader is None:
            raise ValueError('插件无法加载')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        ctx = PluginContext(self, manifest)
        hooks = {}
        setup = getattr(module, 'setup', None)
        if callable(setup):
            provided = setup(ctx)
            if isinstance(provided, dict):
                hooks.update(provided)
        for name in HOOK_NAMES:
            if name not in hooks:
                candidate = getattr(module, name, None)
                if callable(candidate):
                    hooks[name] = candidate
        if hooks:
            self.plugins.append({'id': manifest['id'], 'hooks': hooks, 'ctx': ctx, 'manifest': manifest})

    def _load_game(self, folder: Path, manifest: dict):
        entry = (folder / manifest['entry']).resolve()
        if not entry.is_relative_to(folder.resolve()) or not entry.is_file():
            raise ValueError('游戏插件入口文件不合法')
        spec = importlib.util.spec_from_file_location(
            f'host_game_{manifest["id"].replace("-", "_")}', entry,
            submodule_search_locations=[str(folder.resolve())])
        if spec is None or spec.loader is None:
            raise ValueError('游戏插件无法加载')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        factory = getattr(module, 'create_game', None)
        if not callable(factory):
            raise ValueError('游戏插件缺少 create_game(ctx)')
        meta = manifest.get('game') if isinstance(manifest.get('game'), dict) else {}
        kind = str(meta.get('kind') or manifest['id']).strip()
        if not kind:
            raise ValueError('游戏插件缺少 kind')
        self.games.append({'id': manifest['id'], 'manifest': manifest, 'factory': factory,
                           'folder': str(folder), 'kind': kind})

    def game_kinds(self) -> dict:
        result = {}
        for item in self.games:
            meta = item['manifest'].get('game') or {}
            kind = item['kind']
            result[kind] = {
                'kind': kind,
                'name': str(meta.get('name') or item['manifest'].get('name') or kind)[:80],
                'defaultBaseUrl': str(meta.get('defaultBaseUrl') or '')[:500],
                'description': str(meta.get('description') or item['manifest'].get('description') or '')[:300],
                'capabilities': [str(x)[:24] for x in (meta.get('capabilities') or []) if isinstance(x, str)][:16],
                'plugin': item['id'],
            }
        return result

    def create_game(self, kind: str, ctx):
        for item in self.games:
            if item['kind'] != kind:
                continue
            return item['factory'](ctx)
        return None

    def persona_text(self) -> str:
        if not self.personas:
            return ''
        text = '\n\n'.join(self.personas)
        return ('\n\n以下是用户安装的人设扩展包，按顺序叠加；与角色卡冲突时以角色卡为准：\n'
                + text[:PERSONA_LIMIT] + '\n')

    # ---------- 调用 ----------

    async def _notify(self, name: str, *args):
        for plugin in list(self.plugins):
            hook = plugin['hooks'].get(name)
            if not hook:
                continue
            try:
                if inspect.iscoroutinefunction(hook):
                    await asyncio.wait_for(hook(*args, plugin['ctx']), self.timeout)
                else:
                    hook(*args, plugin['ctx'])
            except Exception as exc:
                log.warning('Plugin %s hook %s failed (%s)', plugin['id'], name, type(exc).__name__)

    async def on_tick(self, now=None):
        await self._notify('on_tick', now or datetime.now())

    async def on_danmaku(self, item):
        await self._notify('on_danmaku', item)

    async def on_stream_start(self, source):
        await self._notify('on_stream_start', source)

    async def on_stream_end(self, source):
        await self._notify('on_stream_end', source)

    async def on_speech(self, text):
        await self._notify('on_speech', text)

    def spawn(self, name: str, *args):
        """给同步调用点（游戏事件）用的后台通知。"""
        if not self.plugins:
            return
        job = asyncio.create_task(self._notify(name, *args))
        self.tasks.add(job)
        job.add_done_callback(self.tasks.discard)

    async def tick_loop(self, interval=30):
        while True:
            await self.on_tick(datetime.now())
            await asyncio.sleep(interval)
