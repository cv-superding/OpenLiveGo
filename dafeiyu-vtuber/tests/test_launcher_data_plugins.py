"""Launcher data plugins use real manifests, isolated settings and mocked OS edges."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from host import plugin_market
from test_launcher_lifecycle import load_launcher

launcher = load_launcher()


class LauncherDataPluginTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.installed = self.root / 'installed'
        self.installed.mkdir()
        self.config = {'paths': {'obs': 'keep-this-path'}, 'server': {'port': 18765}}
        self.state = {'window': None, 'busy': False, 'lock': threading.Lock(),
                      'host_proc': None, 'host_mode': None}
        self.api = launcher.Api()
        for target, changes in (
            (plugin_market, dict(PLUGINS=self.root, BUILTIN=self.root / 'builtin',
                                 INSTALLED=self.installed, STATE=self.root / 'state.json',
                                 CATALOG=self.root / 'catalog.json', REMOTE=self.root / 'remote.json')),
            (launcher, dict(plugin_market=plugin_market, _state=self.state)),
        ):
            context = patch.multiple(target, **changes)
            context.start()
            self.addCleanup(context.stop)
        context = patch.object(launcher.launcher_paths, 'load_config', side_effect=lambda: dict(self.config))
        context.start()
        self.addCleanup(context.stop)
        def save(value):
            self.config = value
            return True
        context = patch.object(launcher.launcher_paths, 'save_config', side_effect=save)
        self.save = context.start()
        self.addCleanup(context.stop)
        context = patch.object(launcher, 'host_alive', return_value=False)
        self.health = context.start()
        self.addCleanup(context.stop)

    def call(self, name, *args):
        self.assertTrue(hasattr(self.api, name), name + ' is not implemented')
        return getattr(self.api, name)(*args)

    def install(self, plugin_id, kind, payload, enabled=True, **metadata):
        folder = self.installed / plugin_id
        folder.mkdir()
        manifest = {'id': plugin_id, 'name': plugin_id, 'version': '1.0.0',
                    'type': kind, 'file': kind + '.json', 'apiVersion': 1, **metadata}
        (folder / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
        (folder / (kind + '.json')).write_text(json.dumps(payload), encoding='utf-8')
        state = plugin_market._state()
        state[plugin_id] = enabled
        plugin_market._write_json(plugin_market.STATE, state)
        return folder

    def preset(self, **kwargs):
        return self.install('preset', 'startup', {'schema': 1, 'hostMode': 'preview',
                                                 'openObs': True, 'openPreview': True, **kwargs})

    def test_default_theme_does_not_write_configuration(self):
        result = self.call('get_launcher_theme')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['pluginId'], '')
        self.assertEqual(result['tokens']['surface'], '#ffffff')
        self.save.assert_not_called()

    def test_theme_preview_reads_installed_colors_without_saving(self):
        self.install('preview-theme', 'theme', {'schema': 1, 'tokens': {'accent': '#245bb9'}})
        result = self.call('preview_launcher_theme', 'preview-theme')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['tokens']['accent'], '#245bb9')
        self.save.assert_not_called()
        self.assertEqual(self.call('get_launcher_theme')['pluginId'], '')

    def test_theme_applies_without_replacing_other_configuration(self):
        self.install('theme', 'theme', {'schema': 1, 'tokens': {'accent': '#245bb9'}})
        result = self.call('set_launcher_theme', 'theme')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['tokens']['accent'], '#245bb9')
        self.assertEqual(self.config['paths'], {'obs': 'keep-this-path'})
        self.assertEqual(self.config['server'], {'port': 18765})
        restored = self.call('get_launcher_theme')
        self.assertEqual(restored['pluginId'], 'theme')
        self.call('set_launcher_theme', '')
        self.assertEqual(self.call('get_launcher_theme')['pluginId'], '')

    def test_disabled_missing_corrupt_and_incompatible_theme_fall_back(self):
        folder = self.install('theme', 'theme', {'schema': 1, 'tokens': {}})
        self.assertTrue(self.call('set_launcher_theme', 'theme')['ok'])
        plugin_market.set_enabled('theme', False)
        self.assertEqual(self.call('get_launcher_theme')['pluginId'], '')
        self.assertFalse(self.call('set_launcher_theme', 'theme')['ok'])
        plugin_market.set_enabled('theme', True)
        (folder / 'theme.json').write_text('{"schema":1,"tokens":{"text":"#ffffff"}}', encoding='utf-8')
        self.assertEqual(self.call('get_launcher_theme')['pluginId'], '')
        self.assertFalse(self.call('set_launcher_theme', 'theme')['ok'])

    def test_data_plugins_have_launcher_status_not_stopped_or_pending(self):
        self.install('theme', 'theme', {'schema': 1, 'tokens': {}})
        result = self.api.list_plugins()
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['items'][0]['runtimeStatus'], 'launcher')
        self.assertFalse(result['restartRequired'])

    def test_broken_data_plugin_reports_failure_even_when_host_is_stopped(self):
        folder = self.install('broken-theme', 'theme', {'schema': 1, 'tokens': {}})
        (folder / 'theme.json').unlink()
        result = self.api.list_plugins()
        self.assertTrue(result['ok'], result)
        item = next(row for row in result['items'] if row['id'] == 'broken-theme')
        self.assertTrue(item['installedBroken'])
        self.assertEqual(item['runtimeStatus'], 'failed')
        self.assertTrue(item['runtimeError'])

    def test_data_environment_setup_never_installs_base_or_plugin_dependencies(self):
        self.install('theme', 'theme', {'schema': 1, 'tokens': {}})
        with patch.object(self.api, '_install_dependencies') as install:
            result = self.api.setup_plugin_environment('theme')
        self.assertTrue(result['ok'], result)
        install.assert_not_called()

    def test_prepare_and_cancel_have_no_startup_side_effects(self):
        self.preset()
        with patch.object(self.api, '_start_host') as host, patch.object(self.api, '_open_obs') as obs, \
                patch.object(self.api, 'open_preview') as preview:
            plan = self.call('prepare_startup_plugin', 'preset')
            self.assertTrue(plan['ok'], plan)
            self.assertEqual([x['id'] for x in plan['steps']], ['host', 'obs', 'preview'])
            cancelled = self.call('run_startup_plugin', 'preset', plan['revision'], False)
            self.assertFalse(cancelled['ok'])
        host.assert_not_called()
        obs.assert_not_called()
        preview.assert_not_called()

    def test_confirmed_startup_holds_one_lock_and_reports_order(self):
        self.preset()
        calls = []
        def action(step, mode=None):
            self.assertTrue(self.state['busy'])
            calls.append(step)
            return {'ok': True, 'mode': mode, 'message': step}
        with patch.object(self.api, '_start_host', side_effect=lambda mode: action('host', mode)), \
                patch.object(self.api, '_open_obs', side_effect=lambda: action('obs')), \
                patch.object(self.api, 'open_preview', side_effect=lambda: action('preview')):
            plan = self.call('prepare_startup_plugin', 'preset')
            result = self.call('run_startup_plugin', 'preset', plan['revision'], True)
        self.assertTrue(result['ok'], result)
        self.assertEqual(calls, ['host', 'obs', 'preview'])
        self.assertFalse(self.state['busy'])
        self.assertEqual([x['id'] for x in result['completed']], calls)

    def test_changed_payload_requires_new_confirmation(self):
        folder = self.preset()
        plan = self.call('prepare_startup_plugin', 'preset')
        (folder / 'startup.json').write_text('{"schema":1,"hostMode":"live"}', encoding='utf-8')
        with patch.object(self.api, '_start_host') as host:
            result = self.call('run_startup_plugin', 'preset', plan['revision'], True)
        self.assertFalse(result['ok'])
        self.assertTrue(result['needsConfirmation'])
        host.assert_not_called()
        self.assertFalse(self.state['busy'])

    def test_preview_preset_does_not_reuse_or_replace_live_host(self):
        self.preset()
        self.health.return_value = True
        with patch.object(self.api, '_current_host_mode', return_value='live'), \
                patch.object(self.api, '_start_host') as host, patch.object(self.api, '_open_obs') as obs, \
                patch.object(self.api, '_stop_host') as stop:
            plan = self.call('prepare_startup_plugin', 'preset')
            self.assertFalse(plan['ok'])
        host.assert_not_called()
        obs.assert_not_called()
        stop.assert_not_called()

    def test_partial_failure_stops_following_actions_and_unlocks(self):
        self.preset()
        with patch.object(self.api, '_start_host', return_value={'ok': True, 'mode': 'preview'}), \
                patch.object(self.api, '_open_obs', return_value={'ok': False, 'message': 'fixture failure'}), \
                patch.object(self.api, 'open_preview') as preview:
            plan = self.call('prepare_startup_plugin', 'preset')
            result = self.call('run_startup_plugin', 'preset', plan['revision'], True)
        self.assertFalse(result['ok'])
        self.assertTrue(result['partial'])
        self.assertEqual([x['id'] for x in result['completed']], ['host'])
        self.assertEqual(result['failedStep'], 'obs')
        preview.assert_not_called()
        self.assertFalse(self.state['busy'])


if __name__ == '__main__':
    unittest.main()
