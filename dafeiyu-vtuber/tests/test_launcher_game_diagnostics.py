"""Game page diagnostics use bounded host status, never direct game probes."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def test_sts2_missing_static_assets_are_not_ready_even_when_dll_matches(self):
        self.data['games'][0]['kind'] = 'sts2'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mods = root / 'mods'
            mods.mkdir()
            dll = mods / 'STS2AIAgent.dll'
            dll.write_bytes(b'same dll')
            with patch.object(launcher, 'host_alive', return_value=False), \
                    patch.object(launcher, 'find_game', return_value=root), \
                    patch.object(launcher, 'BUILD_DLL', dll):
                result = self.api.get_game_environment()
        self.assertFalse(result['mod']['ok'])
        self.assertIn('STS2AIAgent.pck', result['mod']['missing'])
        self.assertIn('mod_id.json', result['mod']['missing'])


if __name__ == '__main__':
    unittest.main()
