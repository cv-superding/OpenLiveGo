"""星露谷游戏插件：只读轮询、独立话题及零网络离线演示。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from host.game_api import GameAdapter

# Resolve this plugin's implementation, not a stale globally imported sdv module
# from another installation or the paired market checkout.
_spec = importlib.util.spec_from_file_location(__name__ + '_sdv', Path(__file__).with_name('sdv.py'))
sdv_impl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sdv_impl)


class SdvGame(GameAdapter):
    kind = 'sdv'
    name = '星露谷物语'
    default_base_url = sdv_impl.DEFAULT_URL
    capabilities = ()

    def create_topics(self):
        return sdv_impl.SdvTopics(self.scheduler, self.safety, self.config)

    def create_reader(self, topics):
        return sdv_impl.StardewReader(
            self.session,
            self.ctx.base_url or self.default_base_url,
            self.scheduler,
            self.config,
            self.hub,
            topics=topics,
        )

    def demo_state(self, cycle, chat=True):
        # Pure fixture construction: no reader/session creation or network calls.
        index = int(cycle) % 3 if chat else 0
        state = {
            '_sdv_demo': True, 'ok': True, 'worldReady': True,
            'time': {'timeOfDay': (650, 1200, 2450)[index], 'season': 'spring', 'dayOfMonth': 1},
            'location': {'name': ('Farm', 'Town', 'FarmHouse')[index]},
            'player': {'money': 500, 'stamina': 270},
        }
        info = sdv_impl.summarize(state, self.safety)
        return {'state': state, 'projection': sdv_impl.project_state(info, online=False, age=0, demo=True)}


def create_game(ctx):
    return SdvGame(ctx)
