"""Evaluate the real PyInstaller recipe with controlled build edges."""
from contextlib import chdir
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / 'legacy' / 'python-launcher'


class LauncherPackagingTests(unittest.TestCase):
    def test_build_keeps_host_external_and_embeds_required_launcher_assets(self):
        captured = {}
        def analysis(scripts, **kwargs):
            captured['scripts'] = scripts
            captured['analysis'] = kwargs
            return SimpleNamespace(pure=[], scripts=scripts, binaries=[], datas=kwargs['datas'])
        def executable(*args, **kwargs):
            captured['exe'] = kwargs
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            runpy.run_path(str(LAUNCHER / 'DaFeiYu-Live.spec'), init_globals={
                'Analysis': analysis, 'PYZ': lambda pure: pure, 'EXE': executable,
                'SPECPATH': str(LAUNCHER),
            })
        build = captured['analysis']
        self.assertEqual(captured['scripts'], [str(LAUNCHER / 'launcher.py')])
        self.assertEqual(build['pathex'], [str(LAUNCHER)])
        self.assertIn('host', build['excludes'])
        self.assertIn((str(ROOT / 'launcher_ui'), 'launcher_ui'), build['datas'])
        self.assertIn((str(ROOT / 'app-icon.ico'), '.'), build['datas'])
        self.assertEqual(captured['exe']['icon'], [str(ROOT / 'app-icon.ico')])
        self.assertTrue({'yaml', 'dotenv', 'zipfile'} <= set(build['hiddenimports']))
        self.assertFalse(captured['exe']['console'])
        self.assertFalse(captured['exe']['upx'])


class WindowsLauncherEntryTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows batch entry requires cmd.exe')
    def test_batch_reaches_fake_launcher_from_an_unrelated_directory(self):
        source = (LAUNCHER / '启动OpenLive.bat').read_text(encoding='ascii')
        # Reject external redirection targets before executing the copied script.
        # Diagnostic output suppression in cmd.exe must use its NUL device.
        targets = re.findall(r'(?<!>)>(?![>&])\s*("[^"]*"|[^\s>&]+)', source)
        self.assertTrue(targets)
        self.assertEqual({target.strip('"').lower() for target in targets}, {'nul'})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / 'project with spaces'
            project.mkdir()
            unrelated = root / 'unrelated'
            unrelated.mkdir()
            legacy = project / 'legacy' / 'python-launcher'
            legacy.mkdir(parents=True)
            script = legacy / 'start.bat'
            script.write_text(source, encoding='ascii')
            (project / 'webview.py').write_text('# Offline import fixture only.\n', encoding='utf-8')
            (legacy / 'launcher.py').write_text(
                'from pathlib import Path\n'
                'Path(__file__).with_name("called.txt").write_text(str(Path.cwd()), encoding="utf-8")\n',
                encoding='utf-8')
            env = dict(os.environ, PYTHONPATH=str(project), PYTHONNOUSERSITE='1',
                       PYTHONDONTWRITEBYTECODE='1')
            env['PATH'] = str(Path(sys.executable).parent) + os.pathsep + env.get('PATH', '')
            result = subprocess.run(
                [env.get('COMSPEC', 'cmd.exe'), '/d', '/c', str(script)],
                cwd=unrelated, env=env, input=b'\n', stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout)
            marker = legacy / 'called.txt'
            self.assertTrue(marker.is_file(), result.stdout)
            self.assertEqual(Path(marker.read_text(encoding='utf-8')), project)


if __name__ == '__main__':
    unittest.main()
