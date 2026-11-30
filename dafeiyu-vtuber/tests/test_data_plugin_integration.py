"""Exercise real marketplace transactions and runtime isolation for launcher data."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host import plugin_market
from host.plugins import PluginManager


class DataPluginIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.builtin = self.root / 'builtin'
        self.installed = self.root / 'installed'
        self.builtin.mkdir()
        self.installed.mkdir()
        p = patch.multiple(plugin_market, PLUGINS=self.root, BUILTIN=self.builtin,
                           INSTALLED=self.installed, CATALOG=self.root / 'catalog.json',
                           STATE=self.root / 'state.json', REMOTE=self.root / 'remote.json')
        p.start()
        self.addCleanup(p.stop)
        self.catalog = []

    def add(self, plugin_id, kind, payload, **extra):
        folder = self.builtin / plugin_id
        folder.mkdir()
        manifest = {'id': plugin_id, 'name': plugin_id, 'version': '1.0.0',
                    'type': kind, 'file': kind + '.json', 'apiVersion': 1, **extra}
        (folder / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
        (folder / (kind + '.json')).write_text(json.dumps(payload), encoding='utf-8')
        self.catalog.append({'id': plugin_id, 'builtin': True})
        (self.root / 'catalog.json').write_text(json.dumps({'plugins': self.catalog}), encoding='utf-8')
        return folder

    def test_theme_and_startup_install_without_host_restart(self):
        for plugin_id, kind, payload in (
            ('test-theme', 'theme', {'schema': 1, 'tokens': {}}),
            ('test-startup', 'startup', {'schema': 1, 'hostMode': 'preview'}),
        ):
            with self.subTest(kind=kind):
                self.add(plugin_id, kind, payload)
                result = plugin_market.install(plugin_id)
                self.assertTrue(result['ok'], result)
                self.assertFalse(result['restartRequired'])
                item = next(x for x in plugin_market.catalog()['items'] if x['id'] == plugin_id)
                self.assertTrue(item['enabled'])
                self.assertEqual(item['installedType'], kind)
                self.assertEqual(item['consumer'], 'launcher')
                for enabled in (False, True):
                    change = plugin_market.set_enabled(plugin_id, enabled)
                    self.assertTrue(change['ok'], change)
                    self.assertFalse(change['restartRequired'])
                removed = plugin_market.uninstall(plugin_id)
                self.assertTrue(removed['ok'])
                self.assertFalse(removed['restartRequired'])

    def test_data_install_and_toggle_do_not_change_host_runtime_signature(self):
        before = plugin_market.runtime_signature()
        self.add('theme', 'theme', {'schema': 1, 'tokens': {}})
        result = plugin_market.install('theme')
        self.assertTrue(result['ok'], result)
        self.assertEqual(plugin_market.runtime_signature(), before)
        plugin_market.set_enabled('theme', False)
        self.assertEqual(plugin_market.runtime_signature(), before)

    def test_runtime_never_imports_or_reports_launcher_data(self):
        for kind in ('theme', 'startup'):
            payload = {'schema': 1, 'tokens': {}} if kind == 'theme' else {'schema': 1, 'openObs': True}
            folder = self.add(kind, kind, payload)
            (folder / 'plugin.py').write_text('raise AssertionError("data must not execute")', encoding='utf-8')
            result = plugin_market.install(kind)
            self.assertTrue(result['ok'], result)
        hub = SimpleNamespace(status={})
        manager = PluginManager(hub=hub).load()
        self.assertEqual(manager.plugins, [])
        self.assertEqual(manager.games, [])
        self.assertEqual(manager.persona_text(), '')
        self.assertEqual(manager.snapshot()['items'], [])

    def test_invalid_payload_is_rejected_before_replacing_installed_theme(self):
        folder = self.add('theme', 'theme', {'schema': 1, 'tokens': {}})
        first = plugin_market.install('theme')
        self.assertTrue(first['ok'], first)
        original = (self.installed / 'theme' / 'theme.json').read_bytes()
        (folder / 'theme.json').write_text('{"schema":1,"tokens":{},"script":"oops"}', encoding='utf-8')
        result = plugin_market.install('theme', force=True)
        self.assertFalse(result['ok'])
        self.assertEqual((self.installed / 'theme' / 'theme.json').read_bytes(), original)

    def test_data_manifest_cannot_smuggle_python_dependencies_or_entry(self):
        for index, extra in enumerate(({'entry': 'plugin.py'}, {'requirements': ['requests']},
                                       {'permissions': ['status']})):
            with self.subTest(extra=extra):
                folder = self.add('bad-' + str(index), 'theme', {'schema': 1, 'tokens': {}}, **extra)
                (folder / 'plugin.py').write_text('raise AssertionError("no")', encoding='utf-8')
                self.assertIsNone(plugin_market.read_manifest(folder))


if __name__ == '__main__':
    unittest.main()
