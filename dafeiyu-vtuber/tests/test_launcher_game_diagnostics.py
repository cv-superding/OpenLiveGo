"""Game page diagnostics use bounded host status, never direct game probes."""
import io
import json
import shutil
import unittest
from unittest.mock import patch

from test_launcher_lifecycle import load_launcher
from test_launcher_mod_install import Sts2InstallFixture

launcher = load_launcher()


class LauncherGameDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.api = launcher.Api()
        self.data = {'ok': True, 'active': 'truck', 'games': [
            {'id': 'truck', 'name': 'Truck', 'kind': 'ets2', 'enabled': True}],
            'gameKinds': {'ets2': {'name': 'ETS2', 'enabled': True}}, 'kinds': {'ets2': 'ETS2'}}
        for name, value in (('get_games', self.data),):
            context = patch.object(self.api, name, return_value=value)
            context.start()
            self.addCleanup(context.stop)

    def test_running_diagnostics_are_filtered_and_never_expose_secret_details(self):
        payload = {'ok': True, 'game_diagnostics': {'kind': 'ets2', 'adapter_status': 'ready',
            'reader_status': 'running', 'reader_tasks': ['snapshots'], 'online': True,
            'status': 'connected', 'detail': 'api_key=private', 'url': 'http://private/?key=secret'}}
        with patch.object(launcher, 'host_alive', return_value=True), \
                patch.object(launcher, 'local_open', return_value=io.BytesIO(json.dumps(payload).encode())):
            result = self.api.get_game_environment()
        self.assertIn('runtimeKnown', result)
        self.assertTrue(result['runtimeKnown'])
        self.assertEqual(result['diagnostics']['kind'], 'ets2')
        self.assertEqual(result['diagnostics']['reader_status'], 'running')
        self.assertNotIn('private', json.dumps(result))
        self.assertNotIn('secret', json.dumps(result))

    def test_mismatched_running_adapter_is_not_reported_as_current_connection(self):
        payload = {'ok': True, 'game_diagnostics': {'kind': 'sts2', 'online': True}}
        with patch.object(launcher, 'host_alive', return_value=True), \
                patch.object(launcher, 'local_open', return_value=io.BytesIO(json.dumps(payload).encode())):
            result = self.api.get_game_environment()
        self.assertIn('runtimeKnown', result)
        self.assertFalse(result['runtimeKnown'])
        self.assertEqual(result['diagnostics'], {})

    def test_stopped_host_does_not_trigger_network(self):
        with patch.object(launcher, 'host_alive', return_value=False), \
                patch.object(launcher, 'local_open', side_effect=AssertionError('no host request')):
            result = self.api.get_game_environment()
        self.assertIn('runtimeKnown', result)
        self.assertFalse(result['runtimeKnown'])
        self.assertFalse(result['hostRunning'])

    def test_unavailable_status_reports_unknown_not_loaded(self):
        with patch.object(launcher, 'host_alive', return_value=True), \
                patch.object(launcher, 'local_open', side_effect=OSError('private error')):
            result = self.api.get_game_environment()
        self.assertTrue(result['hostRunning'])
        self.assertIn('runtimeKnown', result)
        self.assertFalse(result['runtimeKnown'])
        self.assertEqual(result['diagnostics'], {})



