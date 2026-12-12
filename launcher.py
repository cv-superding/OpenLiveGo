"""大肥鱼直播助手 · 桌面启动器

一个窗口解决全部：左边环境检查，右边内嵌控制台，不再往外部浏览器跳。

界面是本地 HTML（launcher_ui/），用 pywebview 的 EdgeChromium 内核渲染，
所以能做出 Web 那套圆角和阴影。Python 只做三件事，通过 js_api 暴露给页面：
  1. 环境检查（Python / 依赖 / 插件提供的游戏工具 / 主播程序）
  2. 安装或更新 game-sts2 插件提供的 Mod 工具，带进度
  3. 启动主播程序

刻意不打包项目代码：运行时按 exe 所在目录找同级的 dafeiyu-vtuber，
所以改完 Python 代码不用重新打包。
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import webview

import launcher_paths


def app_dir() -> Path:
    """项目根：打包后是 exe 目录，源码运行时是脚本目录。"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def ui_dir() -> Path:
    """页面资源：打包后在 _MEIPASS 里，源码运行时在脚本旁边。"""
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS) / 'launcher_ui'
    return Path(__file__).resolve().parent / 'launcher_ui'


BASE = app_dir()
PROJECT = BASE / 'dafeiyu-vtuber'
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
try:
    from host import plugin_market
except Exception:  # 项目代码缺失时插件页显示错误，不影响其他功能
    plugin_market = None

# 打包成 --windowed 后自身没有控制台，但子进程（tasklist / python / wmic）会自己
# 开一个黑窗口，一闪就关。控制台页每 3 秒查一次 OBS 进程，于是黑窗不停闪。
# 所有「只取输出」的调用都必须带上这个标志。
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
def sts2_plugin_enabled() -> bool:
    if plugin_market is None:
        return False
    try:
        for item in plugin_market.enabled_plugins():
            meta = item.get('manifest', {}).get('game') or {}
            if meta.get('kind') == 'sts2':
                return True
    except Exception:
        return False
    return False


def _sts2_configured_game_dir():
    """Only an absent setting permits auto-detection; unreadable/invalid data fails closed."""
    try:
        data = json.loads(Path(launcher_paths.CONFIG_PATH).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict):
        raise ValueError('配置根节点必须是对象')
    paths = data.get('paths', {})
    if not isinstance(paths, dict):
        raise ValueError('paths 必须是对象')
    if 'game' not in paths:
        return None
    value = paths['game']
    if not isinstance(value, str) or not value.strip() or '\x00' in value:
        raise ValueError('paths.game 必须是非空游戏目录字符串')
    game = Path(value)
    return (game if game.is_absolute() else BASE / game).resolve()


def _installed_sts2_modinstall():
    """Load only the validated installed STS2 Mod tool in a private namespace."""
    repair = '请在插件市场修复或重新安装已安装的 game-sts2 插件'
    if plugin_market is None:
        return None, f'{repair}（插件市场不可用）'
    try:
        configured = _sts2_configured_game_dir()
    except (OSError, ValueError) as exc:
        return None, f'游戏路径配置读取失败：{launcher_paths.CONFIG_PATH}（{type(exc).__name__}: {exc}）'
    try:
        installed_root = Path(plugin_market.INSTALLED).resolve()
        folder = installed_root / 'game-sts2'
        if (not folder.is_dir() or folder.resolve() != folder
                or not (folder / 'plugin.json').resolve().is_relative_to(folder)):
            return None, f'{repair}（未找到安全的已安装插件目录）'
        rows = plugin_market.installed_plugins()
        row = next((item for item in rows if item.get('id') == 'game-sts2'), None)
        manifest = plugin_market.read_manifest(folder)
        if (not row or row.get('broken') or row.get('path') is None
                or Path(row['path']).resolve() != folder.resolve()
                or not isinstance(manifest, dict)
                or manifest.get('id') != 'game-sts2'
                or manifest.get('type') != 'game'
                or (manifest.get('game') or {}).get('kind') != 'sts2'
                or not plugin_market.compatibility(manifest).get('compatible')):
            return None, f'{repair}（清单损坏或不兼容）'
        if not row.get('enabled'):
            return None, f'{repair}（插件已停用）'
        path = (folder / 'modinstall.py').resolve()
        if not path.is_relative_to(folder) or not path.is_file():
            return None, f'{repair}（工具文件缺失或越界）'
        name = f'_launcher_sts2_modinstall_{uuid.uuid4().hex}'
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            return None, f'{repair}（工具接口无法加载）'
        module = importlib.util.module_from_spec(spec)
        # dataclasses needs its defining module during execution; never retain it globally.
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        finally:
            sys.modules.pop(name, None)
        inspect.signature(module.resolve_paths).bind(host_root=BASE, settings_path=launcher_paths.CONFIG_PATH)
        for method in ('status', 'install', 'configured_game_dir', 'find_game_dir'):
            inspect.signature(getattr(module, method)).bind(paths=None)

        # Inject only into this freshly loaded tool, never subprocess or generic imports.
        original_find = module.find_game_dir

        def configured_game_dir(*, paths=None):
            return configured

        module.configured_game_dir = configured_game_dir

        def find_game_dir(*, paths=None):
            if configured is not None:
                return original_find(paths=paths)
            return find_game()

        module.find_game_dir = find_game_dir
        module.game_running = game_running
        return module, ''
    except Exception:
        return None, f'{repair}（插件损坏或工具接口异常）'


def _sts2_tool_paths(modinstall):
    return modinstall.resolve_paths(host_root=BASE, settings_path=launcher_paths.CONFIG_PATH)


def _sts2_mod_status():
    """One installed-tool status mapping for both legacy launcher UI contracts."""
    module, error = _installed_sts2_modinstall()
    failed = {'ok': False, 'text': error, 'missing': []}
    if module is None:
        return '', failed
    try:
        info = module.status(paths=_sts2_tool_paths(module))
        game_path = info['game_dir'] or ''
        missing = info['missing_static']
        if info.get('message'):
            return game_path, {**failed, 'text': info['message'], 'missing': missing}
        if missing:
            text = '缺少资源：' + '、'.join(missing)
        elif not info['installed']:
            text = '未安装'
        elif not info['build_ready']:
            text = '无编译产物可比对'
        elif info['up_to_date']:
            text = '已是最新'
        else:
            text = '有更新'
        # The tool's installed_version is an mtime, NOT a semantic Mod version.
        version = None
        if game_path:
            for name in ('mod_manifest.json', 'mod_id.json'):
                try:
                    manifest = json.loads((Path(game_path) / 'mods' / name).read_text(encoding='utf-8-sig'))
                    value = manifest.get('version') if isinstance(manifest, dict) else None
                    if isinstance(value, str) and value.strip():
                        version = value.strip()[:80]
                        break
                except (OSError, ValueError, UnicodeError):
                    continue
        return game_path, {'ok': bool(info['up_to_date']), 'missing': missing,
                           'text': text + (f' · {version}' if version else '')}
    except Exception:
        return '', {**failed, 'text': '请在插件市场修复 game-sts2 插件（工具状态接口异常）'}


GAME_CANDIDATES = [
    BASE / 'Slay the Spire 2',
    Path(r'C:\Program Files (x86)\Steam\steamapps\common\Slay the Spire 2'),
    Path(r'C:\Program Files\Steam\steamapps\common\Slay the Spire 2'),
    Path(r'D:\Steam\steamapps\common\Slay the Spire 2'),
]
BUILD_DLL = BASE / 'STS2-Agent-dafeiyu' / 'STS2AIAgent' / 'bin' / 'Release' / 'net9.0' / 'STS2AIAgent.dll'
STATIC_FILES = ('STS2AIAgent.pck', 'mod_id.json')


def _read_host_port() -> int:
    """主播程序端口：优先 launcher_settings.json 的 server.port，其次 config.yaml。"""
    try:
        raw = launcher_paths.load_config()
        server = raw.get('server') if isinstance(raw.get('server'), dict) else {}
        port = int(server.get('port') or 0)
        if 1024 <= port <= 65535:
            return port
    except Exception:
        pass
    try:
        text = (PROJECT / 'config.yaml').read_text(encoding='utf-8')
    except OSError:
        return 8765
    in_server = False
    for line in text.splitlines():
        if re.match(r'^server:\s*(#.*)?$', line):
            in_server = True
            continue
        if not in_server:
            continue
        match = re.match(r'^\s+port:\s*(\d+)', line)
        if match:
            return int(match.group(1))
        if line.strip() and not line.startswith((' ', '\t', '#')):
            break
    return 8765


# 系统代理（梯子）会把 127.0.0.1 的请求也接走，代理端对本地端口通常直接 502。
# 主播程序和启动器在同一台机器上，所有本机请求一律绕过代理。
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _active_host_port() -> int | None:
    """主播程序运行时会写 runtime/host-port.txt；优先用它，避免改了端口后
    启动器找不到还跑在旧端口上的进程。文件可能是崩溃留下的，先验证健康。"""
    port_file = PROJECT / 'runtime' / 'host-port.txt'
    try:
        port = int(port_file.read_text(encoding='utf-8').strip())
        if not 1024 <= port <= 65535:
            return None
    except (OSError, ValueError):
        return None
    try:
        with _LOCAL_OPENER.open(f'http://127.0.0.1:{port}/health', timeout=1.5) as response:
            if response.status == 200:
                return port
    except Exception:
        try:
            port_file.unlink(missing_ok=True)
        except OSError:
            pass
    return None


HOST_PORT = _active_host_port() or _read_host_port()
HOST_LOG = PROJECT / 'runtime' / 'host.log'


def _tail_text(path: Path, limit: int = 6000) -> str:
    try:
        return path.read_bytes()[-limit:].decode('utf-8', 'replace')
    except OSError:
        return ''


def local_open(url, timeout=5):
    return _LOCAL_OPENER.open(url, timeout=timeout)


def _request_error_message(exc) -> str:
    """host 没启动时给可操作的提示，而不是干巴巴的 URLError。"""
    if isinstance(exc, urllib.error.URLError):
        return '连不上主播程序：请先启动，或检查服务端口'
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return '连不上主播程序：请先启动，或检查服务端口'
    return f'请求失败：{type(exc).__name__}'


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def game_running() -> bool:
    try:
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq SlayTheSpire2.exe'],
                             capture_output=True, timeout=8, creationflags=NO_WINDOW)
        return out.returncode != 0 or 'slaythespire2' in (out.stdout or b'').decode('gbk', errors='replace').lower()
    except (OSError, subprocess.SubprocessError):
        return True  # 查不出来按「在跑」处理，宁可拒绝也别写坏文件


def obs_running() -> bool:
    """OBS 没开就没有画面可推，开播按钮不该可用。"""
    try:
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq obs64.exe'],
                             capture_output=True, timeout=8, creationflags=NO_WINDOW)
        return 'obs64' in (out.stdout or b'').decode('gbk', errors='replace').lower()
    except (OSError, subprocess.SubprocessError):
        return False


