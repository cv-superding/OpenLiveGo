"""杀戮尖塔 2 游戏插件：只读 Mod 状态、牌局解说与 Mod 工具。"""
from __future__ import annotations

import hashlib
import importlib.util
import sys
from types import ModuleType
from pathlib import Path

from host.game_api import GameAdapter

_HERE = Path(__file__).resolve().parent
# Path/content-scoped imports: never borrow another installed copy's modules.
_digest = hashlib.sha256(str(_HERE).encode() + b''.join(
    (_HERE / name).read_bytes() for name in ('game.py', 'modinstall.py', 'modconfig.py'))).hexdigest()[:20]
_PACKAGE = '_dafeiyu_sts2_' + _digest
if _PACKAGE not in sys.modules:
    _package = ModuleType(_PACKAGE)
    _package.__path__ = [str(_HERE)]
    sys.modules[_PACKAGE] = _package


def _sibling(name):
    key = _PACKAGE + '.' + name
    if key in sys.modules:
        return sys.modules[key]
    path = _HERE / (name + '.py')
    # Preserve explicit legacy configure only for this exact source file.
    cached = sys.modules.get(name)
    if name == 'modinstall' and getattr(cached, '__file__', None) and Path(cached.__file__).resolve() == path:
        sys.modules[key] = cached
        return cached
    spec = importlib.util.spec_from_file_location(key, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(key, None)
        raise
    return module


modinstall = _sibling('modinstall')
modconfig = _sibling('modconfig')


class Sts2Game(GameAdapter):
    kind = 'sts2'
    name = '杀戮尖塔 2'
    default_base_url = 'http://127.0.0.1:8080'
    capabilities = ('mod',)

    def __init__(self, ctx):
        super().__init__(ctx)
        # 每个适配器保存独立路径；不能让后创建的实例重配先前实例。
        self._mod_paths = modinstall.resolve_paths(
            host_root=getattr(ctx, 'host_root', None),
            settings_path=getattr(ctx, 'settings_path', None),
        )
        self.topics = None

    def create_topics(self):
        self.topics = _sibling('game').GameTopics(self.scheduler, self.safety, self.config)
        return self.topics

    def create_reader(self, topics):
        return _sibling('game').GameReader(
            self.session,
            self.ctx.base_url or self.default_base_url,
            topics,
            self.hub,
            self.config,
        )

    def demo_state(self, cycle, chat=True):
        state = {'run_id': 'DEMO-NOT-A-REAL-RUN', 'screen': 'COMBAT', 'turn': 1,
                 'run': {'floor': cycle + 6, 'current_hp': 28, 'max_hp': 80, 'character_name': '铁甲战士'},
                 'combat': {'room_type': 'Elite', 'enemies': [{'name': '模拟精英'}],
                            'player': {'current_hp': 28, 'max_hp': 80}}}
        if not chat:
            state = {'run_id': 'DEMO-NOT-A-REAL-RUN', 'screen': 'MAP',
                     'run': {'floor': 6, 'current_hp': 52, 'max_hp': 80, 'character_name': '铁甲战士'}}
        return {'state': state, 'projection': _sibling('game').project_state(state)}

    def diagnostics(self, reader=None):
        """Expose closed health enums only; GameRuntime retains kind/task ownership."""
        if reader is None:
            return {'status': 'pending'}
        http = getattr(reader, 'http_diagnostic', {})
        if http.get('status') == 'error':
            return {'status': 'connection_error', 'stale': True}
        if http.get('status') != 'ok':
            return {'status': 'pending'}
        import time
        received = getattr(reader, 'last_state_at', None)
        stale = received is None or time.monotonic() - received > reader.stale_seconds
        return {'status': 'stale' if stale else 'online', 'stale': stale}

    def mod_status(self):
        return modinstall.status(paths=self._mod_paths)

    def install_mod(self):
        return modinstall.install(paths=self._mod_paths)

    def mod_config_read(self):
        return modconfig.read(paths=self._mod_paths)

    def mod_config_write(self, payload):
        return modconfig.write(payload, paths=self._mod_paths)


def create_game(ctx):
    return Sts2Game(ctx)
