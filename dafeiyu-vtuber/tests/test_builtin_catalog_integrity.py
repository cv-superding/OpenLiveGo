"""Builtin discovery and newly integrated market pairs; isolated installation only.

Run from dafeiyu-vtuber with the existing backend environment. No user settings,
network, real host, OBS, pip, or source-market build is used. Set
DAFEIYU_MARKET_ROOT to test pairs against another market checkout.
"""
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host import plugin_data, plugin_market
from host.plugins import PluginManager

ROOT = Path(__file__).resolve().parents[2]
BUILTIN = ROOT / 'plugins' / 'builtin'
CATALOG = ROOT / 'plugins' / 'catalog.json'
MARKET = Path(os.environ.get('DAFEIYU_MARKET_ROOT',
                            'F:/Code/Qoder-CN-Project/DaFeiYu-Live-Plugin-market'))
# Pair only the new integrations owned by this task, not unrelated legacy edits.
PAIRS = {
    'game-ets2': 'games', 'game-ats': 'games', 'game-minecraft': 'games',
    'stream-welcome': 'general', 'chat-milestones': 'general', 'break-reminder': 'general',
    'theme-default': 'themes', 'theme-dark': 'themes', 'theme-forest': 'themes',
    'theme-high-contrast': 'themes', 'startup-preview': 'startup',
    'startup-live-preview': 'startup', 'startup-radio': 'startup',
}
DATA_IDS = {key for key, category in PAIRS.items() if category in ('themes', 'startup')}


def builtin_folders():
    return {folder.name: folder for folder in BUILTIN.iterdir()
            if folder.is_dir() and not folder.name.startswith('.')
            and (folder / 'plugin.json').is_file()}


def package_bytes(folder):
    # Generated interpreter caches are not package source or release assets.
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob('*')
            if path.is_file() and '__pycache__' not in path.parts
            and path.suffix.lower() not in ('.pyc', '.pyo')}


class BuiltinCatalogIntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.installed = self.root / 'installed'
        self.installed.mkdir()
        context = patch.multiple(
            plugin_market, PLUGINS=self.root, BUILTIN=BUILTIN,
            INSTALLED=self.installed, CATALOG=CATALOG,
            STATE=self.root / 'state.json', REMOTE=self.root / 'remote_catalog.json')
        context.start()
        self.addCleanup(context.stop)

    def test_catalog_indexes_exactly_existing_builtin_directories(self):
        body = json.loads(CATALOG.read_text(encoding='utf-8'))
        self.assertEqual(body['schema'], 1)
        rows = body['plugins']
        ids = [row['id'] for row in rows]
        self.assertEqual(len(ids), len(set(ids)), 'duplicate builtin IDs')
        self.assertTrue(all(row.get('builtin') is True for row in rows))
        self.assertEqual(set(ids), set(builtin_folders()),
                         'catalog must cover actual folders, not absent or stale hardcoded packages')

    def test_real_market_discovers_all_builtins_without_installing_or_enabling(self):
        data = plugin_market.catalog(include_remote=False)
        self.assertTrue(data['ok'], data)
        items = {item['id']: item for item in data['items']}
        self.assertEqual(set(items), set(builtin_folders()))
        for plugin_id, item in items.items():
            with self.subTest(plugin_id=plugin_id):
                self.assertFalse(item['installed'])
                self.assertFalse(item['enabled'])
        self.assertEqual(list(self.installed.iterdir()), [])
        self.assertFalse((self.root / 'state.json').exists())

    def test_new_game_stream_and_data_packages_are_discoverable_candidates(self):
        data = plugin_market.catalog(include_remote=False)
        self.assertTrue(data['ok'], data)
        items = {item['id']: item for item in data['items']}
        for plugin_id, category in PAIRS.items():
            with self.subTest(plugin_id=plugin_id):
                self.assertIn(plugin_id, items)
                expected_type = {'games': 'game', 'general': 'python',
                                 'themes': 'theme', 'startup': 'startup'}[category]
                self.assertEqual(items[plugin_id]['type'], expected_type)

    def test_new_integrations_match_market_package_bytes(self):
        if not (MARKET / 'plugins').is_dir():
            self.skipTest('set DAFEIYU_MARKET_ROOT to a local market checkout for pairing checks')
        for plugin_id, category in PAIRS.items():
            with self.subTest(plugin_id=plugin_id):
                source = MARKET / 'plugins' / category / plugin_id
                target = BUILTIN / plugin_id
                self.assertTrue((source / 'plugin.json').is_file(), str(source))
                self.assertTrue((target / 'plugin.json').is_file(), str(target))
                self.assertEqual(package_bytes(target), package_bytes(source))

    def install_data(self):
        for plugin_id in sorted(DATA_IDS):
            result = plugin_market.install(plugin_id)
            self.assertTrue(result['ok'], result)
            self.assertFalse(result['restartRequired'])

    def test_all_seven_data_packages_validate_without_executable_declarations(self):
        for plugin_id in sorted(DATA_IDS):
            with self.subTest(plugin_id=plugin_id):
                folder = BUILTIN / plugin_id
                manifest = plugin_market.read_manifest(folder)
                self.assertIsInstance(manifest, dict, str(folder))
                self.assertEqual(manifest['id'], plugin_id)
                for field in ('entry', 'permissions', 'requirements'):
                    self.assertFalse(manifest.get(field), field)
                self.assertEqual(plugin_data.read_payload(folder, manifest)['schema'], 1)

    def test_installed_data_never_enters_host_import_or_runtime_signature(self):
        before = plugin_market.runtime_signature()
        self.install_data()
        self.assertEqual(len(plugin_market.installed_plugins()), 7)
        self.assertEqual(plugin_market.runtime_signature(), before)
        for folder in self.installed.iterdir():
            (folder / 'plugin.py').write_text(
                'raise AssertionError("declarative data must never execute")\n', encoding='utf-8')
        hub = SimpleNamespace(status={})
        with patch('host.plugins.importlib.util.spec_from_file_location',
                   side_effect=AssertionError('data attempted Python import')):
            manager = PluginManager(hub=hub).load()
        self.assertEqual(manager.plugins, [])
        self.assertEqual(manager.games, [])
        self.assertEqual(manager.persona_text(), '')
        self.assertEqual(manager.snapshot()['items'], [])

    def test_data_environment_setup_does_not_reach_pip(self):
        # Loader guards import-time host port/config reads; all assets stay temporary.
        from test_launcher_lifecycle import load_launcher
        launcher = load_launcher()
        self.install_data()
        with patch.object(launcher, 'plugin_market', plugin_market), \
                patch.object(launcher, 'host_alive', return_value=False), \
                patch.object(launcher, '_state', {'lock': threading.Lock(), 'busy': False}), \
                patch.object(launcher.launcher_paths, 'load_config',
                             side_effect=AssertionError('data setup must not read settings')):
            api = launcher.Api()
            with patch.object(api, '_install_dependencies',
                              side_effect=AssertionError('data attempted pip installation')) as pip:
                for plugin_id in sorted(DATA_IDS):
                    with self.subTest(plugin_id=plugin_id):
                        result = api.setup_plugin_environment(plugin_id)
                        self.assertTrue(result['ok'], result)
                        self.assertFalse(result['restartRequired'])
                pip.assert_not_called()


if __name__ == '__main__':
    unittest.main()
