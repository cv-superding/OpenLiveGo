"""插件市场状态写入失败回归：真实生产方法、临时插件、不联网。"""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from host import plugin_market


class PluginMarketStateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'plugins'
        self.builtin = self.root / 'builtin'
        self.installed = self.root / 'installed'
        self.state = self.root / 'state.json'
        self.target = self.installed / 'state-test'
        self.builtin.mkdir(parents=True)
        self.installed.mkdir()
        self.enterContext(patch.multiple(
            plugin_market, PROJECT=Path(temporary.name), PLUGINS=self.root,
            BUILTIN=self.builtin, INSTALLED=self.installed,
            CATALOG=self.root / 'catalog.json', REMOTE=self.root / 'remote_catalog.json',
            STATE=self.state))
        self.enterContext(patch.object(
            plugin_market, '_download', side_effect=AssertionError('Network is disabled')))
        self.write_plugin(self.builtin / 'state-test', '1.0.0')
        (self.root / 'catalog.json').write_text(json.dumps({
            'plugins': [{'id': 'state-test', 'builtin': True}]}), encoding='utf-8')
        self.write_state({'other-plugin': True})

    def write_plugin(self, folder, version):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'plugin.json').write_text(json.dumps({
            'id': 'state-test', 'name': 'State test', 'version': version,
            'author': 'Test', 'description': 'Temporary test plugin',
            'type': 'python', 'entry': 'plugin.py', 'tags': []}), encoding='utf-8')
        (folder / 'plugin.py').write_text(f'VERSION = {version!r}\n', encoding='utf-8')

    def write_state(self, state):
        self.state.write_text(json.dumps(state), encoding='utf-8')

    def fail_state_write(self):
        replace = plugin_market.os.replace

        def fail_state_replace(source, destination):
            if Path(destination) == self.state:
                raise PermissionError('State file is read-only')
            return replace(source, destination)

        return patch.object(plugin_market.os, 'replace', side_effect=fail_state_replace)

    def item(self):
        return next(item for item in plugin_market.catalog()['items']
                    if item['id'] == 'state-test')

    def check_partial_install(self, result, original_state):
        self.assertEqual((self.target / 'plugin.py').read_text(encoding='utf-8'),
                         "VERSION = '1.0.0'\n")
        self.assertEqual(self.state.read_bytes(), original_state)
        self.assertTrue(self.item()['installed'])
        self.assertFalse(self.item()['enabled'])
        self.assertEqual(plugin_market.enabled_plugins(), [])
        self.assertFalse(result['ok'], result)
        self.assertIn('插件文件已安装', result['message'])
        self.assertIn('状态', result['message'])
        self.assertIn('失败', result['message'])
        self.assertNotIn('已安装并启用', result['message'])
        self.assertEqual(list(self.installed.glob('.install-*')), [])

    def test_first_builtin_install_reports_partial_when_state_write_fails(self):
        original_state = self.state.read_bytes()
        with self.fail_state_write():
            result = plugin_market.install('state-test')
        self.check_partial_install(result, original_state)

    def test_first_remote_install_reports_partial_when_state_write_fails(self):
        # No pre-existing state file: copied files alone do not enable the plugin.
        self.state.unlink()
        (self.root / 'catalog.json').write_text(json.dumps({'plugins': [{
            'id': 'state-test', 'name': 'State test', 'version': '1.0.0',
            'type': 'python', 'download': 'https://example.test/state-test.zip'}]}),
            encoding='utf-8')
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            for name in ('plugin.json', 'plugin.py'):
                bundle.writestr(name, (self.builtin / 'state-test' / name).read_bytes())
        with patch.object(plugin_market, '_download', return_value=archive.getvalue()):
            with self.fail_state_write():
                result = plugin_market.install('state-test')
        self.assertEqual(plugin_market.read_manifest(self.target)['version'], '1.0.0')
        self.assertFalse(self.state.exists())
        self.assertTrue(self.item()['installed'])
        self.assertFalse(self.item()['enabled'])
        self.assertEqual(plugin_market.enabled_plugins(), [])
        self.assertFalse(result['ok'], result)
        self.assertIn('插件文件已安装', result['message'])
        self.assertIn('状态', result['message'])
        self.assertIn('失败', result['message'])
        self.assertNotIn('已安装并启用', result['message'])

    def test_forced_update_reports_copied_files_and_unchanged_state_on_write_failure(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                self.write_plugin(self.target, '0.9.0')
                self.write_state({'state-test': enabled, 'other-plugin': True})
                original_state = self.state.read_bytes()
                with self.fail_state_write():
                    result = plugin_market.install('state-test', force=True)
                self.assertEqual(plugin_market.read_manifest(self.target)['version'], '1.0.0')
                self.assertEqual(self.state.read_bytes(), original_state)
                self.assertEqual(self.item()['enabled'], enabled)
                self.assertEqual(plugin_market.backup_versions('state-test'), ['0.9.0'])
                self.assertFalse(result['ok'], result)
                self.assertIn('插件文件已安装', result['message'])
                self.assertIn('状态', result['message'])
                self.assertIn('失败', result['message'])
                self.assertNotIn('已安装并启用', result['message'])

    def test_uninstall_reports_deleted_files_and_failed_state_cleanup(self):
        self.write_plugin(self.target, '1.0.0')
        self.write_state({'state-test': True, 'other-plugin': True})
        original_state = self.state.read_bytes()
        with self.fail_state_write():
            result = plugin_market.uninstall('state-test')
        self.assertFalse(self.target.exists())
        self.assertEqual(self.state.read_bytes(), original_state)
        self.assertFalse(self.item()['installed'])
        self.assertFalse(self.item()['enabled'])
        self.assertEqual(plugin_market.enabled_plugins(), [])
        self.assertFalse(result['ok'], result)
        self.assertIn('插件文件已删除', result['message'])
        self.assertIn('状态', result['message'])
        self.assertIn('清理', result['message'])
        self.assertIn('失败', result['message'])

    def test_rollback_reports_restored_files_but_not_completion_on_state_write_failure(self):
        backup = self.root / '.backup' / 'state-test' / '1.0.0'
        self.write_plugin(backup, '1.0.0')
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                self.write_plugin(self.target, '2.0.0')
                self.write_state({'state-test': enabled, 'other-plugin': True})
                original_state = self.state.read_bytes()
                with self.fail_state_write():
                    result = plugin_market.rollback('state-test')
                self.assertEqual((self.target / 'plugin.py').read_text(encoding='utf-8'),
                                 "VERSION = '1.0.0'\n")
                self.assertEqual(self.state.read_bytes(), original_state)
                self.assertEqual(self.item()['installedVersion'], '1.0.0')
                self.assertEqual(self.item()['enabled'], enabled)
                self.assertTrue((backup / 'plugin.py').is_file())
                self.assertFalse(result['ok'], result)
                self.assertIn('插件文件已恢复到 1.0.0', result['message'])
                self.assertIn('状态', result['message'])
                self.assertIn('失败', result['message'])
                self.assertIn('回滚未完成', result['message'])
                self.assertNotIn('已回滚到', result['message'])

    def test_install_success_persists_enabled_state_without_losing_other_plugins(self):
        result = plugin_market.install('state-test')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['version'], '1.0.0')
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8')),
                         {'state-test': True, 'other-plugin': True})
        self.assertEqual(plugin_market.read_manifest(self.target)['version'], '1.0.0')
        self.assertTrue(self.item()['enabled'])
        self.assertEqual([item['id'] for item in plugin_market.enabled_plugins()], ['state-test'])

    def test_uninstall_success_removes_only_the_uninstalled_plugins_state(self):
        self.write_plugin(self.target, '1.0.0')
        self.write_state({'state-test': True, 'other-plugin': True})
        result = plugin_market.uninstall('state-test')
        self.assertTrue(result['ok'], result)
        self.assertFalse(self.target.exists())
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8')),
                         {'other-plugin': True})
        self.assertFalse(self.item()['installed'])

    def test_rollback_success_restores_backup_and_preserves_disabled_state(self):
        self.write_plugin(self.target, '2.0.0')
        self.write_plugin(self.root / '.backup' / 'state-test' / '1.0.0', '1.0.0')
        self.write_state({'state-test': False, 'other-plugin': True})
        result = plugin_market.rollback('state-test')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['version'], '1.0.0')
        self.assertEqual(plugin_market.read_manifest(self.target)['version'], '1.0.0')
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8')),
                         {'state-test': False, 'other-plugin': True})
        self.assertFalse(self.item()['enabled'])


if __name__ == '__main__':
    unittest.main()
