"""插件市场安全单测：zip 加固、sha256、semver 更新判断、备份/回滚、能力门控。不连网。"""
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from host import plugin_market
from host.config import load_config
from host.plugins import PluginContext, PluginManager
from host.scheduler import Scheduler
from host.web import Hub


def make_zip(version='1.0.0', permissions=None, extra=None):
    manifest = {'id': 'test-plugin', 'name': 'Test', 'version': version, 'type': 'python', 'entry': 'plugin.py'}
    if permissions is not None:
        manifest['permissions'] = permissions
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('plugin.json', json.dumps(manifest))
        zf.writestr('plugin.py', 'def on_danmaku(item, ctx):\n    ctx.offer("hi")\n')
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


class FakeResponse:
    def __init__(self, data):
        self._data, self.status = data, 200

    def read(self, n=-1):
        return self._data if n < 0 else self._data[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, data):
        self.data = data

    def open(self, request, timeout=None):
        return FakeResponse(self.data)


class MarketSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name) / 'plugins'
        self.builtin = self.root / 'builtin'
        self.installed = self.root / 'installed'
        self.builtin.mkdir(parents=True)
        self.installed.mkdir(parents=True)
        (self.root / 'catalog.json').write_text(json.dumps({'plugins': []}), encoding='utf-8')
        self._patch = patch.multiple(
            plugin_market, PLUGINS=self.root, BUILTIN=self.builtin, INSTALLED=self.installed,
            CATALOG=self.root / 'catalog.json', REMOTE=self.root / 'remote_catalog.json',
            STATE=self.root / 'state.json')
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self.tmp.cleanup()

    def set_remote(self, version, sha256, permissions=None):
        entry = {'id': 'test-plugin', 'name': 'Test', 'type': 'python', 'version': version,
                 'download': 'https://example.test/p.zip', 'sha256': sha256}
        if permissions is not None:
            entry['permissions'] = permissions
        (self.root / 'remote_catalog.json').write_text(
            json.dumps({'source': 'test', 'items': [entry]}), encoding='utf-8')

    def extract(self, data):
        dest = Path(self.tmp.name) / 'extract-test'
        dest.mkdir(exist_ok=True)
        return plugin_market._extract_zip(data, dest)

    def item(self):
        return next(x for x in plugin_market.catalog()['items'] if x['id'] == 'test-plugin')

    # ---------- zip 加固 ----------
    def test_zip_rejects_parent_traversal(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('../evil.txt', 'x')
        with self.assertRaises(ValueError):
            self.extract(buf.getvalue())

    def test_zip_rejects_absolute_and_drive_paths(self):
        for name in ('/evil.txt', 'C:/evil.txt', 'C:\\evil.txt'):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as zf:
                zf.writestr(name, 'x')
            with self.assertRaises(ValueError, msg=name):
                self.extract(buf.getvalue())

    def test_zip_rejects_symlink(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            info = zipfile.ZipInfo('link')
            info.external_attr = 0o120777 << 16
            zf.writestr(info, 'target')
        with self.assertRaises(ValueError):
            self.extract(buf.getvalue())

    def test_zip_rejects_cumulative_bomb(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            for i in range(5):
                zf.writestr(f'f{i}.txt', 'x' * 50)
        with patch.object(plugin_market, 'MAX_PLUGIN_TOTAL_BYTES', 100):
            with self.assertRaises(ValueError):
                self.extract(buf.getvalue())

    def test_zip_accepts_valid_plugin(self):
        folder = self.extract(make_zip('1.0.0'))
        self.assertEqual(plugin_market.read_manifest(folder)['id'], 'test-plugin')

    # ---------- sha256 / 安装 ----------
    def test_install_checks_sha256(self):
        data = make_zip('1.0.0')
        self.set_remote('1.0.0', hashlib.sha256(data).hexdigest())
        result = plugin_market.install('test-plugin', opener=FakeOpener(data))
        self.assertTrue(result['ok'], result)
        self.assertTrue((self.installed / 'test-plugin' / 'plugin.json').is_file())

    def test_install_rejects_bad_sha256(self):
        data = make_zip('1.0.0')
        self.set_remote('1.0.0', 'deadbeef' * 8)
        result = plugin_market.install('test-plugin', opener=FakeOpener(data))
        self.assertFalse(result['ok'])
        self.assertIn('sha256', result['message'])
        self.assertFalse((self.installed / 'test-plugin').exists())

    # ---------- semver ----------
    def test_update_available_uses_semver_not_string_inequality(self):
        data = make_zip('1.0.0')
        self.set_remote('1.0.0', hashlib.sha256(data).hexdigest())
        plugin_market.install('test-plugin', opener=FakeOpener(data))
        newer = make_zip('1.2.0')
        self.set_remote('1.2.0', hashlib.sha256(newer).hexdigest())
        self.assertTrue(self.item()['updateAvailable'])
        older = make_zip('0.9.0')
        self.set_remote('0.9.0', hashlib.sha256(older).hexdigest())
        self.assertFalse(self.item()['updateAvailable'])

    def test_version_key_handles_partial_versions(self):
        self.assertTrue(plugin_market._newer('1.10.0', '1.9.0'))
        self.assertTrue(plugin_market._newer('2.0', '1.99.99'))
        self.assertFalse(plugin_market._newer('1.0.0', '1.0.0'))

    # ---------- 备份 / 回滚 ----------
    def test_update_backs_up_and_rollback_restores(self):
        d1 = make_zip('1.0.0')
        self.set_remote('1.0.0', hashlib.sha256(d1).hexdigest())
        plugin_market.install('test-plugin', opener=FakeOpener(d1))
        d2 = make_zip('2.0.0')
        self.set_remote('2.0.0', hashlib.sha256(d2).hexdigest())
        result = plugin_market.install('test-plugin', force=True, opener=FakeOpener(d2))
        self.assertTrue(result['ok'], result)
        self.assertEqual(plugin_market.read_manifest(self.installed / 'test-plugin')['version'], '2.0.0')
        self.assertIn('1.0.0', plugin_market.backup_versions('test-plugin'))
        self.assertTrue(self.item()['rollbackAvailable'])
        rollback = plugin_market.rollback('test-plugin')
        self.assertTrue(rollback['ok'], rollback)
        self.assertEqual(plugin_market.read_manifest(self.installed / 'test-plugin')['version'], '1.0.0')

    def test_rollback_without_backup_fails(self):
        self.assertFalse(plugin_market.rollback('test-plugin')['ok'])

    def test_permissions_surface_in_catalog(self):
        data = make_zip('1.0.0', permissions=['speak'])
        self.set_remote('1.0.0', hashlib.sha256(data).hexdigest(), permissions=['speak'])
        plugin_market.install('test-plugin', opener=FakeOpener(data))
        self.assertEqual(self.item()['permissions'], ['speak'])

    def test_plugin_requirements_parsed_and_pip_options_filtered(self):
        folder = self.installed / 'dep-plugin'
        folder.mkdir()
        (folder / 'plugin.json').write_text(json.dumps({
            'id': 'dep-plugin', 'name': 'D', 'version': '1.0.0', 'type': 'python', 'entry': 'plugin.py',
            'requirements': ['requests>=2', '-r evil.txt', 'numpy']}), encoding='utf-8')
        (folder / 'plugin.py').write_text('def on_tick(now, ctx):\n    pass\n', encoding='utf-8')
        manifest = plugin_market.read_manifest(folder)
        self.assertEqual(manifest['requirements'], ['requests>=2', '-r evil.txt', 'numpy'])
        self.assertEqual(plugin_market.plugin_requirements('dep-plugin'), ['requests>=2', 'numpy'])
        item = next(x for x in plugin_market.catalog()['items'] if x['id'] == 'dep-plugin')
        self.assertIn('numpy', item['requirements'])

    def test_builtin_game_plugins_declare_no_extra_python_deps(self):
        # 现有游戏插件只用基础依赖；增量机制对它们是空操作，不会强装任何东西。
        builtin = Path(__file__).resolve().parents[2] / 'plugins' / 'builtin'
        for kind in ('game-ets2', 'game-ats', 'game-minecraft'):
            manifest = plugin_market.read_manifest(builtin / kind)
            self.assertIsNotNone(manifest)
            self.assertEqual(manifest.get('requirements', []), [])


class RequirementsSplitTests(unittest.TestCase):
    def test_base_requirements_exclude_platform_extras(self):
        root = Path(__file__).resolve().parents[1]
        core = (root / 'requirements.txt').read_text(encoding='utf-8')
        for pkg in ('mini_racer', 'PyExecJS', 'betterproto', 'pure-protobuf', 'Brotli'):
            self.assertNotIn(pkg, core)
        self.assertIn('mini_racer', (root / 'requirements-douyin.txt').read_text(encoding='utf-8'))
        self.assertIn('pure-protobuf', (root / 'requirements-bilibili.txt').read_text(encoding='utf-8'))


class CapabilityGatingTests(unittest.TestCase):
    def make_ctx(self, permissions):
        sched = Scheduler(load_config()['brain'])
        hub = Hub('test', 'offline', load_config()['audio'])
        self.mem = object()
        manager = PluginManager(sched, hub, self.mem)
        manifest = {'id': 'p', 'type': 'python'}
        if permissions is not None:
            manifest['permissions'] = permissions
        return PluginContext(manager, manifest), sched, hub

    def test_legacy_plugin_keeps_full_access(self):
        ctx, sched, hub = self.make_ctx(None)
        self.assertFalse(ctx.restricted)
        self.assertIs(ctx.scheduler, sched)
        self.assertIs(ctx.hub, hub)
        self.assertIs(ctx.memory, self.mem)
        self.assertTrue(ctx.offer('hi'))
        self.assertEqual(ctx.status, hub.status)

    def test_restricted_speak_only(self):
        ctx, sched, hub = self.make_ctx(['speak'])
        self.assertTrue(ctx.restricted)
        self.assertIsNone(ctx.scheduler)
        self.assertIsNone(ctx.hub)
        self.assertIsNone(ctx.memory)
        self.assertEqual(ctx.status, {})
        self.assertTrue(ctx.offer('hi'))
        self.assertTrue(sched.queue)

    def test_restricted_without_speak_is_denied(self):
        ctx, sched, _ = self.make_ctx(['memory'])
        self.assertFalse(ctx.offer('hi'))
        self.assertFalse(sched.queue)
        self.assertIs(ctx.memory, self.mem)

    def test_restricted_empty_denies_everything(self):
        ctx, sched, _ = self.make_ctx([])
        self.assertFalse(ctx.offer('hi'))
        self.assertIsNone(ctx.memory)
        self.assertEqual(ctx.status, {})
        self.assertFalse(sched.queue)

    def test_status_permission_gates_status(self):
        ctx, _, hub = self.make_ctx(['status'])
        self.assertEqual(ctx.status, hub.status)
        self.assertIsNone(ctx.memory)


if __name__ == '__main__':
    unittest.main()