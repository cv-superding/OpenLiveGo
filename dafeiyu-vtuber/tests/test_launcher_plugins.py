"""Plugin launcher bridge regressions; no real processes, dialogs or plugin execution."""

import io
import json
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

from test_launcher_lifecycle import load_launcher


launcher = load_launcher()


class LauncherPluginTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.api = launcher.Api()
        self.market = types.SimpleNamespace(
            catalog=Mock(return_value={'ok': True, 'items': [
                {'id': 'one', 'installed': True, 'enabled': True},
                {'id': 'two', 'installed': True, 'enabled': True}]}),
            runtime_signature=Mock(return_value='current'),
            installed_plugins=Mock(return_value=[]),
            compatibility=Mock(return_value={'compatible': True, 'compatibilityReason': ''}),
            refresh_local=Mock(return_value={'ok': True, 'sourceKind': 'local'}),
            install=Mock(return_value={'ok': True, 'restartRequired': True}),
            plugin_requirements=Mock(return_value=[]),
        )
        self.state = {'window': None, 'busy': False, 'lock': threading.Lock(),
                      'host_proc': None, 'host_mode': None}
        for name, value in (('BASE', self.root), ('PROJECT', self.root / 'host'),
                            ('plugin_market', self.market), ('_state', self.state)):
            ctx = patch.object(launcher, name, value)
            ctx.start()
            self.addCleanup(ctx.stop)
        ctx = patch.object(launcher, 'host_alive', return_value=False)
        self.health = ctx.start()
        self.addCleanup(ctx.stop)

    def snapshot(self, signature='current'):
        self.health.return_value = True
        payload = {'ok': True, 'plugins': {'signature': signature, 'items': [
            {'id': 'one', 'status': 'loaded'},
            {'id': 'two', 'status': 'failed', 'error': '入口文件加载失败'}]}}
        return patch.object(launcher, 'local_open',
                            side_effect=lambda *a, **kw: io.BytesIO(json.dumps(payload).encode()))

    def test_running_diagnostics_do_not_treat_enabled_as_loaded(self):
        with self.snapshot():
            result = self.api.list_plugins()
        self.assertFalse(result['restartRequired'])
        self.assertEqual(result['items'][0]['runtimeStatus'], 'loaded')
        self.assertEqual(result['items'][1]['runtimeStatus'], 'failed')
        self.assertEqual(result['items'][1]['runtimeError'], '入口文件加载失败')

    def test_changed_install_requires_restart_even_after_new_launcher_instance(self):
        with self.snapshot('before-install'):
            result = launcher.Api().list_plugins()
        self.assertTrue(result['restartRequired'])
        self.assertEqual(result['items'][0]['runtimeStatus'], 'pending')

    def test_stopped_host_is_not_reported_as_loaded(self):
        result = self.api.list_plugins()
        self.assertFalse(result['hostRunning'])
        self.assertFalse(result['restartRequired'])
        self.assertEqual(result['items'][0]['runtimeStatus'], 'stopped')

    def test_runtime_probe_failure_is_not_reported_as_loaded(self):
        self.health.return_value = True
        with patch.object(launcher, 'local_open', side_effect=OSError('fixture')):
            result = self.api.list_plugins()
        self.assertEqual(result['items'][0]['runtimeStatus'], 'unknown')
        self.assertFalse(result['runtimeKnown'])

    def test_plugin_mutation_respects_host_action_lock(self):
        self.state['busy'] = True
        result = self.api.install_plugin('one')
        self.assertFalse(result['ok'])
        self.market.install.assert_not_called()

    def test_plugin_exception_becomes_failure_and_unlocks(self):
        self.market.install.side_effect = ValueError('插件 ID 不合法')
        with patch.object(self.api, '_network_opener', return_value=object()):
            result = self.api.install_plugin('bad')
        self.assertFalse(result['ok'])
        self.assertFalse(self.state['busy'])

    def test_uninstalled_plugin_dependency_setup_does_not_run_pip(self):
        with patch.object(self.api, '_install_dependencies') as install:
            result = self.api.setup_plugin_environment('missing')
        self.assertFalse(result['ok'])
        install.assert_not_called()
        self.assertFalse(self.state['busy'])

    def test_game_registry_uses_actual_installed_manifest(self):
        self.market.installed_plugins.return_value = [{
            'id': 'game-one', 'enabled': False, 'path': str(self.root),
            'manifest': {'id': 'game-one', 'type': 'game', 'version': '1.2.0',
                         'name': 'Installed Game', 'game': {'kind': 'fixture'}}}]
        self.market.catalog.return_value = {'ok': True, 'items': [{
            'id': 'game-one', 'installed': True, 'type': 'persona',
            'version': '9.0.0', 'game': {'kind': 'wrong-candidate'}}]}
        kinds = self.api._installed_game_kinds()
        self.assertEqual(list(kinds), ['fixture'])
        self.assertEqual(kinds['fixture']['version'], '1.2.0')
        self.assertFalse(kinds['fixture']['enabled'])

    def test_duplicate_game_kind_uses_first_deterministic_plugin(self):
        self.market.installed_plugins.return_value = [
            {'id': ident, 'enabled': True, 'manifest': {
                'id': ident, 'type': 'game', 'version': '1.0',
                'game': {'kind': 'fixture', 'name': ident}}}
            for ident in ('a-plugin', 'z-plugin')]
        self.assertEqual(self.api._installed_game_kinds()['fixture']['pluginId'], 'a-plugin')

    def test_local_source_selection_has_explicit_cancel_and_preserves_source(self):
        window = types.SimpleNamespace(create_file_dialog=Mock(return_value=None))
        self.state['window'] = window
        with patch.object(launcher.webview, 'FOLDER_DIALOG', 1, create=True):
            result = self.api.choose_plugin_source()
        self.assertTrue(result['cancelled'])
        self.market.refresh_local.assert_not_called()

    def test_local_source_selection_passes_exact_selected_directory(self):
        window = types.SimpleNamespace(create_file_dialog=Mock(return_value=[str(self.root)]))
        self.state['window'] = window
        with patch.object(launcher.webview, 'FOLDER_DIALOG', 1, create=True):
            result = self.api.choose_plugin_source()
        self.assertTrue(result['ok'])
        self.market.refresh_local.assert_called_once_with(str(self.root))

    def test_mod_config_tool_loads_from_actual_plugin_root_and_receives_paths(self):
        self.market.INSTALLED = self.root / 'plugin-root' / 'installed'
        self.market.BUILTIN = self.root / 'plugin-root' / 'builtin'
        folder = self.market.INSTALLED / 'game-sts2'
        folder.mkdir(parents=True)
        (folder / 'modconfig.py').write_text(
            'received = None\n'
            'def configure(*, host_root, settings_path):\n'
            '    global received\n'
            '    received = (host_root, settings_path)\n', encoding='utf-8')
        self.market.read_manifest = Mock(return_value={'id': 'game-sts2', 'type': 'game',
                                                       'game': {'kind': 'sts2'}})
        self.market.installed_plugins.return_value = [{'id': 'game-sts2', 'enabled': True}]
        config = self.root / 'settings.json'
        with patch.object(launcher.launcher_paths, 'CONFIG_PATH', config):
            module = self.api._modconfig_module()
        self.assertIsNotNone(module)
        self.assertEqual(module.received, (self.root, config))

    def test_open_plugin_directory_uses_market_root(self):
        expected = self.root / 'actual-plugins'
        self.market.PLUGINS = expected
        with patch.object(launcher.os, 'startfile', create=True), \
                patch.object(launcher.subprocess, 'Popen'):
            result = self.api.open_plugin_dir()
        self.assertTrue(result['ok'], result)
        self.assertTrue(expected.is_dir())
        self.assertFalse((self.root / 'plugins').exists())

    def test_refresh_local_source_uses_saved_directory(self):
        self.market.catalog.return_value = {'ok': True, 'items': [],
                                            'sourceKind': 'local', 'localSource': str(self.root)}
        self.assertTrue(self.api.refresh_local_plugin_source()['ok'])
        self.market.refresh_local.assert_called_once_with(str(self.root))


if __name__ == '__main__':
    unittest.main()
