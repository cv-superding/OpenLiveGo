"""Game page diagnostics use bounded host status, never direct game probes."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from host.games import GameStore
from test_launcher_lifecycle import load_launcher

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
        payload = {'ok': True, 'game_diagnostics': {'kind': 'ats', 'online': True}}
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


class GameStoreSelectionTests(unittest.TestCase):
    """没有内置默认游戏：配置缺失/为空就是「还没配置游戏」，不会凭空造一个。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'games.json'
        self.tower = {'id': 'tower', 'name': 'Tower', 'kind': 'ets2', 'enabled': True}

    def write(self, payload):
        self.path.write_text(json.dumps(payload), encoding='utf-8')

    def test_empty_or_unknown_active_falls_back_to_first_game(self):
        for payload in ({'active': '', 'games': [self.tower]},
                        {'active': 'missing', 'games': [self.tower]},
                        {'active': 'tower', 'games': [self.tower]}):
            with self.subTest(payload=payload):
                self.write(payload)
                data = GameStore(self.path).read()
                self.assertEqual(data['active'], 'tower')
                self.assertEqual(data['games'][0]['kind'], 'ets2')
                self.assertEqual(GameStore(self.path).active_game()['id'], 'tower')

    def test_missing_or_empty_config_reports_no_games(self):
        self.assertEqual(GameStore(self.path).read(), {'active': '', 'games': []})
        self.assertEqual(GameStore(self.path).active_game(), {})
        self.write({'active': 'tower', 'games': []})
        self.assertEqual(GameStore(self.path).read(), {'active': '', 'games': []})
        self.assertEqual(GameStore(self.path).active_game(), {})

    def test_write_round_trips_and_accepts_no_games(self):
        store = GameStore(self.path)
        result = store.write({'active': 'tower', 'games': [self.tower]})
        self.assertTrue(result['ok'], result)
        self.assertEqual(store.read()['active'], 'tower')
        empty = store.write({'active': 'tower', 'games': []})
        self.assertTrue(empty['ok'], empty)
        self.assertEqual(store.read(), {'active': '', 'games': []})


if __name__ == '__main__':
    unittest.main()
