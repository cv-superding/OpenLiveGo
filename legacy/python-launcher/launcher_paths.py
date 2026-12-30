"""外部程序的定位：OBS / 抖音直播伴侣。

三级探测，从最可靠到最宽容：
  1. 用户上次手动选过的路径（配置文件）
  2. 注册表卸载项里的 InstallLocation / DisplayIcon（最准，装哪都找得到）
  3. 打包常见的安装路径
  4. 正在运行的进程的 exe 路径（已经开着的一定找得到）

找不到不算错——返回 None，由界面提示用户手动选或者去下载。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

def _base_dir() -> Path:
    """项目根目录。

    打包后 __file__ 指向 PyInstaller 的临时解压目录 _MEIPASS，
    拿它当基准去找「同级的 OBS / 直播伴侣」必然找不到——
    exe 用户看到的就是「没找到」，而走注册表的 OBS / 直播伴侣却正常。
    所以 frozen 时必须用 exe 自身所在目录。
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


BASE = _base_dir()
CONFIG_PATH = BASE / 'launcher_settings.json'

# 只取输出的子进程不要弹黑窗（打包成 --windowed 后尤其明显）
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def _env_path(var: str, *parts: str) -> Path:
    """拼一个带环境变量的候选路径；变量不存在时退化成相对路径，反正 is_dir() 会失败。"""
    base = os.environ.get(var)
    return Path(base, *parts) if base else Path(*parts)


# 每个目标：识别用的 exe 名（可多个），以及已知的常见目录
TARGETS = {
    'obs': {
        'label': 'OBS Studio',
        'exe': ('obs64.exe',),
        'marker': (),
        'subdirs': ('bin/64bit', ''),
        'known': [
            Path(r'C:\Program Files\obs-studio\bin\64bit'),
            Path(r'C:\Program Files (x86)\obs-studio\bin\64bit'),
            Path(r'F:\steam\steamapps\common\OBS Studio\bin\64bit'),
            Path(r'D:\Steam\steamapps\common\OBS Studio\bin\64bit'),
        ],
        'process': 'obs64.exe',
        'registry': ('OBS Studio',),
        'download': 'https://obsproject.com/download',
    },
    'companion': {
        'label': '抖音直播伴侣',
        'exe': ('直播伴侣 Launcher.exe', '直播伴侣.exe'),
        'marker': (),
        'subdirs': ('',),
        'known': [
            Path(r'C:\Program Files\DouyinMoyu'),
            Path(r'C:\Program Files (x86)\DouyinMoyu'),
            Path(r'F:\AdobeAll\douyin-zhibo\webcast_mate'),
            Path(r'D:\Program Files\DouyinMoyu'),
            Path(r'D:\DouyinMoyu'),
            _env_path('LOCALAPPDATA', 'DouyinMoyu'),
            _env_path('LOCALAPPDATA', 'Programs', 'DouyinMoyu'),
        ],
        # 进程名不固定，但开着的时候这两个名字能兜住；关着就只能靠注册表和手动选择
        'process': '直播伴侣 Launcher.exe',
        'registry': ('直播伴侣', '直播伴侣'),
        'download': 'https://stream.douyin.com/',
    },
}