def host_alive(timeout: float = 2) -> bool:
    try:
        with local_open(f'http://127.0.0.1:{HOST_PORT}/health', timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def find_game() -> Path | None:
    """游戏根目录。走 launcher_paths，这样用户手动选的路径也能用。"""
    hit = launcher_paths.detect('game')
    return Path(hit['path']) if hit['ok'] else None


GAME_PID_PATH = Path(__file__).resolve().parent / 'runtime' / 'game.pid'


def _remember_game_pid(pid: int) -> None:
    """记住启动器拉起的游戏 PID。进程没了就当作没记过，不留下会误杀别人的旧值。"""
    try:
        GAME_PID_PATH.parent.mkdir(parents=True, exist_ok=True)
        GAME_PID_PATH.write_text(str(pid), encoding='utf-8')
    except OSError:
        pass


def _remembered_game_pid() -> int | None:
    try:
        raw = GAME_PID_PATH.read_text(encoding='utf-8').strip()
    except OSError:
        return None
    try:
        pid = int(raw)
    except ValueError:
        return None
    # 只认自己启动的那个进程；PID 会被系统复用，所以还要核对进程名。
    if not _pid_is_game(pid):
        return None
    return pid


def _forget_game_pid() -> None:
    try:
        GAME_PID_PATH.unlink(missing_ok=True)
    except OSError:
        pass


def _pid_is_game(pid: int) -> bool:
    try:
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'],
                             capture_output=True, timeout=8, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    text = (out.stdout or b'').decode('gbk', errors='replace').lower()
    return 'slaythespire2.exe' in text


def _pid_is_alive(pid: int) -> bool:
    try:
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'],
                             capture_output=True, timeout=8, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return True   # 查不出来按还活着处理，别谎报已关闭
    return str(pid) in (out.stdout or b'').decode('gbk', errors='replace')


_state = {'window': None, 'host_proc': None, 'busy': False, 'lock': threading.Lock(),
          'host_mode': None, 'obs_proc': None, 'game_proc': None}

# 页面消息队列：安装依赖时 pip 每秒能吐几十行，逐行 evaluate_js 会把跨线程调用
# 堆满消息泵，窗口最大化/拖动时整个界面像卡死。这里合并成 ~8 次/秒的批量推送。
_push_lock = threading.Lock()
_push_pending: dict[str, tuple] = {}
_push_logs: list[list[str]] = []
_push_event = threading.Event()
_push_worker_started = False


def _eval_in_page(window, fn: str, args: tuple) -> None:
    payload = ', '.join(json.dumps(a, ensure_ascii=False) for a in args)
    try:
        window.evaluate_js(f'window.{fn}({payload})')
    except Exception:
        pass  # 页面已关闭/正在销毁时别再折腾


def _push_loop() -> None:
    while True:
        _push_event.wait()
        _push_event.clear()
        time.sleep(0.12)   # 把这一小段时间里的进度与日志合成一批
        with _push_lock:
            pending = list(_push_pending.items())
            _push_pending.clear()
            logs = _push_logs[-400:]
            _push_logs.clear()
        window = _state['window']
        if not window:
            continue
        if logs:
            _eval_in_page(window, 'appendLogs', (logs,))
        for fn, args in pending:
            _eval_in_page(window, fn, args)


def _configure_webview2() -> None:
    """关掉 WebView2 的原生窗口遮挡检测。

    Windows 10/11 上最大化/全屏时 Chromium 的 CalculateNativeWinOcclusion 会把
    窗口判成被遮挡并暂停合成，表现为整窗白屏或界面卡死。仅影响本进程的 WebView2。
    """
    if os.name != 'nt':
        return
    flags = os.environ.get('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS', '')
    if 'CalculateNativeWinOcclusion' in flags:
        return
    if '--disable-features=' in flags:
        flags = flags.replace('--disable-features=',
                              '--disable-features=CalculateNativeWinOcclusion,', 1)
    else:
        flags = f'{flags} --disable-features=CalculateNativeWinOcclusion'.strip()
    os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = flags


def _initial_window_size() -> tuple[int, int]:
    """按当前屏幕算初始窗口，别一上来就比屏幕还高（Windows 会等比缩小，界面被挤扁）。"""
    if os.name != 'nt':
        return 1180, 820
    try:
        import ctypes

        user32 = ctypes.windll.user32
        try:
            scale = user32.GetDpiForSystem() / 96.0
        except Exception:
            scale = 1.0
        screen_w = user32.GetSystemMetrics(0) / scale
        screen_h = user32.GetSystemMetrics(1) / scale
        width = max(960, min(1180, int(screen_w * 0.94)))
        height = max(660, min(820, int((screen_h - 48) * 0.94)))
        return width, height
    except Exception:
        return 1180, 820


def icon_path() -> Path:
    """窗口图标：打包后在 _MEIPASS 里，源码运行时在脚本旁边。"""
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS) / 'app-icon.ico'
    return Path(__file__).resolve().parent / 'app-icon.ico'


def apply_window_icon(title: str = '大肥鱼直播助手') -> bool:
    """给 pywebview 的窗口换上自己的图标。

    pywebview 在 Windows 上不会把 exe 的图标继承给窗口，标题栏和任务栏会显示
    它自带的默认图标。这里直接发 WM_SETICON 换掉。

    刻意用 ctypes 而不是 pywin32：pywin32 不是标准库，打包时不会被自动收集，
    上一版就是因为 exe 里没有 win32gui 而静默失败（源码模式能跑，exe 不行）。
    """
    ico = icon_path()
    if not ico.is_file():
        return False

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

    WM_SETICON, ICON_BIG, ICON_SMALL = 0x0080, 1, 0
    IMAGE_ICON, LR_LOADFROMFILE = 1, 0x0010

    found = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value == title and user32.IsWindowVisible(hwnd):
                found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc(_cb), 0)
    if not found:
        return False

    hwnd = found[0]
    big = user32.LoadImageW(None, str(ico), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
    small = user32.LoadImageW(None, str(ico), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
    if not big and not small:
        return False
    if big:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big)
    if small:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small)
    return True


def _icon_worker():
    # 窗口是 webview.start 之后才建出来的，轮询几次直到设置成功
    for _ in range(25):
        if apply_window_icon():
            return
        time.sleep(0.3)


