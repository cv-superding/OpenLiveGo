"""启动器回归：只用临时配置和受控子进程，不启动真实服务。"""

from contextlib import chdir
import ctypes
import importlib.util
import io
import json
from ctypes import wintypes
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / 'legacy' / 'python-launcher'
if str(LAUNCHER) not in sys.path:
    sys.path.insert(0, str(LAUNCHER))
import launcher_paths


def load_launcher():
    original_read = Path.read_text

    def read_text(path, *args, **kwargs):
        if path.name == 'host-port.txt':
            raise FileNotFoundError(path)
        return original_read(path, *args, **kwargs)

    spec = importlib.util.spec_from_file_location('launcher_lifecycle_test_target', LAUNCHER / 'launcher.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'webview': types.ModuleType('webview')}), \
            patch.object(Path, 'read_text', read_text), \
            patch.object(launcher_paths, 'load_config', return_value={'server': {'port': 18765}}):
        spec.loader.exec_module(module)
    return module


launcher = load_launcher()


class LauncherResourcePathTests(unittest.TestCase):
    def test_source_resources_stay_at_project_root_from_unrelated_directory(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            self.assertEqual(launcher.app_dir(), ROOT)
            self.assertEqual(launcher.ui_dir(), ROOT / 'launcher_ui')
            self.assertEqual(launcher.icon_path(), ROOT / 'app-icon.ico')

    def test_frozen_resources_keep_executable_and_bundle_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe_dir = Path(tmp) / 'portable'
            bundle_dir = Path(tmp) / 'bundle'
            with patch.object(sys, 'frozen', True, create=True), \
                    patch.object(sys, 'executable', str(exe_dir / 'launcher.exe')), \
                    patch.object(sys, '_MEIPASS', str(bundle_dir), create=True):
                self.assertEqual(launcher.app_dir(), exe_dir)
                self.assertEqual(launcher_paths._base_dir(), exe_dir)
                self.assertEqual(launcher.ui_dir(), bundle_dir / 'launcher_ui')
                self.assertEqual(launcher.icon_path(), bundle_dir / 'app-icon.ico')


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
        context = patch.multiple(launcher_paths, BASE=root, CONFIG_PATH=root / 'launcher_settings.json')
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


class LauncherRuntimeSettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / 'dafeiyu-vtuber'
        self.project.mkdir()
        self.settings = self.root / 'launcher_settings.json'
        self.original = {'paths': {'obs': 'test-only'}, 'preferences': {'theme': 'dark'}}
        self.settings.write_text(json.dumps(self.original), encoding='utf-8')
        for name, value in {'BASE': self.root, 'CONFIG_PATH': self.settings}.items():
            patcher = patch.object(launcher_paths, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_yaml(self, system_proxy='true'):
        (self.project / 'config.yaml').write_text(
            'server:\n  host: 127.0.0.1\n  port: 18765\n'
            f'network:\n  use_system_proxy: {system_proxy}\n'
            'other:\n  use_system_proxy: false\n', encoding='utf-8')

    def test_yaml_proxy_flag_is_inherited_without_reading_sibling_sections(self):
        for raw, expected in (('false', 'direct'), ('False # explicit', 'direct'),
                              ('TRUE', 'system'), ('true', 'system'),
                              ('falsehood', 'system')):
            with self.subTest(flag=raw):
                self.write_yaml(raw)
                settings = launcher_paths.runtime_settings()
                self.assertEqual(settings['network']['mode'], expected)
                self.assertEqual(settings['server']['port'], 18765)

    def test_network_only_save_preserves_inherited_server_port(self):
        self.write_yaml()
        result = launcher_paths.save_runtime_settings(network={'mode': 'direct'})
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['server']['port'], 18765)
        self.assertEqual(result['network']['mode'], 'direct')
        saved = json.loads(self.settings.read_text(encoding='utf-8'))
        for key, value in self.original.items():
            self.assertEqual(saved[key], value)
        from host import runtime_settings
        with patch.object(runtime_settings, 'PATH', self.settings):
            host_settings = runtime_settings.read()
            self.assertEqual(host_settings['server'], result['server'])
            for key in ('mode', 'host', 'port', 'no_proxy'):
                self.assertEqual(host_settings['network'][key], result['network'][key])

    def test_server_only_save_preserves_inherited_proxy_mode(self):
        self.write_yaml('false')
        result = launcher_paths.save_runtime_settings(server={'port': 19001})
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['server']['port'], 19001)
        self.assertEqual(result['network']['mode'], 'direct')

    def test_proxy_cannot_reuse_inherited_server_port(self):
        self.write_yaml()
        result = launcher_paths.save_runtime_settings(
            network={'mode': 'proxy', 'host': '127.0.0.1', 'port': 18765})
        self.assertFalse(result['ok'], result)
        self.assertEqual(json.loads(self.settings.read_text(encoding='utf-8')), self.original)

    def test_partial_save_keeps_explicit_runtime_values_over_yaml_defaults(self):
        self.write_yaml('true')
        self.settings.write_text(json.dumps({
            **self.original, 'server': {'port': 19002}, 'network': {'mode': 'direct'},
        }), encoding='utf-8')
        result = launcher_paths.save_runtime_settings(network={'port': 7900})
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['server']['port'], 19002)
        self.assertEqual(result['network']['mode'], 'direct')
        self.assertEqual(result['network']['port'], 7900)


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