UNINSTALL_KEYS = [
    (r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM'),
    (r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM'),
    (r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKCU'),
]


# ---------- 配置 ----------

def load_config() -> dict:
    try:
        with open(CONFIG_PATH, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(data: dict) -> bool:
    try:
        tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + '.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)
        return True
    except OSError:
        return False


# ---------- 运行设置（服务端口 / 代理） ----------

DEFAULT_SERVER = {'host': '127.0.0.1', 'port': 8765}

# pip 源。默认走国内镜像：新手多半没有代理，官方源在国内经常几十 KB/s 甚至超时。
PIP_MIRRORS = {
    'tsinghua': 'https://pypi.tuna.tsinghua.edu.cn/simple',
    'aliyun': 'https://mirrors.aliyun.com/pypi/simple',
    'tencent': 'https://mirrors.cloud.tencent.com/pypi/simple',
    'official': 'https://pypi.org/simple',
}
PIP_SOURCES = ('tsinghua', 'aliyun', 'tencent', 'official', 'custom')

DEFAULT_NETWORK = {
    'mode': 'system',
    'host': '127.0.0.1',
    'port': 7897,
    'no_proxy': '127.0.0.1,localhost,::1',
    'pip_source': 'tsinghua',
    'pip_url': '',
}
NETWORK_MODES = ('system', 'proxy', 'direct')
PROXY_KEYS = ('http_proxy', 'https_proxy', 'all_proxy',
              'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY')
HOST_RE = re.compile(r'^[A-Za-z0-9.\-]{1,120}$')


def _clean_runtime_server(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    try:
        port = int(raw.get('port', DEFAULT_SERVER['port']))
    except (TypeError, ValueError):
        port = DEFAULT_SERVER['port']
    if not 1024 <= port <= 65535:
        port = DEFAULT_SERVER['port']
    return {'host': '127.0.0.1', 'port': port}


def _clean_runtime_network(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    mode = str(raw.get('mode') or 'system').strip().lower()
    if mode not in NETWORK_MODES:
        mode = 'system'
    host = str(raw.get('host') or DEFAULT_NETWORK['host']).strip()
    if not HOST_RE.match(host):
        host = DEFAULT_NETWORK['host']
    try:
        port = int(raw.get('port', DEFAULT_NETWORK['port']))
    except (TypeError, ValueError):
        port = DEFAULT_NETWORK['port']
    if not 1 <= port <= 65535:
        port = DEFAULT_NETWORK['port']
    no_proxy = str(raw.get('no_proxy') or DEFAULT_NETWORK['no_proxy']).strip()
    if len(no_proxy) > 500:
        no_proxy = DEFAULT_NETWORK['no_proxy']
    pip_source = str(raw.get('pip_source') or DEFAULT_NETWORK['pip_source']).strip().lower()
    if pip_source not in PIP_SOURCES:
        pip_source = DEFAULT_NETWORK['pip_source']
    pip_url = str(raw.get('pip_url') or '').strip()
    if len(pip_url) > 300 or (pip_url and not re.match(r'^https?://[^\s]+$', pip_url)):
        pip_url = ''
    if pip_source == 'custom' and not pip_url:
        pip_source = DEFAULT_NETWORK['pip_source']
    return {'mode': mode, 'host': host, 'port': port, 'no_proxy': no_proxy,
            'pip_source': pip_source, 'pip_url': pip_url}


def pip_index_url(network: dict) -> str:
    """把设置里的 pip 源转成实际的 index URL；返回空串表示用 pip 自带默认（官方源）。"""
    source = str((network or {}).get('pip_source') or DEFAULT_NETWORK['pip_source']).strip().lower()
    if source == 'custom':
        return str(network.get('pip_url') or '').strip()
    return PIP_MIRRORS.get(source, '')


def apply_pip_env(env: dict, network: dict) -> dict:
    """给 pip 子进程注入镜像源。不走 pip 配置文件，免得动到用户全局环境。"""
    url = pip_index_url(network)
    if url:
        env['PIP_INDEX_URL'] = url
        env['PIP_TRUSTED_HOST'] = url.split('://', 1)[-1].split('/', 1)[0]
    env['PIP_DISABLE_PIP_VERSION_CHECK'] = '1'
    env.setdefault('PIP_DEFAULT_TIMEOUT', '30')
    return env


DEFAULT_CANVAS = {'width': 1920, 'height': 1080}
PRESET_CANVAS = {'portrait': {'width': 1080, 'height': 1920}}
PRESET_LAYOUTS = {
    'portrait': {
        'game': {'left': 24, 'top': 270, 'width': 1032, 'height': 581},
        'danmaku': {'left': 590, 'top': 870, 'width': 466, 'height': 750},
        'components': {
            'status': {'left': 24, 'top': 24, 'width': 520, 'height': 220},
            'subtitle': {'left': 24, 'top': 1750, 'width': 1032, 'height': 140},
            'avatar': {'left': 0, 'top': 860, 'width': 540, 'height': 870},
            'music': {'left': 568, 'top': 24, 'width': 488, 'height': 220},
        },
    },
}
DEFAULT_COMPONENTS = {
    'status': {'left': 24, 'top': 24, 'width': 408, 'height': 258},
    'subtitle': {'left': 456, 'top': 856, 'width': 1040, 'height': 200},
    'avatar': {'left': 1320, 'top': 360, 'width': 600, 'height': 720},
    'music': {'left': 660, 'top': 24, 'width': 600, 'height': 220},
}
DEFAULT_OBS = {
    'preset': 'standard',
    'canvas': dict(DEFAULT_CANVAS),
    'game': {'left': 456, 'top': 24, 'width': 1440, 'height': 810},
    'danmaku': {'left': 24, 'top': 300, 'width': 408, 'height': 756},
    'components': {name: dict(rect) for name, rect in DEFAULT_COMPONENTS.items()},
    'delay': 0,
    'sources': {'stage': True, 'status': True, 'danmaku': True, 'subtitle': True,
                'avatar': True, 'music': True},
}
OBS_SOURCES = ('stage', 'status', 'danmaku', 'subtitle', 'avatar', 'music')
OBS_COMPONENTS = ('status', 'subtitle', 'avatar', 'music')
CANVAS_W, CANVAS_H = 1920, 1080


def _clean_obs_canvas(value, preset: str = '') -> dict:
    base = PRESET_CANVAS.get(preset, DEFAULT_CANVAS)
    raw = value if isinstance(value, dict) else base
    result = {}
    for key in ('width', 'height'):
        fallback = base[key]
        try:
            number = int(raw.get(key, fallback))
        except (TypeError, ValueError):
            number = fallback
        result[key] = max(320, min(3840, number))
    return result


def _clean_obs_rect(value, fallback, canvas: dict) -> dict:
    raw = value if isinstance(value, dict) else {}
    result = {}
    for key in ('left', 'top', 'width', 'height'):
        try:
            number = int(raw.get(key, fallback[key]))
        except (TypeError, ValueError):
            number = fallback[key]
        limit = canvas['width'] if key in ('left', 'width') else canvas['height']
        result[key] = max(0, min(limit, number))
    result['width'] = max(1, result['width'])
    result['height'] = max(1, result['height'])
    result['left'] = min(result['left'], canvas['width'] - result['width'])
    result['top'] = min(result['top'], canvas['height'] - result['height'])
    return result


def _auto_obs_components(canvas: dict, game: dict, danmaku: dict) -> dict:
    width, height = canvas['width'], canvas['height']
    if width > height:
        status_top = 24
        status = {
            'left': danmaku['left'], 'top': status_top, 'width': danmaku['width'],
            'height': max(120, danmaku['top'] - status_top - 18),
        }
        subtitle_top = min(game['top'] + game['height'] + 22, height - 190)
        subtitle = {
            'left': game['left'], 'top': subtitle_top,
            'width': max(480, game['width'] - 400),
            'height': max(110, height - 24 - subtitle_top),
        }
        scale = min(width / 1920, height / 1080)
        avatar_width, avatar_height = round(600 * scale), round(720 * scale)
        avatar = {
            'left': width - avatar_width, 'top': height - avatar_height,
            'width': avatar_width, 'height': avatar_height,
        }
        music = {'left': max(0, width // 2 - 300), 'top': 24, 'width': 600, 'height': 220}
        return {'status': status, 'subtitle': subtitle, 'avatar': avatar, 'music': music}

    status_height = max(160, min(240, round(height * 0.115)))
    status = {'left': round(width * 0.022), 'top': 24,
              'width': round(width * 0.48), 'height': status_height}
    subtitle_height = max(90, round(height * 0.075))
    subtitle = {'left': 24, 'top': height - 24 - subtitle_height,
                'width': max(1, width - 48), 'height': subtitle_height}
    avatar_height = round(height * 0.453)
    avatar = {'left': 0, 'top': subtitle['top'] - 20 - avatar_height,
              'width': round(width * 0.5), 'height': avatar_height}
    music = {'left': status['left'] + status['width'] + 24, 'top': 24,
             'width': max(1, width - status['left'] - status['width'] - 48),
             'height': status_height}
    return {'status': status, 'subtitle': subtitle, 'avatar': avatar, 'music': music}


def _clean_obs(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    preset = str(raw.get('preset') or DEFAULT_OBS['preset'])[:40]
    preset_layout = PRESET_LAYOUTS.get(preset) or {}
    canvas = _clean_obs_canvas(raw.get('canvas'), preset)
    game = _clean_obs_rect(raw.get('game'), preset_layout.get('game', DEFAULT_OBS['game']), canvas)
    danmaku = _clean_obs_rect(raw.get('danmaku'), preset_layout.get('danmaku', DEFAULT_OBS['danmaku']), canvas)
    fallback = preset_layout.get('components') or _auto_obs_components(canvas, game, danmaku)
    raw_components = raw.get('components') if isinstance(raw.get('components'), dict) else {}
    components = {
        name: _clean_obs_rect(raw_components.get(name), fallback[name], canvas)
        for name in OBS_COMPONENTS
    }
    sources = raw.get('sources') if isinstance(raw.get('sources'), dict) else {}
    try:
        delay = float(raw.get('delay', 0))
    except (TypeError, ValueError):
        delay = 0
    return {
        'preset': preset,
        'canvas': canvas,
        'game': game,
        'danmaku': danmaku,
        'components': components,
        'delay': max(0.0, min(30.0, delay)),
        'sources': {name: bool(sources.get(name, DEFAULT_OBS['sources'][name])) for name in OBS_SOURCES},
    }


def _config_yaml_port() -> int:
    try:
        text = (BASE / 'dafeiyu-vtuber' / 'config.yaml').read_text(encoding='utf-8')
    except OSError:
        return DEFAULT_SERVER['port']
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
        if line.strip() and not line.startswith((' ', '	')):
            break
    return DEFAULT_SERVER['port']


def _config_yaml_proxy_mode() -> str:
    try:
        text = (BASE / 'dafeiyu-vtuber' / 'config.yaml').read_text(encoding='utf-8')
    except OSError:
        return 'system'
    in_network = False
    for line in text.splitlines():
        if re.match(r'^network:\s*(#.*)?$', line):
            in_network = True
            continue
        if not in_network:
            continue
        match = re.match(r'^\s+use_system_proxy:\s*(true|false)\b', line, re.I)
        if match:
            return 'system' if match.group(1).lower() == 'true' else 'direct'
        if line.strip() and not line.startswith((' ', '	')):
            break
    return 'system'


def runtime_settings(cfg: dict | None = None) -> dict:
    """界面用：显式写过的段优先，否则回落到 config.yaml，再否则默认值。"""
    data = cfg if cfg is not None else load_config()
    server_raw = data.get('server') if isinstance(data.get('server'), dict) else None
    if server_raw:
        server = _clean_runtime_server(server_raw)
    else:
        server = {'host': '127.0.0.1', 'port': _config_yaml_port()}
    network_raw = data.get('network') if isinstance(data.get('network'), dict) else None
    if network_raw:
        network = _clean_runtime_network(network_raw)
    else:
        network = {**DEFAULT_NETWORK, 'mode': _config_yaml_proxy_mode()}
    return {
        'server': server,
        'network': network,
        'obs': obs_settings(data),
    }


def _config_overlay() -> dict:
    """轻量解析 config.yaml 的 overlay 段；启动器不依赖 PyYAML。"""
    try:
        text = (BASE / 'dafeiyu-vtuber' / 'config.yaml').read_text(encoding='utf-8')
    except OSError:
        return {}
    in_overlay = False
    section = ''
    game, danmaku, canvas = {}, {}, {}
    delay = 0
    for line in text.splitlines():
        if re.match(r'^overlay:\s*(#.*)?$', line):
            in_overlay = True
            continue
        if not in_overlay:
            continue
        if line.strip() and not line.startswith((' ', '	')):
            break
        match = re.match(r'^\s+(game|danmaku|canvas):\s*(#.*)?$', line)
        if match:
            section = match.group(1)
            continue
        match = re.match(r'^\s+game_delay_seconds:\s*([\d.]+)', line)
        if match:
            try:
                delay = float(match.group(1))
            except ValueError:
                delay = 0
            continue
        match = re.match(r'^\s{4}(left|top|width|height):\s*(\d+)', line)
        if match and section:
            key, value = match.group(1), int(match.group(2))
            if section == 'canvas':
                if key in ('width', 'height'):
                    canvas[key] = value
            elif section == 'game':
                game[key] = value
            else:
                danmaku[key] = value
    if not game and not danmaku and not canvas:
        return {}
    return {'game': game, 'danmaku': danmaku, 'canvas': canvas, 'delay': delay}


def obs_settings(cfg: dict | None = None) -> dict:
    raw = cfg if cfg is not None else load_config()
    if isinstance(raw.get('obs'), dict):
        return _clean_obs(raw['obs'])
    overlay = _config_overlay()
    if not overlay:
        return _clean_obs(DEFAULT_OBS)
    return _clean_obs({
        'preset': 'custom',
        'canvas': overlay.get('canvas') or DEFAULT_CANVAS,
        'game': overlay.get('game') or DEFAULT_OBS['game'],
        'danmaku': overlay.get('danmaku') or DEFAULT_OBS['danmaku'],
        'delay': overlay.get('delay', 0),
        'sources': DEFAULT_OBS['sources'],
    })


def save_obs_settings(obs) -> dict:
    data = load_config()
    folded = _clean_obs(obs)
    data['obs'] = folded
    if not save_config(data):
        return {'ok': False, 'message': '写入 launcher_settings.json 失败', 'obs': folded}
    return {'ok': True, 'message': 'OBS 预设已保存，重新生成场景后生效', 'obs': folded}



def save_runtime_settings(server=None, network=None) -> dict:
    data = load_config()
    current = runtime_settings(data)
    # 部分修改必须保留当前有效值，包括尚未写入 JSON 的 YAML 回退值。
    folded_server = _clean_runtime_server({
        **current['server'], **(server if isinstance(server, dict) else {}),
    })
    folded_network = _clean_runtime_network({
        **current['network'], **(network if isinstance(network, dict) else {}),
    })
    if folded_network['mode'] == 'proxy' and folded_network['port'] == folded_server['port']:
        return {'ok': False, 'message': '代理端口不能和服务端口相同',
                'server': folded_server, 'network': folded_network}
    data['server'] = folded_server
    data['network'] = folded_network
    if not save_config(data):
        return {'ok': False, 'message': '写入 launcher_settings.json 失败',
                'server': folded_server, 'network': folded_network}
    return {'ok': True, 'message': '已保存，重启主播程序后生效；改过服务端口请重新生成 OBS 场景',
            'server': folded_server, 'network': folded_network}


def proxy_url(network: dict) -> str:
    return f"http://{network['host']}:{network['port']}"


def apply_network_env(env: dict, network: dict) -> dict:
    mode = network.get('mode') if network.get('mode') in NETWORK_MODES else 'system'
    if mode == 'direct':
        for key in PROXY_KEYS:
            env.pop(key, None)
        env['NO_PROXY'] = '*'
        env['no_proxy'] = '*'
        return env
    elif mode == 'proxy':
        url = proxy_url(network)
        for key in PROXY_KEYS:
            env[key] = url
    parts = [p.strip() for p in str(network.get('no_proxy') or '').split(',') if p.strip()]
    for host in ('127.0.0.1', 'localhost', '::1'):
        if host not in parts:
            parts.append(host)
    no_proxy = ','.join(parts)
    env['NO_PROXY'] = no_proxy
    env['no_proxy'] = no_proxy
    return env


# ---------- 探测 ----------

def _has_target(directory: Path, spec: dict) -> Path | None:
    """目录里（含约定子目录）有没有目标 exe，返回可执行文件所在目录。"""
    for sub in spec['subdirs']:
        cand = directory / sub if sub else directory
        if not cand.is_dir():
            continue
        for exe in spec['exe']:
            if (cand / exe).is_file():
                return cand
        for marker in spec['marker']:
            if (cand / marker).exists():
                return cand
    return None


def _from_registry(spec: dict) -> Path | None:
    try:
        import winreg
    except ImportError:
        return None

    for sub, hive in UNINSTALL_KEYS:
        root = winreg.HKEY_LOCAL_MACHINE if hive == 'HKLM' else winreg.HKEY_CURRENT_USER
        try:
            key = winreg.OpenKey(root, sub)
        except OSError:
            continue
        try:
            count = winreg.QueryInfoKey(key)[0]
        except OSError:
            continue
        for i in range(count):
            try:
                name = winreg.EnumKey(key, i)
                sk = winreg.OpenKey(key, name)
            except OSError:
                continue
            try:
                try:
                    display = winreg.QueryValueEx(sk, 'DisplayName')[0] or ''
                except OSError:
                    display = ''
                if not any(k in display for k in spec['registry']):
                    continue
                for field in ('InstallLocation', 'DisplayIcon'):
                    try:
                        raw = winreg.QueryValueEx(sk, field)[0] or ''
                    except OSError:
                        continue
                    if not raw:
                        continue
                    raw = raw.strip('"').split(',')[0]
                    p = Path(raw)
                    start = p if p.is_dir() else p.parent
                    # 注册表可能只给到安装根目录，往下找一两层
                    for depth in (start, *start.parents[:0]):
                        hit = _has_target(depth, spec)
                        if hit:
                            return hit
                    # 兜底：在根目录下找一层子目录
                    try:
                        for child in start.iterdir():
                            if child.is_dir():
                                hit = _has_target(child.parent / child.name, spec)
                                if hit:
                                    return hit
                    except OSError:
                        pass
            finally:
                try:
                    winreg.CloseKey(sk)
                except OSError:
                    pass
        try:
            winreg.CloseKey(key)
        except OSError:
            pass
    return None


def _from_process(name: str | None) -> Path | None:
    """已经在跑的程序一定能拿到真实路径。

    Win11 24H2 起 WMIC 默认不再安装，所以不能再只依赖 wmic；找不到就直接
    用 PowerShell 的 CIM 查询。两条路都只取 stdout，不弹窗。
    """
    if not name:
        return None
    commands = []
    if shutil.which('wmic'):
        commands.append(['wmic', 'process', 'where', f"name='{name}'", 'get', 'ExecutablePath'])
    commands.append([
        'powershell', '-NoProfile', '-NonInteractive', '-Command',
        f"(Get-CimInstance Win32_Process -Filter \"name='{name}'\" | "
        f"Select-Object -First 1 -ExpandProperty ExecutablePath)",
    ])
    for command in commands:
        try:
            out = subprocess.run(command, capture_output=True, timeout=10, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            continue
        for encoding in ('utf-8', 'gbk'):
            text = (out.stdout or b'').decode(encoding, errors='replace')
            for line in text.splitlines():
                line = line.strip().strip('"')
                if line.lower().endswith('.exe') and Path(line).is_file():
                    return Path(line).parent
    return None


def detect(kind: str, config: dict | None = None) -> dict:
    spec = TARGETS[kind]
    cfg = config if config is not None else load_config()
    saved = (cfg.get('paths') or {}).get(kind)

    # 1) 用户选过的
    if saved:
        p = Path(saved)
        hit = _has_target(p, spec)
        if hit:
            return {'path': str(hit), 'source': 'saved', 'ok': True}
        # 存过但已经失效（卸载/移动），继续往下探测

    # 2) 注册表
    hit = _from_registry(spec)
    if hit:
        return {'path': str(hit), 'source': 'registry', 'ok': True}

    # 3) 常见路径
    for cand in spec['known']:
        hit = _has_target(cand if cand.is_dir() else cand.parent, spec)
        if hit:
            return {'path': str(hit), 'source': 'known', 'ok': True}

    # 4) 运行中的进程
    hit = _from_process(spec['process'])
    if hit:
        return {'path': str(hit), 'source': 'running', 'ok': True}

    return {'path': None, 'source': None, 'ok': False}


def detect_all() -> dict:
    cfg = load_config()
    return {
        'items': {kind: {**detect(kind, cfg), 'label': TARGETS[kind]['label'],
                         'download': TARGETS[kind]['download']} for kind in TARGETS},
        'paths': cfg.get('paths') or {},
    }


def remember(kind: str, directory: str) -> dict:
    """记下用户选的目录；返回校验结果，选错了要能立刻告诉他。"""
    if kind not in TARGETS:
        return {'ok': False, 'message': '未知项目'}
    spec = TARGETS[kind]
    p = Path(directory)
    hit = _has_target(p, spec)
    # 很多人会选到上一层（比如 webcast_mate 的父目录），往下再找一层
    if not hit and p.is_dir():
        try:
            for child in p.iterdir():
                if child.is_dir():
                    hit = _has_target(child, spec)
                    if hit:
                        break
        except OSError:
            pass
    if not hit:
        names = ' / '.join(spec['exe']) or spec['marker'][0]
        return {'ok': False, 'message': f'这个目录里没找到 {names}，选到程序所在的那个文件夹试试'}

    cfg = load_config()
    paths = cfg.setdefault('paths', {})
    paths[kind] = str(hit)
    if not save_config(cfg):
        return {'ok': False, 'message': '路径可用，但保存 launcher_settings.json 失败'}
    return {'ok': True, 'path': str(hit), 'message': '已记住'}