class Api:
    """暴露给页面的接口。

    注意：pywebview 会把 js_api 对象上的**所有非方法属性**递归序列化给 JS。
    这里一旦挂上 window 或 Popen 这种对象，它就会顺着 native → AccessibilityObject
    一路展开到递归溢出（实测报 maximum recursion depth exceeded，窗口白屏）。
    所以实例上不存任何状态，全部放在模块级 _state 里。
    """

    def _game_plugin_status(self) -> tuple[str, bool]:
        if plugin_market is None:
            return '插件模块不可用', False
        try:
            games = json.loads((PROJECT / 'games.json').read_text(encoding='utf-8'))
            active = str(games.get('active') or '').strip()
            items = games.get('games') or []
            current = next((g for g in items if isinstance(g, dict) and str(g.get('id') or '') == active), {})
            kind = str(current.get('kind') or '').strip()
            if not kind:
                return '还没选择游戏', False
            enabled = []
            installed = []
            for item in plugin_market.enabled_plugins():
                meta = item.get('manifest', {}).get('game') or {}
                if meta.get('kind') == kind:
                    enabled.append(item['id'])
            installed_root = getattr(plugin_market, 'INSTALLED', None)
            if installed_root and Path(installed_root).is_dir():
                for folder in Path(installed_root).iterdir():
                    manifest = plugin_market.read_manifest(folder) if folder.is_dir() else None
                    meta = manifest.get('game') if manifest else None
                    if isinstance(meta, dict) and meta.get('kind') == kind:
                        installed.append(manifest['id'])
            if enabled:
                return f'已启用：{enabled[0]}', True
            if installed:
                return f'未启用：{installed[0]}', False
            return '未安装（可选）', False
        except Exception:
            return '读取插件状态失败', False

    def _read_env_values(self) -> dict:
        try:
            text = (PROJECT / '.env').read_text(encoding='utf-8')
        except OSError:
            return {}
        values = {}
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            key, value = key.strip(), value.strip()
            if key.startswith('export '):
                key = key[7:].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in '\"\'':
                value = value[1:-1]
            values[key] = value
        return values

    def _env_missing(self, mode: str = 'live') -> list[str]:
        """mode='live' 校验正式开播所需配置；mode='preview' 对应 host --offline，
        不读密钥、不连平台，零配置即可启动，因此不做任何拦截。"""
        if mode == 'preview':
            return []
        values = self._read_env_values()
        missing = []
        from host import endpoints
        if not endpoints.parse(values):
            missing.append('模型 API Key')
        provider = (values.get('TTS_PROVIDER') or 'elevenlabs').strip().lower()
        if provider == 'elevenlabs':
            if not values.get('ELEVENLABS_API_KEY'):
                missing.append('ElevenLabs Key')
            if not values.get('ELEVENLABS_VOICE_ID'):
                missing.append('ElevenLabs 音色')
        if not (values.get('DOUYIN_ROOM_ID') or values.get('BILI_ROOM_ID')):
            missing.append('直播间号')
        return missing

    def _env_flags(self) -> dict:
        from host import endpoints
        values = self._read_env_values()
        return {
            'hasDeepseek': bool(endpoints.parse(values)),
            'hasDouyinRoom': bool(values.get('DOUYIN_ROOM_ID')),
            'hasBiliRoom': bool(values.get('BILI_ROOM_ID')),
            'hasRoom': bool(values.get('DOUYIN_ROOM_ID') or values.get('BILI_ROOM_ID')),
        }

    def check(self) -> dict:
        items = {}
        try:
            venv_dir = self._venv_dir()
            venv_py = self._venv_python()
            default_dir = PROJECT / '.venv'
            items['python'] = {
                'ok': venv_py.is_file(),
                'text': '虚拟环境就绪' if venv_py.is_file() else '缺少虚拟环境',
                'path': str(venv_dir),
                'defaultPath': str(default_dir),
                'isCustom': venv_dir.resolve() != default_dir.resolve(),
            }

            if venv_py.is_file():
                code = ('import importlib.util as u;'
                        'mods={"aiohttp","brotli","pure_protobuf","yarl","dotenv","yaml","qrcode",'
                        '"mutagen","pypinyin","edge_tts"};'
                        'print(len([m for m in mods if u.find_spec(m) is None]))')
                out = subprocess.run([str(venv_py), '-c', code], capture_output=True, timeout=40,
                                     creationflags=NO_WINDOW)
                missing = (out.stdout or b'').decode('utf-8', 'replace').strip() or '?'
                items['packages'] = {'ok': missing == '0',
                                     'text': '核心依赖齐全' if missing == '0' else f'缺少 {missing} 个'}
            else:
                items['packages'] = {'ok': False, 'text': '虚拟环境还没建'}

            games = self.get_games()
            current = next((g for g in games.get('games', [])
                            if g.get('id') == games.get('active')), {})
            if current.get('kind') == 'sts2':
                game_path, mod = _sts2_mod_status()
                items['game'] = {'ok': bool(game_path), 'path': game_path,
                                 'text': game_path or '没找到游戏目录'}
                items['mod'] = mod

            # 当前 games.json 选中的游戏是否有已启用的插件。启动器和主播程序共用同一份插件目录。
            plugin_text, plugin_ok = self._game_plugin_status()
            items['plugin'] = {'ok': plugin_ok, 'text': plugin_text}

            try:
                obs_hit = launcher_paths.detect('obs')
                items['obs'] = {'ok': bool(obs_hit.get('ok')),
                                'text': obs_hit.get('path') if obs_hit.get('ok') else '未找到'}
            except Exception:
                items['obs'] = {'ok': False, 'text': '检测失败'}

            scene = self._obs_scene_status()
            items['obsScene'] = {'ok': scene['sceneReady'],
                                 'text': '场景已就绪' if scene['sceneReady'] else scene['sceneReason']}

            # 只检查配置项是否存在，不读取/回显任何密钥值。
            env_path = PROJECT / '.env'
            if not env_path.is_file():
                items['config'] = {'ok': False, 'text': '缺少 .env'}
            else:
                missing = self._env_missing()
                items['config'] = {
                    'ok': not missing,
                    'text': '密钥与直播间已配置' if not missing else '缺少：' + ' / '.join(missing),
                    'missing': missing,
                    **self._env_flags(),
                }

            alive = host_alive(0.8)
            items['host'] = {'ok': alive, 'text': '正在运行' if alive else '未启动'}
            return {'items': items, 'error': None}
        except Exception as exc:
            return {'items': items, 'error': f'{type(exc).__name__}: {exc}'}

    def install(self) -> dict:
        with _state['lock']:
            if _state['busy']:
                return {'ok': False, 'message': '正在处理，请稍候'}
            _state['busy'] = True
        try:
            return self._install()
        finally:
            _state['busy'] = False

    def _install(self) -> dict:
        self._push('setProgress', 8, '检查已安装的 game-sts2 插件…')
        module, error = _installed_sts2_modinstall()
        if module is None:
            self._push('setProgress', 0, error)
            return {'ok': False, 'message': error}
        try:
            paths = _sts2_tool_paths(module)
            self._push('setProgress', 28, '检查资源与游戏进程，备份并校验 DLL…')
            result = module.install(paths=paths)
            if (not isinstance(result, dict) or type(result.get('ok')) is not bool
                    or not isinstance(result.get('message'), str)):
                raise ValueError('unsupported tool result')
        except Exception:
            result = {'ok': False, 'message': '请在插件市场修复 game-sts2 插件（安装工具接口异常）'}
        self._push('setProgress', 100 if result['ok'] else 0, result['message'])
        self._log(result['message'])
        return result

    def _host_action(self, action, *args) -> dict:
        with _state['lock']:
            if _state['busy']:
                return {'ok': False, 'message': '正在安装/处理其他任务，完成后再操作'}
            _state['busy'] = True
        try:
            return action(*args)
        finally:
            with _state['lock']:
                _state['busy'] = False

    def start_host(self, mode: str = 'live') -> dict:
        """preview 不连直播间；所有页面入口共用同一生命周期锁。"""
        if mode not in ('live', 'preview'):
            return {'ok': False, 'message': f'未知的启动模式：{mode}'}
        return self._host_action(self._start_host, mode)

    def _start_host(self, mode: str) -> dict:
        global HOST_PORT
        proc = _state.get('host_proc')
        if proc is not None and proc.poll() is None and not host_alive(0.7):
            return {'ok': False, 'message': '主播进程仍在运行但服务未就绪，请先停止或重启'}
        new_port = _read_host_port()
        if new_port != HOST_PORT:
            if host_alive():   # 旧端口还有进程：先重启，别起两个
                return {'ok': False, 'message': f'端口已改为 {new_port}，先点「重启主播程序」'}
            HOST_PORT = new_port
        if host_alive(0.7):
            actual_mode = self._current_host_mode()
            if actual_mode is not None:
                _state['host_mode'] = actual_mode
            return {'ok': True, 'mode': actual_mode,
                    'message': '主播程序已经在运行了'}
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.4)
                probe.connect(('127.0.0.1', HOST_PORT))
            return {'ok': False, 'message': f'端口 {HOST_PORT} 已被其他程序监听，换一个服务端口'}
        except OSError:
            pass  # 连不上通常就是空闲；TIME_WAIT 也不会误报
        py = self._venv_python()
        if not py.is_file():
            return {'ok': False, 'message': '虚拟环境不存在，先在环境页点「一键配置环境」'}
        missing = self._env_missing(mode)
        if missing:
            return {'ok': False, 'needsConfig': True, 'mode': mode,
                    'message': '启动前先补全 .env：' + ' / '.join(missing)}
        try:
            env = dict(os.environ)
            # 代理模式（system / proxy / direct）来自运行设置；pip 和主播程序用同一套。
            launcher_paths.apply_network_env(env, launcher_paths.runtime_settings()['network'])
            env['PYTHONUTF8'] = '1'
            env['PYTHONUNBUFFERED'] = '1'
            HOST_LOG.parent.mkdir(parents=True, exist_ok=True)
            # 不再弹黑窗口：输出写进 runtime/host.log，启动失败时直接回传到界面。
            cmd = [str(py), '-m', 'host.app']
            if mode == 'preview':
                cmd.append('--offline')   # 预览：不连直播间、零付费，画面链路照常可验
            with open(HOST_LOG, 'wb') as log_file:
                _state['host_proc'] = subprocess.Popen(
                    cmd, cwd=str(PROJECT), env=env,
                    stdout=log_file, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            _state['host_mode'] = mode
        except Exception as exc:
            _state['host_mode'] = None
            return {'ok': False, 'message': f'启动失败：{exc}'}

        proc = _state['host_proc']
        deadline = time.monotonic() + 20
        checks = 0
        while time.monotonic() < deadline:
            if proc is not None and proc.poll() is not None:
                _state['host_proc'] = None
                _state['host_mode'] = None
                return {'ok': False,
                        'message': f'主播程序启动失败（退出码 {proc.returncode}）',
                        'detail': _tail_text(HOST_LOG), 'logPath': str(HOST_LOG)}
            if checks % 4 == 0 and host_alive(0.3):
                _state['host_mode'] = mode
                msg = ('本地预览已启动：未连接直播间，OBS 各源可正常加载'
                       if mode == 'preview' else '主播程序已就绪，控制台会自动加载')
                return {'ok': True, 'mode': mode, 'message': msg}
            checks += 1
            time.sleep(0.2)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass
        if proc is not None and proc.poll() is None:
            return {'ok': False, 'mode': mode,
                    'message': '20 秒内没有就绪，结束进程失败，请先点「停止」再重试',
                    'detail': _tail_text(HOST_LOG), 'logPath': str(HOST_LOG)}
        _state['host_proc'] = None
        _state['host_mode'] = None
        return {'ok': False, 'message': '20 秒内没有就绪，已结束这次启动；原因见下方日志',
                'detail': _tail_text(HOST_LOG), 'logPath': str(HOST_LOG)}

    def stop_host(self) -> dict:
        return self._host_action(self._stop_host)

    def _stop_host(self) -> dict:
        """HTTP 探活失败不代表退出；自有进程必须等待 poll/wait 确认。"""
        proc = _state.get('host_proc')
        healthy = host_alive()
        if healthy:
            base = f'http://127.0.0.1:{HOST_PORT}'
            try:
                req = urllib.request.Request(
                    base + '/api/shutdown', data=b'{}',
                    headers={'Content-Type': 'application/json', 'Origin': base},
                    method='POST')
                with local_open(req, timeout=5):
                    pass
            except Exception:
                pass
            for _ in range(16):
                exited = proc.poll() is not None if proc is not None else not host_alive()
                if exited:
                    break
                time.sleep(0.5)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass
            if proc.poll() is None:
                return {'ok': False, 'message': '停止失败：主播进程仍在运行，请重试'}
        if proc is None and healthy and host_alive():
            return {'ok': False, 'message': '停止超时，请手动关闭主播程序'}
        if _state.get('host_proc') is proc:
            _state['host_proc'] = None
            _state['host_mode'] = None
        return {'ok': True, 'message': '主播程序已停止' if proc is not None or healthy else '主播程序本来就没在运行'}

    def _current_host_mode(self) -> str | None:
        mode = _state.get('host_mode')
        if mode in ('preview', 'live'):
            return mode
        try:
            with local_open(f'http://127.0.0.1:{HOST_PORT}/health', timeout=2) as response:
                mode = json.loads(response.read().decode('utf-8')).get('mode')
            return {'offline': 'preview', 'live': 'live'}.get(mode)
        except Exception:
            return None

    def restart_host(self) -> dict:
        return self._host_action(self._restart_host)

    def _restart_host(self) -> dict:
        global HOST_PORT
        mode = self._current_host_mode()
        if mode is None:
            return {'ok': False, 'message': '无法确认主播运行模式，请先停止，再选择本地预览或正式启动'}
        stopped = self._stop_host()
        if not stopped.get('ok'):
            return stopped
        HOST_PORT = _read_host_port()
        started = self._start_host(mode)
        if started.get('ok'):
            label = '本地预览' if mode == 'preview' else '主播程序'
            started['message'] = f'{label}已重启，端口 {HOST_PORT}'
        return started

    # ---------- 运行设置 / 网络 ----------

    def get_runtime_config(self) -> dict:
        runtime = launcher_paths.runtime_settings()
        return {
            'ok': True,
            **runtime,
            'currentPort': HOST_PORT,
            'restartRequired': runtime['server']['port'] != HOST_PORT,
            'hostRunning': host_alive(),
        }

    def save_runtime_config(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {'ok': False, 'message': '参数不对'}
        server = payload.get('server') if isinstance(payload.get('server'), dict) else None
        network = payload.get('network') if isinstance(payload.get('network'), dict) else None
        result = launcher_paths.save_runtime_settings(server, network)
        result.update({
            'currentPort': HOST_PORT,
            'restartRequired': result.get('server', {}).get('port') != HOST_PORT,
            'hostRunning': host_alive(),
        })
        return result

    def test_network(self, payload: dict | None = None) -> dict:
        """用当前/指定的代理设置测试模型接口（OpenAI 兼容）和语音的连通性。"""
        payload = payload if isinstance(payload, dict) else {}
        runtime = launcher_paths.runtime_settings()
        incoming = payload.get('network')
        network = launcher_paths._clean_runtime_network({
            **runtime['network'],
            **(incoming if isinstance(incoming, dict) else {}),
        })
        mode = network['mode']
        if mode == 'proxy':
            proxy = launcher_paths.proxy_url(network)
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
        elif mode == 'direct':
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        else:
            opener = urllib.request.build_opener()

        # 测用户实际配置的 OpenAI 兼容接口，而不是写死某个服务商。
        values = self._read_env_values()
        from host import endpoints
        eps = endpoints.parse(values)
        base = (eps[0]['baseUrl'] if eps else '') or values.get('DEEPSEEK_BASE_URL') or 'https://api.deepseek.com'
        llm_key = (eps[0].get('apiKey') if eps else '') or values.get('DEEPSEEK_HOST_API_KEY') or ''
        tts_key = values.get('ELEVENLABS_API_KEY') or ''
        targets = [('llm', '模型接口', base.rstrip('/') + '/models')]
        if (values.get('TTS_PROVIDER') or 'elevenlabs').strip().lower() == 'elevenlabs':
            targets.append(('tts', '语音', 'https://api.elevenlabs.io/v1/models'))
        results = []
        for name, label, url in targets:
            started = time.monotonic()
            headers = {'User-Agent': 'DaFeiYu-Launcher/1.0'}
            # 带上配置的 Key 才有意义：否则 /models 永远 401，分不清"网不通"和"Key 错"。
            if name == 'llm' and llm_key:
                headers['Authorization'] = f'Bearer {llm_key}'
            if name == 'tts' and tts_key:
                headers['xi-api-key'] = tts_key
            try:
                request = urllib.request.Request(url, headers=headers)
                with opener.open(request, timeout=10) as response:
                    status = response.status
            except urllib.error.HTTPError as exc:
                status = exc.code
            except Exception as exc:
                results.append({'name': name, 'label': label, 'ok': False, 'status': None,
                                'latency': None, 'message': f'连不上：{type(exc).__name__}'})
                continue
            latency = int((time.monotonic() - started) * 1000)
            if status in (401, 403):
                message = f'HTTP {status}，Key 无效或未授权'
            elif status == 404:
                message = f'HTTP {status}，接口地址或路径不对'
            else:
                message = f'HTTP {status}，{latency} ms'
            results.append({'name': name, 'label': label, 'ok': 200 <= status < 400,
                            'status': status, 'latency': latency, 'message': message})
        return {'ok': True, 'results': results}

    # ---------- 插件市场 ----------

    def _network_opener(self):
        network = launcher_paths.runtime_settings()['network']
        mode = network.get('mode')
        if mode == 'proxy':
            url = launcher_paths.proxy_url(network)
            return urllib.request.build_opener(urllib.request.ProxyHandler({'http': url, 'https': url}))
        if mode == 'direct':
            return urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return urllib.request.build_opener()

    def list_plugins(self) -> dict:
        if plugin_market is None:
            return {'ok': False, 'items': [], 'message': '项目里的插件模块不可用'}
        try:
            data = plugin_market.catalog()
            if not data.get('ok'):
                return data
            running = host_alive()
            snapshot = {}
            if running:
                try:
                    with local_open(f'http://127.0.0.1:{HOST_PORT}/api/status', timeout=3) as response:
                        status = json.loads(response.read().decode('utf-8'))
                    if isinstance(status, dict) and status.get('ok'):
                        snapshot = status.get('plugins') or {}
                except (OSError, ValueError, TypeError):
                    pass
            known = isinstance(snapshot, dict) and bool(snapshot.get('signature'))
            pending = running and (not known or snapshot['signature'] != plugin_market.runtime_signature())
            diagnostics = {row['id']: row for row in snapshot.get('items', [])
                           if isinstance(row, dict) and row.get('id')} if known else {}
            items = []
            for raw in data.get('items') or []:
                item = dict(raw)
                diagnostic = diagnostics.get(item.get('id'), {})
                if not item.get('installed'):
                    state = 'not-installed'
                elif item.get('installedBroken'):
                    state = 'failed'
                    diagnostic = {'error': item.get('installedError') or '插件文件缺失或清单损坏'}
                elif item.get('consumer') == 'launcher':
                    state = 'launcher' if item.get('enabled') else 'disabled'
                elif not running:
                    state = 'stopped'
                elif not known:
                    state = 'unknown'
                elif pending:
                    state = 'pending'
                else:
                    state = diagnostic.get('status') or ('disabled' if not item.get('enabled') else 'unknown')
                item.update(runtimeStatus=state, runtimeError=diagnostic.get('error', '') if state == 'failed' else '')
                items.append(item)
            return {**data, 'items': items, 'hostRunning': running,
                    'runtimeKnown': bool(known), 'restartRequired': bool(pending)}
        except Exception as exc:
            return {'ok': False, 'items': [], 'message': f'读取插件状态失败：{type(exc).__name__}'}

    def _plugin_action(self, operation, *args, network=False, **kwargs) -> dict:
        with _state['lock']:
            if _state['busy']:
                return {'ok': False, 'message': '正在处理其他任务，请稍候'}
            _state['busy'] = True
        try:
            if plugin_market is None:
                return {'ok': False, 'message': '项目里的插件模块不可用'}
            if network:
                kwargs['opener'] = self._network_opener()
            method = getattr(plugin_market, operation) if isinstance(operation, str) else operation
            result = method(*args, **kwargs)
            if not isinstance(result, dict):
                return {'ok': False, 'message': '插件操作没有返回有效结果'}
            running = host_alive()
            return {**result, 'hostRunning': running,
                    'restartRequired': bool(result.get('restartRequired') and running)}
        except Exception as exc:
            return {'ok': False, 'message': f'插件操作失败：{type(exc).__name__}'}
        finally:
            _state['busy'] = False

    def _launcher_plugin(self, plugin_id: str, kind: str):
        if plugin_market is None:
            raise ValueError('项目里的插件模块不可用')
        item = next((row for row in plugin_market.installed_plugins()
                     if row['id'] == plugin_id), None)
        if not item or not item.get('enabled'):
            raise ValueError('请先安装并启用该插件')
        manifest = item['manifest']
        if manifest.get('type') != kind or plugin_market.compatibility_reason(manifest):
            raise ValueError('插件类型不匹配或 API 不兼容')
        from host.plugin_data import read_payload
        return manifest, read_payload(Path(item['path']), manifest)

    def get_launcher_theme(self) -> dict:
        from host.plugin_data import DEFAULT_TOKENS
        config = launcher_paths.load_config()
        appearance = config.get('appearance')
        plugin_id = appearance.get('theme', '') if isinstance(appearance, dict) else ''
        if plugin_id:
            try:
                manifest, payload = self._launcher_plugin(plugin_id, 'theme')
                return {'ok': True, 'pluginId': plugin_id, 'name': manifest['name'],
                        'tokens': payload['tokens']}
            except (ValueError, OSError):
                return {'ok': True, 'pluginId': '', 'name': '默认主题', 'tokens': dict(DEFAULT_TOKENS),
                        'fallback': True, 'message': '所选主题不可用，已回退默认主题'}
        return {'ok': True, 'pluginId': '', 'name': '默认主题', 'tokens': dict(DEFAULT_TOKENS)}

    def preview_launcher_theme(self, plugin_id: str = '') -> dict:
        from host.plugin_data import DEFAULT_TOKENS
        if not plugin_id:
            return {'ok': True, 'pluginId': '', 'name': '默认主题', 'tokens': dict(DEFAULT_TOKENS)}
        try:
            manifest, payload = self._launcher_plugin(plugin_id, 'theme')
            return {'ok': True, 'pluginId': plugin_id, 'name': manifest['name'], 'tokens': payload['tokens']}
        except (ValueError, OSError):
            return {'ok': False, 'message': '主题未安装、已停用、损坏或不兼容'}

    def set_launcher_theme(self, plugin_id: str = '') -> dict:
        def apply():
            if not isinstance(plugin_id, str):
                return {'ok': False, 'message': '主题 ID 不合法'}
            try:
                if plugin_id:
                    self._launcher_plugin(plugin_id, 'theme')
                config = launcher_paths.load_config()
                appearance = config.get('appearance')
                config['appearance'] = {**(appearance if isinstance(appearance, dict) else {}),
                                        'theme': plugin_id}
                if not launcher_paths.save_config(config):
                    return {'ok': False, 'message': '主题设置保存失败'}
                return {**self.get_launcher_theme(), 'message': '主题已保存', 'restartRequired': False}
            except (ValueError, OSError):
                return {'ok': False, 'message': '主题未安装、已停用、损坏或不兼容'}
        return self._host_action(apply)

    def _startup_plan(self, plugin_id: str) -> dict:
        manifest, payload = self._launcher_plugin(plugin_id, 'startup')
        mode = payload['hostMode']
        running = host_alive()
        if running and mode != 'none' and self._current_host_mode() != mode:
            raise ValueError('当前主播运行模式与预设不同；请先手动停止，再选择所需模式，不会自动替换')
        steps = []
        if mode != 'none':
            steps.append({'id': 'host', 'label': '启动本地预览（不连接直播间）' if mode == 'preview'
                          else '启动正式主播（使用已配置的模型与直播间）'})
        if payload['openObs']:
            steps.append({'id': 'obs', 'label': '检查并准备 OBS 场景，然后打开 OBS'})
        if payload['openPreview']:
            if mode == 'none' and not running:
                raise ValueError('本地画面预览需要已运行的主播程序，或在预设中指定启动模式')
            steps.append({'id': 'preview', 'label': '打开本机画面预览'})
        # Settings affect OBS paths/layout and server ports; changes require another preview.
        fingerprint = {'manifest': manifest, 'payload': payload, 'settings': launcher_paths.load_config()}
        revision = hashlib.sha256(json.dumps(fingerprint, sort_keys=True, ensure_ascii=False,
                                            separators=(',', ':')).encode('utf-8')).hexdigest()
        return {'ok': True, 'pluginId': plugin_id, 'name': manifest['name'], 'revision': revision,
                'steps': steps, 'hostMode': mode, 'payload': payload,
                'message': '仅预览操作计划，确认后才执行；失败时停止后续步骤，不关闭已启动程序'}

    def prepare_startup_plugin(self, plugin_id: str) -> dict:
        try:
            plan = self._startup_plan(plugin_id)
            token = uuid.uuid4().hex
            self._startup_confirmation = {'pluginId': plugin_id, 'revision': token,
                                          'fingerprint': plan['revision'], 'expires': time.monotonic() + 300}
            return {**{key: value for key, value in plan.items() if key != 'payload'},
                    'revision': token, 'restartRequired': False}
        except (ValueError, OSError):
            self._startup_confirmation = None
            return {'ok': False, 'message': '启动预设不可用，或当前主播模式与预设冲突；请检查启用状态和运行模式'}

    def run_startup_plugin(self, plugin_id: str, revision: str, confirmed: bool = False) -> dict:
        if confirmed is not True:
            self._startup_confirmation = None
            return {'ok': False, 'cancelled': True, 'message': '已取消，未执行任何启动动作'}
        def text(value, limit, fallback=''):
            return (value.strip()[:limit] or fallback) if isinstance(value, str) else fallback

        def run():
            completed = []
            step_id = ''
            try:
                prepared = getattr(self, '_startup_confirmation', None)
                self._startup_confirmation = None  # One confirmation cannot be replayed.
                plan = self._startup_plan(plugin_id)
                if (not prepared or prepared['pluginId'] != plugin_id or prepared['revision'] != revision
                        or prepared['fingerprint'] != plan['revision'] or time.monotonic() > prepared['expires']):
                    return {'ok': False, 'needsConfirmation': True, 'message': '预设或设置已变化，请重新预览并确认'}
                for step in plan['steps']:
                    step_id = step['id']
                    if step_id == 'host':
                        result = self._start_host(plan['hostMode'])
                        if (isinstance(result, dict) and result.get('ok') is True
                                and result.get('mode') != plan['hostMode']):
                            result = {'ok': False, 'message': '主播实际模式与预设不同，已停止后续步骤'}
                    elif step_id == 'obs':
                        result = self._open_obs()
                    else:
                        result = self.open_preview()
                    if not isinstance(result, dict) or result.get('ok') is not True:
                        valid = isinstance(result, dict) and result.get('ok') is False
                        failure = {'ok': False, 'partial': bool(completed), 'completed': completed,
                                   'failedStep': step_id, 'message': text(result.get('message'), 1000,
                                   '启动步骤失败') if valid else '启动步骤返回无效结果'}
                        if isinstance(result, dict):
                            for key, limit in (('detail', 8000), ('logPath', 2048)):
                                value = text(result.get(key), limit)
                                if value:
                                    failure[key] = value
                            if type(result.get('needsConfig')) is bool:
                                failure['needsConfig'] = result['needsConfig']
                        return failure
                    completed.append({'id': step_id, 'message': text(result.get('message'), 1000, '已完成')})
                return {'ok': True, 'completed': completed, 'message': '启动预设已执行完成'}
            except Exception as exc:
                return {'ok': False, 'partial': bool(completed), 'completed': completed,
                        'failedStep': step_id, 'message': f'启动预设未完成：{type(exc).__name__}'}
        return {**self._host_action(run), 'restartRequired': False}

    def install_plugin(self, plugin_id: str) -> dict:
        return self._plugin_action('install', plugin_id, force=False, network=True)

    def update_plugin(self, plugin_id: str) -> dict:
        return self._plugin_action('install', plugin_id, force=True, network=True)

    def rollback_plugin(self, plugin_id: str) -> dict:
        return self._plugin_action('rollback', plugin_id)

    def plugin_backups(self, plugin_id: str) -> dict:
        if plugin_market is None:
            return {'ok': False, 'versions': []}
        try:
            return {'ok': True, 'versions': plugin_market.backup_versions(plugin_id)}
        except (ValueError, OSError):
            return {'ok': False, 'versions': [], 'message': '读不到插件备份'}

    def setup_plugin_environment(self, plugin_id: str) -> dict:
        """增量配插件环境：先确保基础（核心+当前平台）在，再只补装该插件声明的额外依赖。

        基础一键配环境永远不装插件依赖；不想播游戏的人不会被强装游戏环境。
        """
        with _state['lock']:
            if _state['busy']:
                return {'ok': False, 'message': '正在处理其他任务，请稍候'}
            _state['busy'] = True
        try:
            if host_alive():
                return {'ok': False, 'message': '先停止主播程序，再配插件环境'}
            if plugin_market is None:
                return {'ok': False, 'message': '项目里的插件模块不可用'}
            installed = next((item for item in plugin_market.installed_plugins()
                              if item['manifest'].get('id') == plugin_id), None)
            if installed is None:
                return {'ok': False, 'message': '先安装插件，再配置它的依赖环境'}
            compatibility = plugin_market.compatibility(installed['manifest'])
            if not compatibility['compatible']:
                return {'ok': False, 'message': compatibility['compatibilityReason']}
            if installed['manifest'].get('type') in ('theme', 'startup'):
                return {'ok': True, 'message': '数据插件无需 Python 环境或额外依赖',
                        'restartRequired': False}
            reqs = plugin_market.plugin_requirements(plugin_id)
            base = self._install_dependencies(start=5, end=60)
            if not base.get('ok'):
                return base
            if not reqs:
                self._push('setProgress', 100, '插件环境已就绪')
                self._log(f'插件 {plugin_id} 无需额外 Python 依赖', 'ok')
                return {'ok': True, 'message': '基础环境已就绪；该插件无需额外 Python 依赖'}
            py = self._venv_python()
            env = dict(os.environ)
            launcher_paths.apply_network_env(env, launcher_paths.runtime_settings()['network'])
            env['PYTHONUTF8'] = '1'
            self._push('setProgress', 70, '增量补装插件依赖…')
            self._log(f'增量安装插件 {plugin_id} 声明的依赖：{", ".join(reqs)}')
            try:
                code, lines = self._stream_process(
                    [str(py), '-m', 'pip', 'install', '--disable-pip-version-check', *reqs],
                    env, 70, 96, '安装插件依赖')
            except (OSError, subprocess.SubprocessError) as exc:
                return {'ok': False, 'message': f'启动 pip 失败：{exc}'}
            if code != 0:
                tail = ' / '.join(line.strip() for line in (lines or [])[-3:] if line.strip())
                return {'ok': False, 'message': f'插件依赖安装失败（退出码 {code}）：{tail or "看日志"}'}
            self._push('setProgress', 100, '插件环境已就绪')
            self._log(f'插件 {plugin_id} 增量依赖安装完成', 'ok')
            return {'ok': True, 'message': f'已增量补装 {len(reqs)} 项插件依赖，重启主播程序后生效'}
        except Exception as exc:
            return {'ok': False, 'message': f'配置插件环境失败：{type(exc).__name__}'}
        finally:
            _state['busy'] = False

    def uninstall_plugin(self, plugin_id: str) -> dict:
        return self._plugin_action('uninstall', plugin_id)

    def set_plugin_enabled(self, plugin_id: str, enabled: bool) -> dict:
        return self._plugin_action('set_enabled', plugin_id, bool(enabled))

    def refresh_plugin_catalog(self, url: str) -> dict:
        return self._plugin_action('refresh_remote', url, network=True)

    def clear_plugin_source(self) -> dict:
        return self._plugin_action('clear_remote')

    def choose_plugin_source(self) -> dict:
        def choose():
            window = _state.get('window')
            if window is None:
                return {'ok': False, 'message': '窗口还没准备好'}
            data = plugin_market.catalog()
            start = data.get('localSource') or str(BASE)
            picked = window.create_file_dialog(webview.FOLDER_DIALOG, directory=start)
            if not picked:
                return {'ok': False, 'cancelled': True, 'message': '已取消选择插件市场'}
            folder = picked[0] if isinstance(picked, (list, tuple)) else picked
            return plugin_market.refresh_local(str(folder))
        return self._plugin_action(choose)

    def refresh_local_plugin_source(self) -> dict:
        def refresh():
            data = plugin_market.catalog()
            folder = data.get('localSource') if data.get('sourceKind') == 'local' else ''
            if not folder:
                return {'ok': False, 'message': '先选择本地插件市场目录'}
            return plugin_market.refresh_local(folder)
        return self._plugin_action(refresh)

    def open_plugin_dir(self) -> dict:
        folder = Path(plugin_market.PLUGINS) if plugin_market is not None else PROJECT / 'plugins'
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == 'nt':
                os.startfile(str(folder))
            else:
                import subprocess
                subprocess.Popen(['xdg-open', str(folder)])
            return {'ok': True, 'message': f'已打开 {folder}'}
        except Exception as exc:
            return {'ok': False, 'message': f'打开插件目录失败：{exc}'}

    # ---------- OBS 预设 ----------

    def _obs_active(self) -> bool:
        # tasklist 在刚创建进程时可能还看不到它；保留自有句柄防止快速连点重复打开。
        proc = _state.get('obs_proc')
        return (proc is not None and proc.poll() is None) or obs_running()

    def _obs_scene_status(self, hit=None) -> dict:
        try:
            from scripts import make_obs
            appdata = os.environ.get('APPDATA')
            if not appdata:
                return {'sceneReady': False, 'sceneReason': 'APPDATA 未设置，无法定位 OBS 配置目录'}
            hit = hit if hit is not None else launcher_paths.detect('obs')
            if not hit.get('ok'):
                return {'sceneReady': False, 'sceneReason': '没找到 OBS，先在环境页选择安装目录'}
            exe = Path(hit['path']) / 'obs64.exe'
            if not exe.is_file():
                return {'sceneReady': False, 'sceneReason': '没找到 obs64.exe'}
            return make_obs.scene_status(Path(appdata) / 'obs-studio', exe,
                                         launcher_paths.CONFIG_PATH, PROJECT)
        except Exception as exc:
            return {'sceneReady': False, 'sceneReason': f'OBS 场景检测失败：{type(exc).__name__}: {exc}'}

    def get_obs_config(self) -> dict:
        try:
            appdata = os.environ.get('APPDATA')
            obs_dir = Path(appdata) / 'obs-studio' if appdata else None
            scene_path = obs_dir / 'basic' / 'scenes' / 'DaFeiYu.json' if obs_dir else None
            profile_path = obs_dir / 'basic' / 'profiles' / 'DaFeiYu' / 'basic.ini' if obs_dir else None
            hit = launcher_paths.detect('obs')
            host_running = host_alive()
            return {
                'ok': True,
                'obs': launcher_paths.obs_settings(),
                'obsRunning': self._obs_active(),
                'hostRunning': host_running,
                'obsPath': hit.get('path') if hit.get('ok') else '',
                'scenePath': str(scene_path) if scene_path else '',
                'sceneExists': bool(scene_path and scene_path.is_file()),
                'profilePath': str(profile_path) if profile_path else '',
                'profileExists': bool(profile_path and profile_path.is_file()),
                **self._obs_scene_status(hit),
                'previewUrl': f'http://127.0.0.1:{HOST_PORT}/overlay/preview/' if host_running else '',
            }
        except Exception as exc:
            return {'ok': False, 'sceneReady': False,
                    'message': f'OBS 配置检测失败：{type(exc).__name__}: {exc}'}

    def save_obs_config(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {'ok': False, 'message': '参数不对'}
        result = launcher_paths.save_obs_settings(payload.get('obs') if isinstance(payload.get('obs'), dict) else payload)
        result.update({'hostRunning': host_alive(), 'currentPort': HOST_PORT, 'obsRunning': obs_running()})
        return result

    def _write_env_content(self, text: str) -> Path:
        env_path = PROJECT / '.env'
        tmp_path = env_path.with_name('.env.tmp')
        try:
            env_path.parent.mkdir(parents=True, exist_ok=True)
            if env_path.is_file():
                shutil.copy2(env_path, env_path.with_name('.env.bak'))
            tmp_path.write_text(text, encoding='utf-8')
            os.replace(tmp_path, env_path)
            return env_path
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _update_env_values(self, updates: dict) -> Path:
        env_path = PROJECT / '.env'
        example = PROJECT / '.env.example'
        if not env_path.is_file() and example.is_file():
            shutil.copy2(example, env_path)
        try:
            text = env_path.read_text(encoding='utf-8')
        except OSError:
            text = ''
        lines = text.splitlines()
        seen = set()
        for index, line in enumerate(lines):
            stripped = line.strip()
            if not stripped or stripped.startswith('#') or '=' not in stripped:
                continue
            key = stripped.split('=', 1)[0].strip()
            if key in updates:
                lines[index] = f'{key}={updates[key]}'
                seen.add(key)
        for key, value in updates.items():
            if key not in seen:
                lines.append(f'{key}={value}')
        return self._write_env_content('\n'.join(lines).rstrip() + '\n')

    def get_env_text(self) -> dict:
        """给内置编辑器读取 .env；不存在时从模板建一份。"""
        env_path = PROJECT / '.env'
        example = PROJECT / '.env.example'
        try:
            if not env_path.is_file() and example.is_file():
                shutil.copy2(example, env_path)
            text = env_path.read_text(encoding='utf-8') if env_path.is_file() else ''
            return {'ok': True, 'text': text, 'path': str(env_path),
                    'missing': self._env_missing(), 'hostRunning': host_alive(0.6)}
        except Exception as exc:
            return {'ok': False, 'message': f'读取 .env 失败：{exc}'}

    def get_env_form(self) -> dict:
        from host import endpoints
        values = self._read_env_values()
        items = endpoints.parse(values)
        primary = items[0] if items else {}
        return {'ok': True,
                'deepseekKey': primary.get('apiKey', ''),
                'llmBaseUrl': primary.get('baseUrl', values.get('DEEPSEEK_BASE_URL', '')),
                'llmModel': primary.get('model', values.get('DEEPSEEK_HOST_MODEL', '')),
                'douyinRoom': values.get('DOUYIN_ROOM_ID', ''),
                'biliRoom': values.get('BILI_ROOM_ID', ''),
                'missing': self._env_missing(),
                **self._env_flags()}

    def save_env_form(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {'ok': False, 'message': '参数不对'}
        updates = {}
        for field, key in (('deepseekKey', 'DEEPSEEK_HOST_API_KEY'),
                           ('llmBaseUrl', 'DEEPSEEK_BASE_URL'),
                           ('llmModel', 'DEEPSEEK_HOST_MODEL'),
                           ('douyinRoom', 'DOUYIN_ROOM_ID'),
                           ('biliRoom', 'BILI_ROOM_ID')):
            if field not in payload:
                continue
            value = payload[field]
            if not isinstance(value, str):
                return {'ok': False, 'message': '填写内容格式不对'}
            value = value.strip()
            if '\n' in value or '\r' in value:
                return {'ok': False, 'message': '填写内容里不能换行'}
            if key == 'DEEPSEEK_HOST_API_KEY' and not value:
                continue
            updates[key] = value
        if not updates:
            return {'ok': False, 'message': '没有要保存的内容'}
        try:
            from host import endpoints
            values = self._read_env_values()
            items = endpoints.parse(values)
            model_keys = {'DEEPSEEK_HOST_API_KEY': 'apiKey',
                          'DEEPSEEK_BASE_URL': 'baseUrl', 'DEEPSEEK_HOST_MODEL': 'model'}
            if values.get(endpoints.KEY) and items and model_keys.keys() & updates.keys():
                primary = dict(items[0])
                for key, field in model_keys.items():
                    if key in updates:
                        primary[field] = updates[key]
                if not endpoints.parse({endpoints.KEY: json.dumps([primary])}):
                    return {'ok': False, 'message': '模型接口、Key 和模型名不能为空，地址须为 http/https'}
                items[0] = primary
                updates[endpoints.KEY] = endpoints.dump(items)
            env_path = self._update_env_values(updates)
            missing = self._env_missing()
            running = host_alive(0.6)
            message = '配置已保存' if not missing else '已保存；还缺：' + ' / '.join(missing)
            if running:
                message += '；正在运行的主播程序需要重启才会生效'
            return {'ok': True, 'message': message, 'missing': missing,
                    **self._env_flags(), 'hostRunning': running, 'path': str(env_path)}
        except Exception as exc:
            return {'ok': False, 'message': f'保存配置失败：{exc}'}

    def save_env_text(self, text: str) -> dict:
        if not isinstance(text, str):
            return {'ok': False, 'message': '内容格式不对'}
        if len(text) > 200_000:
            return {'ok': False, 'message': '.env 内容过长（上限 200 KB）'}
        try:
            env_path = self._write_env_content(text)
            missing = self._env_missing()
            message = ('已保存 .env，可以启动直播了' if not missing
                       else '已保存 .env；还缺：' + ' / '.join(missing))
            running = host_alive(0.6)
            if running:
                message += '；正在运行的主播程序需要重启才会生效'
            return {'ok': True, 'message': message, 'missing': missing,
                    'hostRunning': running, 'path': str(env_path)}
        except Exception as exc:
            return {'ok': False, 'message': f'保存 .env 失败：{exc}'}

    def edit_env(self) -> dict:
        """保留外部编辑入口；启动器界面默认使用内置编辑器。"""
        env_path = PROJECT / '.env'
        example = PROJECT / '.env.example'
        try:
            if not env_path.is_file() and example.is_file():
                shutil.copy2(example, env_path)
            env_path.touch(exist_ok=True)
            if os.name == 'nt':
                os.startfile(str(env_path))
            else:
                subprocess.Popen(['xdg-open', str(env_path)])
            return {'ok': True, 'message': '已打开 .env；填好密钥和直播间号后点「重新检查」'}
        except Exception as exc:
            return {'ok': False, 'message': f'打开 .env 失败：{exc}'}

    def open_preview(self) -> dict:
        if not host_alive():
            return {'ok': False, 'message': '主播程序没启动，先启动再看预览'}
        return self.open_url(f'http://127.0.0.1:{HOST_PORT}/overlay/preview/')

    # ---------- 环境安装 / 外部程序 ----------

    def _venv_dir(self) -> Path:
        cfg = launcher_paths.load_config()
        if not isinstance(cfg, dict):
            return PROJECT / '.venv'
        paths = cfg.get('paths')
        raw = paths.get('venv') if isinstance(paths, dict) else None
        if isinstance(raw, str) and raw.strip():
            return Path(raw)
        return PROJECT / '.venv'

    def _venv_python(self) -> Path:
        return self._venv_dir() / 'Scripts' / 'python.exe'

    def _save_venv_dir(self, path: Path | None) -> bool:
        cfg = launcher_paths.load_config()
        paths = cfg.setdefault('paths', {})
        if path is None:
            paths.pop('venv', None)
        else:
            paths['venv'] = str(path)
        return launcher_paths.save_config(cfg)

    def _find_bootstrap_python(self) -> list[str] | None:
        if not getattr(sys, 'frozen', False) and sys.version_info >= (3, 11):
            return [sys.executable]
        for version in ('3.12', '3.13', '3.11'):
            try:
                check = subprocess.run(['py', f'-{version}', '-c', 'import sys'],
                                       capture_output=True, timeout=10, creationflags=NO_WINDOW)
                if check.returncode == 0:
                    return ['py', f'-{version}']
            except (OSError, subprocess.SubprocessError):
                continue
        found = shutil.which('python')
        return [found] if found else None

    def _stream_process(self, command, env, start, end, label):
        creation = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        proc = subprocess.Popen(
            command, cwd=str(PROJECT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=creation, text=True, encoding='utf-8', errors='replace', bufsize=1,
        )
        lines, step = [], 0
        for raw in proc.stdout:
            line = re.sub(r'\x1b\[[0-9;]*m', '', (raw or '')).rstrip()
            if not line:
                continue
            lines.append(line)
            if len(lines) > 300:
                lines = lines[-300:]
            step += 1
            pct = min(end, start + min(end - start - 2, int(step * 1.6)))
            self._log(line[:300])
            self._push('setProgress', pct, f'{label}…')
        return proc.wait(), lines

    def install_dependencies(self) -> dict:
        with _state['lock']:
            if _state['busy']:
                return {'ok': False, 'message': '正在处理其他任务，请稍候'}
            _state['busy'] = True
        try:
            return self._install_dependencies()
        finally:
            _state['busy'] = False

    def _platform_name(self) -> str:
        """读 config.yaml 的 platform，决定增量装哪套平台 extras；读不到默认 B站。"""
        try:
            for line in (PROJECT / 'config.yaml').read_text(encoding='utf-8').splitlines():
                if line.strip().startswith('platform:'):
                    name = line.split(':', 1)[1].split('#')[0].strip().lower()
                    return name if name in ('bilibili', 'douyin') else 'bilibili'
        except OSError:
            pass
        return 'bilibili'

    def _install_dependencies(self, start: int = 0, end: int = 100) -> dict:
        span = max(0, end - start)
        def pct(value):
            return start + round(span * value / 100)
        if host_alive():
            return {'ok': False, 'message': '先停止主播程序，再安装/更新依赖'}
        py = self._venv_python()
        if not py.is_file():
            boot = self._find_bootstrap_python()
            if not boot:
                return {'ok': False, 'message': '没找到可用的 Python 3.11+，先安装 Python'}
            venv_dir = self._venv_dir()
            self._push('setProgress', pct(4), '创建虚拟环境…')
            self._log(f'正在创建虚拟环境：{venv_dir}')
            try:
                venv_dir.parent.mkdir(parents=True, exist_ok=True)
                created = subprocess.run(
                    [*boot, '-m', 'venv', str(venv_dir)],
                    cwd=str(PROJECT), capture_output=True, timeout=180, creationflags=NO_WINDOW,
                    text=True, encoding='utf-8', errors='replace')
            except (OSError, subprocess.SubprocessError) as exc:
                return {'ok': False, 'message': f'创建虚拟环境失败：{exc}'}
            if created.returncode != 0:
                tail = (created.stderr or created.stdout or '').strip().splitlines()[-3:]
                return {'ok': False, 'message': '创建虚拟环境失败：' + (' / '.join(tail) or '未知错误')}
            py = self._venv_python()
        if not py.is_file():
            return {'ok': False, 'message': '虚拟环境里没有 python.exe'}
        env = dict(os.environ)
        launcher_paths.apply_network_env(env, launcher_paths.runtime_settings()['network'])
        env['PYTHONUTF8'] = '1'
        platform = self._platform_name()
        # 基础只装通用核心 + 当前平台 extras；游戏插件依赖不在这里装（装插件时增量补）。
        files = [(PROJECT / 'requirements.txt', '核心'), (PROJECT / f'requirements-{platform}.txt', platform)]
        self._push('setProgress', pct(12), '安装依赖…')
        self._log(f'开始安装 Python 依赖（核心 + {platform} 平台，日志较多，请稍候）…')
        for index, (req, label) in enumerate(files):
            if not req.is_file():
                return {'ok': False, 'message': f'{req.name} 不存在'}
            try:
                code, lines = self._stream_process(
                    [str(py), '-m', 'pip', 'install', '--disable-pip-version-check', '-r', str(req)],
                    env, pct(14 + index * 40), pct(54 + index * 40), f'安装{label}依赖')
            except (OSError, subprocess.SubprocessError) as exc:
                return {'ok': False, 'message': f'启动 pip 失败：{exc}'}
            if code != 0:
                tail = ' / '.join(line.strip() for line in (lines or [])[-3:] if line.strip())
                return {'ok': False, 'message': f'依赖安装失败（退出码 {code}）：{tail or "看日志"}'}
        verify_imports = 'import aiohttp, yaml, dotenv, pypinyin'
        if platform == 'bilibili':
            verify_imports += ', brotli, pure_protobuf'
        else:
            verify_imports += ', requests, betterproto, websocket, execjs, py_mini_racer'
        try:
            verify = subprocess.run(
                [str(py), '-c', verify_imports],
                capture_output=True, timeout=60, creationflags=NO_WINDOW)
            if verify.returncode != 0:
                return {'ok': False, 'message': '安装完成但导入检查失败，看日志末尾'}
        except (OSError, subprocess.SubprocessError):
            pass
        self._push('setProgress', pct(100), '依赖安装完成')
        self._log('依赖安装完成', 'ok')
        return {'ok': True, 'message': '依赖安装完成'}

    def setup_environment(self) -> dict:
        """一键配齐通用运行环境：虚拟环境 + Python 依赖 + 外部程序检查。"""
        with _state['lock']:
            if _state['busy']:
                return {'ok': False, 'message': '正在处理其他任务，请稍候'}
            _state['busy'] = True
        try:
            if host_alive():
                return {'ok': False, 'message': '先停止主播程序，再配环境'}
            for key in ('venv', 'deps', 'external', 'config'):
                self._push('setSetupStep', key, 'pending', '待检查')
            self._push('setSetupStep', 'venv', 'running', '创建/检查中')
            self._push('setProgress', 2, '检查 Python 环境…')
            deps = self._install_dependencies(start=5, end=70)
            if not deps.get('ok'):
                self._push('setSetupStep', 'venv', 'failed', '失败')
                self._push('setSetupStep', 'deps', 'failed', '失败')
                return deps
            self._push('setSetupStep', 'venv', 'done', '已就绪')
            self._push('setSetupStep', 'deps', 'done', '已就绪')
            self._push('setSetupStep', 'external', 'running', '检查 OBS')
            self._push('setProgress', 86, '检查外部程序…')
            warnings = []
            try:
                paths = launcher_paths.detect_all().get('items') or {}
                obs_ok = bool((paths.get('obs') or {}).get('ok'))
                if not obs_ok:
                    warnings.append('没找到 OBS Studio，稍后在环境页选择安装目录')
                self._push('setSetupStep', 'external', 'done' if obs_ok else 'warn',
                           '已找到 OBS' if obs_ok else '未找到 OBS')
            except Exception:
                warnings.append('外部程序检测失败，请稍后重新检查')
                self._push('setSetupStep', 'external', 'warn', '检测失败')
            env_ok = (PROJECT / '.env').is_file()
            if not env_ok:
                warnings.append('还没有 .env，密钥和直播间号需要按说明填写')
            self._push('setSetupStep', 'config', 'done' if env_ok else 'warn',
                       '已就绪' if env_ok else '缺少 .env')
            self._push('setProgress', 100, '环境已配齐')
            self._log('一键配置环境完成', 'ok')
            message = '环境已配齐：Python 依赖已就绪'
            if warnings:
                message += '；注意：' + '；'.join(warnings)
            return {'ok': True, 'message': message, 'warnings': warnings}
        except Exception as exc:
            return {'ok': False, 'message': f'配环境失败：{type(exc).__name__}: {exc}'}
        finally:
            _state['busy'] = False

    def make_obs_scene(self) -> dict:
        return self._host_action(self._make_obs_scene)

    def _make_obs_scene(self, hit=None) -> dict:
        # 内部方法不再次拿锁，open_obs 的判断→生成→校验→启动由同一 busy guard 保护。
        try:
            if self._obs_active():
                return {'ok': False, 'message': '先完全退出 OBS，再生成场景配置'}
            appdata = os.environ.get('APPDATA')
            if not appdata:
                return {'ok': False, 'message': 'APPDATA 未设置，无法定位 OBS 配置目录'}
            hit = hit if hit is not None else launcher_paths.detect('obs')
            if not hit.get('ok'):
                return {'ok': False, 'message': '没找到 OBS，先在环境页选择安装目录'}
            exe = Path(hit['path']) / 'obs64.exe'
            if not exe.is_file():
                return {'ok': False, 'message': '没找到 obs64.exe'}
            py = self._venv_python()
            script = PROJECT / 'scripts' / 'make_obs.py'
            if not py.is_file():
                return {'ok': False, 'message': '虚拟环境不存在，先安装依赖'}
            if not script.is_file():
                return {'ok': False, 'message': '找不到 scripts/make_obs.py'}
            env = dict(os.environ)
            env['PYTHONUTF8'] = '1'
            self._push('setProgress', 5, '生成 OBS 场景…')
            command = [str(py), str(script), '--obs-dir', str(Path(appdata) / 'obs-studio'),
                       '--obs-exe', str(exe), '--settings', str(launcher_paths.CONFIG_PATH)]
            code, lines = self._stream_process(command, env, 8, 96, '生成 OBS 场景')
            if code != 0:
                tail = ' / '.join(line.strip() for line in (lines or [])[-2:] if line.strip())
                return {'ok': False, 'message': f'生成失败：{tail or "看日志"}'}
            status = self._obs_scene_status(hit)
            if not status['sceneReady']:
                return {'ok': False, **status, 'message': '生成后校验失败：' + status['sceneReason']}
            self._push('setProgress', 100, 'OBS 场景已生成')
            return {'ok': True, **status, 'message': 'OBS 场景已生成，现在可以打开 OBS'}
        except Exception as exc:
            return {'ok': False, 'message': f'生成 OBS 场景失败：{type(exc).__name__}: {exc}'}

    def open_obs(self) -> dict:
        return self._host_action(self._open_obs)

    def _open_obs(self) -> dict:
        try:
            if self._obs_active():
                return {'ok': True, 'alreadyRunning': True, 'obsRunning': True,
                        'message': 'OBS 已在运行，未覆盖配置或重复打开；应用新配置前请先退出 OBS'}
            hit = launcher_paths.detect('obs')
            if not hit.get('ok'):
                return {'ok': False, 'message': '没找到 OBS，先在环境页选择安装目录'}
            exe = Path(hit['path']) / 'obs64.exe'
            if not exe.is_file():
                return {'ok': False, 'message': '没找到 obs64.exe'}
            status = self._obs_scene_status(hit)
            if not status['sceneReady']:
                generated = self._make_obs_scene(hit)
                if not generated.get('ok'):
                    return generated
                status = self._obs_scene_status(hit)
            if not status['sceneReady']:
                return {'ok': False, **status, 'message': status['sceneReason']}
            if self._obs_active():
                return {'ok': True, 'alreadyRunning': True, 'obsRunning': True,
                        'message': 'OBS 已在运行，未重复打开'}
            command = [str(exe), '--profile', 'DaFeiYu', '--collection', 'DaFeiYu']
            if status.get('startVirtualCam'):
                command.append('--startvirtualcam')
            _state['obs_proc'] = subprocess.Popen(command, cwd=str(exe.parent))
            return {'ok': True, 'sceneReady': True, 'message': '正在打开 OBS'}
        except Exception as exc:
            return {'ok': False, 'message': f'打开 OBS 失败：{type(exc).__name__}: {exc}'}

    def login_bilibili(self) -> dict:
        py = self._venv_python()
        script = PROJECT / 'scripts' / 'login_bilibili.py'
        if not py.is_file():
            return {'ok': False, 'message': '虚拟环境不存在，先安装依赖'}
        if not script.is_file():
            return {'ok': False, 'message': '找不到 scripts/login_bilibili.py'}
        try:
            subprocess.Popen([str(py), str(script)], cwd=str(PROJECT),
                             creationflags=subprocess.CREATE_NEW_CONSOLE if os.name == 'nt' else 0)
            return {'ok': True, 'message': '已打开登录窗口，用 B站 App 扫码即可'}
        except Exception as exc:
            return {'ok': False, 'message': f'打开登录窗口失败：{exc}'}

    def detect_paths(self) -> dict:
        """游戏 / OBS / 直播伴侣的自动定位结果。"""
        try:
            return {'ok': True, **launcher_paths.detect_all()}
        except Exception as exc:
            return {'ok': False, 'message': f'{type(exc).__name__}: {exc}'}

    def choose_folder(self, kind: str) -> dict:
        """弹系统文件夹选择框，让用户手动指定。"""
        window = _state['window']
        if window is None:
            return {'ok': False, 'message': '窗口还没准备好'}
        start = (launcher_paths.load_config().get('paths') or {}).get(kind) or str(BASE)
        try:
            picked = window.create_file_dialog(webview.FOLDER_DIALOG, directory=start)
        except Exception as exc:
            return {'ok': False, 'message': f'打不开选择框：{exc}'}
        if not picked:
            return {'ok': False, 'message': '已取消', 'cancelled': True}
        folder = picked[0] if isinstance(picked, (list, tuple)) else picked
        return launcher_paths.remember(kind, folder)

    def start_game(self) -> dict:
        """启动游戏本体。

        只做一件事：把游戏进程拉起来，让内置 Mod 去连自己的 HTTP 服务。
        不启动主播程序、不改配置、不等 Mod 就绪——那两件事分别是「启动主播程序」
        和游戏页的运行环境检查，混在一起会让失败原因看不清。
        """
        if game_running():
            return {'ok': True, 'alreadyRunning': True, 'message': '游戏已经在运行了'}
        hit = launcher_paths.detect('game')
        if not hit.get('ok'):
            return {'ok': False, 'message': '没找到游戏目录；先在游戏页点「选择目录」'}
        root = Path(hit['path'])
        exe = next((root / name for name in ('SlayTheSpire2.exe',) if (root / name).is_file()), None)
        if exe is None:
            return {'ok': False, 'message': f'游戏目录里没有 SlayTheSpire2.exe：{root}'}
        try:
            # 不接管 stdout：游戏自己开窗口，拉走的输出在关闭时还会卡住父进程。
            proc = subprocess.Popen([str(exe)], cwd=str(root), creationflags=NO_WINDOW)
            _state['game_proc'] = proc
        except OSError as exc:
            return {'ok': False, 'message': f'启动游戏失败：{exc}'}
        # 记住 PID：启动器自己重启后内存里的 _state 就没了，只有落盘才能继续关掉自己拉起的游戏。
        _remember_game_pid(proc.pid)
        return {'ok': True, 'message': '游戏已启动；Mod 会在游戏内自己连上本地服务',
                'path': str(root), 'pid': proc.pid}

    def stop_game(self) -> dict:
        """结束游戏进程。只关启动器自己拉起的那一个，不按名字杀别人的进程。"""
        proc = _state.get('game_proc')
        pid = None
        if proc is not None and proc.poll() is None:
            pid = proc.pid
        else:
            pid = _remembered_game_pid()
        if pid is None:
            if not game_running():
                return {'ok': True, 'message': '游戏没有在运行'}
            return {'ok': False,
                    'message': '游戏不是这个启动器拉起的，请从游戏窗口或任务管理器关闭'}
        if not _pid_is_alive(pid):
            _forget_game_pid()
            _state['game_proc'] = None
            return {'ok': True, 'message': '游戏已经退出了'}
        forced = False
        try:
            subprocess.run(['taskkill', '/PID', str(pid)], capture_output=True,
                           timeout=10, creationflags=NO_WINDOW)
            # taskkill 不带 /F 是请求关闭窗口；游戏可能弹「确认退出」，等一会儿再强杀。
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and _pid_is_alive(pid):
                time.sleep(0.4)
            forced = _pid_is_alive(pid)
            if forced:
                subprocess.run(['taskkill', '/PID', str(pid), '/F'], capture_output=True,
                               timeout=10, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError) as exc:
            return {'ok': False, 'message': f'结束游戏失败：{exc}'}
        _forget_game_pid()
        _state['game_proc'] = None
        return {'ok': True,
                'message': '游戏没有响应关闭请求，已强制结束' if forced else '游戏已关闭'}

    def choose_venv_folder(self) -> dict:
        """选择 Python 环境目录：空目录会在下次配环境时创建，已有 venv 可直接用。"""
        if host_alive():
            return {'ok': False, 'message': '先停止主播程序，再更换环境目录'}
        window = _state['window']
        if window is None:
            return {'ok': False, 'message': '窗口还没准备好'}
        start = str(self._venv_dir().parent)
        try:
            picked = window.create_file_dialog(webview.FOLDER_DIALOG, directory=start)
        except Exception as exc:
            return {'ok': False, 'message': f'打不开选择框：{exc}'}
        if not picked:
            return {'ok': False, 'message': '已取消', 'cancelled': True}
        folder = Path(picked[0] if isinstance(picked, (list, tuple)) else picked).resolve()
        python = folder / 'Scripts' / 'python.exe'
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if any(folder.iterdir()) and not python.is_file():
                return {'ok': False,
                        'message': '这个目录不是空的，也没有 Scripts\\python.exe；请选空文件夹或现成的 .venv'}
        except OSError as exc:
            return {'ok': False, 'message': f'环境目录不可用：{exc}'}
        if not self._save_venv_dir(folder):
            return {'ok': False, 'message': '环境目录可用，但保存 launcher_settings.json 失败'}
        if python.is_file():
            message = f'环境目录已切换：{folder}'
        else:
            message = f'环境目录已切换：{folder}；点「一键配置环境」安装依赖'
        return {'ok': True, 'path': str(folder), 'isCustom': True, 'message': message}

    def reset_venv_folder(self) -> dict:
        if host_alive():
            return {'ok': False, 'message': '先停止主播程序，再恢复默认环境目录'}
        if not self._save_venv_dir(None):
            return {'ok': False, 'message': '恢复失败：保存 launcher_settings.json 出错'}
        default = PROJECT / '.venv'
        return {'ok': True, 'path': str(default), 'isCustom': False,
                'message': f'已恢复默认环境目录：{default}'}

    def open_url(self, url: str) -> dict:
        """去下载页。只允许 http/https，别让页面借这个口子执行本地命令。"""
        if not isinstance(url, str) or not url.startswith(('http://', 'https://')):
            return {'ok': False, 'message': '不支持的链接'}
        import webbrowser
        try:
            opened = webbrowser.open(url)
            if not opened:
                return {'ok': False, 'message': '系统没有可用的默认浏览器'}
            return {'ok': True}
        except Exception as exc:
            return {'ok': False, 'message': str(exc)}

    def get_env_config(self) -> dict:
        """用户级配置（模型 key / 语音 / 房间号），已脱敏。直接读 .env，不需要主播程序在跑。"""
        try:
            from host import envconfig
            return envconfig.read()
        except Exception as exc:
            return {'ok': False, 'message': f'读不到配置：{type(exc).__name__}'}

    def save_env_config(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {'ok': False, 'message': '参数不对'}
        try:
            from host import envconfig
            return envconfig.write(payload)
        except Exception as exc:
            return {'ok': False, 'message': f'保存失败：{type(exc).__name__}: {exc}'}

    def _modconfig_module(self):
        """游戏 Mod 配置是纯文件读写；优先用已安装插件，其次内置插件，都不在则 None。"""
        import importlib.util
        if plugin_market is None:
            return None
        installed = Path(plugin_market.INSTALLED) / 'game-sts2'
        folder = installed if installed.exists() else Path(plugin_market.BUILTIN) / 'game-sts2'
        manifest = plugin_market.read_manifest(folder)
        if (not manifest or manifest.get('id') != 'game-sts2' or manifest.get('type') != 'game'
                or manifest.get('game', {}).get('kind') != 'sts2'
                or not plugin_market.compatibility(manifest).get('compatible')):
            return None
        if folder == installed and not any(item.get('enabled') and item.get('id') == 'game-sts2'
                                            for item in plugin_market.installed_plugins()):
            return None
        path = (folder / 'modconfig.py').resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            return None
        try:
            folder = str(path.parent)
            if folder not in sys.path:
                sys.path.insert(0, folder)  # modconfig 依赖同目录 modinstall
            spec = importlib.util.spec_from_file_location('launcher_modconfig', path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            configure = getattr(module, 'configure', None)
            if configure:
                configure(host_root=BASE, settings_path=launcher_paths.CONFIG_PATH)
            return module
        except Exception:
            return None

    def get_mod_config(self) -> dict:
        """游戏 Mod 自己的配置（%APPDATA%\\STS2AIAgent\\settings.json）。文件读写，离线可用。"""
        module = self._modconfig_module()
        if module is None:
            return {'ok': False, 'message': '当前没有提供 Mod 工具的游戏插件'}
        try:
            return module.read()
        except Exception as exc:
            return {'ok': False, 'message': f'读不到 Mod 配置：{type(exc).__name__}'}

    def save_mod_config(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {'ok': False, 'message': '参数不对'}
        module = self._modconfig_module()
        if module is None:
            return {'ok': False, 'message': '当前没有提供 Mod 工具的游戏插件'}
        try:
            return module.write(payload)
        except Exception as exc:
            return {'ok': False, 'message': f'保存失败：{type(exc).__name__}: {exc}'}

    def test_chat(self, name: str, text: str, kind: str = 'danmaku') -> dict:
        """模拟一条弹幕/进场/送礼/点赞，验证 AI 会不会回——不用真开播、不用真观众。"""
        if kind not in ('danmaku', 'enter', 'gift', 'like'):
            return {'ok': False, 'message': '未知类型'}
        body = {'name': (name or '测试观众').strip()[:24],
                'text': (text or '').strip()[:200], 'kind': kind}
        if kind == 'danmaku' and not body['text']:
            return {'ok': False, 'message': '写点内容'}
        try:
            req = urllib.request.Request(
                f'http://127.0.0.1:{HOST_PORT}/api/test-chat',
                data=json.dumps(body).encode('utf-8'),
                headers={'Content-Type': 'application/json',
                         'Origin': f'http://127.0.0.1:{HOST_PORT}'},
                method='POST')
            with local_open(req, timeout=15) as r:
                data = json.loads(r.read().decode('utf-8'))
            return {'ok': bool(data.get('ok')), 'message': '已投递，等她回应'}
        except Exception as exc:
            # 404 = 主播程序不是 --manual-chat 模式，这个接口压根没注册
            if getattr(exc, 'code', None) == 404:
                return {'ok': False, 'message': '主播程序不是测试模式，启动时加 --manual-chat 才能在这里投递'}
            return {'ok': False, 'message': f'投递失败：{type(exc).__name__}'}

    def get_avatar_packs(self) -> dict:
        """可用形象包列表。"""
        try:
            with local_open(f'http://127.0.0.1:{HOST_PORT}/api/avatar/packs', timeout=8) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as exc:
            return {'ok': False, 'message': f'读不到形象列表：{type(exc).__name__}'}

    def avatar_action(self, action: str) -> dict:
        """手动触发一次形象动作（跳舞等）。"""
        return self._post_json('/api/avatar/action', {'action': action})

    def switch_avatar_pack(self, pack: str) -> dict:
        """切换形象包，形象页会自动重载。"""
        return self._post_json('/api/avatar/pack', {'pack': pack})

    def _post_json(self, path: str, body: dict, timeout: int = 20) -> dict:
        try:
            req = urllib.request.Request(
                f'http://127.0.0.1:{HOST_PORT}{path}',
                data=json.dumps(body).encode('utf-8'),
                headers={'Content-Type': 'application/json',
                         'Origin': f'http://127.0.0.1:{HOST_PORT}'},
                method='POST')
            with local_open(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as exc:
            return {'ok': False, 'message': _request_error_message(exc)}

    def generate_media(self, kind: str, prompt: str, size: str = '', place: dict = None) -> dict:
        """让 AI 画图/出视频并贴到画面上。图片约 10 秒，视频可能要一两分钟。"""
        body = {'kind': 'video' if kind == 'video' else 'image', 'prompt': prompt}
        if size:
            body['size'] = size
        if place:
            body.update(place)
        return self._post_json('/api/media/generate', body, timeout=280)

    def media_list(self) -> dict:
        """生成历史。页面是 file://，缩略图要绝对地址才加载得出来。"""
        try:
            with local_open(f'http://127.0.0.1:{HOST_PORT}/api/media/list', timeout=10) as r:
                data = json.loads(r.read().decode('utf-8'))
        except Exception as exc:
            return {'ok': False, 'message': f'读不到素材：{type(exc).__name__}', 'items': []}
        for item in data.get('items') or []:
            url = item.get('url') or ''
            if url.startswith('/'):
                item['absUrl'] = f'http://127.0.0.1:{HOST_PORT}{url}'
        return data

    def media_show(self, url: str, place: dict = None) -> dict:
        body = {'url': url}
        if place:
            body.update(place)
        return self._post_json('/api/media/show', body)

    def media_hide(self) -> dict:
        return self._post_json('/api/media/hide', {})

    def music_state(self) -> dict:
        """点歌台：当前曲目、队列、音量。曲库清单前端用不上，不往页面传。"""
        try:
            with local_open(f'http://127.0.0.1:{HOST_PORT}/api/music/state', timeout=6) as r:
                data = json.loads(r.read().decode('utf-8'))
        except Exception as exc:
            return {'ok': False, 'message': f'读不到点歌台：{type(exc).__name__}'}
        if isinstance(data, dict):
            data.pop('tracks', None)   # 曲库清单（可能上百首）前端用不上
        return data

    def music_action(self, action: str, query: str = '', volume: float | None = None) -> dict:
        """点歌台操作：add / next / pause / resume / clear / volume / rescan。"""
        if action not in ('add', 'next', 'pause', 'resume', 'clear', 'volume', 'rescan'):
            return {'ok': False, 'message': '未知操作'}
        body = {'action': action}
        if query:
            body['query'] = query
        if volume is not None:
            body['volume'] = volume
        return self._post_json('/api/music/action', body, timeout=15)

    def _installed_game_kinds(self) -> dict:
        """已安装游戏插件注册的 kind；启动器不依赖主播程序即可展示。"""
        if plugin_market is None:
            return {}
        result = {}
        try:
            installed = sorted(plugin_market.installed_plugins(),
                               key=lambda item: item['manifest'].get('id', ''))
            for item in installed:
                manifest = item['manifest']
                if manifest.get('type') != 'game':
                    continue
                meta = manifest.get('game') if isinstance(manifest.get('game'), dict) else {}
                kind = str(meta.get('kind') or '').strip()
                if not kind:
                    continue
                compatible = plugin_market.compatibility(manifest)
                if kind in result and (result[kind]['enabled'] or not item.get('enabled')):
                    continue
                result[kind] = {
                    'kind': kind,
                    'name': meta.get('name') or manifest.get('name') or kind,
                    'defaultBaseUrl': meta.get('defaultBaseUrl') or '',
                    'capabilities': meta.get('capabilities') or [],
                    'description': meta.get('description') or manifest.get('description') or '',
                    'pluginId': manifest.get('id') or '',
                    'version': manifest.get('version') or '',
                    'enabled': bool(item.get('enabled')) and compatible['compatible'],
                    'compatible': compatible['compatible'],
                    'repository': manifest.get('repository') or '',
                    'homepage': manifest.get('homepage') or '',
                }
        except Exception:
            return {}
        return result

    def get_games(self) -> dict:
        """本地读取游戏列表；不要求主播程序已启动。"""
        from host.games import GameStore
        try:
            data = GameStore(PROJECT / 'games.json').read()
            game_kinds = self._installed_game_kinds()
            return {'ok': True, 'kinds': {k: v['name'] for k, v in game_kinds.items()},
                    'gameKinds': game_kinds, **data}
        except Exception as exc:
            return {'ok': False, 'message': f'读不到游戏配置：{type(exc).__name__}'}

    def save_games(self, payload: dict) -> dict:
        """写回 games.json，供下次启动主播程序读取。"""
        from host.games import GameStore
        if not isinstance(payload, dict):
            return {'ok': False, 'message': '格式不对'}
        try:
            result = GameStore(PROJECT / 'games.json').write(payload)
        except Exception as exc:
            return {'ok': False, 'message': f'保存游戏配置失败：{type(exc).__name__}'}
        return {**result, 'kinds': {k: v['name'] for k, v in self._installed_game_kinds().items()},
                'gameKinds': self._installed_game_kinds()}

    def set_active_game(self, game_id: str) -> dict:
        from host.games import GameStore
        store = GameStore(PROJECT / 'games.json')
        data = store.read()
        game_id = str(game_id or '').strip()
        if not any(g.get('id') == game_id for g in data.get('games', [])):
            return {'ok': False, 'message': '找不到这个游戏配置'}
        data['active'] = game_id
        return self.save_games(data)

    def _game_diagnostics(self, kind: str) -> dict:
        try:
            with local_open(f'http://127.0.0.1:{HOST_PORT}/api/status', timeout=3) as response:
                raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                return {}
            status = json.loads(raw.decode('utf-8'))
            data = status.get('game_diagnostics') if isinstance(status, dict) and status.get('ok') else None
            if not isinstance(data, dict) or not kind or data.get('kind') != kind:
                return {}
            clean = {'kind': kind}
            enums = {
                'adapter_status': ('ready', 'disabled', 'not-installed', 'create-failed'),
                'reader_status': ('not-started', 'running', 'failed', 'stopped'),
                'status': ('ready', 'online', 'connected', 'offline', 'disconnected', 'paused',
                           'stale', 'config_error', 'error', 'demo', 'waiting', 'unavailable'),
            }
            for key, values in enums.items():
                if data.get(key) in values:
                    clean[key] = data[key]
            for key in ('installed', 'enabled', 'online', 'demo', 'stale'):
                if type(data.get(key)) is bool:
                    clean[key] = data[key]
            tasks = data.get('reader_tasks')
            clean['reader_tasks'] = [task for task in ('snapshots', 'stream')
                                     if isinstance(tasks, list) and task in tasks]
            if data.get('error'):
                clean['error'] = '游戏数据任务异常，请检查插件依赖和连接状态'
            return clean
        except (OSError, ValueError, TypeError, UnicodeError):
            return {}

    def get_game_environment(self) -> dict:
        """游戏页顶部的环境摘要：当前插件、游戏目录、Mod、主播程序。"""
        data = self.get_games()
        if not data.get('ok'):
            return data
        current = next((g for g in data.get('games', []) if g.get('id') == data.get('active')), {})
        kind = str(current.get('kind') or '')
        plugin = (data.get('gameKinds') or {}).get(kind) or {}
        game_dir, mod = _sts2_mod_status() if kind == 'sts2' else ('', None)
        running = host_alive()
        diagnostics = self._game_diagnostics(kind) if running else {}
        return {
            'ok': True,
            'active': data.get('active'),
            'games': data.get('games') or [],
            'game': current,
            'plugin': plugin,
            'kinds': data.get('kinds') or {},
            'gameKinds': data.get('gameKinds') or {},
            'gamePath': str(game_dir) if game_dir else '',
            'mod': mod,
            'hostRunning': running,
            # 游戏本体是否在跑。和 hostRunning 分开：游戏先起、主播程序后起也能工作。
            'gameRunning': game_running() if kind == 'sts2' else False,
            'diagnostics': diagnostics,
            'runtimeKnown': bool(diagnostics),
        }

    def _persona_path(self) -> Path:
        try:
            from host.config import load_config
            card = (load_config().get('persona') or {}).get('card')
        except Exception:
            card = None
        return PROJECT / (card or 'memory/角色卡.md')

    def get_persona(self) -> dict:
        """人格卡（系统提示词）。直接读文件，主播程序没启动也能看改。"""
        path = self._persona_path()
        try:
            text = path.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeDecodeError):
            text = ''
        return {'ok': True, 'path': str(path), 'text': text, 'exists': path.is_file()}

    def save_persona(self, text: str) -> dict:
        if not isinstance(text, str):
            return {'ok': False, 'message': '内容不对'}
        if len(text) > 40000:
            return {'ok': False, 'message': '内容太长（上限 4 万字符）'}
        path = self._persona_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file():
                backup = path.with_suffix(path.suffix + '.bak')
                backup.write_text(path.read_text(encoding='utf-8'), encoding='utf-8')
            tmp = path.with_suffix(path.suffix + '.tmp')
            tmp.write_text(text, encoding='utf-8')
            os.replace(tmp, path)
        except OSError as exc:
            return {'ok': False, 'message': f'写入失败：{exc}'}
        # 主播程序按 mtime 热重载人格卡：在跑就下一句生效，没跑就等启动。
        return {'ok': True, 'message': '已保存，下一句就生效' if host_alive() else '已保存，启动主播程序后生效'}

    def test_endpoint(self, base_url: str, api_key: str, model: str) -> dict:
        """试打一个模型端点，返回能否连通和耗时。"""
        body = {'baseUrl': base_url or '', 'apiKey': api_key or '', 'model': model or ''}
        try:
            req = urllib.request.Request(
                f'http://127.0.0.1:{HOST_PORT}/api/test-endpoint',
                data=json.dumps(body).encode('utf-8'),
                headers={'Content-Type': 'application/json',
                         'Origin': f'http://127.0.0.1:{HOST_PORT}'},
                method='POST')
            with local_open(req, timeout=40) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as exc:
            return {'ok': False, 'message': f'测试失败：{type(exc).__name__}'}

    def test_llm(self, base_url: str = '', api_key: str = '', model: str = '') -> dict:
        """直接试打模型端点，不经过主播程序——配完就能验，不用先把它跑起来。

        参数留空时回退到已保存的 .env：界面上「Key 留空 = 沿用已保存」的习惯
        在这里同样成立，否则改完模型名想测一下还得重新粘一遍 Key。
        """
        values = self._read_env_values()
        base = (base_url or values.get('DEEPSEEK_BASE_URL') or 'https://api.deepseek.com/v1').strip()
        key = (api_key or values.get('DEEPSEEK_HOST_API_KEY') or '').strip()
        name = (model or values.get('DEEPSEEK_HOST_MODEL') or 'deepseek-chat').strip()
        if not key:
            return {'ok': False, 'message': '还没有 API Key：填一个再测，或先保存'}
        base = base.rstrip('/')
        if not base.endswith('/chat/completions'):
            base = f'{base}/chat/completions'
        payload = {
            'model': name,
            'messages': [{'role': 'user', 'content': '只回复两个字：可以'}],
            'max_tokens': 16,
            'temperature': 0,
            'stream': False,
        }
        req = urllib.request.Request(
            base,
            data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {key}'},
            method='POST')
        start = time.perf_counter()
        try:
            with self._network_opener().open(req, timeout=30) as resp:
                data = json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                return {'ok': False, 'message': 'Key 无效或没有权限（401/403）'}
            detail = ''
            try:
                detail = exc.read().decode('utf-8', 'ignore')[:160]
            except Exception:
                pass
            return {'ok': False, 'message': f'服务端返回 {exc.code}：{detail}'}
        except Exception as exc:
            return {'ok': False, 'message': f'连不上：{type(exc).__name__}'}
        latency = time.perf_counter() - start
        try:
            reply = str(data['choices'][0]['message']['content'] or '').strip()
        except (KeyError, IndexError, TypeError):
            return {'ok': False, 'message': '返回格式不对，确认地址是 OpenAI 兼容接口（结尾 /v1）'}
        return {'ok': True, 'message': f'连通 · {latency:.1f}s', 'reply': reply[:60],
                'latency': round(latency, 2), 'model': name}

    def tts_preview(self, text: str) -> dict:
        """用当前语音配置合成一句，返回音频地址。"""
        try:
            req = urllib.request.Request(
                f'http://127.0.0.1:{HOST_PORT}/api/tts-preview',
                data=json.dumps({'text': text or ''}).encode('utf-8'),
                headers={'Content-Type': 'application/json',
                         'Origin': f'http://127.0.0.1:{HOST_PORT}'},
                method='POST')
            with local_open(req, timeout=40) as r:
                data = json.loads(r.read().decode('utf-8'))
        except Exception as exc:
            return {'ok': False, 'message': f'试听失败：{type(exc).__name__}'}
        # 启动器页面是 file://，相对路径会被解析到本地文件；这里补成绝对地址。
        url = data.get('audioUrl')
        if data.get('ok') and isinstance(url, str) and url.startswith('/'):
            data['audioUrl'] = f'http://127.0.0.1:{HOST_PORT}{url}'
        return data

    def check_douyin(self, value: str) -> dict:
        """试解析直播间地址，看能不能认出房间。用户在设置页点「验证」时调。"""
        if not isinstance(value, str) or not value.strip():
            return {'ok': False, 'message': '先填内容再验证'}
        try:
            query = urllib.parse.quote(value.strip(), safe='')
            with local_open(f'http://127.0.0.1:{HOST_PORT}/api/douyin-check?value={query}',
                                        timeout=30) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as exc:
            return {'ok': False, 'message': _request_error_message(exc)}

    def get_status(self) -> dict:
        """读主播程序的状态快照，并补上「链路是否真的能用」的判断。

        桌面端页面是 file://，直接 fetch 127.0.0.1 会被 CORS 挡（Origin 是 null），
        所以统一由 Python 代理取数据。

        重要：hub.status.stream.live 只是**会话记录**——它由启动时从上次会话恢复而来，
        不代表画面真的在往外推。真正能开播需要三环齐全：OBS 在跑、平台已连、形象页已就位。
        缺任何一环就只报告缺口，不让界面显示「直播中」。
        """
        try:
            with local_open(f'http://127.0.0.1:{HOST_PORT}/api/status', timeout=3) as r:
                data = json.loads(r.read().decode('utf-8'))
        except Exception:
            return {'ok': False}

        link = {
            'obs': obs_running(),
            'platform': data.get('bilibili') == 'connected',
            'avatar': bool(data.get('avatar_ready')),
            'game': bool(data.get('game_online') or data.get('game_stream')),
        }
        # 游戏只是解说素材，不挡开播；前三环缺一样观众就看不到画面
        ready = link['obs'] and link['platform'] and link['avatar']
        data['link'] = link
        data['linkReady'] = ready
        data['blockers'] = [k for k in ('obs', 'platform', 'avatar') if not link[k]]
        return data

    def stream(self, action: str) -> dict:
        if action not in ('start', 'end'):
            return {'ok': False, 'message': '未知操作'}
        try:
            req = urllib.request.Request(
                f'http://127.0.0.1:{HOST_PORT}/api/stream',
                data=json.dumps({'action': action}).encode('utf-8'),
                headers={'Content-Type': 'application/json',
                         'Origin': f'http://127.0.0.1:{HOST_PORT}'},  # 接口要求同源 Origin
                method='POST')
            with local_open(req, timeout=20):
                pass
            return {'ok': True, 'message': '已下播，她会先道别再整理记忆' if action == 'end' else '已开播'}
        except Exception as exc:
            return {'ok': False, 'message': f'操作失败：{type(exc).__name__}: {exc}'}

    # --- 往页面推消息 ---

    def _push(self, fn: str, *args) -> None:
        """把界面更新塞进队列，由后台线程合并后再进页面。

        日志按批送（window.appendLogs），进度/状态只保留最新一条。
        这样即使 pip 日志刷屏，也不会在窗口最大化时阻塞窗口消息循环。
        """
        if not _state['window']:
            return
        global _push_worker_started
        with _push_lock:
            if fn == 'appendLog':
                text = str(args[0]) if args else ''
                tone = str(args[1]) if len(args) > 1 else ''
                _push_logs.append([text, tone])
                if len(_push_logs) > 600:
                    del _push_logs[:-600]
            else:
                _push_pending[fn] = args
            start_worker = not _push_worker_started
            if start_worker:
                _push_worker_started = True
        if start_worker:
            threading.Thread(target=_push_loop, name='launcher-ui-push', daemon=True).start()
        _push_event.set()

    def _log(self, text: str, tone: str = '') -> None:
        self._push('appendLog', text, tone)


def main():
    _configure_webview2()
    api = Api()
    width, height = _initial_window_size()
    window = webview.create_window(
        'DaFeiYu-Live · 大肥鱼直播助手',
        url=(ui_dir() / 'index.html').as_uri(),
        js_api=api,
        width=width,
        height=height,
        min_size=(900, 640),
        background_color='#f4f5f7',
    )
    _state['window'] = window
    webview.start(_icon_worker)


if __name__ == '__main__':
    main()
