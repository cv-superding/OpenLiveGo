"""Market filesystem transactions; temporary data only, never executes plugins."""
import hashlib
import io
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from host import plugin_market as market


class MarketFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'plugins'
        self.builtin = self.root / 'builtin'
        self.installed = self.root / 'installed'
        self.builtin.mkdir(parents=True)
        self.installed.mkdir()
        self.target = self.installed / 'transaction-test'
        self.state = self.root / 'state.json'
        self.enterContext(patch.multiple(
            market, PLUGINS=self.root, BUILTIN=self.builtin, INSTALLED=self.installed,
            CATALOG=self.root / 'catalog.json', REMOTE=self.root / 'remote_catalog.json',
            STATE=self.state))
        self.enterContext(patch.object(market, '_download', side_effect=AssertionError('No network')))
        (self.root / 'catalog.json').write_text('{"plugins": []}', encoding='utf-8')

    def plugin(self, folder, version='1.0.0', **fields):
        folder.mkdir(parents=True, exist_ok=True)
        manifest = dict(id='transaction-test', version=version, type='python', entry='plugin.py')
        manifest.update(fields)
        (folder / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
        (folder / 'plugin.py').write_text('raise AssertionError("Do not execute")\n', encoding='utf-8')
        return manifest

    def candidate(self, **fields):
        item = dict(id='transaction-test', version='2.0.0', type='python',
                    download='https://example.test/plugin.zip')
        item.update(fields)
        (self.root / 'remote_catalog.json').write_text(
            json.dumps({'source': 'https://example.test/catalog.json', 'items': [item]}), encoding='utf-8')
        return item

    def archive(self, **fields):
        folder = self.root / 'archive-input'
        self.plugin(folder, fields.pop('version', '2.0.0'), **fields)
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            for path in folder.iterdir():
                archive.writestr(path.name, path.read_bytes())
        return output.getvalue()

    def builtin_candidate(self):
        self.plugin(self.builtin / 'transaction-test', '2.0.0')
        (self.root / 'catalog.json').write_text(json.dumps({
            'plugins': [{'id': 'transaction-test', 'builtin': True}]}), encoding='utf-8')


class TransactionTests(MarketFixture):
    def test_failed_switch_restores_old_version_and_state(self):
        self.plugin(self.target)
        self.builtin_candidate()
        self.state.write_text('{"transaction-test": false}', encoding='utf-8')
        original = market.os.replace

        def fail_new(source, destination):
            if Path(destination) == self.target and Path(source).name != 'previous':
                raise PermissionError('Switch blocked')
            return original(source, destination)

        with patch.object(market.os, 'replace', side_effect=fail_new):
            result = market.install('transaction-test', force=True)
        self.assertFalse(result['ok'], result)
        self.assertEqual(market.read_manifest(self.target)['version'], '1.0.0')
        self.assertFalse(json.loads(self.state.read_text())['transaction-test'])
        self.assertEqual(list(self.installed.glob('.install-*')), [])

    def test_bad_backup_does_not_destroy_current(self):
        self.plugin(self.target, '2.0.0')
        backup = self.root / '.backup' / 'transaction-test' / '1.0.0'
        backup.mkdir(parents=True)
        (backup / 'broken.txt').write_text('invalid', encoding='utf-8')
        result = market.rollback('transaction-test')
        self.assertFalse(result['ok'], result)
        self.assertEqual(market.read_manifest(self.target)['version'], '2.0.0')

    def test_update_preserves_disabled_state(self):
        self.plugin(self.target)
        self.builtin_candidate()
        self.state.write_text('{"transaction-test": false}', encoding='utf-8')
        result = market.install('transaction-test', force=True)
        self.assertTrue(result['ok'], result)
        self.assertFalse(json.loads(self.state.read_text())['transaction-test'])
        self.assertTrue(result['restartRequired'])

    def test_failed_state_commit_reports_partial_and_does_not_prune(self):
        self.plugin(self.target)
        self.builtin_candidate()
        with patch.object(market, '_write_json', return_value=False), patch.object(market, '_prune_backups') as prune:
            result = market.install('transaction-test', force=True)
        self.assertFalse(result['ok'])
        self.assertTrue(result['partial'])
        self.assertTrue(result['restartRequired'])
        prune.assert_not_called()
        self.assertEqual(market.read_manifest(self.target)['version'], '2.0.0')

    def test_remote_package_identity_fields_must_match(self):
        for changes in ({'version': '3.0.0'}, {'type': 'game', 'game': {'kind': 'other'}},
                        {'apiVersion': 2}, {'id': 'other-plugin'}):
            with self.subTest(changes=changes):
                self.plugin(self.target)
                data = self.archive(**changes)
                self.candidate(sha256=hashlib.sha256(data).hexdigest())
                with patch.object(market, '_download', return_value=data):
                    result = market.install('transaction-test', force=True)
                self.assertFalse(result['ok'], result)
                self.assertEqual(market.read_manifest(self.target)['version'], '1.0.0')

    def test_candidate_and_installed_manifest_are_independent(self):
        self.plugin(self.target, type='game', game={'kind': 'real-game'})
        self.candidate(type='python', apiVersion=99)
        item = market.catalog()['items'][0]
        self.assertFalse(item['compatible'])
        self.assertIn('apiVersion', item['compatibilityReason'])
        self.assertEqual(item['installedType'], 'game')
        self.assertEqual(item['installedGame']['kind'], 'real-game')
        self.assertEqual(item['installedManifest']['version'], '1.0.0')
        self.assertEqual(market.installed_plugins()[0]['manifest']['type'], 'game')

    def test_unsupported_api_cannot_enable_or_load(self):
        self.plugin(self.target, apiVersion=99)
        self.state.write_text('{"transaction-test": true}', encoding='utf-8')
        self.assertEqual(market.read_manifest(self.target)['apiVersion'], 99)
        self.assertFalse(market.set_enabled('transaction-test', True)['ok'])
        self.assertEqual(market.enabled_plugins(), [])
        self.assertTrue(market.set_enabled('transaction-test', False)['ok'])

    def test_installed_only_update_explains_missing_source(self):
        self.plugin(self.target)
        result = market.install('transaction-test', force=True)
        self.assertFalse(result['ok'])
        self.assertIn('下载', result['message'])

    def test_runtime_signature_ignores_candidates_and_tracks_enable(self):
        self.plugin(self.target)
        first = market.runtime_signature()
        self.candidate()
        self.assertEqual(market.runtime_signature(), first)
        market.set_enabled('transaction-test', True)
        self.assertNotEqual(market.runtime_signature(), first)

    def test_runtime_signature_ignores_import_cache_creation(self):
        self.plugin(self.target)
        first = market.runtime_signature()
        cache = self.target / '__pycache__'
        cache.mkdir()
        (cache / 'plugin.cpython-test.pyc').write_bytes(b'cache only')
        # Force a visible directory-time change even on coarse filesystems.
        market.os.utime(self.target, ns=(1_800_000_000_000_000_000, 1_800_000_000_000_000_000))
        self.assertEqual(market.runtime_signature(), first)

    def test_runtime_signature_changes_on_same_version_reinstall(self):
        self.builtin_candidate()
        self.assertTrue(market.install('transaction-test')['ok'])
        first = market.runtime_signature()
        self.assertTrue(market.install('transaction-test', force=True)['ok'])
        self.assertNotEqual(market.runtime_signature(), first)
        current = market.runtime_signature()
        self.assertEqual(market.runtime_signature(), current)

    def test_atomic_json_uses_distinct_temporary_names_and_cleans_failure(self):
        destinations = []
        original = market.os.replace

        def record(source, destination):
            destinations.append(str(source))
            return original(source, destination)

        with patch.object(market.os, 'replace', side_effect=record):
            self.assertTrue(market._write_json(self.state, {'a': True}))
            self.assertTrue(market._write_json(self.state, {'b': True}))
        self.assertEqual(len(set(destinations)), 2)
        with patch.object(market.os, 'replace', side_effect=PermissionError('read only')):
            self.assertFalse(market._write_json(self.state, {}))
        self.assertEqual(list(self.root.glob('state.json*.tmp')), [])

    def test_concurrent_state_mutations_do_not_lose_entries(self):
        ids = [f'worker-{i}' for i in range(8)]
        for plugin_id in ids:
            self.plugin(self.installed / plugin_id, id=plugin_id)
        gate = threading.Barrier(len(ids))
        results = []

        def enable(plugin_id):
            gate.wait(timeout=5)
            results.append(market.set_enabled(plugin_id, True))

        threads = [threading.Thread(target=enable, args=(plugin_id,)) for plugin_id in ids]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertTrue(all(item['ok'] for item in results), results)
        self.assertEqual(len(results), len(ids))
        self.assertEqual(json.loads(self.state.read_text()), dict.fromkeys(ids, True))


if __name__ == '__main__':
    unittest.main()
