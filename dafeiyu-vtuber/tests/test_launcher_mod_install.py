"""Real launcher + installed STS2 file tool; all external state is temporary."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from host import plugin_market
from test_launcher_lifecycle import ROOT, load_launcher

launcher = load_launcher()


class Sts2InstallFixture:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.root / 'host'
        self.project = self.base / 'dafeiyu-vtuber'
        self.project.mkdir(parents=True)
        self.game = self.base / 'Slay the Spire 2'
        self.mods = self.game / 'mods'
        self.mods.mkdir(parents=True)
        (self.game / 'SlayTheSpire2.exe').write_bytes(b'fixture only')
        self.dll = self.mods / 'STS2AIAgent.dll'
        self.dll.write_bytes(b'old DLL')
        (self.mods / 'STS2AIAgent.pck').write_bytes(b'original PCK')
        self.manifest = self.mods / 'mod_manifest.json'
        self.manifest.write_text('{"version": "1.2.3"}', encoding='utf-8')
        self.build = self.base / 'STS2-Agent-dafeiyu/STS2AIAgent/bin/Release/net9.0/STS2AIAgent.dll'
        self.build.parent.mkdir(parents=True)
        self.build.write_bytes(b'new DLL')
        self.settings = self.root / 'launcher_settings.json'
        self.settings.write_text(json.dumps({'paths': {'game': str(self.game)}, 'untouched': 42}), encoding='utf-8')
        self.market = self.root / 'market'
        self.installed = self.market / 'installed'
        self.folder = self.installed / 'game-sts2'
        self.folder.mkdir(parents=True)
        self.marker = self.root / 'tool-executed'
        self.package_manifest = {'id': 'game-sts2', 'type': 'game', 'entry': 'plugin.py',
                                 'apiVersion': 1, 'game': {'kind': 'sts2'}}
        self.write_package_manifest()
        (self.folder / 'plugin.py').write_text('raise AssertionError("game entry must not load")\n', encoding='utf-8')
        self.tool = self.folder / 'modinstall.py'
        shutil.copyfile(ROOT / 'plugins/builtin/game-sts2/modinstall.py', self.tool)
        self.market.mkdir(exist_ok=True)
        (self.market / 'state.json').write_text('{"game-sts2": true}', encoding='utf-8')
        self.data = {'ok': True, 'active': 'tower', 'games': [
            {'id': 'tower', 'name': 'Tower', 'kind': 'sts2', 'enabled': True}],
            'gameKinds': {'sts2': {'enabled': True, 'pluginId': 'game-sts2'}}, 'kinds': {'sts2': 'STS2'}}
        self.progress = []
        self.process_calls = []
        self.api = self.launcher.Api()
        for context in (
            patch.multiple(plugin_market, PLUGINS=self.market, INSTALLED=self.installed,
                           BUILTIN=self.market / 'builtin', STATE=self.market / 'state.json',
                           CATALOG=self.market / 'catalog.json', REMOTE=self.market / 'remote.json'),
            patch.multiple(self.launcher, BASE=self.base, PROJECT=self.project, BUILD_DLL=self.build,
                           plugin_market=plugin_market,
                           _state={'busy': False, 'lock': threading.Lock(), 'window': None}),
            patch.multiple(self.launcher.launcher_paths, BASE=self.base, CONFIG_PATH=self.settings),
            patch.dict(self.launcher.launcher_paths.TARGETS, {'game': {
                **self.launcher.launcher_paths.TARGETS['game'], 'known': [self.game]}}),
            patch.object(self.launcher.launcher_paths, '_from_registry', return_value=None),
            patch.object(self.launcher.launcher_paths, '_from_process', return_value=None),
            patch.object(self.launcher, 'host_alive', return_value=False),
            patch.object(self.launcher, 'local_open', side_effect=AssertionError('network isolated')),
            patch.object(self.launcher.subprocess, 'run', side_effect=self.process_probe),
            patch.object(self.launcher.subprocess, 'Popen', side_effect=AssertionError('no processes')),
            patch.object(self.api, '_obs_scene_status', return_value={'sceneReady': False, 'sceneReason': 'isolated'}),
            patch.object(self.api, '_game_plugin_status', return_value=('fixture', True)),
            patch.object(self.api, 'get_games', side_effect=lambda: self.data),
            patch.object(self.api, '_push', side_effect=lambda *args: self.progress.append(args)),
            patch.dict('os.environ', {'APPDATA': str(self.root / 'appdata')}),
        ):
            context.start()
            self.addCleanup(context.stop)

    def write_package_manifest(self):
        (self.folder / 'plugin.json').write_text(json.dumps(self.package_manifest), encoding='utf-8')

    def process_probe(self, command, **kwargs):
        if command[0] != 'tasklist':
            raise AssertionError('unexpected process: ' + repr(command))
        self.process_calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout=b'no matching process', stderr=b'')

    def snapshot(self):
        return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.mods.iterdir() if p.is_file()}

    def assert_repair(self, result):
        self.assertFalse(result['ok'], result)
        self.assertIn('插件市场', result['message'])
        self.assertIn('game-sts2', result['message'])


class LauncherModInstallTests(Sts2InstallFixture, unittest.TestCase):
    launcher = launcher

    def test_missing_static_resources_refuse_before_any_file_write(self):
        for name in ('STS2AIAgent.pck', 'mod_manifest.json'):
            with self.subTest(missing=name):
                path = self.mods / name
                original = path.read_bytes()
                path.unlink()
                before = self.snapshot()
                result = self.api.install()
                self.assertFalse(result['ok'], result)
                self.assertIn(name, result['message'])
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.launcher._state['busy'])
                path.write_bytes(original)

    def test_both_manifest_names_install_only_dll_and_keep_first_backup_on_repeat(self):
        for name in ('mod_manifest.json', 'mod_id.json'):
            with self.subTest(manifest=name):
                for path in self.mods.iterdir():
                    if path.name not in ('STS2AIAgent.dll', 'STS2AIAgent.pck'):
                        path.unlink()
                self.dll.write_bytes(b'old DLL')
                manifest = self.mods / name
                manifest.write_text('{"version":"2.4.0"}', encoding='utf-8')
                resources = {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                             for p in (manifest, self.mods / 'STS2AIAgent.pck')}
                first = self.api.install()
                self.assertTrue(first['ok'], first)
                self.assertEqual(self.dll.read_bytes(), b'new DLL')
                backup = self.mods / 'STS2AIAgent.dll.bak'
                self.assertEqual(backup.read_bytes(), b'old DLL')
                snapshot = self.snapshot()
                second = self.api.install()
                self.assertTrue(second['ok'], second)
                self.assertEqual(second.get('action'), 'current')
                self.assertEqual(self.snapshot(), snapshot)
                for filename, value in resources.items():
                    path = self.mods / filename
                    self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), value)
                self.assertEqual(set(self.snapshot()), {'STS2AIAgent.dll', 'STS2AIAgent.dll.bak', 'STS2AIAgent.pck', name})
        self.assertTrue(any(event[0] == 'setProgress' and event[1] == 100 for event in self.progress))

    def test_process_failure_timeout_and_running_game_refuse_without_writes(self):
        for result in (subprocess.CompletedProcess(['tasklist'], 1, stdout=b''),
                       subprocess.TimeoutExpired('tasklist', 8),
                       subprocess.CompletedProcess(['tasklist'], 0, stdout=b'SlayTheSpire2.exe')):
            with self.subTest(result=type(result).__name__, code=getattr(result, 'returncode', None)):
                before = self.snapshot()
                with patch.object(self.launcher.subprocess, 'run', side_effect=(
                        result if isinstance(result, Exception) else lambda *args, **kwargs: result)):
                    response = self.api.install()
                self.assertFalse(response['ok'], response)
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.launcher._state['busy'])

    def test_tasklist_is_hidden_and_bounded(self):
        self.assertTrue(self.api.install()['ok'])
        self.assertTrue(self.process_calls)
        for command, kwargs in self.process_calls:
            self.assertEqual(command, ['tasklist', '/FI', 'IMAGENAME eq SlayTheSpire2.exe'])
            self.assertEqual(kwargs.get('creationflags'), self.launcher.NO_WINDOW)
            self.assertEqual(kwargs.get('timeout'), 8)

    def test_backup_failure_stops_before_copy_or_replace(self):
        backup = self.mods / 'STS2AIAgent.dll.bak'
        with patch.object(shutil, 'copy2', side_effect=OSError('fixture backup failure')) as copy, \
                patch.object(self.launcher.os, 'replace', wraps=self.launcher.os.replace) as replace:
            result = self.api.install()
        self.assertFalse(result['ok'], result)
        self.assertIn('fixture backup failure', result['message'])
        copy.assert_called_once_with(self.dll, backup)
        replace.assert_not_called()
        self.assertEqual(self.dll.read_bytes(), b'old DLL')
        self.assertFalse((self.mods / 'STS2AIAgent.dll.tmp').exists())
        self.assertFalse(self.launcher._state['busy'])

    def test_copy_failure_cleans_partial_temp_without_replace(self):
        copy2 = shutil.copy2
        tmp = self.mods / 'STS2AIAgent.dll.tmp'

        def copy(src, dst, *args, **kwargs):
            if Path(dst) == tmp:
                tmp.write_bytes(b'partial DLL')
                raise OSError('fixture copy failure')
            return copy2(src, dst, *args, **kwargs)

        with patch.object(shutil, 'copy2', side_effect=copy), \
                patch.object(self.launcher.os, 'replace', wraps=self.launcher.os.replace) as replace:
            result = self.api.install()
        self.assertFalse(result['ok'], result)
        self.assertIn('fixture copy failure', result['message'])
        replace.assert_not_called()
        self.assertEqual(self.dll.read_bytes(), b'old DLL')
        self.assertEqual((self.mods / 'STS2AIAgent.dll.bak').read_bytes(), b'old DLL')
        self.assertFalse(tmp.exists())
        self.assertFalse(self.launcher._state['busy'])

    def test_validation_failure_cleans_corrupt_temp_without_replace(self):
        copy2 = shutil.copy2
        tmp = self.mods / 'STS2AIAgent.dll.tmp'

        def copy(src, dst, *args, **kwargs):
            if Path(dst) == tmp:
                tmp.write_bytes(b'corrupted copy')
                return str(tmp)
            return copy2(src, dst, *args, **kwargs)

        with patch.object(shutil, 'copy2', side_effect=copy), \
                patch.object(self.launcher.os, 'replace', wraps=self.launcher.os.replace) as replace:
            result = self.api.install()
        self.assertFalse(result['ok'], result)
        self.assertIn('DLL 复制校验失败', result['message'])
        replace.assert_not_called()
        self.assertEqual(self.dll.read_bytes(), b'old DLL')
        self.assertEqual((self.mods / 'STS2AIAgent.dll.bak').read_bytes(), b'old DLL')
        self.assertFalse(tmp.exists())
        self.assertFalse(self.launcher._state['busy'])

    def test_replace_failure_keeps_old_dll_and_cleans_validated_temp(self):
        tmp = self.mods / 'STS2AIAgent.dll.tmp'
        with patch.object(self.launcher.os, 'replace', side_effect=OSError('fixture replace failure')) as replace:
            result = self.api.install()
        self.assertFalse(result['ok'], result)
        self.assertIn('fixture replace failure', result['message'])
        replace.assert_called_once_with(tmp, self.dll)
        self.assertEqual(self.dll.read_bytes(), b'old DLL')
        self.assertEqual((self.mods / 'STS2AIAgent.dll.bak').read_bytes(), b'old DLL')
        self.assertFalse(tmp.exists())
        self.assertFalse(self.launcher._state['busy'])

    def test_disabled_missing_broken_and_incompatible_packages_never_execute_tool(self):
        self.tool.write_text('from pathlib import Path\nPath(' + repr(str(self.marker)) + ').write_text("ran")\n', encoding='utf-8')
        for reason in ('disabled', 'id', 'type', 'kind', 'api', 'broken', 'missing'):
            with self.subTest(reason=reason):
                metadata = dict(self.package_manifest)
                if reason == 'id':
                    metadata['id'] = 'another-plugin'
                elif reason == 'type':
                    metadata.update(type='python')
                elif reason == 'kind':
                    metadata['game'] = {'kind': 'other'}
                elif reason == 'api':
                    metadata['apiVersion'] = 99
                (self.folder / 'plugin.json').write_text('invalid' if reason == 'broken' else json.dumps(metadata), encoding='utf-8')
                (self.market / 'state.json').write_text(json.dumps({'game-sts2': reason != 'disabled'}), encoding='utf-8')
                if reason == 'missing':
                    self.tool.unlink()
                before = self.snapshot()
                self.assert_repair(self.api.install())
                self.assertFalse(self.marker.exists())
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.launcher._state['busy'])

    def test_no_builtin_fallback_or_automatic_market_repair(self):
        shutil.move(str(self.folder), str(self.market / 'builtin-package'))
        builtin = self.market / 'builtin'
        builtin.mkdir()
        shutil.move(str(self.market / 'builtin-package'), str(builtin / 'game-sts2'))
        before = self.snapshot()
        with patch.object(plugin_market, 'install', side_effect=AssertionError('no automatic install')), \
                patch.object(plugin_market, 'ensure_game_plugin', side_effect=AssertionError('no migration')):
            self.assert_repair(self.api.install())
        self.assertEqual(self.snapshot(), before)

    def test_unsupported_tool_interface_reports_market_repair(self):
        for source in ('def install():\n    return {"ok": True}\n',
                       'def resolve_paths(): pass\ndef status(): pass\ndef install(): pass\n',
                       'raise RuntimeError("broken installed tool")\n'):
            with self.subTest(source=source[:30]):
                self.tool.write_text(source, encoding='utf-8')
                before = self.snapshot()
                self.assert_repair(self.api.install())
                self.assertEqual(self.snapshot(), before)

    def test_invalid_manual_path_never_falls_back_to_auto_detected_game(self):
        self.settings.write_text(json.dumps({'paths': {'game': str(self.root / 'missing-game')}}), encoding='utf-8')
        self.assertEqual(self.launcher.find_game(), self.game)
        before = self.snapshot()
        result = self.api.install()
        self.assertFalse(result['ok'], result)
        self.assertEqual(self.snapshot(), before)
        self.assertIn('游戏目录', result['message'])

    def test_auto_detection_uses_host_target_without_rewriting_settings(self):
        external = self.root / 'steam-game'
        self.game.rename(external)
        self.game = external
        self.mods = external / 'mods'
        self.dll = self.mods / 'STS2AIAgent.dll'
        self.settings.write_text('{"paths": {}, "untouched": 42}', encoding='utf-8')
        with patch.dict(self.launcher.launcher_paths.TARGETS, {'game': {
                **self.launcher.launcher_paths.TARGETS['game'], 'known': [external]}}):
            expected = self.launcher.find_game()
            before = self.settings.read_bytes()
            result = self.api.install()
            self.assertTrue(result['ok'], result)
            self.assertEqual(Path(self.api.get_game_environment()['gamePath']), expected)
            self.assertEqual(self.settings.read_bytes(), before)
        self.assertEqual(self.dll.read_bytes(), b'new DLL')

    def test_relative_saved_path_uses_host_root(self):
        self.settings.write_text('{"paths":{"game":"Slay the Spire 2"}}', encoding='utf-8')
        result = self.api.install()
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.dll.read_bytes(), b'new DLL')

    def test_dynamic_load_preserves_module_names_and_search_path(self):
        original_path = list(sys.path)
        names = ('modinstall', 'game', 'plugin', 'launcher_modinstall')
        sentinels = {name: types.ModuleType(name) for name in names}
        with patch.dict(sys.modules, sentinels):
            before = set(sys.modules)
            result = self.api.install()
            self.assertTrue(result['ok'], result)
            self.assertEqual(sys.path, original_path)
            for name in names:
                self.assertIs(sys.modules[name], sentinels[name])
            self.assertFalse([name for name in set(sys.modules) - before if 'modinstall' in name])

    def test_install_mutex_rejects_second_operation_and_releases_after_exception(self):
        entered, release = threading.Event(), threading.Event()
        results = []

        def probe(*args, **kwargs):
            entered.set()
            if not release.wait(3):
                raise AssertionError('worker timeout')
            return subprocess.CompletedProcess(args[0], 0, stdout=b'')

        with patch.object(self.launcher.subprocess, 'run', side_effect=probe):
            worker = threading.Thread(target=lambda: results.append(self.api.install()))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertFalse(self.api.install()['ok'])
            finally:
                release.set()
                worker.join(4)
        self.assertFalse(worker.is_alive())
        self.assertTrue(results[0]['ok'], results)
        self.assertFalse(self.launcher._state['busy'])
        with patch.object(self.api, '_install', side_effect=RuntimeError('unexpected')):
            with self.assertRaises(RuntimeError):
                self.api.install()
        self.assertFalse(self.launcher._state['busy'])
        self.assertTrue(self.api.install()['ok'])

    def link(self, path, target, directory=False):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except OSError as exc:
            if directory and sys.platform == 'win32':
                import _winapi
                _winapi.CreateJunction(str(target), str(path))
            else:
                self.skipTest(f'symlink unavailable: {exc}')

    def test_game_mods_directory_cannot_escape_game_boundary(self):
        outside = self.root / 'outside-mods'
        self.mods.rename(outside)
        self.link(self.mods, outside, directory=True)
        before = (outside / 'STS2AIAgent.dll').read_bytes()
        result = self.api.install()
        self.assertFalse(result['ok'], result)
        self.assertIn('目录', result['message'])
        self.assertEqual((outside / 'STS2AIAgent.dll').read_bytes(), before)

    def test_dll_backup_and_temporary_links_cannot_escape_mods(self):
        outside = self.root / 'outside.dll'
        outside.write_bytes(b'outside must survive')
        for filename in ('STS2AIAgent.dll', 'STS2AIAgent.dll.bak', 'STS2AIAgent.dll.tmp'):
            with self.subTest(filename=filename):
                path = self.mods / filename
                if path.exists():
                    path.unlink()
                self.link(path, outside)
                result = self.api.install()
                self.assertFalse(result['ok'], result)
                self.assertEqual(outside.read_bytes(), b'outside must survive')
                path.unlink()
                self.dll.write_bytes(b'old DLL')

    def test_installed_folder_and_tool_cannot_escape_market_boundaries(self):
        outside = self.root / 'outside-package'
        self.folder.rename(outside)
        self.link(self.folder, outside, directory=True)
        self.assert_repair(self.api.install())
        self.folder.unlink()
        outside.rename(self.folder)
        outside_tool = self.root / 'outside-modinstall.py'
        self.tool.rename(outside_tool)
        self.link(self.tool, outside_tool)
        self.assert_repair(self.api.install())
        self.assertEqual(self.dll.read_bytes(), b'old DLL')


class LauncherSts2ConfigSafetyTests(Sts2InstallFixture, unittest.TestCase):
    launcher = launcher

    def setUp(self):
        super().setUp()
        self.other_game = self.root / 'other-steam-game'
        shutil.copytree(self.game, self.other_game)
        self.other_dll = self.other_game / 'mods/STS2AIAgent.dll'
        self.other_dll.write_bytes(b'other old DLL')
        context = patch.dict(self.launcher.launcher_paths.TARGETS, {'game': {
            **self.launcher.launcher_paths.TARGETS['game'], 'known': [self.other_game, self.game]}})
        context.start()
        self.addCleanup(context.stop)

    def game_files(self):
        return {str(path.relative_to(self.root)): (path.read_bytes(), path.stat().st_mtime_ns)
                for game in (self.game, self.other_game) for path in game.rglob('*') if path.is_file()}

    def settings_snapshot(self):
        return (self.settings.read_bytes(), self.settings.stat().st_mtime_ns) if self.settings.exists() else None

    def assert_config_refused(self, read_error=None):
        import builtins
        import io
        files_before = self.game_files()
        settings_before = self.settings_snapshot()
        original_open = builtins.open

        def open_file(file, *args, **kwargs):
            if Path(file) == self.settings:
                raise read_error
            return original_open(file, *args, **kwargs)

        with (patch.object(builtins, 'open', side_effect=open_file) if read_error else nullcontext()), \
                (patch.object(io, 'open', side_effect=open_file) if read_error else nullcontext()):
            check = self.api.check()
            environment = self.api.get_game_environment()
            result = self.api.install()
        self.assertEqual(self.game_files(), files_before, 'no game copy may be modified')
        self.assertEqual(self.settings_snapshot(), settings_before)
        self.assertFalse(self.launcher._state['busy'])
        self.assertFalse(result['ok'], result)
        self.assertIn('配置', result['message'])
        self.assertIn('launcher_settings.json', result['message'])
        self.assertIsNone(check['error'], check)
        self.assertTrue(environment['ok'], environment)
        self.assertFalse(check['items']['game']['ok'])
        self.assertEqual(check['items']['game']['path'], '')
        self.assertEqual(environment['gamePath'], '')
        self.assertFalse(check['items']['mod']['ok'])
        self.assertEqual(check['items']['mod'], environment['mod'])
        self.assertEqual(environment['mod']['text'], result['message'])

    def test_bad_json_settings_refuse_without_auto_detecting_another_game(self):
        self.settings.write_text('{"paths":', encoding='utf-8')
        self.assert_config_refused()

    def test_settings_read_oserrors_refuse_without_auto_detecting_another_game(self):
        for error in (PermissionError(13, 'fixture permission denied'), OSError(5, 'fixture read failure')):
            with self.subTest(error=type(error).__name__):
                self.assert_config_refused(read_error=error)

    def test_non_object_settings_and_paths_refuse_without_writes(self):
        for data in (None, [], 42, 'invalid', {'paths': None}, {'paths': []},
                     {'paths': False}, {'paths': 'invalid'}):
            with self.subTest(data=data):
                self.settings.write_text(json.dumps(data), encoding='utf-8')
                self.assert_config_refused()

    def test_illegal_game_path_values_refuse_without_writes(self):
        for value in (None, False, 42, [], {}, '', '   ', 'invalid\x00path'):
            with self.subTest(value=value):
                self.settings.write_text(json.dumps({'paths': {'game': value}}), encoding='utf-8')
                self.assert_config_refused()

    def test_invalid_paths_are_reported_by_real_check_and_environment(self):
        self.settings.write_text(json.dumps({'paths': 'invalid'}), encoding='utf-8')
        (self.project / 'games.json').write_text(json.dumps(self.data), encoding='utf-8')
        files_before = self.game_files()
        settings_before = self.settings_snapshot()
        # Keep venv resolution and the persisted GameStore selection real.
        with patch.object(self.api, 'get_games', self.launcher.Api.get_games.__get__(self.api)):
            check = self.api.check()
            environment = self.api.get_game_environment()
        self.assertIsNone(check['error'], check)
        self.assertEqual(check['items']['python']['path'], str(self.project / '.venv'))
        self.assertFalse(check['items']['python']['ok'])
        self.assertTrue(environment['ok'], environment)
        self.assertFalse(check['items']['game']['ok'])
        self.assertEqual(check['items']['game']['path'], '')
        self.assertFalse(check['items']['mod']['ok'])
        self.assertEqual(check['items']['mod'], environment['mod'])
        self.assertEqual(environment['gamePath'], '')
        self.assertIn('paths 必须是对象', environment['mod']['text'])
        self.assertEqual(self.game_files(), files_before)
        self.assertEqual(self.settings_snapshot(), settings_before)

    def assert_auto_detection_keeps_settings(self):
        settings_before = self.settings_snapshot()
        check = self.api.check()
        environment = self.api.get_game_environment()
        result = self.api.install()
        self.assertIsNone(check['error'], check)
        self.assertTrue(environment['ok'], environment)
        self.assertTrue(result['ok'], result)
        self.assertEqual(check['items']['game']['path'], str(self.other_game))
        self.assertEqual(environment['gamePath'], str(self.other_game))
        self.assertEqual(check['items']['mod'], environment['mod'])
        self.assertEqual(self.dll.read_bytes(), b'old DLL')
        self.assertEqual(self.other_dll.read_bytes(), b'new DLL')
        self.assertEqual(self.settings_snapshot(), settings_before)
        self.assertFalse(self.launcher._state['busy'])

    def test_missing_settings_keep_auto_detection_without_creating_settings(self):
        self.settings.unlink()
        self.assert_auto_detection_keeps_settings()

    def test_valid_empty_paths_keep_auto_detection_without_rewriting_settings(self):
        for data in ({}, {'paths': {}}, {'paths': {'obs': 'unrelated'}, 'untouched': 42}):
            with self.subTest(data=data):
                self.settings.write_text(json.dumps(data), encoding='utf-8')
                self.assert_auto_detection_keeps_settings()


if __name__ == '__main__':
    unittest.main()
