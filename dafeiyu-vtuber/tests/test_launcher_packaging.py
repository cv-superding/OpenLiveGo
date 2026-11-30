"""Evaluate the real PyInstaller recipe with controlled build edges."""
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]


class LauncherPackagingTests(unittest.TestCase):
    def test_build_keeps_host_external_and_embeds_required_launcher_assets(self):
        captured = {}
        def analysis(scripts, **kwargs):
            captured['analysis'] = kwargs
            return SimpleNamespace(pure=[], scripts=scripts, binaries=[], datas=kwargs['datas'])
        def executable(*args, **kwargs):
            captured['exe'] = kwargs
        runpy.run_path(str(ROOT / 'DaFeiYu-Live.spec'), init_globals={
            'Analysis': analysis, 'PYZ': lambda pure: pure, 'EXE': executable,
        })
        build = captured['analysis']
        self.assertIn('host', build['excludes'])
        self.assertIn(('launcher_ui', 'launcher_ui'), build['datas'])
        self.assertIn(('app-icon.ico', '.'), build['datas'])
        self.assertTrue({'yaml', 'dotenv', 'zipfile'} <= set(build['hiddenimports']))
        self.assertFalse(captured['exe']['console'])
        self.assertFalse(captured['exe']['upx'])


if __name__ == '__main__':
    unittest.main()
