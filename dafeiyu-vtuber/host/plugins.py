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


class _PluginLoadError(ValueError):
    """Only host-authored, non-sensitive messages may use this exception."""


def _error_message(exc, phase):
    if isinstance(exc, _PluginLoadError):
        return str(exc)
    if isinstance(exc, asyncio.TimeoutError):
        return f'{phase}超时'
    if isinstance(exc, ImportError):
        return f'{phase}失败：缺少依赖或导入失败'
    if isinstance(exc, SyntaxError):
        return f'{phase}失败：插件代码语法错误'
    if isinstance(exc, OSError):
        return f'{phase}失败：文件读取或系统操作失败'
    return f'{phase}失败：插件执行异常'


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
        self.diagnostics = {}
        self.startup_signature = ''
        self._loaded = False
        self._games_by_kind = {}

    def snapshot(self):
        """Startup signature stays fixed; only per-plugin runtime diagnostics change."""
        return {'signature': self.startup_signature,
                'items': [dict(self.diagnostics[key]) for key in sorted(self.diagnostics)]}

    def _publish_snapshot(self):
        if self.hub is not None:
            self.hub.status['plugins'] = self.snapshot()

    def _record(self, plugin_id, status, error=None):
        item = {'id': plugin_id, 'status': status}
        if error:
            item['error'] = error
        self.diagnostics[plugin_id] = item
        self._publish_snapshot()

    # ---------- 加载 ----------

    def load(self):
        # Installation/enabling changes take effect only in a new host process.
        if self._loaded:
            return self
        self.startup_signature = plugin_market.runtime_signature()
        self._loaded = True
        self._publish_snapshot()
        items = plugin_market.installed_plugins()
        for item in sorted(items, key=lambda value: (value.get('manifest') or {}).get('id')
                           or value.get('id') or Path(value['path']).name):
            manifest = item.get('manifest')
            folder = Path(item['path'])
            plugin_id = item.get('id') or (manifest or {}).get('id') or folder.name
            if item.get('broken'):
                self._record(plugin_id, 'broken' if item.get('enabled') else 'disabled',
                             plugin_market.BROKEN_PLUGIN_ERROR)
                continue
            if (manifest or {}).get('type') in ('theme', 'startup'):
                continue  # Declarative launcher plugins never enter the host lifecycle.
            if not item.get('enabled'):
                self._record(plugin_id, 'disabled')
                continue
            try:
                if not isinstance(manifest, dict):
                    raise _PluginLoadError('插件清单无效或入口文件缺失')
                compatible = plugin_market.compatibility(manifest)
                if not compatible.get('compatible'):
                    raise _PluginLoadError('插件 API 不兼容（支持版本 1）')
                if manifest['type'] == 'python':
                    self._load_python(folder, manifest)
                elif manifest['type'] == 'persona':
                    path = (folder / manifest['file']).resolve()
                    if not path.is_relative_to(folder.resolve()) or not path.is_file():
                        raise _PluginLoadError('人设插件文件不合法')
                    text = path.read_text(encoding='utf-8-sig').strip()
                    if not text:
                        raise _PluginLoadError('人设插件内容为空')
                    self.personas.append(text[:PERSONA_LIMIT])
                elif manifest['type'] == 'game':
                    self._load_game(folder, manifest)
                else:
                    raise _PluginLoadError('插件类型不受支持')
                self._record(plugin_id, 'loaded')
            except Exception as exc:  # 单个插件坏掉不能拖垮主播程序
                error = _error_message(exc, '加载')
                self._record(plugin_id, 'failed', error)
                log.warning('Plugin %s: %s', plugin_id, error)
        loaded = [key for key, value in self.diagnostics.items() if value['status'] == 'loaded']
        if loaded:
            log.info('Plugins loaded: %s', ', '.join(loaded))
        return self

    def _load_python(self, folder: Path, manifest: dict):
        entry = (folder / manifest['entry']).resolve()
        if not entry.is_relative_to(folder.resolve()) or not entry.is_file():
            raise _PluginLoadError('插件入口文件不合法')
        spec = importlib.util.spec_from_file_location(f'host_plugin_{manifest["id"].replace("-", "_")}', entry)
        if spec is None or spec.loader is None:
            raise _PluginLoadError('插件无法加载')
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
        hooks = {name: hook for name, hook in hooks.items() if name in HOOK_NAMES and callable(hook)}
        if not hooks:
            raise _PluginLoadError('插件未提供有效钩子')
        self.plugins.append({'id': manifest['id'], 'hooks': hooks, 'ctx': ctx, 'manifest': manifest})

    def _load_game(self, folder: Path, manifest: dict):
        meta = manifest.get('game') if isinstance(manifest.get('game'), dict) else {}
        kind = str(meta.get('kind') or manifest['id']).strip()
        if not kind:
            raise _PluginLoadError('游戏插件缺少 kind')
        # Deterministic first-wins policy, checked before executing duplicate code.
        if kind in self._games_by_kind:
            raise _PluginLoadError('游戏 kind 重复，已保留先加载的插件')
        entry = (folder / manifest['entry']).resolve()
        if not entry.is_relative_to(folder.resolve()) or not entry.is_file():
            raise _PluginLoadError('游戏插件入口文件不合法')
        spec = importlib.util.spec_from_file_location(
            f'host_game_{manifest["id"].replace("-", "_")}', entry,
            submodule_search_locations=[str(folder.resolve())])
        if spec is None or spec.loader is None:
            raise _PluginLoadError('游戏插件无法加载')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        factory = getattr(module, 'create_game', None)
        if not callable(factory):
            raise _PluginLoadError('游戏插件缺少 create_game(ctx)')
        item = {'id': manifest['id'], 'manifest': manifest, 'factory': factory,
                'folder': str(folder), 'kind': kind}
        self.games.append(item)
        self._games_by_kind[kind] = item

    def game_kinds(self) -> dict:
        result = {}
        for item in self._games_by_kind.values():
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
        item = self._games_by_kind.get(kind)
        if item is None:
            return None
        try:
            adapter = item['factory'](ctx)
            if adapter is None:
                raise _PluginLoadError('游戏插件工厂未返回适配器')
            return adapter
        except Exception as exc:
            error = _error_message(exc, '创建游戏适配器')
            self._record(item['id'], 'failed', error)
            log.warning('Plugin %s: %s', item['id'], error)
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
                # Synchronous hooks deliberately run on the caller's thread. Their
                # returned awaitables need the same timeout as native async hooks.
                result = hook(*args, plugin['ctx'])
                if inspect.isawaitable(result):
                    await asyncio.wait_for(result, self.timeout)
            except Exception as exc:
                error = _error_message(exc, f'钩子 {name}')
                self._record(plugin['id'], 'failed', error)
                log.warning('Plugin %s: %s', plugin['id'], error)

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
