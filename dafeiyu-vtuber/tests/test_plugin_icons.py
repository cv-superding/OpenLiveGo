"""Icon contracts use temporary packages only; no network or plugin execution."""
import ast
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib

from host import plugin_data, plugin_market as market


SIGNATURE = b'\x89PNG\r\n\x1a\n'
PREFIX = 'data:image/png;base64,'
LIMIT = 128 * 1024


def chunk(kind, value):
    return (struct.pack('>I', len(value)) + kind + value
            + struct.pack('>I', zlib.crc32(kind + value) & 0xffffffff))


def png(width=1, height=1, *, depth=8, color=6, compression=0, filtering=0,
        interlace=0, pixels=None, extra=b''):
    header = struct.pack('>IIBBBBB', width, height, depth, color,
                         compression, filtering, interlace)
    if pixels is None:
        pixels = (b'\0' + b'\x40\x80\xc0\xff' * width) * height
    return (SIGNATURE + chunk(b'IHDR', header) + extra
            + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))


def uri(raw):
    return PREFIX + base64.b64encode(raw).decode('ascii')


class PluginIconTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='dafeiyu-icons-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        appdata = self.root / 'appdata'
        appdata.mkdir()
        self.enterContext(patch.dict(os.environ, {'APPDATA': str(appdata),
                                                 'LOCALAPPDATA': str(appdata)}))
        self.enterContext(patch.object(subprocess, 'Popen',
                                       side_effect=AssertionError('No child processes')))
        self.enterContext(patch.object(market.urllib.request, 'build_opener',
                                       side_effect=AssertionError('No network')))
        self.plugins = self.root / 'plugins'
        self.builtin = self.plugins / 'builtin'
        self.installed = self.plugins / 'installed'
        self.builtin.mkdir(parents=True)
        self.installed.mkdir()
        self.enterContext(patch.multiple(
            market, PLUGINS=self.plugins, BUILTIN=self.builtin, INSTALLED=self.installed,
            CATALOG=self.plugins / 'catalog.json', REMOTE=self.plugins / 'remote.json',
            STATE=self.plugins / 'state.json'))
        self.write_json(market.CATALOG, {'plugins': []})
        self.raw = png()

    def write_json(self, path, value):
        path.write_text(json.dumps(value), encoding='utf-8')

    def plugin(self, folder=None, kind='python', *, declaration=True, raw=None, **changes):
        folder = folder or self.root / 'local-plugin'
        folder.mkdir(parents=True, exist_ok=True)
        manifest = {'id': folder.name, 'version': '1.0.0', 'type': kind}
        if kind in ('theme', 'startup'):
            manifest['file'] = 'payload.json'
            payload = ({'schema': 1, 'tokens': {}} if kind == 'theme'
                       else {'schema': 1, 'hostMode': 'preview'})
            self.write_json(folder / 'payload.json', payload)
        elif kind == 'persona':
            manifest['file'] = 'persona.md'
            (folder / 'persona.md').write_text('A fixture persona.', encoding='utf-8')
        else:
            manifest['entry'] = 'plugin.py'
            (folder / 'plugin.py').write_text('raise AssertionError("Never execute")\n', encoding='utf-8')
        if declaration:
            manifest['icon'] = 'icon.png'
        manifest.update(changes)
        self.write_json(folder / 'plugin.json', manifest)
        (folder / 'icon.png').write_bytes(self.raw if raw is None else raw)
        return folder, manifest

    def remote(self, **changes):
        item = {'id': 'icon-test', 'version': '2.0.0', 'type': 'python',
                'download': 'https://example.test/plugin.zip',
                'icon': 'icon.png', 'icon_data': uri(self.raw)}
        item.update(changes)
        return item

    def row(self, plugin_id):
        return next(item for item in market.catalog()['items'] if item['id'] == plugin_id)

    def test_local_manifests_supply_png_data_for_all_plugin_types(self):
        for kind in ('python', 'game', 'persona', 'theme', 'startup'):
            with self.subTest(kind=kind):
                folder, _ = self.plugin(self.root / kind, kind)
                manifest = market.read_manifest(folder)
                self.assertIsNotNone(manifest)
                self.assertEqual(manifest.get('icon'), 'icon.png')
                self.assertEqual(manifest.get('icon_data'), uri(self.raw))

    def test_legacy_and_undeclared_icons_stay_usable_without_embedded_data(self):
        for kind in ('python', 'persona', 'theme', 'startup'):
            with self.subTest(kind=kind):
                folder, _ = self.plugin(self.root / kind, kind, declaration=False,
                                        icon_data=uri(self.raw))
                manifest = market.read_manifest(folder)
                self.assertIsNotNone(manifest)
                self.assertEqual(manifest.get('icon_data'), '')
                self.assertEqual(manifest.get('icon'), '')

    def test_missing_corrupt_and_directory_icons_do_not_break_normal_plugins(self):
        folder, _ = self.plugin()
        icon = folder / 'icon.png'
        for raw in (b'', b'not a PNG', b'<svg onload="alert(1)"/>', self.raw[:33]):
            icon.write_bytes(raw)
            manifest = market.read_manifest(folder)
            self.assertIsNotNone(manifest)
            self.assertEqual(manifest.get('icon_data'), '')
        icon.unlink()
        self.assertEqual(market.read_manifest(folder).get('icon_data'), '')
        icon.mkdir()
        self.assertEqual(market.read_manifest(folder).get('icon_data'), '')

    def test_only_exact_fixed_icon_filename_is_accepted(self):
        for value in ('../icon.png', './icon.png', 'nested/icon.png', r'..\icon.png',
                      '/icon.png', 'C:/icon.png', r'C:\icon.png', '//server/icon.png',
                      'https://example.test/icon.png', 'file:///icon.png', 'icon.png:stream',
                      'ICON.PNG', 'icon.png\0', '', None, 42, [], {}):
            with self.subTest(value=value):
                folder, _ = self.plugin(icon=value, icon_data=uri(self.raw))
                manifest = market.read_manifest(folder)
                self.assertIsNotNone(manifest)
                self.assertEqual(manifest.get('icon_data'), '')
                self.assertEqual(manifest.get('icon'), '')

    def test_local_rejects_symlink_icons_even_when_target_is_inside_package(self):
        folder, _ = self.plugin()
        icon = folder / 'icon.png'
        icon.unlink()
        target = folder / 'other.png'
        target.write_bytes(self.raw)
        try:
            icon.symlink_to(target)
        except OSError as exc:
            self.skipTest(f'Symlink creation unavailable: {exc}')
        self.assertEqual(market.read_manifest(folder).get('icon_data'), '')
        icon.unlink()
        outside = self.root / 'outside.png'
        outside.write_bytes(self.raw)
        icon.symlink_to(outside)
        self.assertEqual(market.read_manifest(folder).get('icon_data'), '')

    def test_local_rejects_linked_plugin_directory(self):
        folder, _ = self.plugin()
        alias = self.root / 'linked-plugin'
        try:
            alias.symlink_to(folder, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f'Symlink creation unavailable: {exc}')
        self.assertEqual(market.read_manifest(alias).get('icon_data'), '')

    def test_windows_reparse_points_and_symlink_metadata_are_rejected(self):
        folder, _ = self.plugin()
        original = Path.lstat
        for blocked in (folder / 'icon.png', folder, folder.parent):
            for mode, attributes in ((stat.S_IFLNK, 0), (stat.S_IFREG, 0x400)):
                def lstat(path, *args, **kwargs):
                    if path == blocked:
                        return SimpleNamespace(st_mode=mode, st_file_attributes=attributes)
                    return original(path, *args, **kwargs)
                with self.subTest(blocked=blocked.name, mode=mode), patch.object(Path, 'lstat', lstat):
                    self.assertEqual(market.read_manifest(folder).get('icon_data'), '')

    def test_install_does_not_turn_linked_icon_into_trusted_regular_file(self):
        folder, _ = self.plugin(self.builtin / 'icon-test')
        self.write_json(market.CATALOG, {'plugins': [{'id': 'icon-test', 'builtin': True}]})
        original = Path.lstat
        def lstat(path, *args, **kwargs):
            if path == folder / 'icon.png':
                return SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)
            return original(path, *args, **kwargs)
        with patch.object(Path, 'lstat', lstat):
            result = market.install('icon-test')
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.row('icon-test').get('icon_data'), '')
        self.assertFalse((self.installed / 'icon-test' / 'icon.png').exists())

    def test_valid_palette_grayscale_truecolor_and_adam7_are_supported(self):
        variants = [png(depth=1, color=0, pixels=b'\0\x80'),
                    png(color=2, pixels=b'\0\x40\x80\xc0'),
                    png(depth=16, color=4, pixels=b'\0\0\xff\xff\xff'),
                    png(depth=1, color=3, pixels=b'\0\x80',
                        extra=chunk(b'PLTE', b'\0\0\0\xff\xff\xff')),
                    png(interlace=1)]
        split = len(zlib.compress(b'\0\x40\x80\xc0\xff')) // 2
        compressed = zlib.compress(b'\0\x40\x80\xc0\xff')
        variants.append(self.raw[:33] + chunk(b'IDAT', compressed[:split])
                        + chunk(b'IDAT', compressed[split:]) + chunk(b'IEND', b''))
        for index, raw in enumerate(variants):
            with self.subTest(case=index):
                folder, _ = self.plugin(raw=raw)
                self.assertEqual(market.read_manifest(folder).get('icon_data'), uri(raw))
                self.assertEqual(market._entry_from_remote(self.remote(icon_data=uri(raw))).get('icon_data'), uri(raw))

    def test_byte_limit_is_inclusive_for_local_and_remote_icons(self):
        exact = png(extra=chunk(b'tEXt', b'Comment\0' + b'x' * (LIMIT - len(self.raw) - 20)))
        self.assertEqual(len(exact), LIMIT)
        for raw, accepted in ((exact, True), (exact + b'x', False)):
            with self.subTest(size=len(raw)):
                folder, _ = self.plugin(raw=raw)
                expected = uri(raw) if accepted else ''
                self.assertEqual(market.read_manifest(folder).get('icon_data'), expected)
                self.assertEqual(market._entry_from_remote(self.remote(icon_data=uri(raw))).get('icon_data'), expected)

    def test_dimensions_crc_chunk_bounds_and_png_header_are_validated(self):
        corrupt_crc = bytearray(self.raw)
        corrupt_crc[29] ^= 1
        bad_stream = (self.raw[:33] + chunk(b'IDAT', b'not zlib') + chunk(b'IEND', b''))
        invalid = [b'JPEG' + self.raw[4:], bytes(corrupt_crc), self.raw[:-1],
                   self.raw + b'trailing', self.raw[:33] + chunk(b'IEND', b''),
                   self.raw[:33] + struct.pack('>I', 0xffffffff) + b'IDAT',
                   png(0, 1), png(1, 0), png(513, 1), png(1, 513),
                   png(depth=3), png(color=1), png(compression=1), png(filtering=1),
                   png(interlace=2), png(pixels=b'\0'), png(pixels=b'\5abcd'),
                   png(extra=chunk(b'IHDR', self.raw[16:29])),
                   png(extra=chunk(b'ABCD', b'x')), bad_stream]
        for index, raw in enumerate(invalid):
            with self.subTest(case=index):
                folder, _ = self.plugin(raw=raw)
                self.assertIsNotNone(market.read_manifest(folder))
                self.assertEqual(market.read_manifest(folder).get('icon_data'), '')
                self.assertEqual(market._entry_from_remote(self.remote(icon_data=uri(raw))).get('icon_data'), '')
        folder, _ = self.plugin(raw=png(512, 512))
        self.assertTrue(market.read_manifest(folder).get('icon_data'))

    def test_remote_preserves_validated_data_and_never_fetches_icon_urls(self):
        valid = market._entry_from_remote(self.remote(icon_url='https://example.test/icon.png'))
        self.assertEqual(valid.get('icon'), 'icon.png')
        self.assertEqual(valid.get('icon_data'), uri(self.raw))
        for data in ('https://example.test/icon.png', 'data:image/svg+xml;base64,PHN2Zy8+',
                     'data:image/jpeg;base64,AAAA', PREFIX + '!!!!', PREFIX + 'AAAA',
                     uri(self.raw) + '\n', None, [], {}, 12, PREFIX + 'A' * (LIMIT * 2)):
            with self.subTest(data=str(data)[:60]):
                item = market._entry_from_remote(self.remote(icon_data=data))
                self.assertIsNotNone(item)
                self.assertEqual(item.get('icon_data'), '')
        for icon in ('https://example.test/icon.png', '../icon.png', None, []):
            item = market._entry_from_remote(self.remote(icon=icon))
            self.assertEqual(item.get('icon_data'), '')
            self.assertEqual(item.get('icon'), '')

    def test_remote_refresh_and_cached_catalog_revalidate_icon_data(self):
        class Response:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(inner, limit):
                return json.dumps({'plugins': [self.remote()]}).encode()[:limit]

        class Opener:
            def open(inner, request, timeout):
                if request.full_url != 'https://example.test/catalog.json':
                    raise AssertionError('Unexpected URL')
                return Response()

        refreshed = market.refresh_remote('https://example.test/catalog.json', opener=Opener())
        self.assertTrue(refreshed['ok'], refreshed)
        self.assertEqual(self.row('icon-test').get('icon_data'), uri(self.raw))
        self.write_json(market.REMOTE, {'source': 'https://example.test/catalog.json',
                                       'items': [self.remote(icon_data='https://example.test/icon.png')]})
        self.assertEqual(self.row('icon-test').get('icon_data'), '')

    def large_icon_catalog(self):
        source = self.root / 'large-icon-market'
        source.mkdir()
        items, expected = [], {}
        for index in range(19):
            plugin_id = f'catalog-icon-{index:02d}'
            # Real, bounded RGBA PNGs with deterministic incompressible pixels.
            pixels = hashlib.shake_256(plugin_id.encode('ascii')).digest(104 * 104 * 4)
            raw = png(104, 104, pixels=b''.join(
                b'\0' + pixels[offset:offset + 416] for offset in range(0, len(pixels), 416)))
            manifest = {'id': plugin_id, 'version': '1.0.0', 'type': 'python',
                        'apiVersion': 1, 'entry': 'plugin.py', 'icon': 'icon.png'}
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                archive.writestr('plugin.json', json.dumps(manifest))
                archive.writestr('plugin.py', 'raise AssertionError("Never execute")\n')
                archive.writestr('icon.png', raw)
            package = output.getvalue()
            filename = plugin_id + '.zip'
            (source / filename).write_bytes(package)
            expected[plugin_id] = uri(raw)
            items.append({**manifest, 'package': filename,
                          'download': 'https://example.test/' + filename,
                          'sha256': hashlib.sha256(package).hexdigest(),
                          'icon_data': expected[plugin_id]})
        data = json.dumps({'plugins': items}, separators=(',', ':')).encode('utf-8')
        self.assertGreater(len(data), 1_000_000)
        self.assertLess(len(data), 2_000_000)
        (source / 'catalog.json').write_bytes(data)
        return source, data, expected

    def catalog_opener(self, data):
        def open_catalog(request, timeout):
            if request.full_url != 'https://example.test/catalog.json':
                raise AssertionError('Unexpected URL')
            response = io.BytesIO(data)
            response.status = 200
            return response
        return SimpleNamespace(open=open_catalog)

    def test_19_icon_catalog_over_old_limit_loads_local_and_cached_icons(self):
        source, _, expected = self.large_icon_catalog()
        result = market.refresh_local(str(source))
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['count'], 19)
        cached = json.loads(market._local_path().read_text(encoding='utf-8'))
        self.assertEqual({item['id']: item['icon_data'] for item in cached['items']}, expected)
        # Display must survive reloading the saved source cache, not the source JSON.
        (source / 'catalog.json').unlink()
        catalog = market.catalog()
        self.assertEqual(catalog['sourceKind'], 'local')
        self.assertEqual(len(catalog['items']), 19)
        self.assertEqual({item['id']: item['icon_data'] for item in catalog['items']}, expected)
        self.assertTrue(all(item['icon'] == 'icon.png' for item in catalog['items']))

    def test_19_icon_catalog_over_old_limit_loads_remote_icons(self):
        _, data, expected = self.large_icon_catalog()
        result = market.refresh_remote('https://example.test/catalog.json',
                                       opener=self.catalog_opener(data))
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['count'], 19)
        cached = json.loads(market.REMOTE.read_text(encoding='utf-8'))
        self.assertEqual({item['id']: item['icon_data'] for item in cached['items']}, expected)
        catalog = market.catalog()
        self.assertEqual(catalog['sourceKind'], 'remote')
        self.assertEqual(len(catalog['items']), 19)
        self.assertEqual({item['id']: item['icon_data'] for item in catalog['items']}, expected)

    def test_catalog_over_two_mb_is_rejected_without_replacing_cached_source(self):
        source, data, _ = self.large_icon_catalog()
        # Whitespace keeps this valid 19-entry JSON; only its byte size is invalid.
        oversized = data + b' ' * (2_000_001 - len(data))
        self.assertEqual(len(oversized), 2_000_001)
        self.write_json(market.REMOTE, {'source': 'https://example.test/catalog.json',
                                       'items': [self.remote()]})
        previous = market.REMOTE.read_bytes()
        (source / 'catalog.json').write_bytes(oversized)
        self.assertFalse(market.refresh_local(str(source))['ok'])
        self.assertFalse(market._local_path().exists())
        self.assertEqual(market.REMOTE.read_bytes(), previous)
        result = market.refresh_remote('https://example.test/catalog.json',
                                       opener=self.catalog_opener(oversized))
        self.assertFalse(result['ok'], result)
        self.assertEqual(market.REMOTE.read_bytes(), previous)
        self.assertEqual(self.row('icon-test')['icon_data'], uri(self.raw))

    def test_builtin_installed_and_candidate_icons_keep_installed_priority(self):
        folder, _ = self.plugin(self.builtin / 'icon-test')
        self.write_json(market.CATALOG, {'plugins': [{'id': 'icon-test', 'builtin': True}]})
        self.assertEqual(self.row('icon-test').get('icon_data'), uri(self.raw))
        self.assertTrue(market.install('icon-test')['ok'])
        record = market.installed_plugins()[0]
        self.assertEqual(record['manifest'].get('icon_data'), uri(self.raw))
        candidate_raw = png(2, 1)
        self.write_json(market.REMOTE, {'source': 'https://example.test/catalog.json',
                                       'items': [self.remote(icon_data=uri(candidate_raw))]})
        row = self.row('icon-test')
        self.assertEqual(row['version'], '2.0.0')
        self.assertEqual(row['installedVersion'], '1.0.0')
        self.assertEqual(row.get('icon_data'), uri(self.raw))
        self.assertEqual(row['installedManifest'].get('icon_data'), uri(self.raw))
        (self.installed / folder.name / 'icon.png').unlink()
        self.assertEqual(self.row('icon-test').get('icon_data'), '')

    def test_legacy_installed_display_uses_validated_builtin_without_changing_installation(self):
        plugin_id = 'game-ets2'
        folder, _ = self.plugin(
            self.installed / plugin_id, 'game', declaration=False,
            permissions=['speak'], requirements=['example-package>=1'],
            game={'kind': 'ets2', 'capabilities': ['read-state']})
        (folder / 'icon.png').unlink()
        (folder / '.install-generation').write_text('game:' + 'a' * 32, encoding='ascii')
        builtin_raw = png(2, 1)
        self.plugin(self.builtin / plugin_id, 'game', raw=builtin_raw, version='2.0.0',
                    permissions=['status'], game={'kind': 'different-builtin-game'})
        self.write_json(market.CATALOG, {'plugins': [{'id': plugin_id, 'builtin': True}]})
        self.write_json(market.STATE, {plugin_id: False})
        self.write_json(market.REMOTE, {'source': 'https://example.test/catalog.json',
                                       'items': [self.remote(id=plugin_id, type='python',
                                                             version='9.0.0', icon_data=uri(png(3, 1)))]})
        installed_manifest = market.read_manifest(folder)
        signature = market.runtime_signature()
        before = {path.relative_to(self.plugins).as_posix():
                  (path.read_bytes(), path.stat().st_mtime_ns)
                  for path in self.plugins.rglob('*') if path.is_file()}
        with patch.object(market.urllib.request, 'urlopen',
                          side_effect=AssertionError('No network during display')):
            row = self.row(plugin_id)
        after = {path.relative_to(self.plugins).as_posix():
                 (path.read_bytes(), path.stat().st_mtime_ns)
                 for path in self.plugins.rglob('*') if path.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(market.read_manifest(folder), installed_manifest)
        self.assertEqual(market.runtime_signature(), signature)
        self.assertEqual(row['installedManifest'], installed_manifest)
        self.assertEqual(row['installedVersion'], '1.0.0')
        self.assertEqual(row['installedType'], 'game')
        self.assertEqual(row['installedGame'], {'kind': 'ets2', 'capabilities': ['read-state']})
        self.assertFalse(row['enabled'])
        self.assertEqual(row['version'], '9.0.0')
        self.assertEqual(row['type'], 'python')
        self.assertEqual(row.get('icon'), 'icon.png')
        self.assertEqual(row.get('icon_data'), uri(builtin_raw))
        self.assertEqual(row['installedManifest'].get('icon_data'), '')

    def test_legacy_installed_display_builtin_fallback_supports_all_plugin_types(self):
        for kind in ('python', 'game', 'persona', 'theme', 'startup'):
            with self.subTest(kind=kind):
                plugin_id = 'legacy-' + kind
                folder, _ = self.plugin(self.installed / plugin_id, kind, declaration=False)
                builtin_raw = png(2, 1)
                self.plugin(self.builtin / plugin_id, kind, raw=builtin_raw)
                self.write_json(market.CATALOG, {'plugins': [{'id': plugin_id, 'builtin': True}]})
                row = self.row(plugin_id)
                self.assertFalse(row['installedBroken'])
                self.assertEqual(row.get('icon_data'), uri(builtin_raw))
                self.assertEqual(row['installedManifest'], market.read_manifest(folder))
                self.assertEqual(row['installedManifest'].get('icon_data'), '')

    def test_legacy_installed_display_requires_matching_valid_builtin_manifest(self):
        for case in ('wrong-type', 'wrong-id', 'incompatible-builtin', 'missing-entry', 'bad-json',
                     'incompatible-installed'):
            with self.subTest(case=case):
                plugin_id = 'legacy-' + case
                self.plugin(self.installed / plugin_id, 'game', declaration=False,
                            apiVersion=2 if case == 'incompatible-installed' else 1)
                builtin, _ = self.plugin(
                    self.builtin / plugin_id, 'python' if case == 'wrong-type' else 'game',
                    id='other-id' if case == 'wrong-id' else plugin_id,
                    apiVersion=2 if case == 'incompatible-builtin' else 1)
                if case == 'missing-entry':
                    (builtin / 'plugin.py').unlink()
                elif case == 'bad-json':
                    (builtin / 'plugin.json').write_text('{', encoding='utf-8')
                self.write_json(market.CATALOG, {'plugins': [{'id': plugin_id, 'builtin': True}]})
                row = self.row(plugin_id)
                self.assertFalse(row['installedBroken'])
                self.assertEqual(row.get('icon'), '')
                self.assertEqual(row.get('icon_data'), '')

    def test_legacy_installed_display_rejects_invalid_builtin_icons(self):
        for case in ('missing', 'corrupt', 'oversized-dimensions', 'undeclared', 'directory'):
            with self.subTest(case=case):
                plugin_id = 'legacy-icon-' + case
                self.plugin(self.installed / plugin_id, declaration=False)
                builtin, _ = self.plugin(self.builtin / plugin_id, declaration=case != 'undeclared',
                                         raw=png(513, 1) if case == 'oversized-dimensions' else
                                         b'not a PNG' if case == 'corrupt' else self.raw)
                if case in ('missing', 'directory'):
                    (builtin / 'icon.png').unlink()
                    if case == 'directory':
                        (builtin / 'icon.png').mkdir()
                self.write_json(market.CATALOG, {'plugins': [{'id': plugin_id, 'builtin': True}]})
                row = self.row(plugin_id)
                self.assertFalse(row['installedBroken'])
                self.assertEqual(row.get('icon'), '')
                self.assertEqual(row.get('icon_data'), '')

    def test_declared_but_invalid_installed_icons_never_use_builtin_fallback(self):
        cases = [('missing', 'icon.png'), ('corrupt', 'icon.png'), ('directory', 'icon.png'),
                 ('invalid-name', '../icon.png'), ('empty', ''), ('null', None)]
        for case, declaration in cases:
            with self.subTest(case=case):
                plugin_id = 'declared-' + case
                folder, _ = self.plugin(self.installed / plugin_id, icon=declaration)
                if case in ('missing', 'directory'):
                    (folder / 'icon.png').unlink()
                    if case == 'directory':
                        (folder / 'icon.png').mkdir()
                elif case == 'corrupt':
                    (folder / 'icon.png').write_bytes(b'not a PNG')
                self.plugin(self.builtin / plugin_id, raw=png(2, 1))
                self.write_json(market.CATALOG, {'plugins': [{'id': plugin_id, 'builtin': True}]})
                row = self.row(plugin_id)
                self.assertFalse(row['installedBroken'])
                self.assertEqual(row.get('icon_data'), '')
                self.assertEqual(row['installedManifest'].get('icon_data'), '')

    def test_broken_legacy_installed_packages_never_use_builtin_fallback(self):
        for case in ('missing-entry', 'bad-json', 'wrong-id', 'invalid-data'):
            with self.subTest(case=case):
                plugin_id = 'broken-legacy-' + case
                kind = 'theme' if case == 'invalid-data' else 'python'
                folder, manifest = self.plugin(self.installed / plugin_id, kind, declaration=False)
                self.plugin(self.builtin / plugin_id, kind, raw=png(2, 1))
                self.write_json(market.CATALOG, {'plugins': [{'id': plugin_id, 'builtin': True}]})
                if case == 'missing-entry':
                    (folder / 'plugin.py').unlink()
                elif case == 'bad-json':
                    (folder / 'plugin.json').write_text('{', encoding='utf-8')
                elif case == 'wrong-id':
                    self.write_json(folder / 'plugin.json', {**manifest, 'id': 'other-id'})
                else:
                    self.write_json(folder / 'payload.json', {'schema': 1, 'tokens': {'unknown': 'bad'}})
                row = self.row(plugin_id)
                self.assertTrue(row['installedBroken'])
                self.assertIsNone(row['installedManifest'])
                self.assertEqual(row.get('icon_data'), '')

    def test_legacy_installed_display_never_borrows_remote_or_other_id_icons(self):
        plugin_id = 'legacy-without-builtin'
        self.plugin(self.installed / plugin_id, declaration=False)
        self.plugin(self.builtin / 'different-plugin', raw=png(2, 1))
        self.write_json(market.CATALOG, {'plugins': [{'id': 'different-plugin', 'builtin': True}]})
        self.write_json(market.REMOTE, {'source': 'https://example.test/catalog.json',
                                       'items': [self.remote(id=plugin_id, icon_data=uri(png(3, 1)))]})
        row = self.row(plugin_id)
        self.assertEqual(row['source'], 'remote')
        self.assertFalse(row['installedBroken'])
        self.assertEqual(row.get('icon'), '')
        self.assertEqual(row.get('icon_data'), '')

    def test_installed_own_icon_keeps_priority_over_different_builtin_and_remote(self):
        plugin_id = 'own-icon'
        self.plugin(self.installed / plugin_id)
        self.plugin(self.builtin / plugin_id, raw=png(2, 1))
        self.write_json(market.CATALOG, {'plugins': [{'id': plugin_id, 'builtin': True}]})
        self.write_json(market.REMOTE, {'source': 'https://example.test/catalog.json',
                                       'items': [self.remote(id=plugin_id, icon_data=uri(png(3, 1)))]})
        row = self.row(plugin_id)
        self.assertEqual(row.get('icon_data'), uri(self.raw))
        self.assertEqual(row['installedManifest'].get('icon_data'), uri(self.raw))

    def test_launcher_api_preserves_validated_catalog_and_installed_icon_data(self):
        # Compile the inspected API method without importing/starting the launcher.
        source = Path(__file__).resolve().parents[2] / 'launcher.py'
        tree = ast.parse(source.read_text(encoding='utf-8-sig'))
        api = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Api')
        method = next(node for node in api.body if isinstance(node, ast.FunctionDef)
                      and node.name == 'list_plugins')
        module = ast.Module(body=[method], type_ignores=[])
        namespace = {'plugin_market': market, 'host_alive': lambda: False}
        exec(compile(ast.fix_missing_locations(module), str(source), 'exec'), namespace)
        self.plugin(self.installed / 'icon-test')
        self.write_json(market.REMOTE, {'source': 'https://example.test/catalog.json',
                                       'items': [self.remote()]})
        response = namespace['list_plugins'](object())
        self.assertTrue(response['ok'], response)
        self.assertEqual(response['items'][0]['icon_data'], uri(self.raw))
        self.assertEqual(response['items'][0]['installedManifest']['icon_data'], uri(self.raw))
        self.assertFalse(response['hostRunning'])

    def test_broken_installed_placeholder_never_uses_candidate_icon(self):
        folder, _ = self.plugin(self.installed / 'icon-test')
        (folder / 'plugin.py').unlink()
        self.write_json(market.REMOTE, {'source': 'https://example.test/catalog.json',
                                       'items': [self.remote()]})
        row = self.row('icon-test')
        self.assertTrue(row['installedBroken'])
        self.assertIsNone(row['installedManifest'])
        self.assertEqual(row.get('icon_data'), '')
        self.assertEqual(market.enabled_plugins(), [])

    def test_theme_and_startup_icons_survive_local_zip_install(self):
        source = self.root / 'market-source'
        source.mkdir()
        items = []
        for kind in ('theme', 'startup'):
            folder, _ = self.plugin(self.root / kind, kind)
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                for path in folder.iterdir():
                    archive.writestr(path.name, path.read_bytes())
            data = output.getvalue()
            package = kind + '.zip'
            (source / package).write_bytes(data)
            items.append({'id': kind, 'version': '1.0.0', 'type': kind, 'package': package,
                          'sha256': hashlib.sha256(data).hexdigest(),
                          'icon': 'icon.png', 'icon_data': uri(self.raw)})
        self.write_json(source / 'catalog.json', {'plugins': items})
        refreshed = market.refresh_local(str(source))
        self.assertTrue(refreshed['ok'], refreshed)
        for kind in ('theme', 'startup'):
            self.assertEqual(self.row(kind).get('icon_data'), uri(self.raw))
            result = market.install(kind)
            self.assertTrue(result['ok'], result)
            self.assertFalse(result['restartRequired'])
            row = self.row(kind)
            self.assertEqual(row['installedManifest'].get('icon_data'), uri(self.raw))
            self.assertEqual((self.installed / kind / 'icon.png').read_bytes(), self.raw)
            payload = plugin_data.read_payload(self.installed / kind, row['installedManifest'])
            self.assertEqual(payload['schema'], 1)
            self.assertEqual(row['consumer'], 'launcher')

    def test_icon_declaration_does_not_relax_data_payload_schemas(self):
        for kind in ('theme', 'startup'):
            folder, manifest = self.plugin(self.root / kind, kind)
            for extra in ({'entry': 'plugin.py'}, {'requirements': ['requests']},
                          {'permissions': ['speak']}):
                with self.subTest(kind=kind, extra=extra), self.assertRaises(ValueError):
                    plugin_data.read_payload(folder, {**manifest, **extra})
            self.write_json(folder / 'payload.json', {'schema': 1, 'tokens': {},
                                                      'icon': 'icon.png', 'command': 'run'})
            with self.assertRaises(ValueError):
                plugin_data.read_payload(folder, manifest)

    def test_display_only_icon_bytes_do_not_change_host_runtime_signature(self):
        folder, _ = self.plugin(self.installed / 'icon-test')
        before = market.runtime_signature()
        (folder / 'icon.png').write_bytes(png(2, 1))
        self.assertEqual(market.runtime_signature(), before)

    def test_icon_update_and_rollback_preserve_bytes_and_disabled_state(self):
        folder, _ = self.plugin(self.builtin / 'icon-test')
        self.write_json(market.CATALOG, {'plugins': [{'id': 'icon-test', 'builtin': True}]})
        self.assertTrue(market.install('icon-test')['ok'])
        self.assertTrue(market.set_enabled('icon-test', False)['ok'])
        new_raw = png(2, 1)
        self.plugin(folder, raw=new_raw, version='1.0.1')
        self.assertTrue(market.install('icon-test', force=True)['ok'])
        self.assertEqual(self.row('icon-test').get('icon_data'), uri(new_raw))
        self.assertFalse(self.row('icon-test')['enabled'])
        result = market.rollback('icon-test')
        self.assertTrue(result['ok'], result)
        row = self.row('icon-test')
        self.assertEqual(row['installedVersion'], '1.0.0')
        self.assertEqual(row.get('icon_data'), uri(self.raw))
        self.assertFalse(row['enabled'])


if __name__ == '__main__':
    unittest.main()
