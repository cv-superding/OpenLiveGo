"""保留旧入口：实际探测代码在 game-sts2 游戏插件里。"""
from pathlib import Path
import runpy

runpy.run_path(str(Path(__file__).resolve().parents[2] / 'plugins' / 'builtin' / 'game-sts2' / 'probe_game.py'),
               run_name='__main__')
