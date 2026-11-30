"""Runtime-only regression tests; all executable plugins are temporary fixtures."""
import asyncio
import ast
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from host import plugin_market
from host.config import ROOT
from host.game_api import GameContext
from host.plugins import PluginManager


class PluginRuntimeStateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.items = []
        self.hub = SimpleNamespace(status={})
        self.signature = patch.object(plugin_market, 'runtime_signature', return_value='startup-state', create=True)
        self.signature_mock = self.signature.start()
        self.addCleanup(self.signature.stop)
        installed = patch.object(plugin_market, 'installed_plugins', side_effect=lambda: list(self.items), create=True)
        installed.start()
        self.addCleanup(installed.stop)
        compat = patch.object(plugin_market, 'compatibility', side_effect=lambda manifest: {
            'compatible': type(manifest.get('apiVersion', 1)) is int and manifest.get('apiVersion', 1) == 1,
            'compatibilityReason': 'Unsupported plugin API',
        }, create=True)
        compat.start()
        self.addCleanup(compat.stop)
        # No accidental reads of actual installed plugins, catalog, or user settings.
        old_loader = patch.object(plugin_market, 'enabled_plugins', side_effect=AssertionError('legacy enumeration'))
        old_loader.start()
        self.addCleanup(old_loader.stop)
        catalog = patch.object(plugin_market, 'catalog', side_effect=AssertionError('catalog is not runtime truth'))
        catalog.start()
        self.addCleanup(catalog.stop)

    def add_plugin(self, plugin_id, code='def on_tick(now, ctx):\n    pass\n', *, enabled=True, **metadata):
        folder = self.root / plugin_id
        folder.mkdir()
        manifest = {'id': plugin_id, 'type': 'python', 'entry': 'plugin.py', 'version': '1.0', **metadata}
        (folder / 'plugin.py').write_text(code, encoding='utf-8')
        (folder / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
        item = {'path': str(folder), 'manifest': manifest, 'enabled': enabled}
        self.items.append(item)
        return item

    def states(self):
        return {item['id']: item for item in self.hub.status['plugins']['items']}

    async def test_installed_manifest_is_runtime_truth_and_snapshot_is_frozen(self):
        self.add_plugin('actual-installed', permissions=[], version='1.0-installed')
        manager = PluginManager(hub=self.hub).load()
        self.assertEqual(manager.plugins[0]['manifest']['version'], '1.0-installed')
        self.assertTrue(manager.plugins[0]['ctx'].restricted)
        self.assertEqual(self.hub.status['plugins'], {
            'signature': 'startup-state', 'items': [{'id': 'actual-installed', 'status': 'loaded'}],
        })
        self.items.clear()
        self.signature_mock.return_value = 'changed-on-disk'
        self.assertIs(manager.load(), manager)  # No hot reload in this runtime.
        await manager.on_tick()
        self.assertEqual(self.hub.status['plugins']['signature'], 'startup-state')
        self.assertEqual(self.states()['actual-installed']['status'], 'loaded')
        self.signature_mock.assert_called_once_with()

    async def test_disabled_and_unsupported_plugins_never_execute(self):
        self.add_plugin('disabled', 'raise AssertionError("must not run")', enabled=False)
        self.add_plugin('future', 'raise AssertionError("must not run")', apiVersion=2)
        self.add_plugin('default-api')
        self.add_plugin('explicit-api', apiVersion=1)
        manager = PluginManager(hub=self.hub).load()
        self.assertEqual([p['id'] for p in manager.plugins], ['default-api', 'explicit-api'])
        self.assertEqual(self.states()['disabled']['status'], 'disabled')
        self.assertEqual(self.states()['future']['status'], 'failed')
        self.assertIn('API', self.states()['future']['error'])

    async def test_failed_plugin_isolated_and_errors_do_not_disclose_exception_body(self):
        self.add_plugin('broken', 'raise RuntimeError("api_key=private-token https://private.example/test")')
        self.add_plugin('good')
        with self.assertLogs('host.plugins', level='WARNING') as logs:
            manager = PluginManager(hub=self.hub).load()
        self.assertEqual([p['id'] for p in manager.plugins], ['good'])
        self.assertEqual(self.states()['broken']['status'], 'failed')
        public = json.dumps(self.hub.status) + '\n'.join(logs.output)
        self.assertNotIn('private-token', public)
        self.assertNotIn('private.example', public)
        self.assertLess(len(self.states()['broken']['error']), 160)

    async def test_duplicate_game_kind_rejects_later_sorted_id_before_import(self):
        self.add_plugin('z-later', 'raise AssertionError("duplicate must not execute")',
                        type='game', game={'kind': 'same', 'name': 'wrong'})
        self.add_plugin('a-first', 'def create_game(ctx):\n    return "first"\n',
                        type='game', game={'kind': 'same', 'name': 'first'})
        manager = PluginManager(hub=self.hub).load()
        self.assertEqual(manager.game_kinds()['same']['plugin'], 'a-first')
        self.assertEqual(manager.create_game('same', None), 'first')
        self.assertEqual(self.states()['z-later']['status'], 'failed')
        self.assertIn('kind', self.states()['z-later']['error'])
        self.assertEqual(len(manager.games), 1)

    async def test_sync_hook_returning_awaitable_is_awaited_on_same_thread(self):
        self.add_plugin('awaitable', '''import threading
async def finish(ctx):
    ctx.status['awaited_thread'] = threading.get_ident()
def on_tick(now, ctx):
    ctx.status['sync_thread'] = threading.get_ident()
    return finish(ctx)
''')
        manager = PluginManager(hub=self.hub).load()
        await manager.on_tick()
        self.assertEqual(self.hub.status.get('awaited_thread'), threading.get_ident())
        self.assertEqual(self.hub.status.get('sync_thread'), threading.get_ident())

    async def test_hook_failure_and_timeout_are_reported_without_breaking_next_plugin(self):
        self.add_plugin('a-failed', 'def on_tick(now, ctx):\n    raise RuntimeError("private-token")\n')
        self.add_plugin('b-timeout', 'import asyncio\nasync def on_tick(now, ctx):\n    await asyncio.sleep(10)\n')
        self.add_plugin('c-good', 'def on_tick(now, ctx):\n    ctx.status["good_called"] = True\n')
        manager = PluginManager(hub=self.hub, timeout=0.01).load()
        await manager.on_tick()
        self.assertTrue(self.hub.status['good_called'])
        self.assertEqual(self.states()['a-failed']['status'], 'failed')
        self.assertEqual(self.states()['b-timeout']['status'], 'failed')
        self.assertEqual(self.states()['c-good']['status'], 'loaded')
        self.assertNotIn('private-token', json.dumps(self.hub.status))
        self.assertEqual(self.hub.status['plugins']['signature'], 'startup-state')

    async def test_persona_path_cannot_escape_installed_folder(self):
        (self.root / 'outside.txt').write_text('private persona', encoding='utf-8')
        self.add_plugin('escape', type='persona', file='../outside.txt')
        manager = PluginManager(hub=self.hub).load()
        self.assertEqual(manager.persona_text(), '')
        self.assertEqual(self.states()['escape']['status'], 'failed')

    async def test_empty_python_plugin_and_invalid_game_factory_have_diagnostics(self):
        self.add_plugin('empty', '# no hooks\n')
        self.add_plugin('bad-game', '# no factory\n', type='game', game={'kind': 'bad'})
        manager = PluginManager(hub=self.hub).load()
        self.assertEqual(manager.game_kinds(), {})
        self.assertEqual(self.states()['empty']['status'], 'failed')
        self.assertEqual(self.states()['bad-game']['status'], 'failed')

    async def test_factory_failure_updates_diagnostics_and_is_isolated(self):
        self.add_plugin('factory-failed', 'def create_game(ctx):\n    raise RuntimeError("private-token")\n',
                        type='game', game={'kind': 'broken'})
        self.add_plugin('healthy-game', 'def create_game(ctx):\n    return "good"\n',
                        type='game', game={'kind': 'good'})
        manager = PluginManager(hub=self.hub).load()
        self.assertIsNone(manager.create_game('broken', None))
        self.assertEqual(self.states()['factory-failed']['status'], 'failed')
        self.assertEqual(manager.create_game('good', None), 'good')
        self.assertNotIn('private-token', json.dumps(self.hub.status))


class InstalledManifestIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_market_reads_installed_not_newer_catalog_and_freezes_startup_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'plugins'
            installed = root / 'installed'
            builtin = root / 'builtin'
            for location, version, code in (
                (installed, '1.0', 'def on_tick(now, ctx):\n    ctx.status["from_installed"] = True\n'),
                (builtin, '9.0', 'raise AssertionError("catalog source must not execute")\n'),
            ):
                folder = location / 'fixture'
                folder.mkdir(parents=True)
                (folder / 'plugin.py').write_text(code, encoding='utf-8')
                (folder / 'plugin.json').write_text(json.dumps({
                    'id': 'fixture', 'type': 'python', 'entry': 'plugin.py', 'version': version,
                }), encoding='utf-8')
            state = root / 'state.json'
            state.write_text(json.dumps({'fixture': True}), encoding='utf-8')
            (root / 'catalog.json').write_text(json.dumps({
                'plugins': [{'id': 'fixture', 'builtin': True}],
            }), encoding='utf-8')
            with patch.multiple(plugin_market, PLUGINS=root, INSTALLED=installed, BUILTIN=builtin,
                                STATE=state, CATALOG=root / 'catalog.json', REMOTE=root / 'remote.json'):
                hub = SimpleNamespace(status={})
                manager = PluginManager(hub=hub).load()
                await manager.on_tick()
                self.assertTrue(hub.status['from_installed'])
                self.assertEqual(manager.plugins[0]['manifest']['version'], '1.0')
                signature = plugin_market.runtime_signature()
                self.assertEqual(hub.status['plugins']['signature'], signature)
                state.write_text(json.dumps({'fixture': False}), encoding='utf-8')
                self.assertNotEqual(plugin_market.runtime_signature(), signature)
                self.assertEqual(manager.snapshot()['signature'], signature)
                self.assertEqual(manager.snapshot()['items'], [{'id': 'fixture', 'status': 'loaded'}])
                restarted = PluginManager(hub=hub).load()
                self.assertEqual(restarted.snapshot()['items'], [{'id': 'fixture', 'status': 'disabled'}])
                self.assertFalse(restarted.plugins)


class GameContextPathsTests(unittest.TestCase):
    def make_context(self, **kwargs):
        return GameContext(plugin=None, config={}, session=None, base_url='', hub=None,
                           scheduler=None, safety=None, guidance=None, life=None, **kwargs)

    def test_legacy_context_defaults_to_launcher_root_and_shared_settings(self):
        ctx = self.make_context()
        self.assertEqual(ctx.host_root, ROOT.parent)
        self.assertEqual(ctx.settings_path, ROOT.parent / 'launcher_settings.json')
        self.assertEqual(ctx.config, {})

    def test_explicit_paths_and_custom_root_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = self.make_context(host_root=root)
            self.assertEqual(ctx.host_root, root)
            self.assertEqual(ctx.settings_path, root / 'launcher_settings.json')
            settings = root / 'other-settings.json'
            self.assertEqual(self.make_context(host_root=str(root), settings_path=str(settings)).settings_path, settings)

    def test_app_passes_real_host_root_and_runtime_settings_path(self):
        source = (ROOT / 'host' / 'app.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == 'GameContext']
        self.assertEqual(len(calls), 1)
        keywords = {kw.arg: ast.unparse(kw.value) for kw in calls[0].keywords}
        self.assertEqual(keywords.get('host_root'), 'ROOT.parent')
        self.assertEqual(keywords.get('settings_path'), 'runtime_settings.PATH')
