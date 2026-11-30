"""启动器回归：只用临时配置和受控子进程，不启动真实服务。"""

import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import launcher_paths


def load_launcher():
    original_read = Path.read_text

    def read_text(path, *args, **kwargs):
        if path.name == 'host-port.txt':
            raise FileNotFoundError(path)
        return original_read(path, *args, **kwargs)

    spec = importlib.util.spec_from_file_location('launcher_lifecycle_test_target', ROOT / 'launcher.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'webview': types.ModuleType('webview')}), \
            patch.object(Path, 'read_text', read_text), \
            patch.object(launcher_paths, 'load_config', return_value={'server': {'port': 18765}}):
        spec.loader.exec_module(module)
    return module


launcher = load_launcher()


class Process:
    def __init__(self, refuses_exit=False):
        self.returncode = None
        self.refuses_exit = refuses_exit
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        if self.refuses_exit:
            raise OSError('test process refuses termination')
        self.returncode = 0

    def kill(self):
        if self.refuses_exit:
            raise OSError('test process refuses kill')
        self.returncode = -9

    def wait(self, timeout=None):
        if self.returncode is None:
            raise TimeoutError('test process still running')
        return self.returncode


class LauncherLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.api = launcher.Api()
        state = {'window': None, 'host_proc': None, 'host_mode': None,
                 'busy': False, 'lock': threading.Lock()}
        for name, value in (('_state', state), ('PROJECT', root), ('HOST_LOG', root / 'runtime' / 'host.log')):
            context = patch.object(launcher, name, value)
            context.start()
            self.addCleanup(context.stop)

    def test_unhealthy_owned_process_is_actually_stopped(self):
        proc = Process()
        launcher._state.update(host_proc=proc, host_mode='preview')
        with patch.object(launcher, 'host_alive', return_value=False), patch.object(launcher.time, 'sleep'):
            result = self.api.stop_host()
        self.assertTrue(result['ok'], result)
        self.assertIsNotNone(proc.poll(), '不健康不等于已退出，必须结束自有子进程')
        self.assertIsNone(launcher._state['host_proc'])

    def test_failed_termination_keeps_owned_process_handle(self):
        proc = Process(refuses_exit=True)
        launcher._state.update(host_proc=proc, host_mode='preview')
        with patch.object(launcher, 'host_alive', return_value=False), patch.object(launcher.time, 'sleep'):
            result = self.api.stop_host()
        self.assertFalse(result['ok'], result)
        self.assertIs(launcher._state['host_proc'], proc)
        self.assertEqual(launcher._state['host_mode'], 'preview')

    def test_restart_preserves_preview_in_spawned_command(self):
        old = Process()
        launcher._state.update(host_proc=old, host_mode='preview')
        spawned = []

        def popen(command, **kwargs):
            spawned.append(command)
            return Process()

        with patch.object(launcher, 'host_alive', side_effect=lambda *args: bool(spawned)), \
                patch.object(self.api, '_venv_python', return_value=Path(sys.executable)), \
                patch.object(self.api, '_env_missing', side_effect=lambda mode='live': [] if mode == 'preview' else ['正式开播配置']), \
                patch.object(launcher, '_read_host_port', return_value=launcher.HOST_PORT), \
                patch.object(launcher_paths, 'runtime_settings', return_value={'network': {'mode': 'direct'}}), \
                patch.object(launcher.socket.socket, 'connect', side_effect=OSError('not listening')), \
                patch.object(launcher.subprocess, 'Popen', side_effect=popen), \
                patch.object(launcher.time, 'sleep'):
            result = self.api.restart_host()
        self.assertTrue(result['ok'], result)
        self.assertIn('--offline', spawned[0])
        self.assertEqual(result['mode'], 'preview')
        self.assertIsNotNone(old.poll())

    def test_parallel_start_is_rejected_before_second_health_probe(self):
        entered = threading.Event()
        release = threading.Event()
        calls = []
        results = []

        def health(*args):
            calls.append(threading.get_ident())
            if len(calls) == 1:
                entered.set()
                release.wait(3)
            return True

        def first_start():
            results.append(self.api.start_host('preview'))

        with patch.object(launcher, 'host_alive', side_effect=health), \
                patch.object(launcher, 'local_open', return_value=io.BytesIO(b'{"mode":"offline"}')), \
                patch.object(launcher, '_read_host_port', return_value=launcher.HOST_PORT):
            worker = threading.Thread(target=first_start)
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                second = self.api.start_host('preview')
            finally:
                release.set()
                worker.join(4)
        self.assertFalse(second['ok'], second)
        self.assertEqual(len(calls), 1)
        self.assertTrue(results[0]['ok'])
        self.assertFalse(launcher._state['busy'])

    def test_start_does_not_forget_unhealthy_but_live_owned_process(self):
        proc = Process()
        launcher._state.update(host_proc=proc, host_mode='preview')
        exited = Process()
        exited.returncode = 1
        with patch.object(launcher, 'host_alive', return_value=False), \
                patch.object(launcher, '_read_host_port', return_value=launcher.HOST_PORT), \
                patch.object(self.api, '_venv_python', return_value=Path(sys.executable)), \
                patch.object(launcher.socket.socket, 'connect', side_effect=OSError('not listening')), \
                patch.object(launcher.subprocess, 'Popen', return_value=exited):
            result = self.api.start_host('preview')
        self.assertFalse(result['ok'], result)
        self.assertIs(launcher._state['host_proc'], proc)

    def test_existing_host_reports_actual_mode_not_requested_mode(self):
        with patch.object(launcher, 'host_alive', return_value=True), \
                patch.object(launcher, '_read_host_port', return_value=launcher.HOST_PORT), \
                patch.object(launcher, 'local_open', return_value=io.BytesIO(b'{"mode":"offline"}')):
            result = self.api.start_host('live')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['mode'], 'preview')

    def test_startup_timeout_keeps_handle_if_process_refuses_exit(self):
        stubborn = Process(refuses_exit=True)
        with patch.object(launcher, 'host_alive', return_value=False), \
                patch.object(launcher, '_read_host_port', return_value=launcher.HOST_PORT), \
                patch.object(self.api, '_venv_python', return_value=Path(sys.executable)), \
                patch.object(launcher.socket.socket, 'connect', side_effect=OSError('not listening')), \
                patch.object(launcher.subprocess, 'Popen', return_value=stubborn), \
                patch.object(launcher.time, 'monotonic', side_effect=[0, 21]):
            result = self.api.start_host('preview')
        self.assertFalse(result['ok'], result)
        self.assertIs(launcher._state['host_proc'], stubborn)
        self.assertEqual(launcher._state['host_mode'], 'preview')
        self.assertNotIn('已结束', result['message'])

    def test_endpoint_list_satisfies_launcher_model_readiness(self):
        values = {'DEEPSEEK_ENDPOINTS': json.dumps([
            {'name': 'fixture', 'baseUrl': 'https://model.example.test/v1',
             'model': 'fixture-model', 'apiKey': 'fake-only-key'}]),
            'TTS_PROVIDER': 'edge', 'BILI_ROOM_ID': '123'}
        with patch.object(self.api, '_read_env_values', return_value=values):
            self.assertEqual(self.api._env_missing(), [])
            self.assertTrue(self.api._env_flags()['hasDeepseek'])

    def test_guide_reads_and_updates_active_primary_endpoint(self):
        from host.endpoints import parse
        env = launcher.PROJECT / '.env'
        values = [{'name': 'first', 'baseUrl': 'https://model.example.test/v1',
                   'model': 'old-model', 'apiKey': 'fake-primary'},
                  {'name': 'backup', 'baseUrl': 'https://backup.example.test/v1',
                   'model': 'backup-model', 'apiKey': 'fake-backup'}]
        env.write_text('DEEPSEEK_ENDPOINTS=' + json.dumps(values) + '\nTTS_PROVIDER=edge\nBILI_ROOM_ID=123\n', encoding='utf-8')
        form = self.api.get_env_form()
        self.assertEqual(form['llmModel'], 'old-model')
        with patch.object(launcher, 'host_alive', return_value=False):
            result = self.api.save_env_form({'deepseekKey': '', 'llmModel': 'new-model'})
        self.assertTrue(result['ok'], result)
        parsed = parse(self.api._read_env_values())
        self.assertEqual(parsed[0]['model'], 'new-model')
        self.assertEqual(parsed[0]['apiKey'], 'fake-primary')
        self.assertEqual(parsed[1]['apiKey'], 'fake-backup')


