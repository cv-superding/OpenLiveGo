"""OBS 顺序启动回归：配置、路径和全部进程均隔离到临时目录。"""

from contextlib import ExitStack
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import launcher_paths
from scripts import make_obs


def load_launcher():
    original_read = Path.read_text

    def read_text(path, *args, **kwargs):
        if path.name == 'host-port.txt':
            raise FileNotFoundError(path)
        return original_read(path, *args, **kwargs)

    spec = importlib.util.spec_from_file_location('launcher_obs_test_target', ROOT / 'launcher.py')
    module = importlib.util.module_from_spec(spec)
    with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
        stack.enter_context(patch.dict(sys.modules, {'webview': types.ModuleType('webview')}))
        stack.enter_context(patch.object(Path, 'read_text', read_text))
        stack.enter_context(patch.object(launcher_paths, 'BASE', Path(temp)))
        stack.enter_context(patch.object(launcher_paths, 'CONFIG_PATH', Path(temp) / 'settings.json'))
        stack.enter_context(patch.object(launcher_paths, 'load_config', return_value={'server': {'port': 18765}}))
        spec.loader.exec_module(module)
    return module


launcher = load_launcher()


class ObsLaunchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.project = self.base / 'dafeiyu-vtuber'
        self.project.mkdir()
        (self.project / 'scripts').mkdir()
        shutil.copy2(ROOT / 'dafeiyu-vtuber' / 'scripts' / 'make_obs.py',
                     self.project / 'scripts' / 'make_obs.py')
        self.appdata = self.base / 'appdata'
        self.obs_dir = self.appdata / 'obs-studio'
        self.settings = self.base / 'isolated-settings.json'
        self.obs_exe = self.base / 'obs-install' / 'bin' / '64bit' / 'obs64.exe'
        self.obs_exe.parent.mkdir(parents=True)
        self.obs_exe.write_bytes(b'not an executable')
        self.py = self.project / '.venv' / 'Scripts' / 'python.exe'
        self.py.parent.mkdir(parents=True)
        self.py.write_bytes(b'not an interpreter')
        (self.project / 'config.yaml').write_text(
            'server:\n  port: 18765\noverlay:\n'
            '  game_delay_seconds: 0\n'
            '  game: {left: 456, top: 24, width: 1440, height: 810}\n'
            '  danmaku: {left: 24, top: 300, width: 408, height: 756}\n', encoding='utf-8')
        self.settings.write_text(json.dumps({'server': {'port': 18765},
            'obs': launcher_paths.DEFAULT_OBS}), encoding='utf-8')
        self.api = launcher.Api()
        state = {'window': None, 'host_proc': None, 'host_mode': None,
                 'busy': False, 'lock': threading.Lock(), 'obs_proc': None}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for target, name, value in (
            (launcher, 'BASE', self.base), (launcher, 'PROJECT', self.project),
            (launcher, 'HOST_LOG', self.project / 'runtime' / 'host.log'),
            (launcher, '_state', state), (launcher_paths, 'BASE', self.base),
            (launcher_paths, 'CONFIG_PATH', self.settings), (make_obs, 'ROOT', self.project),
        ):
            self.stack.enter_context(patch.object(target, name, value))
        self.stack.enter_context(patch.dict(launcher.os.environ, {'APPDATA': str(self.appdata)}))
        self.running = self.stack.enter_context(patch.object(launcher, 'obs_running', return_value=False))
        self.stack.enter_context(patch.object(launcher, 'host_alive', return_value=False))
        self.stack.enter_context(patch.object(launcher_paths, 'detect',
            return_value={'ok': True, 'path': str(self.obs_exe.parent), 'source': 'test'}))
        self.stack.enter_context(patch.object(launcher, 'sts2_plugin_enabled', return_value=False))
        self.stack.enter_context(patch.object(self.api, '_game_plugin_status', return_value=('test', True)))
        self.stack.enter_context(patch.object(self.api, '_venv_python', return_value=self.py))
        self.stack.enter_context(patch.object(self.api, '_push'))
        self.process = Mock()
        self.process.poll.return_value = None
        self.popen = self.stack.enter_context(patch.object(launcher.subprocess, 'Popen', return_value=self.process))
        self.stack.enter_context(patch.object(launcher.subprocess, 'run',
            side_effect=AssertionError('unexpected real process probe')))
        self.stream = self.stack.enter_context(patch.object(self.api, '_stream_process', side_effect=self.generate))

    @property
    def scene(self):
        return self.obs_dir / 'basic' / 'scenes' / 'DaFeiYu.json'

    @property
    def profile(self):
        return self.obs_dir / 'basic' / 'profiles' / 'DaFeiYu' / 'basic.ini'

    def generate(self, command, env, *args):
        self.assertTrue(launcher._state['busy'], '生成必须在同一 busy guard 内')
        self.assertEqual(Path(command[0]), self.py)
        self.assertEqual(Path(command[1]), self.project / 'scripts' / 'make_obs.py')
        with patch.object(sys, 'argv', command[1:]), patch('sys.stdout', new=io.StringIO()):
            make_obs.main()
        return 0, ['isolated fixture generated']

    def prime(self):
        result = self.api.make_obs_scene()
        self.assertTrue(result['ok'], result)
        self.stream.reset_mock()

    def checked_scene(self):
        # check() 不应真的运行 Python 的依赖检测。
        with patch.object(self.api, '_venv_python', return_value=self.base / 'missing-python.exe'):
            result = self.api.check()
        self.assertIsNone(result['error'], result)
        return result['items']['obsScene']

    def test_existing_scene_alone_is_not_ready_in_both_status_apis(self):
        self.scene.parent.mkdir(parents=True)
        self.scene.write_text('{}', encoding='utf-8')
        config = self.api.get_obs_config()
        self.assertTrue(config['sceneExists'])
        self.assertFalse(config.get('sceneReady', True), config)
        self.assertFalse(self.checked_scene()['ok'])

    def test_first_open_generates_before_launch_with_explicit_selection(self):
        (self.base / 'obs.bat').write_text('stale launcher', encoding='utf-8')
        events = []

        def generate(*args):
            events.append('generate')
            self.assertFalse(self.popen.called)
            return self.generate(*args)

        def popen(command, **kwargs):
            events.append('open')
            self.assertTrue(launcher._state['busy'])
            self.assertTrue(self.api.get_obs_config()['sceneReady'])
            self.assertEqual(command, [str(self.obs_exe), '--profile', 'DaFeiYu', '--collection', 'DaFeiYu'])
            self.assertEqual(kwargs['cwd'], str(self.obs_exe.parent))
            return self.process

        self.stream.side_effect = generate
        self.popen.side_effect = popen
        result = self.api.open_obs()
        self.assertTrue(result['ok'], result)
        self.assertEqual(events, ['generate', 'open'])
        self.assertFalse(launcher._state['busy'])
        self.assertTrue(self.checked_scene()['ok'])

    def test_generator_initializes_first_use_and_uses_explicit_settings_file(self):
        self.assertFalse(self.obs_dir.exists())
        result = self.api.make_obs_scene()
        self.assertTrue(result['ok'], result)
        self.assertTrue(self.scene.is_file())
        self.assertTrue(self.profile.is_file())
        command = self.stream.call_args.args[0]
        self.assertIn('--settings', command)
        self.assertEqual(Path(command[command.index('--settings') + 1]), self.settings)
        self.assertTrue(self.api.get_obs_config()['sceneReady'])

    def test_ready_open_does_not_regenerate_or_require_python(self):
        self.prime()
        self.py.unlink()
        result = self.api.open_obs()
        self.assertTrue(result['ok'], result)
        self.stream.assert_not_called()
        self.popen.assert_called_once()

    def test_saved_port_layout_and_source_changes_invalidate_readiness(self):
        for change in ('port', 'canvas', 'delay', 'sources', 'game', 'danmaku', 'components'):
            with self.subTest(change=change):
                self.prime()
                data = json.loads(self.settings.read_text(encoding='utf-8'))
                if change == 'port':
                    data['server']['port'] += 1
                elif change == 'canvas':
                    data['obs']['canvas']['width'] -= 10
                elif change == 'delay':
                    data['obs']['delay'] = 4
                elif change == 'sources':
                    data['obs']['sources']['music'] = False
                elif change == 'components':
                    data['obs']['components']['avatar']['left'] -= 1
                else:
                    data['obs'][change]['left'] += 1
                self.settings.write_text(json.dumps(data), encoding='utf-8')
                self.assertFalse(self.api.get_obs_config()['sceneReady'])
                self.assertFalse(self.checked_scene()['ok'])
                result = self.api.open_obs()
                self.assertTrue(result['ok'], result)
                self.stream.assert_called_once()
                launcher._state['obs_proc'] = None
                self.stream.reset_mock()
                self.popen.reset_mock()

    def test_unrelated_launcher_settings_do_not_invalidate_generation(self):
        self.prime()
        data = json.loads(self.settings.read_text(encoding='utf-8'))
        data['network'] = {'mode': 'direct'}
        data['paths'] = {'venv': 'unrelated'}
        self.settings.write_text(json.dumps(data), encoding='utf-8')
        self.assertTrue(self.api.get_obs_config()['sceneReady'])
        self.assertTrue(self.api.open_obs()['ok'])
        self.stream.assert_not_called()

    def test_config_generator_and_executable_changes_invalidate_readiness(self):
        self.prime()
        for path in (self.project / 'config.yaml', self.project / 'scripts' / 'make_obs.py'):
            with self.subTest(path=path):
                with path.open('a', encoding='utf-8') as output:
                    output.write('\n# modified input\n')
                self.assertFalse(self.api.get_obs_config()['sceneReady'])
                self.prime()
        other = self.obs_exe.parent / 'other'
        other.mkdir()
        (other / 'obs64.exe').write_bytes(b'other fake executable')
        with patch.object(launcher_paths, 'detect', return_value={'ok': True, 'path': str(other)}):
            self.assertFalse(self.api.get_obs_config()['sceneReady'])

    def test_missing_and_modified_outputs_invalidate_readiness(self):
        self.prime()
        for path in (self.scene, self.profile, self.project / 'runtime' / 'obs' / 'avatar.html',
                     self.project / 'obs.bat'):
            with self.subTest(path=path):
                path.unlink()
                self.assertFalse(self.api.get_obs_config()['sceneReady'])
                self.assertFalse(self.checked_scene()['ok'])
                self.prime()
                with path.open('a', encoding='utf-8') as output:
                    output.write('tampered')
                self.assertFalse(self.api.get_obs_config()['sceneReady'])
                self.prime()

    def test_nonzero_generation_never_launches_and_releases_guard(self):
        self.stream.side_effect = None
        self.stream.return_value = (1, ['fixture failure'])
        result = self.api.open_obs()
        self.assertFalse(result['ok'], result)
        self.popen.assert_not_called()
        self.assertFalse(launcher._state['busy'])

    def test_zero_exit_without_outputs_is_failure_for_generate_and_open(self):
        self.stream.side_effect = None
        self.stream.return_value = (0, [])
        for action in (self.api.make_obs_scene, self.api.open_obs):
            with self.subTest(action=action.__name__):
                result = action()
                self.assertFalse(result['ok'], result)
                self.popen.assert_not_called()
                self.assertFalse(launcher._state['busy'])

    def test_unexpected_generator_exception_is_failure_and_releases_guard(self):
        self.stream.side_effect = RuntimeError('fixture unexpected error')
        for action in (self.api.make_obs_scene, self.api.open_obs):
            with self.subTest(action=action.__name__):
                result = action()
                self.assertFalse(result['ok'], result)
                self.popen.assert_not_called()
                self.assertFalse(launcher._state['busy'])

    def test_launch_exception_returns_failure_and_releases_guard(self):
        self.prime()
        self.popen.side_effect = OSError('fixture spawn failure')
        result = self.api.open_obs()
        self.assertFalse(result['ok'], result)
        self.assertFalse(launcher._state['busy'])

    def test_running_obs_never_generates_overwrites_or_spawns(self):
        self.scene.parent.mkdir(parents=True)
        self.scene.write_text('preserve user scene', encoding='utf-8')
        self.running.return_value = True
        result = self.api.open_obs()
        self.assertTrue(result['ok'], result)
        self.assertTrue(result.get('alreadyRunning'), result)
        self.assertFalse(self.api.make_obs_scene()['ok'])
        self.assertEqual(self.scene.read_text(encoding='utf-8'), 'preserve user scene')
        self.stream.assert_not_called()
        self.popen.assert_not_called()

    def test_owned_starting_obs_prevents_duplicate_open_before_process_probe_catches_up(self):
        self.prime()
        first = self.api.open_obs()
        second = self.api.open_obs()
        self.assertTrue(first['ok'], first)
        self.assertTrue(second.get('alreadyRunning'), second)
        self.popen.assert_called_once()
        self.stream.assert_not_called()

    def test_busy_rejects_open_before_detection_or_generation(self):
        launcher._state['busy'] = True
        result = self.api.open_obs()
        self.assertFalse(result['ok'], result)
        self.stream.assert_not_called()
        self.popen.assert_not_called()
        self.running.assert_not_called()

    def test_obs_normal_rewrite_keeps_semantic_readiness(self):
        self.prime()
        data = json.loads(self.scene.read_text(encoding='utf-8'))
        uuids = {source['uuid']: f'rewritten-{index}' for index, source in enumerate(data['sources'])}
        for source in data['sources']:
            source['uuid'] = uuids[source['uuid']]
            source['private_settings'] = {'obs-added': True}
            source['settings']['obs-added-setting'] = 'ignored'
            if source['id'] == 'scene':
                for entry in source['settings']['items']:
                    entry['source_uuid'] = uuids[entry['source_uuid']]
                    entry['id'] += 100
        data['sources'].reverse()
        data['obs-added-metadata'] = 'ignored'
        data['virtual-camera'] = {'type2': 0, 'scene': '', 'obs-added': True}
        self.scene.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding='utf-8')
        with self.profile.open('a', encoding='utf-8') as output:
            output.write('\n[Output]\nMode=Advanced\n[SimpleOutput]\nVBitrate=9000\n')
        self.assertTrue(self.api.get_obs_config()['sceneReady'])
        self.assertTrue(self.checked_scene()['ok'])
        self.assertTrue(self.api.open_obs()['ok'])
        self.stream.assert_not_called()

    def test_semantic_layout_links_sources_and_canvas_damage_invalidates_readiness(self):
        for change in ('layout', 'link', 'source', 'page', 'canvas'):
            with self.subTest(change=change):
                self.prime()
                data = json.loads(self.scene.read_text(encoding='utf-8'))
                stage = next(source for source in data['sources'] if source['name'] == make_obs.STAGE)
                if change == 'layout':
                    stage['settings']['items'][0]['pos']['x'] += 5
                elif change == 'link':
                    stage['settings']['items'][0]['source_uuid'] = 'broken-link'
                elif change == 'source':
                    data['sources'] = [source for source in data['sources'] if source['id'] != 'browser_source']
                elif change == 'page':
                    source = next(source for source in data['sources'] if source['id'] == 'browser_source')
                    source['settings']['local_file'] = str(self.base / 'unrelated.html')
                else:
                    text = self.profile.read_text(encoding='utf-8-sig').replace('BaseCX=1920', 'BaseCX=1919')
                    self.profile.write_text(text, encoding='utf-8-sig')
                self.scene.write_text(json.dumps(data), encoding='utf-8')
                self.assertFalse(self.api.get_obs_config()['sceneReady'])
                self.assertFalse(self.checked_scene()['ok'])

    def test_manifest_missing_corrupt_or_incomplete_is_not_ready(self):
        manifest = self.project / 'runtime' / 'obs' / 'manifest.json'
        for damage in ('missing', 'json', 'artifacts'):
            with self.subTest(damage=damage):
                self.prime()
                if damage == 'missing':
                    manifest.unlink()
                elif damage == 'json':
                    manifest.write_text('{broken', encoding='utf-8')
                else:
                    data = json.loads(manifest.read_text(encoding='utf-8'))
                    data['artifacts'] = {}
                    manifest.write_text(json.dumps(data), encoding='utf-8')
                self.assertFalse(self.api.get_obs_config()['sceneReady'])
                self.assertFalse(self.checked_scene()['ok'])

    def test_manifest_write_failure_preserves_record_and_cleans_temporary_file(self):
        self.prime()
        manifest = self.project / 'runtime' / 'obs' / 'manifest.json'
        before = manifest.read_bytes()
        data = json.loads(self.settings.read_text(encoding='utf-8'))
        data['obs']['delay'] = 3
        self.settings.write_text(json.dumps(data), encoding='utf-8')
        replace = make_obs.os.replace

        def fail_record(source, target):
            if Path(target) == manifest:
                raise OSError('fixture manifest replace failure')
            return replace(source, target)

        with patch.object(make_obs.os, 'replace', side_effect=fail_record):
            result = self.api.open_obs()
        self.assertFalse(result['ok'], result)
        self.assertEqual(manifest.read_bytes(), before)
        self.assertEqual(list(manifest.parent.glob('.manifest.json.*')), [])
        self.assertFalse(self.api.get_obs_config()['sceneReady'])
        self.popen.assert_not_called()
        self.assertFalse(launcher._state['busy'])

    def test_inputs_changed_during_generation_never_publish_readiness_or_launch(self):
        build_launcher = make_obs.launcher

        def change_config(*args):
            build_launcher(*args)
            data = json.loads(self.settings.read_text(encoding='utf-8'))
            data['server']['port'] += 1
            self.settings.write_text(json.dumps(data), encoding='utf-8')

        with patch.object(make_obs, 'launcher', side_effect=change_config):
            result = self.api.open_obs()
        self.assertFalse(result['ok'], result)
        self.assertFalse(self.api.get_obs_config()['sceneReady'])
        self.popen.assert_not_called()
        self.assertFalse(launcher._state['busy'])

    def test_zero_exit_with_stale_outputs_does_not_launch(self):
        self.prime()
        data = json.loads(self.settings.read_text(encoding='utf-8'))
        data['server']['port'] += 1
        self.settings.write_text(json.dumps(data), encoding='utf-8')
        self.stream.side_effect = None
        self.stream.return_value = (0, [])
        result = self.api.open_obs()
        self.assertFalse(result['ok'], result)
        self.popen.assert_not_called()
        self.assertFalse(launcher._state['busy'])

    def test_delay_keeps_virtual_camera_start_argument(self):
        data = json.loads(self.settings.read_text(encoding='utf-8'))
        data['obs']['delay'] = 3
        self.settings.write_text(json.dumps(data), encoding='utf-8')
        self.assertTrue(self.api.open_obs()['ok'])
        command = self.popen.call_args.args[0]
        self.assertIn('--startvirtualcam', command)
        self.assertEqual(command[command.index('--profile') + 1], 'DaFeiYu')
        self.assertEqual(command[command.index('--collection') + 1], 'DaFeiYu')

    def test_parallel_generate_and_open_share_guard_without_nested_lock(self):
        entered = threading.Event()
        release = threading.Event()
        results = []

        def generate(*args):
            entered.set()
            if not release.wait(3):
                raise TimeoutError('test release was not signaled')
            return self.generate(*args)

        self.stream.side_effect = generate
        worker = threading.Thread(target=lambda: results.append(self.api.open_obs()))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertFalse(self.api.make_obs_scene()['ok'])
            self.assertFalse(self.api.open_obs()['ok'])
            self.popen.assert_not_called()
        finally:
            release.set()
            worker.join(5)
        self.assertFalse(worker.is_alive(), 'guard must not deadlock during internal generation')
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['ok'], results)
        self.popen.assert_called_once()
        self.assertFalse(launcher._state['busy'])

    def test_obs_started_during_readiness_probe_prevents_generation(self):
        self.running.side_effect = [False, True]
        result = self.api.open_obs()
        self.assertFalse(result['ok'], result)
        self.stream.assert_not_called()
        self.popen.assert_not_called()
        self.assertFalse(launcher._state['busy'])

    def test_obs_started_during_generation_is_not_opened_again(self):
        def generate(*args):
            result = self.generate(*args)
            self.running.return_value = True
            return result

        self.stream.side_effect = generate
        result = self.api.open_obs()
        self.assertTrue(result.get('alreadyRunning'), result)
        self.stream.assert_called_once()
        self.popen.assert_not_called()
        self.assertFalse(launcher._state['busy'])

    def test_path_detection_exception_is_failure_and_releases_guard(self):
        with patch.object(launcher_paths, 'detect', side_effect=RuntimeError('fixture detection failure')):
            for action in (self.api.make_obs_scene, self.api.open_obs):
                self.assertFalse(action()['ok'])
                self.assertFalse(launcher._state['busy'])
            self.assertFalse(self.api.get_obs_config()['ok'])
        self.stream.assert_not_called()
        self.popen.assert_not_called()

    def test_missing_appdata_returns_failure_without_writing_relative_obs_config(self):
        with patch.dict(launcher.os.environ):
            launcher.os.environ.pop('APPDATA', None)
            for action in (self.api.make_obs_scene, self.api.open_obs):
                self.assertFalse(action()['ok'])
        self.stream.assert_not_called()
        self.popen.assert_not_called()
        self.assertFalse(launcher._state['busy'])


if __name__ == '__main__':
    unittest.main()