class LauncherSts2StatusTests(Sts2InstallFixture, unittest.TestCase):
    launcher = launcher

    def statuses(self):
        check = self.api.check()
        self.assertIsNone(check['error'], check)
        environment = self.api.get_game_environment()
        self.assertTrue(environment['ok'], environment)
        self.assertEqual(check['items']['mod']['ok'], environment['mod']['ok'])
        self.assertEqual(check['items']['mod']['text'], environment['mod']['text'])
        self.assertEqual(check['items']['mod']['missing'], environment['mod']['missing'])
        self.assertEqual(check['items']['game']['path'], environment['gamePath'])
        return check['items']['mod'], environment

    def test_active_ets2_does_not_report_installed_sts2_as_current_game(self):
        self.data['active'] = 'truck'
        self.data['games'].append({'id': 'truck', 'name': 'Truck', 'kind': 'ets2', 'enabled': True})
        (self.project / 'games.json').write_text(json.dumps(self.data), encoding='utf-8')
        before = self.snapshot()
        # Exercise the persisted active selection, not the fixture's get_games stub.
        with patch.object(self.api, 'get_games', self.launcher.Api.get_games.__get__(self.api)):
            check = self.api.check()
            environment = self.api.get_game_environment()
        self.assertIsNone(check['error'], check)
        self.assertTrue(environment['ok'], environment)
        self.assertEqual(environment['game']['kind'], 'ets2')
        self.assertEqual(environment['gamePath'], '')
        self.assertIsNone(environment['mod'])
        self.assertNotIn('game', check['items'])
        self.assertNotIn('mod', check['items'])
        self.assertEqual(self.process_calls, [])
        self.assertEqual(self.snapshot(), before)

    def test_game_store_normalizes_empty_or_unknown_active_before_status(self):
        tower = {'id': 'tower', 'name': 'Tower', 'kind': 'sts2', 'enabled': True}
        cases = (
            ({'active': '', 'games': [tower]}, 'tower', 'sts2'),
            ({'active': 'missing', 'games': [tower]}, 'tower', 'sts2'),
            ({'active': '', 'games': []}, 'sts2', 'sts2'),
        )
        get_games = self.launcher.Api.get_games.__get__(self.api)
        with patch.object(self.api, 'get_games', get_games):
            for payload, expected_id, expected_kind in cases:
                with self.subTest(payload=payload):
                    (self.project / 'games.json').write_text(json.dumps(payload), encoding='utf-8')
                    before = self.snapshot()
                    check = self.api.check()
                    environment = self.api.get_game_environment()
                    self.assertIsNone(check['error'], check)
                    self.assertTrue(environment['ok'], environment)
                    self.assertEqual(environment['game']['id'], expected_id)
                    self.assertEqual(environment['game']['kind'], expected_kind)
                    self.assertEqual(environment['gamePath'], str(self.game))
                    self.assertEqual(check['items']['game']['path'], str(self.game))
                    self.assertEqual(check['items']['mod'], environment['mod'])
                    self.assertFalse(environment['mod']['ok'])
                    self.assertIn('有更新', environment['mod']['text'])
                    self.assertEqual(self.snapshot(), before)

    def test_missing_static_assets_are_not_ready_even_when_dll_matches(self):
        shutil.copyfile(self.build, self.dll)
        (self.mods / 'STS2AIAgent.pck').unlink()
        self.manifest.unlink()
        before = self.snapshot()
        mod, environment = self.statuses()
        self.assertFalse(mod['ok'])
        self.assertEqual(mod['missing'], ['STS2AIAgent.pck', 'mod_manifest.json'])
        self.assertIn('缺少资源', mod['text'])
        self.assertFalse(self.api.install()['ok'])
        self.assertEqual(self.snapshot(), before)

    def test_both_manifest_names_report_real_version_not_mtime(self):
        shutil.copyfile(self.build, self.dll)
        for name in ('mod_manifest.json', 'mod_id.json'):
            with self.subTest(manifest=name):
                self.manifest.unlink()
                self.manifest = self.mods / name
                self.manifest.write_text('{"version":"7.8.9"}', encoding='utf-8')
                mod, environment = self.statuses()
                self.assertTrue(mod['ok'], mod)
                self.assertEqual(mod['missing'], [])
                self.assertIn('7.8.9', mod['text'])
                self.assertNotIn(str(self.dll.stat().st_mtime_ns), mod['text'])
                self.assertIn('已是最新', mod['text'])

    def test_no_build_not_installed_and_update_are_distinct(self):
        mod, _ = self.statuses()
        self.assertIn('有更新', mod['text'])
        self.build.unlink()
        mod, _ = self.statuses()
        self.assertFalse(mod['ok'])
        self.assertIn('无编译产物', mod['text'])
        self.build.write_bytes(b'new DLL')
        self.dll.unlink()
        mod, _ = self.statuses()
        self.assertFalse(mod['ok'])
        self.assertIn('未安装', mod['text'])
        self.assertTrue(self.api.install()['ok'])
        self.assertTrue(self.statuses()[0]['ok'])

    def test_invalid_manifest_does_not_use_timestamp_as_version(self):
        shutil.copyfile(self.build, self.dll)
        for content in ('not json', '[]', '{"version": {"invalid": true}}'):
            with self.subTest(content=content):
                self.manifest.write_text(content, encoding='utf-8')
                mod, _ = self.statuses()
                self.assertTrue(mod['ok'], mod)
                self.assertNotIn(str(self.dll.stat().st_mtime_ns), mod['text'])
                self.assertNotIn('invalid', mod['text'])

    def test_disabled_tool_is_not_executed_by_either_diagnostics_entry(self):
        (self.market / 'state.json').write_text('{"game-sts2":false}', encoding='utf-8')
        self.tool.write_text('from pathlib import Path\nPath(' + repr(str(self.marker)) + ').write_text("ran")\n', encoding='utf-8')
        before = self.snapshot()
        mod, _ = self.statuses()
        self.assertFalse(mod['ok'])
        self.assertIn('插件市场', mod['text'])
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.snapshot(), before)

    def test_bad_manual_path_reports_no_game_in_both_entries(self):
        self.settings.write_text(json.dumps({'paths': {'game': str(self.root / 'invalid-game')}}), encoding='utf-8')
        mod, environment = self.statuses()
        self.assertFalse(mod['ok'])
        self.assertEqual(environment['gamePath'], '')
        self.assertIn('游戏目录', mod['text'])

    def test_status_calls_installed_tool_not_launcher_hash_fallback(self):
        with self.tool.open('a', encoding='utf-8') as output:
            output.write('\n_original_status = status\n'
                         'def status(*, paths=None):\n'
                         '    result = _original_status(paths=paths)\n'
                         '    result["up_to_date"] = False\n'
                         '    return result\n')
        shutil.copyfile(self.build, self.dll)
        mod, _ = self.statuses()
        self.assertFalse(mod['ok'])
        self.assertIn('有更新', mod['text'])


if __name__ == '__main__':
    unittest.main()