class LauncherWindowControlTests(unittest.TestCase):
    def test_window_api_is_inert_without_a_native_window(self):
        launcher._state['window'] = None
        api = launcher.Api()
        self.assertEqual(api.window_state(), {'ok': False, 'maximized': False})
        self.assertEqual(api.window_command('minimize'), {'ok': False})
        self.assertEqual(api.window_command('close'), {'ok': False})
        self.assertEqual(api.window_drag(), {'ok': False})
        self.assertEqual(api.window_dblclick(), {'ok': False})
        self.assertEqual(api.window_resize('bottom-right'), {'ok': False})
        self.assertEqual(api.window_set_metrics(1.25, 40, 138), {'ok': True})

    def test_frame_command_maps_every_resize_edge(self):
        frame = launcher.launcher_frame
        self.assertEqual(set(frame._EDGES), {'left', 'right', 'top', 'bottom', 'top-left', 'top-right',
                                             'bottom-left', 'bottom-right'})
        self.assertEqual(frame._EDGES['top-left'], frame._HTTOPLEFT)
        self.assertEqual(frame._EDGES['bottom-right'], frame._HTBOTTOMRIGHT)
        self.assertFalse(frame.command(0, 'resize-left'), 'no window handle, no message')

    def test_main_hands_the_custom_frame_worker_to_webview(self):
        started = {}
        with patch.object(launcher.webview, 'create_window', lambda *a, **k: object(), create=True), \
                patch.object(launcher.webview, 'start', lambda fn: started.setdefault('fn', fn), create=True):
            launcher.main()
        self.assertIs(started['fn'], launcher._startup_worker)

    def test_frame_metrics_accept_page_geometry_and_reject_garbage(self):
        frame = launcher.launcher_frame
        frame.set_metrics(1.25, 44, 138, 1095)
        self.assertEqual((frame._state['dpr'], frame._state['bar'], frame._state['inset'], frame._state['inner']),
                         (1.25, 44.0, 138.0, 1095.0))
        frame.set_metrics('x', None, object(), object())
        self.assertEqual((frame._state['dpr'], frame._state['bar'], frame._state['inset'], frame._state['inner']),
                         (1.25, 44.0, 138.0, 1095.0))
        frame.set_metrics(1.0, 40, 138)
        self.assertEqual(frame._state['inner'], 0.0)

    def test_frame_forwards_a_press_with_the_capture_released_and_the_real_cursor(self):
        """系统拖动循环自己管捕获、按真实光标位置算起点：少一样窗口都不会动。"""
        frame = launcher.launcher_frame
        started, skipped = frame._state['drag_started'], frame._state['drag_skipped']

        class FakeUser32:
            def __init__(self, down):
                self.down = down
                self.calls = []

            def GetAsyncKeyState(self, vk):
                self.calls.append(('key', vk))
                return 0x8000 if self.down else 0

            def ReleaseCapture(self):
                self.calls.append(('release',))
                return True

            def GetCursorPos(self, ref):
                point = ctypes.cast(ref, ctypes.POINTER(wintypes.POINT)).contents
                point.x, point.y = 2400, -128
                return True

            def CallWindowProcW(self, old, hwnd, msg, wparam, lparam):
                self.calls.append(('call', old, hwnd, msg, wparam, lparam))
                return 7

        pressed = FakeUser32(True)
        result = frame._forward_press(pressed, 99, 1234, frame._HTCAPTION, frame._WM_NCLBUTTONDOWN)
        self.assertEqual(result, 7)
        self.assertEqual(pressed.calls, [
            ('key', frame._VK_LBUTTON), ('release',),
            ('call', 99, 1234, frame._WM_NCLBUTTONDOWN, frame._HTCAPTION, ((-128 & 0xFFFF) << 16) | 2400),
        ])
        self.assertEqual(frame._state['drag_started'], started + 1)

        released = FakeUser32(False)
        self.assertEqual(frame._forward_press(released, 99, 1234, frame._HTRIGHT, frame._WM_NCLBUTTONDOWN), 0)
        self.assertEqual(released.calls, [('key', frame._VK_LBUTTON)])
        self.assertEqual(frame._state['drag_skipped'], skipped + 1)

        double = FakeUser32(True)
        frame._forward_press(double, 99, 1234, frame._HTCAPTION, frame._WM_NCLBUTTONDBLCLK)
        self.assertNotIn(('release',), double.calls, '双击不需要放捕获，页面还要收到鼠标松开')
        self.assertEqual(frame._state['drag_started'], started + 1)

    def test_window_handle_never_matches_another_process_window(self):
        """标题和正在运行的旧版本完全一样，按标题找会改到别人的窗口上。"""
        launcher._state['window'] = None
        self.assertEqual(launcher._window_hwnd(), 0)
        launcher._state['window'] = types.SimpleNamespace(title='DaFeiYu-Live · 大肥鱼直播助手')
        self.assertEqual(launcher._window_hwnd(), 0, 'the same title in another process must never match')
        launcher._state['window'] = None


if __name__ == '__main__':
    unittest.main()
