"""Local marketplace sources are explicit filesystem roots, never network fallbacks."""
import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from host import plugin_market as market
from test_plugin_market_transactions import MarketFixture


class LocalSourceTests(MarketFixture):
    def local_source(self, **changes):
        folder = self.root.parent / 'local marketplace'
        folder.mkdir(exist_ok=True)
        data = self.archive()
        digest = hashlib.sha256(data).hexdigest()
        package = f'dist/transaction-test/2.0.0/{digest}.zip'
        archive = folder / package
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(data)
        item = dict(id='transaction-test', version='2.0.0', type='python',
                    package=package, sha256=digest)
        item.update(changes)
        (folder / 'catalog.json').write_text(json.dumps({'plugins': [item]}), encoding='utf-8')
        return folder, archive

    def test_local_install_and_source_contract_without_network(self):
        folder, archive = self.local_source()
        result = market.refresh_local(str(folder))
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['sourceKind'], 'local')
        self.assertEqual(Path(result['localSource']), folder.resolve())
        catalog = market.catalog()
        self.assertEqual(catalog['sourceKind'], 'local')
        self.assertEqual(catalog['remoteSource'], '')
        self.assertEqual(Path(catalog['localSource']), folder.resolve())
        self.assertEqual(catalog['items'][0]['source'], 'local')
        self.assertTrue(market.install('transaction-test')['ok'])
        self.assertEqual(market.read_manifest(self.target)['version'], '2.0.0')
        self.assertTrue(archive.is_file())

    def test_local_rejects_unsafe_package_and_invalid_hash(self):
        for changes in ({'package': '../escape.zip'}, {'package': 'C:/escape.zip'},
                        {'package': '/escape.zip'}, {'package': 'https://example.test/p.zip'},
                        {'package': r'..\escape.zip'}, {'sha256': ''}, {'sha256': 'garbage'}):
            with self.subTest(changes=changes):
                folder, _ = self.local_source(**changes)
                result = market.refresh_local(str(folder))
                self.assertFalse(result['ok'], result)
                self.assertFalse(self.target.exists())

    def test_local_never_falls_back_to_download_when_package_disappears(self):
        folder, archive = self.local_source(download='https://example.test/fallback.zip')
        self.assertTrue(market.refresh_local(str(folder))['ok'])
        archive.unlink()
        result = market.install('transaction-test')
        self.assertFalse(result['ok'], result)
        self.assertFalse(self.target.exists())

    def test_local_hash_mismatch_preserves_current(self):
        self.plugin(self.target)
        folder, archive = self.local_source()
        self.assertTrue(market.refresh_local(str(folder))['ok'])
        archive.write_bytes(b'changed')
        result = market.install('transaction-test', force=True)
        self.assertFalse(result['ok'], result)
        self.assertIn('sha256', result['message'])
        self.assertEqual(market.read_manifest(self.target)['version'], '1.0.0')

    def test_local_rejects_symlink_escape(self):
        folder, archive = self.local_source()
        outside = self.root.parent / 'outside.zip'
        outside.write_bytes(archive.read_bytes())
        archive.unlink()
        try:
            archive.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f'Symlink creation unavailable: {exc}')
        self.assertFalse(market.refresh_local(str(folder))['ok'])

    def test_local_catalog_size_limit_preserves_previous_source(self):
        self.candidate()
        folder, _ = self.local_source()
        (folder / 'catalog.json').write_bytes(b' ' * (market.MAX_CATALOG_BYTES + 1))
        self.assertFalse(market.refresh_local(str(folder))['ok'])
        self.assertEqual(market.catalog()['sourceKind'], 'remote')

    def test_local_remote_and_clear_are_exclusive(self):
        folder, _ = self.local_source()
        self.candidate()
        self.assertTrue(market.refresh_local(str(folder))['ok'])
        self.assertEqual(market.catalog()['remoteSource'], '')
        with patch.object(market, '_download', return_value=b'{"plugins": []}'):
            self.assertTrue(market.refresh_remote('https://example.test/catalog.json')['ok'])
        self.assertEqual(market.catalog()['localSource'], '')
        self.assertEqual(market.catalog()['sourceKind'], 'remote')
        self.assertTrue(market.refresh_local(str(folder))['ok'])
        self.assertTrue(market.clear_remote()['ok'])
        self.assertEqual(market.catalog()['sourceKind'], 'builtin')
        self.assertEqual(market.catalog()['localSource'], '')

    def test_remote_same_id_replaces_builtin_candidate_not_installed(self):
        self.builtin_candidate()
        self.plugin(self.target)
        self.candidate(version='3.0.0')
        item = market.catalog()['items'][0]
        self.assertEqual(item['source'], 'remote')
        self.assertEqual(item['version'], '3.0.0')
        self.assertEqual(item['installedVersion'], '1.0.0')


if __name__ == '__main__':
    unittest.main()
