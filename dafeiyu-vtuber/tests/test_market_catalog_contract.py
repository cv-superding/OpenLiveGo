"""Optional two-repository contract checks using built ZIPs, never plugin imports.

Set DAFEIYU_PLUGIN_MARKET to the market source directory to run these checks.
All build outputs, installations and state files stay inside temporary directories.
"""
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from host import plugin_market


MARKET = os.environ.get('DAFEIYU_PLUGIN_MARKET', '')


@unittest.skipUnless(MARKET, 'set DAFEIYU_PLUGIN_MARKET for two-repository contract checks')
class MarketCatalogContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = tempfile.TemporaryDirectory(prefix='dafeiyu-market-contract-')
        cls.addClassCleanup(cls.workspace.cleanup)
        cls.root = Path(cls.workspace.name)
        cls.source = Path(MARKET)
        cls.builder = cls.source / 'tools' / 'build_catalog.py'
        if not cls.builder.is_file():
            raise AssertionError('The selected market has no tools/build_catalog.py')
        cls.release = cls.root / 'release'
        cls.build(cls.source, cls.release)

    @classmethod
    def build(cls, source, output):
        result = subprocess.run(
            [sys.executable, '-I', '-B', str(cls.builder), '--build',
             '--root', str(source), '--output-dir', str(output)],
            cwd=cls.root, capture_output=True, text=True, encoding='utf-8', timeout=60)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(temp.cleanup)
        self.installation = Path(temp.name) / 'plugins'
        scope = contextlib.ExitStack()
        self.addCleanup(scope.close)
        for key, value in {
                'PLUGINS': self.installation,
                'BUILTIN': self.installation / 'builtin',
                'INSTALLED': self.installation / 'installed',
                'CATALOG': self.installation / 'catalog.json',
                'REMOTE': self.installation / 'remote_catalog.json',
                'STATE': self.installation / 'state.json'}.items():
            scope.enter_context(patch.object(plugin_market, key, value))
        self.download = scope.enter_context(patch.object(
            plugin_market, '_download', side_effect=AssertionError('local source must not use network')))

    def item(self, plugin_id):
        return next(row for row in plugin_market.catalog()['items'] if row['id'] == plugin_id)

    def test_catalog_packages_install_all_supported_types_without_network(self):
        result = plugin_market.refresh_local(str(self.release))
        self.assertTrue(result['ok'], result)
        catalog = plugin_market.catalog()
        self.assertEqual(catalog['sourceKind'], 'local')
        required = {'game-sts2', 'game-sdv', 'game-ets2', 'game-ats', 'game-minecraft',
                    'hourly-chime', 'keyword-checkin', 'persona-deepsea', 'persona-tsundere',
                    'stream-welcome', 'break-reminder', 'chat-milestones',
                    'theme-default', 'theme-dark', 'theme-forest', 'theme-high-contrast',
                    'startup-preview', 'startup-live-preview', 'startup-radio'}
        self.assertTrue(required <= {item['id'] for item in catalog['items']})
        installed_types = set()
        for candidate in catalog['items']:
            with self.subTest(plugin=candidate['id']):
                installed = plugin_market.install(candidate['id'])
                self.assertTrue(installed['ok'], installed)
                row = self.item(candidate['id'])
                self.assertEqual(row['installedVersion'], candidate['version'])
                self.assertTrue(row['installedCompatible'])
                installed_types.add(row['installedType'])
        self.assertEqual(installed_types, {'game', 'python', 'persona', 'theme', 'startup'})
        self.assertEqual(len(plugin_market.installed_plugins()), len(catalog['items']))
        self.download.assert_not_called()

    def test_local_update_preserves_disabled_then_rolls_back_and_uninstalls(self):
        self.assertTrue(plugin_market.refresh_local(str(self.release))['ok'])
        plugin_id = 'keyword-checkin'
        self.assertTrue(plugin_market.install(plugin_id)['ok'])
        old_version = self.item(plugin_id)['installedVersion']
        self.assertTrue(plugin_market.set_enabled(plugin_id, False)['ok'])
        old_signature = plugin_market.runtime_signature()

        next_source = self.installation.parent / 'next-source'
        shutil.copytree(self.source / 'plugins', next_source / 'plugins',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        manifest = next_source / 'plugins' / 'general' / plugin_id / 'plugin.json'
        data = json.loads(manifest.read_text(encoding='utf-8'))
        parts = data['version'].split('.')
        parts[-1] = str(int(parts[-1]) + 1)
        data['version'] = '.'.join(parts)
        manifest.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        next_release = self.installation.parent / 'next-release'
        self.build(next_source, next_release)
        self.assertTrue(plugin_market.refresh_local(str(next_release))['ok'])
        self.assertTrue(self.item(plugin_id)['updateAvailable'])
        updated = plugin_market.install(plugin_id, force=True)
        self.assertTrue(updated['ok'], updated)
        self.assertEqual(self.item(plugin_id)['installedVersion'], data['version'])
        self.assertFalse(self.item(plugin_id)['enabled'])
        self.assertNotEqual(old_signature, plugin_market.runtime_signature())
        rollback = plugin_market.rollback(plugin_id)
        self.assertTrue(rollback['ok'], rollback)
        self.assertEqual(self.item(plugin_id)['installedVersion'], old_version)
        self.assertFalse(self.item(plugin_id)['enabled'])
        self.assertTrue(plugin_market.clear_remote()['ok'])
        self.assertTrue(self.item(plugin_id)['installed'])
        self.assertTrue(plugin_market.uninstall(plugin_id)['ok'])
        self.assertFalse((plugin_market.INSTALLED / plugin_id).exists())
        self.download.assert_not_called()


if __name__ == '__main__':
    unittest.main()
