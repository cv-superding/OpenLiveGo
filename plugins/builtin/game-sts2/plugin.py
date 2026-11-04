"""杀戮尖塔 2 游戏插件：只读 Mod 状态、牌局解说与 Mod 工具。"""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from host.game_api import GameAdapter
import game as game_impl
import modconfig
import modinstall


class Sts2Game(GameAdapter):
    kind = 'sts2'
    name = '杀戮尖塔 2'
    default_base_url = 'http://127.0.0.1:8080'
    capabilities = ('mod',)

    def __init__(self, ctx):
        super().__init__(ctx)
        self.topics = None

    def create_topics(self):
        self.topics = game_impl.GameTopics(self.scheduler, self.safety, self.config)
        return self.topics

    def create_reader(self, topics):
        return game_impl.GameReader(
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
        return {'state': state, 'projection': game_impl.project_state(state)}

    def mod_status(self):
        return modinstall.status()

    def install_mod(self):
        return modinstall.install()

    def mod_config_read(self):
        return modconfig.read()

    def mod_config_write(self, payload):
        return modconfig.write(payload)


def create_game(ctx):
    return Sts2Game(ctx)
