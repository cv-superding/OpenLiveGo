import hashlib
import io
import json
import posixpath
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_go_source as exporter

ROOT = Path(__file__).resolve().parents[1]


class SourceSelectionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git('init', '-q')

    def git(self, *args):
        return subprocess.check_output([
            'git', '-c', 'user.name=OpenLive test', '-c', 'user.email=test@example.invalid',
            '-c', 'commit.gpgsign=false', *args,
        ], cwd=self.repo, stderr=subprocess.PIPE)

    def test_reads_only_selected_blobs_from_head(self):
        source = 'cmd/openlive/main.go'
        included = (source, 'internal/game/context.go', 'internal/game/context_test.go',
                    'internal/live/game_diagnostics.go', 'internal/live/game_diagnostics_test.go',
                    'tools/windows/Build-Go.bat', 'legacy/desktop-pet/Pet-Go.bat')
        excluded = (
            'Build-Go.bat', 'OpenLive-Go.bat', 'tools/windows/private.bat',
            'legacy/python-launcher/launcher.py', 'legacy/python-launcher/launcher_paths.py',
            'legacy/python-launcher/launcher_frame.py',
            'legacy/python-launcher/DaFeiYu-Live.spec', 'legacy/python-launcher/启动OpenLive.bat',
            'pet.py', 'pet.bat', 'Pet-Go.bat',
            'legacy/desktop-pet/pet.py', 'legacy/desktop-pet/pet.bat',
            'launcher_settings.json', 'dafeiyu-vtuber/.env', 'dafeiyu-vtuber/config.yaml',
            'dafeiyu-vtuber/vendor/douyin_live/fetcher.py',
            'dafeiyu-vtuber/overlay/avatar/packs/dsh-whale/pack.json',
            'launcher_ui/studio-portrait.webp', 'plugins/builtin/game-ats/plugin.py',
            'plugins/builtin/game-ats/icon.png', 'internal/desktop/private.json',
            'dist/openlive.exe', 'internal/desktop/local_debug.go',
            'plugins/builtin/unreviewed/plugin.json', 'launcher_ui/notes.js',
        )
        for name in (*included, *excluded):
            file = self.repo / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b'committed\n')
        self.git('add', '-f', '--', *included, *excluded)
        self.git('commit', '-qm', 'Fixture')
        for name in (source, 'tools/windows/Build-Go.bat'):
            (self.repo / name).write_bytes(b'staged edit\n')
            self.git('add', '--', name)
            (self.repo / name).write_bytes(b'worktree edit\n')
        (self.repo / 'cmd/openlive/main_test.go').write_bytes(b'untracked\n')
        _, files = exporter.read_sources(self.repo)
        self.assertEqual(files, {name: b'committed\n' for name in included})
        with self.assertRaisesRegex(ValueError, 'LICENSE'):
            exporter.export(self.repo, self.repo / 'incomplete.zip')
        self.assertFalse((self.repo / 'incomplete.zip').exists())

    def test_rejects_git_symlinks_without_following_them(self):
        # This works on Windows even without local symlink privileges.
        (self.repo / 'target').write_bytes(b'../private')
        blob = self.git('hash-object', '-w', 'target').decode().strip()
        self.git('update-index', '--add', '--cacheinfo', f'120000,{blob},LICENSE')
        self.git('commit', '-qm', 'Link')
        with self.assertRaisesRegex(ValueError, 'LICENSE'):
            exporter.read_sources(self.repo)


class CandidateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.first = Path(tmp.name) / 'first.zip'
        exporter.export(ROOT, cls.first)
        with ZipFile(cls.first) as archive:
            cls.files = {n.removeprefix('OpenLiveGo/'): archive.read(n) for n in archive.namelist()}

    def test_repeatable_and_no_overwrite(self):
        second = self.first.with_name('second.zip')
        exporter.export(ROOT, second)
        self.assertEqual(hashlib.sha256(self.first.read_bytes()).digest(),
                         hashlib.sha256(second.read_bytes()).digest())
        with self.assertRaises(FileExistsError):
            exporter.export(ROOT, self.first)

    def test_archive_scope_and_notices(self):
        with ZipFile(self.first) as archive:
            self.assertIsNone(archive.testzip())
            names = archive.namelist()
            self.assertEqual(len(names), len(set(names)))
            self.assertTrue(all(n.startswith('OpenLiveGo/') for n in names))
        for name in self.files:
            path = PurePosixPath(name)
            self.assertNotIn(path.suffix.lower(), {'.exe', '.syso', '.webm', '.zip', '.gz', '.wasm', '.pyc', '.pyo', '.pyw'})
            self.assertFalse(set(path.parts) & {'..', '.git', '.env', 'vendor', 'runtime',
                                                'dsh-whale', 'whale-maid', 'launcher_settings.json'}, name)
            self.assertFalse(name.startswith('dafeiyu-vtuber/memory/'), name)
        self.assertIn('tools/windows/Build-Go.bat', self.files)
        self.assertIn('legacy/desktop-pet/Pet-Go.bat', self.files)
        for name in ('Build-Go.bat', 'OpenLive-Go.bat', 'pet.py', 'pet.bat', 'Pet-Go.bat',
                     'legacy/desktop-pet/pet.py', 'legacy/desktop-pet/pet.bat'):
            self.assertNotIn(name, self.files)
        readme = self.files['README.md'].decode()
        self.assertIn('tools\\windows\\Build-Go.bat', readme)
        self.assertIn('legacy\\desktop-pet\\Pet-Go.bat', readme)
        self.assertIn('--with-pet', readme)
        self.assertIn(r'.\OpenLiveGo.exe -offline', readme)
        self.assertNotIn('build\\OpenLiveGo.exe', readme)
        self.assertNotIn('build\\OpenLiveGo-pet.exe', readme)
        self.assertIn('docs/GO.md', self.files)
        self.assertIn('docs/GO_PLUGINS.md', self.files)
        self.assertIn('plugins/README.md', self.files)
        self.assertIn(b'127.0.0.1', self.files['dafeiyu-vtuber/config.yaml'])
        for name in ('LICENSE', 'dafeiyu-vtuber/LICENSE', 'plugins/builtin/theme-dark/LICENSE'):
            self.assertEqual(self.files[name], subprocess.check_output(['git', 'show', f'HEAD:{name}'], cwd=ROOT))
        for name in ('README.md', 'THIRD_PARTY_NOTICES.md'):
            for url in re.findall(r'\]\(([^)]+)\)', self.files[name].decode()):
                if not url.startswith('https://'):
                    self.assertIn(url, self.files)
        self.assertIn(b'Apache-2.0', self.files['THIRD_PARTY_NOTICES.md'])
        self.assertIn(b'Copyright 2020-2023 wazero authors', self.files['THIRD_PARTY_NOTICES.md'])
        self.assertIn(b'wazero-LICENSE', self.files['THIRD_PARTY_NOTICES.md'])
        guide = 'docs/GO_PLUGINS.md'
        for url in re.findall(r'\]\(([^)]+)\)', self.files[guide].decode()):
            if url.startswith(('https://', 'http://', 'mailto:')):
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(guide), url.split('#', 1)[0]))
            self.assertTrue(target in self.files or any(path.startswith(target.rstrip('/') + '/') for path in self.files), url)

    def test_project_links_match_go_modules(self):
        module = b'github.com/cv-superding/OpenLiveGo'
        self.assertEqual(self.files['go.mod'].splitlines()[0], b'module ' + module)
        self.assertEqual(self.files['tools/winicon/go.mod'].splitlines()[0], b'module ' + module + b'/tools/winicon')
        self.assertIn(b'](https://' + module + b')', self.files['README.md'])

    def test_icon_order_matches_windows_resource_group(self):
        ico = self.files['app-icon.ico']
        count = int.from_bytes(ico[4:6], 'little')
        widths = [ico[6 + 16 * i] or 256 for i in range(count)]
        self.assertEqual(widths, [256, 128, 96, 64, 48, 32, 24, 16])
        with Image.open(io.BytesIO(ico)) as image:
            for size in widths:
                image.size = (size, size)
                image.load()
                self.assertNotEqual(image.getpixel((size // 2, size // 2))[3], 0)

    def test_replaces_art_and_supplies_all_layers(self):
        for name in ('app-icon.ico', 'app-icon.png', 'launcher_ui/mark.png',
                     'launcher_ui/studio-portrait.webp', 'assets/chibi/chibi_base.png',
                     'dafeiyu-vtuber/overlay/shared/whale.svg', 'plugins/builtin/hourly-chime/icon.png'):
            self.assertNotEqual(self.files[name], subprocess.check_output(['git', 'show', f'HEAD:{name}'], cwd=ROOT))
        avatar = 'dafeiyu-vtuber/overlay/avatar/'
        config = json.loads(self.files[avatar + 'avatar.json'])
        self.assertEqual(config['renderer'], 'layers')
        pack_file = avatar + config['pack']
        pack = json.loads(self.files[pack_file])
        self.assertTrue(pack['commercialUse'])
        self.assertNotIn(b'dsh-whale', self.files[avatar + 'avatar.js'])
        layers = pack['layers']
        self.assertEqual(set(layers['eyes']), {'open', 'closed'})
        self.assertEqual(set(layers['mouth']), {'open', 'half', 'closed'})
        for image in (layers['base'], *layers['eyes'].values(), *layers['mouth'].values()):
            path = str(PurePosixPath(pack_file).with_name(image))
            with Image.open(io.BytesIO(self.files[path])) as layer:
                self.assertEqual(layer.size, (pack['canvas']['width'], pack['canvas']['height']))
                self.assertIsNotNone(layer.getbbox())
                self.assertEqual(layer.getpixel((0, 0))[3], 0)

    def test_sample_leaves_space_for_the_default_subtitles(self):
        avatar = 'dafeiyu-vtuber/overlay/avatar/'
        config = json.loads(self.files[avatar + 'avatar.json'])
        display = config['display']
        pack_file = avatar + config['pack']
        pack = json.loads(self.files[pack_file])
        canvas = pack['canvas']
        scale = display['charHeight'] / canvas['charHeight']
        path = str(PurePosixPath(pack_file).with_name(pack['layers']['base']))
        with Image.open(io.BytesIO(self.files[path])) as base:
            left, _, right, bottom = base.getbbox()
        # Landscape layout.js reserves 400 px to the right of the subtitle card.
        self.assertGreaterEqual(display['anchorX'] + (left - canvas['anchorX']) * scale, 1496 + 16)
        self.assertLessEqual(display['anchorX'] + (right - canvas['anchorX']) * scale, 1920 - 24)
        self.assertLessEqual(display['anchorY'] + (bottom - canvas['anchorY']) * scale, 1080 - 24)

    def test_edge_sources_and_embedded_bridge_match_head(self):
        for name in ('edge.go', 'edge_test.go', 'edge_online_test.go', 'edge_bridge.py'):
            path = 'internal/speech/' + name
            with self.subTest(path=path):
                self.assertTrue(path in self.files, path)
                self.assertEqual(self.files[path], subprocess.check_output(
                    ['git', '--no-replace-objects', 'show', f'HEAD:{path}'], cwd=ROOT))
                if name == 'edge.go':
                    self.assertIn(b'//go:embed edge_bridge.py', self.files[path].splitlines())

    def test_game_diagnostics_sources_match_head(self):
        for name in ('game_diagnostics.go', 'game_diagnostics_test.go'):
            path = 'internal/live/' + name
            with self.subTest(path=path):
                self.assertTrue(path in self.files, path)
                self.assertEqual(self.files[path], subprocess.check_output(
                    ['git', '--no-replace-objects', 'show', f'HEAD:{path}'], cwd=ROOT))

    def test_edge_runtime_requirements(self):
        readme = self.files['README.md'].decode()
        self.assertNotIn('构建和运行均无需 Python', readme)
        for term in ('-tts edge', '联网', 'Python 3.10+', 'edge-tts'):
            self.assertIn(term, readme)

    def test_plugins_include_data_and_not_legacy_impls(self):
        plugins = [f for f in self.files if f.startswith('plugins/') and f.endswith('/plugin.json')]
        self.assertIn('plugins/go/livego/plugin.json', plugins)
        self.assertEqual(len(plugins), 18)
        for name in plugins:
            manifest = json.loads(self.files[name])
            for field in ('file', 'icon', 'readmeFile', 'entry'):
                if filename := manifest.get(field):
                    self.assertIn(str(PurePosixPath(name).with_name(filename)), self.files)
            if manifest.get('entry'):
                self.assertEqual(manifest['entry'], 'plugin.py')
            if manifest['id'] == 'game-minecraft':
                self.assertNotIn(b'minecraft_status.py', self.files[name])
        bridge = 'internal/speech/edge_bridge.py'
        stubs = {f'plugins/builtin/{plugin}/plugin.py' for plugin in (
            'break-reminder', 'chat-milestones', 'stream-welcome', 'hourly-chime', 'keyword-checkin',
            'game-ats', 'game-ets2', 'game-minecraft',
        )}
        self.assertEqual({n for n in exporter.source_paths() if n.lower().endswith('.py')}, {bridge})
        self.assertEqual({n for n in self.files if n.lower().endswith('.py')}, stubs | {bridge})
        for path in stubs:
            self.assertEqual(self.files[path], b'# Metadata stub only. OpenLive implements this plugin in Go.\n', path)
        self.assertEqual(sum(n.endswith('/LICENSE') and n.startswith('plugins/') for n in self.files), 17)
        for name in plugins:
            manifest = json.loads(self.files[name])
            self.assertEqual(manifest.get('license'), 'MIT', name)
            if name.startswith('plugins/builtin/'):
                self.assertIn(str(PurePosixPath(name).with_name('LICENSE')), self.files, name)


if __name__ == '__main__':
    unittest.main()
