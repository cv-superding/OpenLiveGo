"""Independent data plugin review; all payloads, installs and state are temporary."""
import ast
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host import plugin_data, plugin_market as market
from host.plugins import PluginManager


class DataReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.installed = self.root / 'installed'
        self.builtin = self.root / 'builtin'
        self.installed.mkdir()
        self.builtin.mkdir()
        self.state = self.root / 'state.json'
        self.state.write_text('{}', encoding='utf-8')
        (self.root / 'catalog.json').write_text('{"plugins":[]}', encoding='utf-8')
        self.enterContext(patch.multiple(
            market, PLUGINS=self.root, INSTALLED=self.installed, BUILTIN=self.builtin,
            STATE=self.state, CATALOG=self.root / 'catalog.json', REMOTE=self.root / 'remote.json'))
        self.enterContext(patch.object(market, '_download', side_effect=AssertionError('No network')))
        self.enterContext(patch.object(PluginManager, '_load_python', side_effect=AssertionError('No code import')))
        self.enterContext(patch.object(PluginManager, '_load_game', side_effect=AssertionError('No code import')))

    def write_plugin(self, folder, kind):
        folder.mkdir()
        manifest = {'id': folder.name, 'name': 'Review fixture', 'version': '1.0.0',
                    'type': kind, 'file': 'payload.json', 'apiVersion': 1}
        (folder / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
        payload = {'schema': 1, 'tokens': {}} if kind == 'theme' else {'schema': 1, 'hostMode': 'preview'}
        (folder / 'payload.json').write_text(json.dumps(payload), encoding='utf-8')
        # Presence of unrelated code must not lead to execution, even if it is invalid Python.
        (folder / 'unused.py').write_text('not executable Python {', encoding='utf-8')
        return manifest

    def rows(self):
        return {item['id']: item for item in market.catalog()['items']}

    def launcher_api(self):
        # Compile only three inspected methods, never import the real launcher module.
        source = Path(__file__).resolve().parents[2] / 'launcher.py'
        tree = ast.parse(source.read_text(encoding='utf-8-sig'))
        api = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Api')
        names = {'_launcher_plugin', 'get_launcher_theme', 'preview_launcher_theme', '_startup_plan'}
        methods = [node for node in api.body if isinstance(node, ast.FunctionDef) and node.name in names]
        self.assertEqual(len(methods), 4)
        module = ast.Module(body=[ast.ClassDef(name='ReviewApi', bases=[], keywords=[],
                                              body=methods, decorator_list=[])], type_ignores=[])
        env = {'plugin_market': market, 'Path': Path,
               'launcher_paths': SimpleNamespace(load_config=lambda: {'appearance': {'theme': 'review-theme'}}),
               'host_alive': lambda: False}
        exec(compile(ast.fix_missing_locations(module), str(source), 'exec'), env)
        return env['ReviewApi']()

    def test_invalid_data_packages_stay_installed_and_never_enter_host_loaders(self):
        for kind in ('theme', 'startup'):
            folder = self.installed / ('review-' + kind)
            self.write_plugin(folder, kind)
            (folder / 'payload.json').write_text('{"schema":1,"unknown-private-token":true}', encoding='utf-8')
        self.state.write_text('{"review-theme":true,"review-startup":true}', encoding='utf-8')
        rows = self.rows()
        for kind in ('theme', 'startup'):
            row = rows['review-' + kind]
            self.assertTrue(row['installed'])
            self.assertTrue(row['installedBroken'])
            self.assertEqual(row['consumer'], 'launcher')
            self.assertEqual(row['installedType'], kind)
            self.assertNotIn('private-token', row['installedError'])
        manager = PluginManager().load()
        self.assertEqual(manager.plugins, [])
        self.assertEqual(manager.games, [])

    def test_valid_data_plugins_never_change_host_signature_or_host_hooks(self):
        before = market.runtime_signature()
        for kind in ('theme', 'startup'):
            folder = self.installed / ('review-' + kind)
            self.write_plugin(folder, kind)
        self.state.write_text('{"review-theme":true,"review-startup":true}', encoding='utf-8')
        self.assertEqual(market.runtime_signature(), before)
        manager = PluginManager().load()
        self.assertEqual(manager.plugins, [])
        self.assertEqual(manager.games, [])
        self.assertEqual(manager.personas, [])

    def test_installed_data_type_survives_missing_or_unparseable_manifest(self):
        before = market.runtime_signature()
        for kind in ('theme', 'startup'):
            plugin_id = 'review-' + kind
            source = self.builtin / plugin_id
            self.write_plugin(source, kind)
            (self.root / 'catalog.json').write_text(json.dumps({'plugins': [{'id': plugin_id, 'builtin': True}]}), encoding='utf-8')
            self.assertTrue(market.install(plugin_id)['ok'])
            self.assertEqual(market.runtime_signature(), before)
            folder = self.installed / plugin_id
            (folder / 'plugin.json').write_bytes(b'{"private_token": INVALID')
            self.assertEqual(market.runtime_signature(), before)
            row = self.rows()[plugin_id]
            self.assertTrue(row['installedBroken'])
            self.assertEqual(row['installedType'], kind)
            self.assertEqual(row['consumer'], 'launcher')
            self.assertFalse(market.set_enabled(plugin_id, True)['ok'])
            disabled = market.set_enabled(plugin_id, False)
            self.assertTrue(disabled['ok'], disabled)
            self.assertFalse(disabled['restartRequired'])
            self.assertEqual(market.runtime_signature(), before)
            (folder / 'plugin.json').unlink()
            self.assertEqual(market.runtime_signature(), before)
            removed = market.uninstall(plugin_id)
            self.assertTrue(removed['ok'], removed)
            self.assertFalse(removed['restartRequired'])
            self.assertEqual(market.runtime_signature(), before)

    def test_broken_payload_cannot_be_enabled_but_can_be_disabled_without_restart(self):
        folder = self.installed / 'review-theme'
        self.write_plugin(folder, 'theme')
        self.state.write_text('{"review-theme":true}', encoding='utf-8')
        (folder / 'payload.json').unlink()
        self.assertFalse(market.set_enabled('review-theme', True)['ok'])
        result = market.set_enabled('review-theme', False)
        self.assertTrue(result['ok'], result)
        self.assertFalse(result['restartRequired'])
        self.assertFalse(json.loads(self.state.read_text())['review-theme'])

    def test_theme_fallback_and_startup_rejection_survive_broken_inventory_records(self):
        api = self.launcher_api()
        for kind in ('theme', 'startup'):
            folder = self.installed / ('review-' + kind)
            self.write_plugin(folder, kind)
            (folder / 'payload.json').write_text('not-json', encoding='utf-8')
        self.state.write_text('{"review-theme":true,"review-startup":true}', encoding='utf-8')
        self.assertEqual(len(market.installed_plugins()), 2)
        theme = api.get_launcher_theme()
        self.assertTrue(theme['ok'])
        self.assertTrue(theme['fallback'])
        self.assertEqual(theme['tokens'], plugin_data.DEFAULT_TOKENS)
        self.assertFalse(api.preview_launcher_theme('review-theme')['ok'])
        with self.assertRaises(ValueError):
            api._startup_plan('review-startup')

    def test_payload_review_rejects_code_duplicates_oversize_and_bad_shapes(self):
        for kind in ('theme', 'startup'):
            folder = self.installed / ('review-' + kind)
            manifest = self.write_plugin(folder, kind)
            for raw in (b'[]', b'\xff\xfe', b' ' * 32769,
                        b'{"schema":1,"schema":2}', b'{"schema":true}',
                        b'{"schema":1,"command":"run"}'):
                (folder / 'payload.json').write_bytes(raw)
                with self.subTest(kind=kind, raw=raw[:40]), self.assertRaises(ValueError):
                    plugin_data.read_payload(folder, manifest)
            self.assertIsNone(market.read_manifest(folder))

    def test_payload_review_blocks_paths_and_executable_declarations(self):
        folder = self.installed / 'review-theme'
        manifest = self.write_plugin(folder, 'theme')
        for file in ('../payload.json', '/payload.json', 'C:/payload.json', 'unused.py'):
            with self.subTest(file=file), self.assertRaises(ValueError):
                plugin_data.read_payload(folder, {**manifest, 'file': file})
        for extra in ({'entry': 'unused.py'}, {'requirements': ['requests']}, {'permissions': ['speak']}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                plugin_data.read_payload(folder, {**manifest, **extra})


if __name__ == '__main__':
    unittest.main()
