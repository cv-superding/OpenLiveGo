"""Offline Windows packaging regressions; never compile or launch the application."""

import ast
import contextlib
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import venv
from pathlib import Path, PurePosixPath
from unittest import mock
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_go_source as exporter

try:
    import package_windows as packager
except ModuleNotFoundError as error:
    if error.name != 'package_windows':
        raise
    packager = None

ROOT = Path(__file__).resolve().parents[1]
STUB_IDS = ('break-reminder', 'chat-milestones', 'stream-welcome', 'hourly-chime',
            'keyword-checkin', 'game-ats', 'game-ets2', 'game-minecraft')
MODULES = (
    'github.com/coder/websocket@v1.8.15', 'github.com/go-ole/go-ole@v1.3.0',
    'github.com/tetratelabs/wazero@v1.12.0', 'github.com/wailsapp/go-webview2@v1.0.22',
    'golang.org/x/sys@v0.44.0', 'golang.org/x/text@v0.22.0', 'gopkg.in/yaml.v3@v3.0.1',
)
# Deliberately non-distributable fixtures, not substitute upstream license texts.
LICENSE_INPUTS = {
    'github.com/coder/websocket@v1.8.15/LICENSE.txt': 'coder-websocket-LICENSE.txt',
    'github.com/go-ole/go-ole@v1.3.0/LICENSE': 'go-ole-LICENSE',
    'github.com/tetratelabs/wazero@v1.12.0/LICENSE': 'wazero-LICENSE',
    'github.com/tetratelabs/wazero@v1.12.0/NOTICE': 'wazero-NOTICE',
    'github.com/wailsapp/go-webview2@v1.0.22/LICENSE': 'go-webview2-LICENSE',
    'github.com/wailsapp/go-webview2@v1.0.22/webviewloader/LICENSE': 'go-webview2-webviewloader-LICENSE',
    'golang.org/x/sys@v0.44.0/LICENSE': 'x-sys-LICENSE',
    'golang.org/x/text@v0.22.0/LICENSE': 'x-text-LICENSE',
    'gopkg.in/yaml.v3@v3.0.1/LICENSE': 'yaml.v3-LICENSE',
    'gopkg.in/yaml.v3@v3.0.1/NOTICE': 'yaml.v3-NOTICE',
}


def pe_image():
    data = bytearray(512)
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 0x3c, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HH', data, 0x84, 0x8664, 1)
    struct.pack_into('<HHH', data, 0x94, 240, 0x22, 0x20b)
    struct.pack_into('<H', data, 0x98 + 68, 2)
    return bytes(data)


class LegacyEntryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='openlive-legacy-test-')
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.project = self.work / '桌宠 project with spaces'
        self.project.mkdir()
        self.unrelated = self.work / 'unrelated'
        self.unrelated.mkdir()
        self.legacy = self.project / 'legacy/desktop-pet'

    def copy_entries(self):
        self.legacy.mkdir(parents=True)
        for name in ('pet.py', 'pet.bat', 'Pet-Go.bat'):
            shutil.copyfile(ROOT / 'legacy/desktop-pet' / name, self.legacy / name)
        launcher = self.project / 'legacy/python-launcher'
        launcher.mkdir()
        shutil.copyfile(ROOT / 'legacy/python-launcher/launcher_paths.py', launcher / 'launcher_paths.py')

    def test_three_root_entries_are_physically_moved(self):
        for name in ('pet.py', 'pet.bat', 'Pet-Go.bat'):
            with self.subTest(name=name):
                self.assertFalse((ROOT / name).exists(), 'old root entry remains')
                self.assertTrue((ROOT / 'legacy/desktop-pet' / name).is_file())

    def test_moved_python_pet_keeps_repository_resources_without_gui_imports(self):
        self.copy_entries()
        script = self.legacy / 'pet.py'
        tree = ast.parse(script.read_text(encoding='utf-8'))
        boundary = next(i for i, node in enumerate(tree.body)
                        if isinstance(node, ast.ImportFrom) and node.module == 'PIL')
        nodes = tree.body[:boundary]
        resources = {'ROOT', 'CHIBI', 'ACTIONS_DIR', 'FRAMES_DIR'}
        nodes += [node for node in tree.body[boundary:] if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id in resources
                          for target in node.targets)]
        namespace = {'__file__': str(script)}
        with mock.patch.object(sys, 'path', list(sys.path)), mock.patch.dict(sys.modules):
            sys.modules.pop('launcher_paths', None)
            exec(compile(ast.Module(body=nodes, type_ignores=[]), str(script), 'exec'), namespace)
        self.assertEqual(namespace['ROOT'], self.project)
        self.assertEqual(namespace['CHIBI'], self.project / 'assets/chibi/chibi_base.png')
        self.assertEqual(namespace['ACTIONS_DIR'], self.project / 'assets/actions')
        self.assertEqual(namespace['FRAMES_DIR'], self.project / 'assets/frames2')

    @unittest.skipUnless(os.name == 'nt', 'Windows batch regression requires cmd.exe')
    def test_moved_python_batch_uses_root_venv_from_unrelated_directory(self):
        self.copy_entries()
        venv.EnvBuilder(with_pip=False).create(self.project / 'dafeiyu-vtuber/.venv')
        (self.legacy / 'pet.py').write_text(
            'import json\nfrom pathlib import Path\n'
            'root = Path(__file__).resolve().parents[2]\n'
            '(root / "called.json").write_text(json.dumps(str(Path.cwd())), encoding="utf-8")\n',
            encoding='utf-8')
        result = self.run_batch(self.legacy / 'pet.bat')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(Path(json.loads((self.project / 'called.json').read_text(encoding='utf-8'))),
                         self.project)

    def test_root_go_batch_entries_are_retired(self):
        self.assertTrue((ROOT / 'tools/windows/Build-Go.bat').is_file())
        for name in ('Build-Go.bat', 'OpenLive-Go.bat'):
            with self.subTest(name=name):
                self.assertFalse((ROOT / name).exists(), 'old root entry remains')

    def test_go_batch_uses_legacy_output_and_preserves_arguments(self):
        script = (ROOT / 'legacy/desktop-pet/Pet-Go.bat').read_bytes()
        self.assertTrue(script.isascii())
        source = script.decode('ascii')
        self.assertIn('build\\legacy\\desktop-pet\\OpenLiveGo-pet.exe', source)
        self.assertIn('call "%ROOT%tools\\windows\\Build-Go.bat" --with-pet', source)
        self.assertRegex(source, r'(?m)^start "" "[^"\r\n]*OpenLiveGo-pet[.]exe" %\*')
        self.assertIn('pushd "%ROOT%"', source)

    def run_batch(self, script, *args, env=None):
        environment = dict(os.environ, PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1')
        if env:
            environment.update(env)
        return subprocess.run([environment.get('COMSPEC', 'cmd.exe'), '/d', '/c', str(script), *args],
            cwd=self.unrelated, env=environment, input=b'\n', stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)

    def fake_build(self, *args):
        source = ROOT / 'tools/windows/Build-Go.bat'
        self.assertTrue(source.is_file(), 'build script has not been moved')
        script = self.project / 'tools/windows/Build-Go.bat'
        script.parent.mkdir(parents=True)
        shutil.copyfile(source, script)
        tools = self.work / 'fake tools'
        tools.mkdir()
        # CMD comes first; go.exe only satisfies the real script's where check.
        (tools / 'go.exe').write_bytes(b'not executable; go.cmd must handle every call')
        (tools / 'go.cmd').write_text(
            '@echo off\n'
            '>>"%GO_TEST_LOG%" echo %*\n'
            'if "%~1"=="run" (\n'
            '  if not exist internal\\startup mkdir internal\\startup\n'
            '  >internal\\startup\\appicon_windows_amd64.syso echo fixture\n'
            '  exit /b 0\n)\n'
            'if not "%~1"=="build" exit /b 7\n'
            'if not exist internal\\startup\\appicon_windows_amd64.syso exit /b 8\n'
            ':output\n'
            'if "%~1"=="-o" (\n  >"%~2" echo fixture\n  exit /b 0\n)\n'
            'shift\nif not "%~1"=="" goto output\nexit /b 9\n', encoding='ascii')
        log = self.work / 'go-calls.txt'
        system = Path(os.environ['SystemRoot']) / 'System32'
        result = self.run_batch(script, *args, env={
            'PATH': str(tools) + os.pathsep + str(system), 'PATHEXT': '.CMD;.EXE;.BAT;.COM',
            'GO_TEST_LOG': str(log), 'GOPROXY': 'off', 'GOSUMDB': 'off', 'GOVCS': '*:off',
        })
        self.assertEqual(result.returncode, 0, result.stdout)
        return log.read_text(encoding='ascii').splitlines()

    @unittest.skipUnless(os.name == 'nt', 'Windows batch regression requires cmd.exe')
    def test_default_build_only_produces_main_executable(self):
        calls = self.fake_build()
        self.assertEqual(len(calls), 2, calls)
        self.assertTrue(calls[0].startswith('run -C tools\\winicon '), calls)
        self.assertTrue(calls[1].endswith('./cmd/openlive'), calls)
        self.assertEqual([p.relative_to(self.project).as_posix()
                          for p in self.project.rglob('*.exe')], ['OpenLiveGo.exe'])
        self.assertFalse((self.project / 'build').exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows batch regression requires cmd.exe')
    def test_explicit_pet_build_only_adds_nested_legacy_executable(self):
        calls = self.fake_build('--with-pet')
        self.assertEqual(len(calls), 3, calls)
        self.assertTrue(calls[-1].endswith('./cmd/pet'), calls)
        self.assertIn('-o build\\legacy\\desktop-pet\\OpenLiveGo-pet.exe', calls[-1])
        self.assertEqual({p.relative_to(self.project).as_posix()
                          for p in self.project.rglob('*.exe')},
                         {'OpenLiveGo.exe', 'build/legacy/desktop-pet/OpenLiveGo-pet.exe'})


class PackagingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix='openlive-package-test-')
        cls.addClassCleanup(temporary.cleanup)
        cls.work = Path(temporary.name)
        cls.source_zip = cls.work / 'source.zip'
        cls.revision, cls.source_digest = exporter.export(ROOT, cls.source_zip)
        cls.brand = {p: subprocess.check_output(['git', '--no-replace-objects', 'show',
                     cls.revision + ':' + p], cwd=ROOT) for p in (
                         'app-icon.ico', 'app-icon.png', 'launcher_ui/mark.png',
                         'launcher_ui/studio-portrait.webp')}
        with ZipFile(cls.source_zip) as archive:
            cls.sources = {n.removeprefix('OpenLiveGo/'): archive.read(n) for n in archive.namelist()}

    def setUp(self):
        self.assertIsNotNone(packager, 'Windows packager has not been implemented')
        temporary = tempfile.TemporaryDirectory(prefix='openlive-package-case-')
        self.addCleanup(temporary.cleanup)
        self.case = Path(temporary.name)
        self.output = self.case / 'OpenLiveGo-windows-amd64.zip'

    def fake_build(self, source, executable):
        for name, content in self.brand.items():
            self.assertEqual((source / name).read_bytes(), content, name)
        self.assertFalse((source / '.git').exists())
        self.assertFalse((source / 'launcher_settings.json').exists())
        self.assertFalse((source / 'dafeiyu-vtuber/.env').exists())
        self.assertTrue((source / 'tools/windows/Build-Go.bat').is_file())
        self.assertTrue((source / 'legacy/desktop-pet/Pet-Go.bat').is_file())
        for name in ('Build-Go.bat', 'OpenLive-Go.bat', 'pet.py', 'pet.bat', 'Pet-Go.bat',
                     'legacy/desktop-pet/pet.py', 'legacy/desktop-pet/pet.bat'):
            self.assertFalse((source / name).exists(), name)
        self.build_tree = source
        self.assertFalse(executable.exists())
        executable.write_bytes(pe_image())
        return 'go1.27.1', {'licenses/' + name: b'fixture-only\n' for name in (
            'Go-LICENSE', *LICENSE_INPUTS.values()) if name != 'wazero-LICENSE'}

    def test_archive_has_one_gui_exe_runtime_resources_and_stable_metadata(self):
        with mock.patch.object(packager, 'build_windows', self.fake_build):
            revision, digest = packager.package(ROOT, self.output)
        self.assertFalse(self.build_tree.exists(), 'temporary source tree leaked')
        self.assertEqual(revision, self.revision)
        self.assertEqual(digest, hashlib.sha256(self.output.read_bytes()).hexdigest())
        with ZipFile(self.output) as archive:
            self.assertIsNone(archive.testzip())
            names = archive.namelist()
            self.assertEqual(names, sorted(set(names)))
            self.assertTrue(all(n.startswith('OpenLiveGo/') for n in names))
            self.assertEqual([n for n in names if n.lower().endswith('.exe')],
                             ['OpenLiveGo/OpenLiveGo.exe'])
            for entry in archive.infolist():
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(entry.create_system, 3)
                self.assertEqual(entry.external_attr >> 16, 0o100644)
            files = {n.removeprefix('OpenLiveGo/'): archive.read(n) for n in names}
        for name in ('app-icon.ico', 'app-icon.png', 'launcher_ui/mark.png',
                     'dafeiyu-vtuber/config.yaml', 'plugins/go/livego/plugin.json',
                     'plugins/go/livego/README.md', 'licenses/wazero-LICENSE'):
            self.assertEqual(files[name], self.brand.get(name, self.sources[name]), name)
        for name in files:
            path = PurePosixPath(name)
            self.assertNotIn(path.suffix.lower(), {'.go', '.bat', '.cmd', '.ps1', '.syso', '.pyc'})
            self.assertFalse(set(path.parts) & {'.git', 'tools', 'cmd', 'internal', 'docs', 'runtime', 'legacy',
                                                'testdata', 'assets', 'memory', 'dsh-whale', 'whale-maid'})
            self.assertFalse(any(p.lower().startswith('.env') or 'settings' in p.lower() for p in path.parts), name)
            self.assertNotIn('pet', name.lower())
        self.assertNotIn('README.md', files)
        self.assertNotIn('plugins/README.md', files)
        self.assertNotIn('launcher_ui/studio-portrait.webp', files)  # embedded, not a pet asset
        metadata = json.loads(files['SOURCE.json'])
        self.assertEqual(metadata['formatVersion'], 1)
        self.assertEqual(metadata['sourceCommit'], self.revision)
        self.assertEqual(metadata['sourceExportSHA256'], self.source_digest)
        self.assertEqual(metadata['sourceExportScope'], 'sanitized-baseline-before-branding')
        self.assertEqual(metadata['brandAssets'], {p: hashlib.sha256(b).hexdigest()
                                                 for p, b in self.brand.items()})
        for path in self.brand:
            self.assertNotEqual(self.brand[path], self.sources[path])  # source exporter stays independent
        self.assertEqual(metadata['goVersion'], 'go1.27.1')
        self.assertEqual(metadata['target'], 'windows/amd64')
        self.assertEqual(metadata['files'], {p: hashlib.sha256(b).hexdigest()
                                            for p, b in files.items() if p != 'SOURCE.json'})
        self.assertIn('WebView2', files['START-HERE.txt'].decode())
        self.assertIn('Python 3.10+', files['START-HERE.txt'].decode())
        self.assertNotIn('无编译产物', files['THIRD_PARTY_NOTICES.md'].decode())
        self.assertIn('yaml', files['THIRD_PARTY_NOTICES.md'].decode())
        self.assertIn('Apache', files['THIRD_PARTY_NOTICES.md'].decode())
        notice = files['THIRD_PARTY_NOTICES.md'].decode()
        for path in self.brand:
            self.assertIn(path, notice)
        self.assertIn('不能按根 MIT', notice)
        self.assertNotIn('图标、启动器内嵌图片、overlay 图层和插件图标均', notice)
        second = self.case / 'repeat.zip'
        with mock.patch.object(packager, 'build_windows', self.fake_build):
            packager.package(ROOT, second)
        self.assertEqual(self.output.read_bytes(), second.read_bytes())
        with mock.patch.object(packager, 'build_windows', side_effect=AssertionError('must fail before build')):
            with self.assertRaises(FileExistsError):
                packager.package(ROOT, self.output)

    def test_plugins_layers_and_only_three_required_demo_fixtures_survive(self):
        sources = dict(self.sources)
        for name in ('private.env', 'dafeiyu-vtuber/overlay/private.json', 'assets/chibi/private.png',
                     'dafeiyu-vtuber/runtime/private.json', 'plugins/builtin/game-ats/fixtures/private.json'):
            sources[name] = b'private'
        files = packager.select_runtime(sources)
        self.assertTrue(all(b != b'private' for b in files.values()))
        self.assertEqual({n for n in files if n.endswith('.py')},
                         {f'plugins/builtin/{p}/plugin.py' for p in STUB_IDS})
        for plugin in STUB_IDS:
            self.assertEqual(files[f'plugins/builtin/{plugin}/plugin.py'],
                             b'# Metadata stub only. OpenLive implements this plugin in Go.\n')
        manifests = [p for p in files if p.endswith('/plugin.json')]
        self.assertEqual(len(manifests), 18)
        for name in manifests:
            manifest = json.loads(files[name])
            for field in ('entry', 'file', 'icon', 'readmeFile'):
                if value := manifest.get(field):
                    self.assertIn(str(PurePosixPath(name).with_name(value)), files)
        self.assertEqual({n for n in files if '/fixtures/' in n}, {
            'plugins/builtin/game-ats/fixtures/telemetry.json',
            'plugins/builtin/game-ets2/fixtures/telemetry.json',
            'plugins/builtin/game-minecraft/fixtures/status.json'})
        expected_overlay = {p for p in self.sources if p.startswith('dafeiyu-vtuber/overlay/')}
        self.assertEqual({p for p in files if p.startswith('dafeiyu-vtuber/overlay/')}, expected_overlay)
        for name, content in files.items():
            if name.endswith(('.md', '.txt')):
                import re
                for link in re.findall(r'\]\(([^)]+)\)', content.decode()):
                    if not link.startswith(('https://', 'http://')):
                        self.assertIn(link, files, (name, link))

    def test_stub_changes_missing_entries_and_new_python_fail_closed(self):
        path = 'plugins/builtin/game-ats/plugin.py'
        for content in (None, b'print("do not execute")\n', self.sources[path] + b'# extra\n'):
            sources = dict(self.sources)
            if content is None:
                del sources[path]
            else:
                sources[path] = content
            with self.subTest(content=content), self.assertRaises(ValueError):
                packager.select_runtime(sources)
        sources = dict(self.sources)
        sources['plugins/builtin/game-ats/extra.py'] = b'# not reviewed\n'
        with self.assertRaises(ValueError):
            packager.select_runtime(sources)
        sources = dict(self.sources)
        path = 'plugins/builtin/game-ats/plugin.json'
        manifest = json.loads(sources[path])
        manifest['entry'] = '../private.py'
        sources[path] = exporter.json_bytes(manifest)
        with self.assertRaises(ValueError):
            packager.select_runtime(sources)

    def test_unsafe_zip_names_duplicates_links_and_file_parent_collisions_are_rejected(self):
        for names in (
            ['.'], ['../private'], ['/abs'], ['C:/private'], ['a\\b'], ['a/../b'], ['a//b'],
            ['a:stream'], ['CON.txt'], ['a.'], ['a '], ['a\x00b'], ['a', 'A'], ['a', 'a/b'],
        ):
            with self.subTest(names=names), self.assertRaises(ValueError):
                packager.validate_paths(names)
        for member in ('../outside', 'OpenLiveGo/../outside', 'Other/LICENSE'):
            archive = self.case / 'unsafe.zip'
            with ZipFile(archive, 'w') as destination:
                destination.writestr(member, b'untrusted')
            with self.subTest(member=member), self.assertRaises(ValueError):
                packager.read_export(archive)
        archive = self.case / 'link.zip'
        entry = ZipInfo('OpenLiveGo/LICENSE')
        entry.create_system = 3
        entry.external_attr = 0o120777 << 16
        with ZipFile(archive, 'w') as destination:
            destination.writestr(entry, b'../private')
        with self.assertRaises(ValueError):
            packager.read_export(archive)
        with self.assertRaises(FileExistsError):
            packager.materialize(self.case, {'LICENSE': b'cannot overwrite existing directory'})

    def test_output_protection_and_build_failure_leave_no_archive_or_source_tree(self):
        directory = self.case / 'existing.zip'
        directory.mkdir()
        for path in (directory, self.case / '.git' / 'new.zip', self.case / 'not-a-zip.exe'):
            with self.subTest(path=path), mock.patch.object(packager, 'build_windows',
                    side_effect=AssertionError('must reject destination first')):
                with self.assertRaises((ValueError, FileExistsError)):
                    packager.package(ROOT, path)
        def failed(source, executable):
            self.build_tree = source
            raise RuntimeError('compiler failed')
        with mock.patch.object(packager, 'build_windows', failed):
            with self.assertRaisesRegex(RuntimeError, 'compiler failed'):
                packager.package(ROOT, self.output)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.build_tree.exists())
        for mutation in ('machine', 'subsystem', 'signature'):
            data = bytearray(pe_image())
            position = {'machine': 0x84, 'subsystem': 0x98 + 68, 'signature': 0}[mutation]
            data[position] = 0
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                packager.validate_executable(bytes(data))

    def test_dirty_and_untracked_worktree_data_never_reach_build_or_metadata(self):
        repo = self.case / 'repo'
        repo.mkdir()
        _, raw = exporter.read_sources(ROOT)
        for name, content in (raw | self.brand).items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        def git(*args):
            return subprocess.check_output(['git', '-c', 'user.name=Package test',
                '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false', *args],
                cwd=repo, stderr=subprocess.PIPE)
        git('init', '-q')
        git('add', '-f', '.')
        git('commit', '-qm', 'Public source fixture')
        revision = git('rev-parse', 'HEAD').decode().strip()
        original = (repo / 'cmd/openlive/main.go').read_bytes()
        (repo / 'cmd/openlive/main.go').write_bytes(b'dirty source')
        for path in self.brand:
            (repo / path).write_bytes(b'dirty brand, not a Git HEAD input')
        git('add', 'cmd/openlive/main.go', *self.brand)
        for name in ('launcher_settings.json', 'dafeiyu-vtuber/.env', 'cmd/openlive/private.go',
                     'build/OpenLiveGo.exe'):
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'private')
        def build(source, executable):
            self.assertEqual((source / 'cmd/openlive/main.go').read_bytes(), original)
            self.assertFalse((source / 'cmd/openlive/private.go').exists())
            return self.fake_build(source, executable)
        with mock.patch.object(packager, 'build_windows', build):
            actual, _ = packager.package(repo, self.output)
        self.assertEqual(actual, revision)
        self.assertEqual((repo / 'build/OpenLiveGo.exe').read_bytes(), b'private')
        with ZipFile(self.output) as archive:
            self.assertEqual(json.loads(archive.read('OpenLiveGo/SOURCE.json'))['sourceCommit'], revision)

    def test_branding_is_pinned_to_revision_and_missing_or_symlink_blobs_fail_closed(self):
        with mock.patch.object(packager.subprocess, 'check_output',
                               wraps=subprocess.check_output) as git:
            self.assertEqual(packager.read_branding(ROOT, self.revision), self.brand)
        for call in git.call_args_list:
            command = call.args[0]
            self.assertIn('--no-replace-objects', command)
            self.assertTrue(any(arg == self.revision or arg.startswith(self.revision + ':')
                                for arg in command), command)
        tree = b''.join(b'100644 blob ' + b'0' * 40 + b'\t' + p.encode() + b'\0'
                        for p in self.brand)
        for invalid in (b'', tree.replace(b'100644', b'120000', 1)):
            with mock.patch.object(packager.subprocess, 'check_output', return_value=invalid), \
                    self.assertRaisesRegex(ValueError, 'brand|Brand'):
                packager.read_branding(ROOT, self.revision)

    def test_dependency_lock_changes_require_license_review(self):
        files = dict(self.sources)
        files['go.mod'] += b'\nrequire example.invalid/new v1.0.0\n'
        with self.assertRaisesRegex(ValueError, 'review|Review'):
            packager.validate_locks(files)

    def test_exact_cached_license_bytes_missing_notices_and_optional_patents(self):
        cache, goroot = self.case / 'modules', self.case / 'go'
        expected = {'licenses/Go-LICENSE': b'Go fixture\r\n'}
        (goroot).mkdir()
        (goroot / 'LICENSE').write_bytes(expected['licenses/Go-LICENSE'])
        for name, target in LICENSE_INPUTS.items():
            path = cache / name
            path.parent.mkdir(parents=True, exist_ok=True)
            data = ('fixture ' + name + '\r\n').encode()
            path.write_bytes(data)
            expected['licenses/' + target] = data
        # These modules must never be scanned or accidentally redistributed.
        (cache / 'private-module').mkdir()
        (cache / 'private-module/LICENSE').write_bytes(b'private')
        self.assertEqual(packager.load_licenses(cache, goroot), expected)
        for name in ('github.com/tetratelabs/wazero@v1.12.0/NOTICE',
                     'github.com/wailsapp/go-webview2@v1.0.22/webviewloader/LICENSE',
                     'gopkg.in/yaml.v3@v3.0.1/NOTICE'):
            path = cache / name
            data = path.read_bytes()
            path.unlink()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'license|NOTICE'):
                packager.load_licenses(cache, goroot)
            path.write_bytes(data)
        (goroot / 'PATENTS').write_bytes(b'Go patent fixture\n')
        expected['licenses/Go-PATENTS'] = b'Go patent fixture\n'
        self.assertEqual(packager.load_licenses(cache, goroot), expected)

    def test_builder_uses_clean_windows_gui_commands_and_rejects_unreviewed_dependencies(self):
        source = self.case / 'source'
        packager.materialize(source, self.sources)
        executable = self.case / 'built.exe'
        calls = []
        env_result = {'GOMODCACHE': str(self.case / 'cache'), 'GOROOT': str(self.case / 'go'),
                      'GOVERSION': 'go1.27.1', 'GOHOSTOS': 'windows', 'GOHOSTARCH': 'amd64'}
        def run(command, **kwargs):
            calls.append((command, kwargs))
            env = kwargs['env']
            expected = {'GOOS': 'windows', 'GOARCH': 'amd64', 'CGO_ENABLED': '0',
                        'GOTOOLCHAIN': 'local', 'GOWORK': 'off', 'GOENV': 'off', 'GOFLAGS': '',
                        'GOPROXY': 'off', 'GOSUMDB': 'off', 'GOVCS': '*:off'}
            for name, value in expected.items():
                self.assertEqual(env[name], value, name)
            self.assertNotIn('native_webview2loader', ' '.join(command))
            self.assertNotIn('./cmd/pet', command)
            if command[1] == 'env':
                return subprocess.CompletedProcess(command, 0, stdout=json.dumps(env_result).encode())
            if command[1] == 'list':
                return subprocess.CompletedProcess(command, 0, stdout=('\n'.join(MODULES) + '\n').encode())
            if command[1] == 'run':
                (source / 'internal/startup/appicon_windows_amd64.syso').write_bytes(b'icon')
            if command[1] == 'build':
                self.assertIn('-trimpath', command)
                self.assertIn('-buildvcs=false', command)
                self.assertIn('-ldflags=-H windowsgui', command)
                self.assertEqual(command[-1], './cmd/openlive')
                self.assertTrue((source / 'internal/startup/appicon_windows_amd64.syso').is_file())
                executable.write_bytes(pe_image())
            return subprocess.CompletedProcess(command, 0, stdout=b'')
        with mock.patch.dict(os.environ, {'GOFLAGS': '-tags=native_webview2loader', 'GOWORK': 'private.work'}), \
                mock.patch.object(packager.shutil, 'which', return_value='C:/Go/bin/go.exe'), \
                mock.patch.object(packager.subprocess, 'run', run), \
                mock.patch.object(packager, 'load_licenses', return_value={'licenses/Go-LICENSE': b'fixture'}):
            version, licenses = packager.build_windows(source, executable)
        self.assertEqual(version, 'go1.27.1')
        self.assertIn('licenses/Go-LICENSE', licenses)
        self.assertEqual([c[0][1] for c in calls], ['env', 'mod', '-C', 'list', 'run', 'build'])
        self.assertEqual(calls[4][0][2:], ['-C', 'tools/winicon', '-mod=readonly', '.'])
        self.assertEqual(executable.read_bytes(), pe_image())
        rejected = self.case / 'unreviewed'
        rejected.mkdir()
        source = rejected / 'source'
        source.mkdir()
        def unreviewed(command, **kwargs):
            if command[1] == 'list':
                return subprocess.CompletedProcess(command, 0,
                    stdout=('\n'.join((*MODULES, 'example.invalid/extra@v1.0.0'))).encode())
            return run(command, **kwargs)
        with mock.patch.object(packager.shutil, 'which', return_value='C:/Go/bin/go.exe'), \
                mock.patch.object(packager.subprocess, 'run', unreviewed), \
                mock.patch.object(packager, 'load_licenses', side_effect=AssertionError('must reject modules first')):
            with self.assertRaisesRegex(ValueError, 'Unreviewed linked modules'):
                packager.build_windows(source, rejected / 'never-built.exe')
        self.assertFalse((rejected / 'never-built.exe').exists())

    def test_cli_supports_output_and_has_no_prebuilt_executable_option(self):
        with mock.patch.object(packager, 'package', return_value=('a' * 40, 'b' * 64)) as package, \
                contextlib.redirect_stdout(io.StringIO()):
            packager.main(['--output', str(self.output)])
        self.assertEqual(package.call_args.args, (ROOT, self.output))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            packager.main(['--exe', 'untrusted.exe'])
        self.assertEqual(raised.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
