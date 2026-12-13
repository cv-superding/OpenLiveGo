"""环境自检：把散在 .env / config.yaml / requirements.txt / 外部工具里的前置条件
集中成一份可读清单，给控制台的「环境」面板用。

原则：
- 只报「有没有 / 通不通」，**绝不回显密钥**，连前缀都不给。
- 每项都带 fix 字段，能直接复制的命令或一句话指引；没问题就留空。
- 检查本身要轻：包用 find_spec 查存在性，不真的 import（有些包 import 时有副作用）。
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = Path(__file__).resolve().parents[2] / 'launcher_settings.json'


def _saved_path(kind: str) -> Path | None:
    try:
        import json
        data = json.loads(SETTINGS.read_text(encoding='utf-8'))
        raw = (data.get('paths') or {}).get(kind)
        return Path(raw) if raw else None
    except (OSError, ValueError, TypeError):
        return None

# requirements.txt 里的发行名 -> 实际 import 名。两者不一致的都列在这里。
PACKAGES = [
    ('aiohttp', 'aiohttp'),
    ('Brotli', 'brotli'),
    ('pure-protobuf', 'pure_protobuf'),
    ('yarl', 'yarl'),
    ('python-dotenv', 'dotenv'),
    ('PyYAML', 'yaml'),
    ('qrcode', 'qrcode'),
    ('mutagen', 'mutagen'),
    ('pypinyin', 'pypinyin'),
    ('edge-tts', 'edge_tts'),
    ('requests', 'requests'),
    ('betterproto', 'betterproto'),
    ('websocket-client', 'websocket'),
    ('PyExecJS', 'execjs'),
    ('mini_racer', 'py_mini_racer'),
]

# 只是「装了更好」而不是「不装跑不了」的包，缺了只给 warn。
OPTIONAL_PACKAGES = {'mini_racer', 'PyExecJS', 'requests', 'betterproto', 'websocket-client'}

OBS_CANDIDATES = [
    Path(r'F:\steam\steamapps\common\OBS Studio\bin\64bit\obs64.exe'),
    Path(r'C:\Program Files\obs-studio\bin\64bit\obs64.exe'),
    Path(r'C:\Program Files (x86)\obs-studio\bin\64bit\obs64.exe'),
]


def _item(key, label, status, detail='', fix='', group=''):
    return {'key': key, 'label': label, 'status': status, 'detail': detail, 'fix': fix, 'group': group}


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def check_packages() -> dict:
    missing, present = [], []
    for pip_name, module in PACKAGES:
        (present if _module_available(module) else missing).append(pip_name)
    if not missing:
        return _item('packages', 'Python 依赖', 'ok', f'{len(present)} 个包齐全', group='runtime')
    hard = [m for m in missing if m not in OPTIONAL_PACKAGES]
    status = 'bad' if hard else 'warn'
    detail = f'缺少 {len(missing)} 个：{", ".join(missing)}'
    return _item('packages', 'Python 依赖', status, detail,
                 '在 dafeiyu-vtuber 目录执行：.venv\\Scripts\\pip install -r requirements.txt '
                 '-i https://pypi.tuna.tsinghua.edu.cn/simple',
                 group='runtime')


def check_python() -> dict:
    v = sys.version_info
    version = f'{v.major}.{v.minor}.{v.micro}'
    if v >= (3, 10):
        return _item('python', 'Python 版本', 'ok', version, group='runtime')
    return _item('python', 'Python 版本', 'bad', f'{version}（需要 3.10 以上）',
                 '升级 Python 到 3.10+ 后重建虚拟环境', group='runtime')


def check_ffmpeg() -> dict:
    path = shutil.which('ffmpeg')
    if path:
        return _item('ffmpeg', 'FFmpeg', 'ok', path, group='runtime')
    return _item('ffmpeg', 'FFmpeg', 'warn', '没找到',
                 '处理音频/视频时需要，装好后把 bin 目录加进 PATH；纯直播可以不管', group='runtime')


def check_obs() -> dict:
    saved = _saved_path('obs')
    if saved:
        candidates = [saved] if saved.is_file() else [saved / 'obs64.exe', saved / 'bin' / '64bit' / 'obs64.exe']
        for p in candidates:
            if p.is_file():
                return _item('obs', 'OBS Studio', 'ok', str(p), group='stream')
    for p in OBS_CANDIDATES:
        if p.is_file():
            return _item('obs', 'OBS Studio', 'ok', str(p), group='stream')
    found = shutil.which('obs64')
    if found:
        return _item('obs', 'OBS Studio', 'ok', found, group='stream')
    return _item('obs', 'OBS Studio', 'warn', '没找到',
                 '直播推流需要；装好后用 obs.bat 生成场景', group='stream')


def check_obs_scene() -> dict:
    appdata = os.environ.get('APPDATA')
    if not appdata:
        return _item('obs_scene', 'OBS 场景', 'warn', '读不到 APPDATA', group='stream')
    scene = Path(appdata) / 'obs-studio' / 'basic' / 'scenes' / 'DaFeiYu.json'
    if scene.is_file():
        return _item('obs_scene', 'OBS 场景', 'ok', 'DaFeiYu.json 已生成', group='stream')
    return _item('obs_scene', 'OBS 场景', 'warn', '还没生成',
                 '运行 obs.bat，会自动建好场景和 7 个来源', group='stream')


def check_dotnet() -> dict:
    local = ROOT.parent / '.dotnet' / 'dotnet.exe'
    if local.is_file():
        return _item('dotnet', 'NET SDK', 'ok', str(local), group='mod')
    found = shutil.which('dotnet')
    if found:
        return _item('dotnet', 'NET SDK', 'ok', found, group='mod')
    return _item('dotnet', 'NET SDK', 'warn', '没找到',
                 '只有自己改游戏 Mod 才需要；不改就不用装', group='mod')


def check_game_mod(adapter=None) -> list:
    """游戏目录 + Mod 安装状态由当前游戏插件提供。"""
    if adapter is None or 'mod' not in (getattr(adapter, 'capabilities', ()) or ()):
        return [_item('mod_plugin', '游戏 Mod', 'warn', '当前游戏插件不提供 Mod 工具',
                      '安装带 Mod 能力的游戏插件后再检查', group='mod')]

    items = []
    try:
        st = adapter.mod_status()
    except Exception as exc:
        return [_item('mod_check', 'Mod 检测', 'warn', f'检查失败：{type(exc).__name__}', group='mod')]

    if not st['game_dir']:
        items.append(_item('game_dir', '游戏目录', 'bad', '没找到安装位置',
                           '确认游戏装在候选路径之一；也可以在控制台手动填路径', group='mod'))
    else:
        items.append(_item('game_dir', '游戏目录', 'ok', st['game_dir'], group='mod'))

        if not st['installed']:
            items.append(_item('mod_install', 'Mod 安装', 'bad', '还没装',
                               '点「安装 Mod」按钮，或把编译产物复制到 mods/ 目录', group='mod'))
        elif st['up_to_date']:
            items.append(_item('mod_install', 'Mod 安装', 'ok', '已是最新', group='mod'))
        else:
            items.append(_item('mod_install', 'Mod 安装', 'warn', '有更新未安装',
                               '点「安装 Mod」按钮覆盖；旧文件会备份成 .bak', group='mod'))

        if st['missing_static']:
            items.append(_item('mod_static', 'Mod 清单', 'bad', f'缺少 {", ".join(st["missing_static"])}',
                               '这两个文件游戏用来识别 Mod，从一个完整安装里复制过来', group='mod'))

    try:
        cfg = adapter.mod_config_read()
    except (OSError, RuntimeError) as exc:
        items.append(_item('mod_config', 'Mod 模型配置', 'warn', f'读不到：{exc}', group='mod'))
        return items

    ep = cfg['endpoint']
    if not ep['apiKeySet']:
        items.append(_item('mod_config', 'Mod 模型配置', 'bad', '接口密钥没填',
                           '在控制台的「游戏 Mod」里填 Base URL 和 API Key（游戏需先退出）', group='mod'))
    elif not cfg['playModelId']:
        items.append(_item('mod_config', 'Mod 模型配置', 'warn', '没绑定游戏模型',
                           '自动游玩依赖 playModelId，在配置里选一个模型并保存', group='mod'))
    else:
        items.append(_item('mod_config', 'Mod 模型配置', 'ok',
                           f'{ep["name"] or "自定义"} · {cfg["model"]["model"]}', group='mod'))
    return items


def check_secrets(secrets: dict) -> list:
    items = []

    try:
        from .endpoints import parse as parse_endpoints
        configured = parse_endpoints(secrets)
    except Exception:
        configured = []
    if configured:
        first = configured[0]
        host = '本地网关' if '127.0.0.1' in first['baseUrl'] or 'localhost' in first['baseUrl'] else '已配置'
        detail = f'{host} · {first["name"]} · {first["model"]}'
        if len(configured) > 1:
            detail += f'（共 {len(configured)} 个）'
        items.append(_item('llm', '大模型接口', 'ok', detail, group='config'))
    else:
        items.append(_item('llm', '大模型接口', 'bad', 'API Key 没填',
                           '在控制台的「主播 AI」里添加模型端点；本地 Ollama/LM Studio 可填任意值', group='config'))

    # 运行时默认是 elevenlabs（providers.TTS），这里必须跟它一致，
    # 否则自检说「edge 就绪」、真开播却因为缺 ElevenLabs key 起不来。
    provider = (secrets.get('TTS_PROVIDER') or 'elevenlabs').strip()
    if provider == 'edge':
        voice = (secrets.get('EDGE_TTS_VOICE') or 'zh-CN-XiaoxiaoNeural').strip()
        items.append(_item('tts', '语音合成', 'ok', f'edge-tts · {voice}', group='config'))
    elif provider == 'elevenlabs':
        if (secrets.get('ELEVENLABS_API_KEY') or '').strip():
            items.append(_item('tts', '语音合成', 'ok', 'ElevenLabs', group='config'))
        else:
            items.append(_item('tts', '语音合成', 'bad', '选了 ElevenLabs 但没填 Key',
                               '在 .env 填 ELEVENLABS_API_KEY，或把 TTS_PROVIDER 改回 edge', group='config'))
    else:
        items.append(_item('tts', '语音合成', 'warn', f'未知后端: {provider}',
                           'TTS_PROVIDER 只能是 edge 或 elevenlabs', group='config'))

    douyin = (secrets.get('DOUYIN_ROOM_ID') or '').strip()
    bili = (secrets.get('BILI_ROOM_ID') or '').strip()
    if douyin or bili:
        which = []
        if douyin:
            which.append('抖音')
        if bili:
            which.append('B站')
        items.append(_item('room', '直播间号', 'ok', ' / '.join(which), group='config'))
    else:
        items.append(_item('room', '直播间号', 'bad', '两个平台都空',
                           '在 .env 填 DOUYIN_ROOM_ID 或 BILI_ROOM_ID；抖音填纯数字房间号', group='config'))

    return items


def collect(secrets: dict, game_online: bool, platform_status: str, adapter=None) -> dict:
    runtime = [check_python(), check_packages(), check_ffmpeg(), check_dotnet()]
    stream = [check_obs(), check_obs_scene()]
    mod = check_game_mod(adapter)
    config = check_secrets(secrets)

    game = (_item('game', '游戏连接', 'ok', '已连接 127.0.0.1:8080', group='stream')
            if game_online else
            _item('game', '游戏连接', 'warn', '没连上',
                  '启动游戏并选择「Play with Mods」；首次加载要手动点一次 Mod 警告', group='stream'))

    items = runtime + stream + [game] + mod + config
    counts = {'ok': 0, 'warn': 0, 'bad': 0}
    for it in items:
        counts[it['status']] = counts.get(it['status'], 0) + 1
    return {'items': items, 'counts': counts, 'ready': counts['bad'] == 0}
