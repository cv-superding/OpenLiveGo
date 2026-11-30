"""Validated, non-executable payloads consumed only by the desktop launcher."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import re

DATA_TYPES = ('theme', 'startup')
MAX_DATA_BYTES = 32_768
DEFAULT_TOKENS = {
    'bg': '#f4f5f7', 'sidebar': '#fbfbfc', 'surface': '#ffffff',
    'sunk': '#f3f4f6', 'sunk-2': '#eceef2',
    'line': '#e3e5e9', 'line-soft': '#edeef1', 'line-strong': '#ccd0d7',
    'text': '#14161a', 'text-2': '#4a505c', 'text-3': '#626a79',
    'accent': '#2b5cd9', 'accent-hover': '#2249b8',
    'accent-soft': '#edf1fd', 'accent-line': '#c9d6f8',
    'ok': '#0d7a52', 'ok-soft': '#e7f5ee', 'ok-line': '#c6e6d6',
    'warn': '#8a5a00', 'warn-soft': '#fbf2dd', 'warn-line': '#eddcb6',
    'bad': '#b3261e', 'bad-soft': '#fceceb', 'bad-line': '#f2cdc9',
}
_COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')


def _object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'重复的 JSON 字段：{key}')
        result[key] = value
    return result


def _schema(value, allowed):
    if not isinstance(value, dict) or type(value.get('schema')) is not int or value['schema'] != 1:
        raise ValueError('数据插件需要 schema=1 的 JSON 对象')
    if set(value) - allowed:
        raise ValueError('数据插件包含不支持的字段')


def _luminance(color):
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
              for x in channels]
    return sum(x * weight for x, weight in zip(linear, (0.2126, 0.7152, 0.0722)))


def _contrast(a, b):
    light, dark = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def validate_theme(value):
    _schema(value, {'schema', 'tokens'})
    overrides = value.get('tokens')
    if not isinstance(overrides, dict):
        raise ValueError('主题 tokens 必须是颜色令牌对象')
    tokens = dict(DEFAULT_TOKENS)
    for key, color in overrides.items():
        if key not in DEFAULT_TOKENS or not isinstance(color, str) or not _COLOR.fullmatch(color):
            raise ValueError(f'不支持的主题令牌或颜色：{key}')
        tokens[key] = color.lower()
    for foreground in ('text', 'text-2', 'text-3'):
        for background in ('bg', 'sidebar', 'surface', 'sunk', 'sunk-2'):
            if _contrast(tokens[foreground], tokens[background]) < 4.5:
                raise ValueError(f'主题文字对比度不足：{foreground}/{background}')
    return {'schema': 1, 'tokens': tokens}


def validate_startup(value):
    _schema(value, {'schema', 'hostMode', 'openObs', 'openPreview'})
    mode = value.get('hostMode', 'none')
    if not isinstance(mode, str) or mode not in ('none', 'preview', 'live'):
        raise ValueError('启动模式只能为 none、preview 或 live')
    for field in ('openObs', 'openPreview'):
        if type(value.get(field, False)) is not bool:
            raise ValueError(f'{field} 必须是布尔值')
    result = {'schema': 1, 'hostMode': mode, 'openObs': value.get('openObs', False),
              'openPreview': value.get('openPreview', False)}
    if mode == 'none' and not result['openObs'] and not result['openPreview']:
        raise ValueError('启动预设至少需要一个动作')
    return result


def read_payload(folder: Path, manifest: dict) -> dict:
    """Read a bounded JSON file, without importing anything from its directory."""
    kind = manifest.get('type')
    if kind not in DATA_TYPES:
        raise ValueError('不是启动器数据插件')
    if manifest.get('entry') or manifest.get('requirements') or manifest.get('permissions'):
        raise ValueError('数据插件不能声明 Python 入口、依赖或主播权限')
    file = manifest.get('file')
    if not isinstance(file, str) or not file or '\\' in file or ':' in file:
        raise ValueError('数据插件需要安全的 JSON 相对路径')
    relative = PurePosixPath(file)
    if relative.is_absolute() or '..' in relative.parts or relative.suffix.lower() != '.json':
        raise ValueError('数据插件需要安全的 JSON 相对路径')
    try:
        root = Path(folder).resolve()
        target = (root / file).resolve()
        if not target.is_relative_to(root):
            raise ValueError('数据插件文件路径越界')
        with target.open('rb') as source:
            raw = source.read(MAX_DATA_BYTES + 1)
        if len(raw) > MAX_DATA_BYTES:
            raise ValueError('数据插件文件超过 32 KiB')
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_object_pairs)
    except (OSError, UnicodeError, RecursionError) as exc:
        raise ValueError('数据插件文件不可读或编码无效') from exc
    return validate_theme(value) if kind == 'theme' else validate_startup(value)
