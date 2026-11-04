"""星露谷物语游戏插件：只读 NagiBridge-Remix 状态并做简单播报。"""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from host.game_api import GameAdapter, SilentTopics
import sdv as sdv_impl


class SdvGame(GameAdapter):
    kind = 'sdv'
    name = '星露谷物语'
    default_base_url = 'http://localhost:7842'
    capabilities = ()

    def create_topics(self):
        return SilentTopics()

    def create_reader(self, topics):
        return sdv_impl.StardewReader(
            self.session,
            self.ctx.base_url or self.default_base_url,
            self.scheduler,
            self.config,
            self.hub,
        )


def create_game(ctx):
    return SdvGame(ctx)
