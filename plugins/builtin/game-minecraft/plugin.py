"""Minecraft Java server-status adapter; deliberately no mod/control capability."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from host.game_api import GameAdapter

# Resolve a private sibling without changing sys.path or sharing cached modules
# with another installed plugin copy. The host may not register this entry in
# sys.modules, so package-relative imports cannot be assumed here.
_spec = importlib.util.spec_from_file_location(
    '_minecraft_status_impl', Path(__file__).with_name('minecraft_status.py'))
_impl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_impl)


class MinecraftGame(GameAdapter):
    kind = 'minecraft'
    name = 'Minecraft Java 服务端状态'
    default_base_url = _impl.DEFAULT_ADDRESS
    capabilities = ()

    def create_topics(self):
        return _impl.MinecraftTopics(self.scheduler, self.safety, self.config)

    def create_reader(self, topics):
        return _impl.MinecraftReader(self.ctx.base_url or self.default_base_url, topics, self.hub, self.config)

    def demo_state(self, cycle, chat=True):
        return _impl.demo_state(cycle)


def create_game(ctx):
    return MinecraftGame(ctx)
