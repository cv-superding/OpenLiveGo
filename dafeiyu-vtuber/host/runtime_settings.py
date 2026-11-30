"""启动器 / 主播程序共享的运行设置：服务端口与代理。

存在项目根的 launcher_settings.json，和启动器的路径配置共用一个文件：
    {"paths": {...}, "server": {"port": 8765}, "network": {"mode": "system", ...}}

为什么要独立于 config.yaml：端口和代理是“本机怎么跑”的设置，启动器、控制台
都要能改，改完重启主播程序生效；`.env` 只放密钥，config.yaml 放直播内容参数。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]       # dafeiyu-vtuber
PATH = ROOT.parent / 'launcher_settings.json'

LOOPBACK = ('127.0.0.1', 'localhost', '::1')
DEFAULT_SERVER = {'host': '127.0.0.1', 'port': 8765}
DEFAULT_NETWORK = {
    'mode': 'system',                 # system | proxy | direct
    'host': '127.0.0.1',
    'port': 7897,
    'no_proxy': '127.0.0.1,localhost,::1',
}
MODES = ('system', 'proxy', 'direct')

# OBS 画面布局预设：坐标在 canvas 指定的画布上（横屏 1920×1080 / 竖屏 1080×1920）。
# 启动器「OBS 预设」页写这里，主播程序启动时覆盖 config.yaml 的 overlay，make_obs.py 也读这里生成场景。
DEFAULT_CANVAS = {'width': 1920, 'height': 1080}
PRESET_CANVAS = {'portrait': {'width': 1080, 'height': 1920}}
# 竖屏预设的完整默认布局；手工只写 preset: portrait 时也能得到合理坐标。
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
HOST_RE = re.compile(r'^[A-Za-z0-9.\-]{1,120}$')
PROXY_KEYS = ('http_proxy', 'https_proxy', 'all_proxy',
              'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY')


def _read_raw() -> dict:
    try:
        data = json.loads(PATH.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _clean_server(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    try:
        port = int(raw.get('port', DEFAULT_SERVER['port']))
    except (TypeError, ValueError):
        port = DEFAULT_SERVER['port']
    if not 1024 <= port <= 65535:
        port = DEFAULT_SERVER['port']
    return {'host': '127.0.0.1', 'port': port}


def _clean_network(value, default_mode='system') -> dict:
    raw = value if isinstance(value, dict) else {}
    mode = str(raw.get('mode') or default_mode).strip().lower()
    if mode not in MODES:
        mode = default_mode if default_mode in MODES else 'system'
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
    return {'mode': mode, 'host': host, 'port': port, 'no_proxy': no_proxy}


def normalize_network(value, default_mode: str = 'system') -> dict:
    return _clean_network(value, default_mode)


def _clean_canvas(value, preset: str = '') -> dict:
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


def _clean_rect(value, fallback, canvas: dict) -> dict:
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


def auto_components(canvas: dict, game: dict, danmaku: dict) -> dict:
    """没有显式保存组件坐标时按画布方向推算；横屏保持旧规则，竖屏用两栏布局。"""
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
        # 形象等比缩放并锚在右下角，保持与启动器一致且不拉伸。
        scale = min(width / 1920, height / 1080)
        avatar_width, avatar_height = round(600 * scale), round(720 * scale)
        avatar = {'left': width - avatar_width, 'top': height - avatar_height,
                  'width': avatar_width, 'height': avatar_height}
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


def normalize_obs(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    preset = str(raw.get('preset') or DEFAULT_OBS['preset'])[:40]
    preset_layout = PRESET_LAYOUTS.get(preset) or {}
    canvas = _clean_canvas(raw.get('canvas'), preset)
    game = _clean_rect(raw.get('game'), preset_layout.get('game', DEFAULT_OBS['game']), canvas)
    danmaku = _clean_rect(raw.get('danmaku'), preset_layout.get('danmaku', DEFAULT_OBS['danmaku']), canvas)
    fallback = preset_layout.get('components') or auto_components(canvas, game, danmaku)
    raw_components = raw.get('components') if isinstance(raw.get('components'), dict) else {}
    components = {
        name: _clean_rect(raw_components.get(name), fallback[name], canvas)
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


def read(default_mode: str = 'system') -> dict:
    raw = _read_raw()
    return {
        'server': _clean_server(raw.get('server')),
        'network': _clean_network(raw.get('network'), default_mode),
        'obs': normalize_obs(raw.get('obs')),
    }


def read_present(default_mode: str = 'system') -> dict:
    """只返回 launcher_settings.json 里显式存在的段。

    配置覆盖必须用这个：文件只有 paths 时不能拿默认 8765/标准布局去盖
    config.yaml 里用户手改过的端口或 overlay。
    """
    raw = _read_raw()
    out = {}
    if isinstance(raw.get('server'), dict):
        out['server'] = _clean_server(raw['server'])
    if isinstance(raw.get('network'), dict):
        out['network'] = _clean_network(raw['network'], default_mode)
    if isinstance(raw.get('obs'), dict):
        out['obs'] = normalize_obs(raw['obs'])
    return out


def write(server=None, network=None, default_mode: str = 'system', obs=None) -> dict:
    """只更新调用方显式传入的段，保留 paths/未知字段。

    关键：不能把默认值写进文件。控制台只改代理时，不能顺手创建一份标准
    obs 覆盖 config.yaml 的自定义布局，也不能凭空写一个 server 段。
    """
    raw = _read_raw()
    existing_server = raw.get('server') if isinstance(raw.get('server'), dict) else {}
    existing_network = raw.get('network') if isinstance(raw.get('network'), dict) else {}
    existing_obs = raw.get('obs') if isinstance(raw.get('obs'), dict) else None

    folded_server = _clean_server(server) if server is not None else (_clean_server(existing_server) if existing_server else None)
    if network is not None:
        folded_network = _clean_network({**existing_network, **network}, default_mode)
    else:
        folded_network = _clean_network(existing_network, default_mode) if existing_network else None
    if folded_server and folded_network and folded_network['mode'] == 'proxy' and folded_network['port'] == folded_server['port']:
        return {'ok': False, 'message': '代理端口不能和服务端口相同',
                'server': folded_server, 'network': folded_network}
    folded_obs = normalize_obs(obs) if obs is not None else (normalize_obs(existing_obs) if existing_obs else None)

    if folded_server is not None:
        raw['server'] = folded_server
    if folded_network is not None:
        raw['network'] = folded_network
    if folded_obs is not None:
        raw['obs'] = folded_obs
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_name(PATH.name + '.tmp')
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(tmp, PATH)
    except OSError as exc:
        return {'ok': False, 'message': f'写入失败：{exc}'}
    result = {'ok': True, 'message': '已保存，重启主播程序后生效；改过服务端口请重新生成 OBS 场景'}
    if folded_server is not None:
        result['server'] = folded_server
    if folded_network is not None:
        result['network'] = folded_network
    if folded_obs is not None:
        result['obs'] = folded_obs
    return result
def proxy_url(network: dict) -> str:
    return f"http://{network['host']}:{network['port']}"


def _with_loopback(no_proxy: str) -> str:
    parts = [p.strip() for p in (no_proxy or '').split(',') if p.strip()]
    for host in LOOPBACK:
        if host not in parts:
            parts.append(host)
    return ','.join(parts)


def apply_env(mode: str, network: dict, env: dict | None = None) -> dict:
    """把代理模式写进子进程/当前进程环境；返回被修改的字典。"""
    target = env if env is not None else os.environ
    mode = mode if mode in MODES else 'system'
    if mode == 'direct':
        for key in PROXY_KEYS:
            target.pop(key, None)
        target['NO_PROXY'] = '*'
        target['no_proxy'] = '*'
        return target
    elif mode == 'proxy':
        url = proxy_url(network)
        for key in ('http_proxy', 'https_proxy', 'all_proxy',
                    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'):
            target[key] = url
    # system：保留系统/环境变量；下面只补回环地址
    no_proxy = _with_loopback(network.get('no_proxy') or DEFAULT_NETWORK['no_proxy'])
    target['NO_PROXY'] = no_proxy
    target['no_proxy'] = no_proxy
    return target


def proxies_for(mode: str, network: dict, local: bool = False):
    """给 requests 用的 proxies 参数：None 表示跟随系统，显式 None 值表示直连。"""
    if local or mode == 'direct':
        return {'http': None, 'https': None}
    if mode == 'proxy':
        url = proxy_url(network)
        return {'http': url, 'https': url}
    return None