class LauncherLayoutTests(unittest.TestCase):
    def test_default_avatar_fits_canvas(self):
        rect = launcher_paths.DEFAULT_COMPONENTS['avatar']
        self.assertLessEqual(rect['left'] + rect['width'], 1920)
        self.assertLessEqual(rect['top'] + rect['height'], 1080)

    def test_auto_avatar_anchors_to_each_canvas_axis(self):
        for width, height in ((1920, 1080), (1280, 720), (1920, 1200)):
            with self.subTest(canvas=(width, height)):
                layout = launcher_paths._clean_obs({'canvas': {'width': width, 'height': height}})
                avatar = layout['components']['avatar']
                self.assertEqual(avatar['left'] + avatar['width'], width)
                self.assertEqual(avatar['top'] + avatar['height'], height)

    def test_saved_rectangles_are_contained_in_small_canvas(self):
        layout = launcher_paths._clean_obs({'canvas': {'width': 320, 'height': 320},
            'game': {'left': 320, 'top': 319, 'width': 900, 'height': 900}})
        for rect in (layout['game'], layout['danmaku'], *layout['components'].values()):
            self.assertGreaterEqual(rect['width'], 1)
            self.assertGreaterEqual(rect['height'], 1)
            self.assertLessEqual(rect['left'] + rect['width'], 320)
            self.assertLessEqual(rect['top'] + rect['height'], 320)


if __name__ == '__main__':
    unittest.main()
