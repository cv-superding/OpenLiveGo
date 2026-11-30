"""Installed broken plugins remain visible without importing plugin code or real state."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from host import plugin_market
from host.plugins import PluginManager


class BrokenPluginFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'plugins'
        self.installed = self.root / 'installed'
        self.builtin = self.root / 'builtin'
        self.installed.mkdir(parents=True)
        self.builtin.mkdir()
        self.state = self.root / 'state.json'
        self.state.write_text(json.dumps({'missing-entry': True, 'broken-json': True}), encoding='utf-8')
        (self.root / 'catalog.json').write_text(json.dumps({'plugins': [
            {'id': 'missing-entry', 'name': 'Candidate entry', 'version': '9.0.0',
             'author': 'candidate', 'description': 'candidate', 'type': 'python',
             'download': 'https://example.invalid/missing-entry.zip'},
            {'id': 'broken-json', 'name': 'Candidate manifest', 'version': '8.0.0',
             'author': 'candidate', 'description': 'candidate', 'type': 'python',
             'download': 'https://example.invalid/broken-json.zip'},
        ]}), encoding='utf-8')
        missing = self.installed / 'missing-entry'
        missing.mkdir()
        (missing / 'plugin.json').write_text(json.dumps({
            'id': 'missing-entry', 'name': 'Actual entry', 'version': '1.0.0',
            'author': 'actual', 'description': 'actual', 'type': 'python', 'entry': 'plugin.py',
        }), encoding='utf-8')
        broken = self.installed / 'broken-json'
        broken.mkdir()
        (broken / 'plugin.json').write_text('{"id":"broken-json",', encoding='utf-8')
        self.patches = patch.multiple(
            plugin_market, PLUGINS=self.root, INSTALLED=self.installed,
            BUILTIN=self.builtin, CATALOG=self.root / 'catalog.json',
            REMOTE=self.root / 'remote_catalog.json', STATE=self.state)
        self.patches.start()
        self.addCleanup(self.patches.stop)


class BrokenVisibilityTests(BrokenPluginFixture):
    def test_market_keeps_broken_actual_distinct_from_candidate(self):
        items = {item['id']: item for item in plugin_market.catalog()['items']}
        missing = items['missing-entry']
        broken = items['broken-json']
        for item in (missing, broken):
            self.assertTrue(item['installed'])
            self.assertTrue(item['installedBroken'])
            self.assertEqual(item['installedStatus'], 'broken')
            self.assertEqual(item['installedError'], '插件清单损坏或入口文件缺失')
            self.assertIsNone(item['installedManifest'])
            self.assertTrue(item['enabled'])
        self.assertEqual(missing['version'], '9.0.0')
        self.assertEqual(missing['installedVersion'], '1.0.0')
        self.assertEqual(missing['installedType'], 'python')
        self.assertEqual(broken['version'], '8.0.0')
        self.assertEqual(broken['installedVersion'], '')
        self.assertEqual(broken['installedType'], '')
        self.assertIsNone(broken['installedApiVersion'])
        self.assertNotIn('example.invalid', missing['installedError'])

    def test_broken_can_be_disabled_reenable_is_rejected_and_uninstalled(self):
        disabled = plugin_market.set_enabled('missing-entry', False)
        self.assertTrue(disabled['ok'], disabled)
        self.assertFalse(json.loads(self.state.read_text(encoding='utf-8'))['missing-entry'])
        rejected = plugin_market.set_enabled('missing-entry', True)
        self.assertFalse(rejected['ok'], rejected)
        self.assertIn('损坏', rejected['message'])
        self.assertFalse(json.loads(self.state.read_text(encoding='utf-8'))['missing-entry'])
        removed = plugin_market.uninstall('missing-entry')
        self.assertTrue(removed['ok'], removed)
        self.assertFalse((self.installed / 'missing-entry').exists())

    def test_runtime_diagnostics_keep_broken_record_without_importing_it(self):
        hub = SimpleNamespace(status={})
        manager = PluginManager(hub=hub).load()
        states = {item['id']: item for item in hub.status['plugins']['items']}
        self.assertEqual(states['missing-entry']['status'], 'broken')
        self.assertEqual(states['broken-json']['status'], 'broken')
        self.assertEqual(states['missing-entry']['error'], '插件清单损坏或入口文件缺失')
        self.assertEqual(manager.plugins, [])

    def test_python_broken_manifest_changes_runtime_signature(self):
        first = plugin_market.runtime_signature()
        manifest = self.installed / 'broken-json' / 'plugin.json'
        manifest.write_text('{"id":"broken-json","broken":true,', encoding='utf-8')
        self.assertNotEqual(plugin_market.runtime_signature(), first)

    def test_broken_installed_only_packages_and_other_valid_packages_are_not_dropped(self):
        (self.root / 'catalog.json').write_text('{"plugins":[]}', encoding='utf-8')
        folder = self.installed / 'valid-other'
        folder.mkdir()
        (folder / 'plugin.json').write_text(json.dumps({
            'id': 'valid-other', 'type': 'python', 'entry': 'plugin.py', 'version': '2.0.0',
        }), encoding='utf-8')
        (folder / 'plugin.py').write_text('raise AssertionError("Never import in inventory")', encoding='utf-8')
        rows = {row['id']: row for row in plugin_market.catalog()['items']}
        self.assertEqual(set(rows), {'missing-entry', 'broken-json', 'valid-other'})
        self.assertTrue(rows['broken-json']['installedOnly'])
        self.assertTrue(rows['broken-json']['installedBroken'])
        self.assertEqual(rows['broken-json']['installedVersion'], '')
        self.assertFalse(rows['valid-other']['installedBroken'])
        self.assertEqual(rows['valid-other']['installedManifest']['version'], '2.0.0')

    def test_malformed_manifest_shapes_are_isolated_and_errors_are_fixed(self):
        folder = self.installed / 'bad-shape'
        folder.mkdir()
        valid = {'id': 'bad-shape', 'type': 'python', 'entry': 'plugin.py'}
        (folder / 'plugin.py').write_text('raise AssertionError("Do not import")', encoding='utf-8')
        variants = (b'\xff\xfe', b'[]',
                    json.dumps({**valid, 'id': 'wrong-id'}).encode(),
                    json.dumps({**valid, 'tags': 123}).encode(),
                    json.dumps({**valid, 'entry': '../private-token.py'}).encode())
        for raw in variants:
            with self.subTest(raw=raw[:60]):
                (folder / 'plugin.json').write_bytes(raw)
                row = next(row for row in plugin_market.catalog()['items'] if row['id'] == 'bad-shape')
                self.assertTrue(row['installed'])
                self.assertTrue(row['installedBroken'])
                self.assertEqual(row['installedError'], '插件清单损坏或入口文件缺失')
                self.assertNotIn('private-token', row['installedError'])
                self.assertNotIn(str(folder), row['installedError'])
                self.assertFalse(plugin_market.set_enabled('bad-shape', True)['ok'])
        (folder / 'plugin.json').unlink()
        self.assertIn('bad-shape', {row['id'] for row in plugin_market.installed_plugins()})

    def test_disabled_broken_runtime_record_keeps_error_without_becoming_executable(self):
        self.assertTrue(plugin_market.set_enabled('missing-entry', False)['ok'])
        manager = PluginManager().load()
        states = {row['id']: row for row in manager.snapshot()['items']}
        self.assertEqual(states['missing-entry']['status'], 'disabled')
        self.assertEqual(states['missing-entry']['error'], '插件清单损坏或入口文件缺失')
        self.assertEqual(plugin_market.enabled_plugins(), [])
        self.assertEqual(manager.plugins, [])

    def test_failed_disable_keeps_state_and_broken_uninstall_preserves_other_flags(self):
        before = self.state.read_bytes()
        with patch.object(plugin_market.os, 'replace', side_effect=PermissionError('private-token')):
            result = plugin_market.set_enabled('missing-entry', False)
        self.assertFalse(result['ok'])
        self.assertNotIn('private-token', result['message'])
        self.assertEqual(self.state.read_bytes(), before)
        self.assertTrue(plugin_market.uninstall('broken-json')['ok'])
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8')), {'missing-entry': True})
        row = next(row for row in plugin_market.catalog()['items'] if row['id'] == 'broken-json')
        self.assertFalse(row['installed'])
        self.assertIsNone(row['installedManifest'])

    def test_entry_repair_and_deletion_change_signature_but_import_cache_does_not(self):
        first = plugin_market.runtime_signature()
        entry = self.installed / 'missing-entry' / 'plugin.py'
        entry.write_text('def on_tick(now, ctx):\n    pass\n', encoding='utf-8')
        repaired = plugin_market.runtime_signature()
        self.assertNotEqual(repaired, first)
        row = next(row for row in plugin_market.catalog()['items'] if row['id'] == 'missing-entry')
        self.assertFalse(row['installedBroken'])
        cache = entry.parent / '__pycache__'
        cache.mkdir()
        (cache / 'plugin.pyc').write_bytes(b'not a plugin revision')
        self.assertEqual(plugin_market.runtime_signature(), repaired)
        entry.unlink()
        self.assertNotEqual(plugin_market.runtime_signature(), repaired)

    def test_candidate_type_never_masks_actual_host_package_or_changes_signature(self):
        before = plugin_market.runtime_signature()
        (self.root / 'catalog.json').write_text(json.dumps({'plugins': [{
            'id': 'missing-entry', 'version': '99.0.0', 'type': 'theme',
            'download': 'https://example.invalid/theme.zip',
        }]}), encoding='utf-8')
        row = next(row for row in plugin_market.catalog()['items'] if row['id'] == 'missing-entry')
        self.assertEqual(row['type'], 'theme')
        self.assertEqual(row['installedType'], 'python')
        self.assertEqual(row['consumer'], 'host')
        self.assertTrue(row['installedBroken'])
        self.assertEqual(plugin_market.runtime_signature(), before)


if __name__ == '__main__':
    unittest.main()
