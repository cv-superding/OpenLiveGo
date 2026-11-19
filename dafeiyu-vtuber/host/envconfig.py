"""用户级配置（.env）的读写。

.env 在 dafeiyu-vtuber 目录下，由 python-dotenv 读取。这里只暴露用户真的会改的
那几项——cookie 和 sessdata 这类需要抓包的东西不放界面，避免误改后更难排查。

两条规矩和 Mod 配置一致：
  1. 读接口绝不返回明文密钥，只给「设没设」和末四位
  2. 写接口空值表示不修改，避免一次保存把已有的 key 抹掉
"""

from __future__ import annotations

import os

from . import endpoints
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
ENV_PATH = BASE / '.env'

# (键, 中文名, 控件类型, 是否密钥, 分组)
FIELDS = [
    ('DEEPSEEK_BASE_URL', '接口地址', 'text', False, 'ai'),
    ('DEEPSEEK_HOST_API_KEY', 'API Key', 'secret', True, 'ai'),
    ('DEEPSEEK_HOST_MODEL', '模型名', 'text', False, 'ai'),

    ('TTS_PROVIDER', '语音引擎', 'select', False, 'tts'),
    ('EDGE_TTS_VOICE', 'Edge 音色', 'text', False, 'tts'),
    ('EDGE_TTS_RATE', '语速（如 +0%）', 'text', False, 'tts'),
    ('ELEVENLABS_API_KEY', 'ElevenLabs Key', 'secret', True, 'tts'),
    ('ELEVENLABS_VOICE_ID', 'ElevenLabs 音色 ID', 'text', False, 'tts'),

    ('DOUYIN_ROOM_ID', '抖音直播间', 'text', False, 'live'),
    ('DOUYIN_COOKIE', '抖音 Cookie', 'secret', True, 'live'),
    ('BILI_ROOM_ID', 'B站房间号', 'text', False, 'live'),

    ('AGNES_API_KEY', 'Agnes API Key', 'secret', True, 'media'),
    ('AGNES_BASE_URL', '接口地址', 'text', False, 'media'),
    ('AGNES_IMAGE_MODEL', '图片模型', 'text', False, 'media'),
    ('AGNES_VIDEO_MODEL', '视频模型', 'text', False, 'media'),
    ('AGNES_WATERMARK_CROP', '去水印裁剪（右/下百分比）', 'text', False, 'media'),
]

GROUPS = [
    ('ai', '主播 AI', '大模型接口，决定她怎么说话'),
    ('tts', '语音', '决定她用什么声音'),
    ('live', '直播间', '开播时连接的房间'),
    ('media', '生成模型', 'AI 画图/出视频，直播时贴在屏幕指定位置'),
]

# 只在这几个可选项里挑，值写错了程序会起不来
CHOICES = {
    'TTS_PROVIDER': ['edge', 'elevenlabs'],
}

SECRET_TAIL = 4


def _parse() -> dict:
    """解析成 {KEY: (value, raw_line_index)}，同时保留原始行。"""
    values = {}
    if not ENV_PATH.is_file():
        return values
    try:
        for line in ENV_PATH.read_text(encoding='utf-8').splitlines():
            s = line.strip()
            if not s or s.startswith('#') or '=' not in s:
                continue
            key, _, val = s.partition('=')
            key = key.strip()
            if key.startswith('export '):
                key = key[7:].strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in '"\'':
                val = val[1:-1]
            values[key] = val
    except OSError:
        pass
    return values


def _mask(secret: str) -> str:
    secret = (secret or '').strip()
    if not secret:
        return ''
    return f'…{secret[-SECRET_TAIL:]}' if len(secret) > SECRET_TAIL else '已设置'


def read() -> dict:
    current = _parse()
    groups = []
    for gid, label, hint in GROUPS:
        fields = []
        for key, name, kind, is_secret, group in FIELDS:
            if group != gid:
                continue
            raw = current.get(key, '')
            fields.append({
                'key': key,
                'name': name,
                'kind': kind,
                'secret': is_secret,
                # 密钥只回掩码；普通配置原样返回
                'value': _mask(raw) if is_secret else raw,
                'set': bool(raw.strip()),
                'choices': CHOICES.get(key, []),
            })
        groups.append({'id': gid, 'label': label, 'hint': hint, 'fields': fields})
    return {
        'ok': True,
        'path': str(ENV_PATH),
        'exists': ENV_PATH.is_file(),
        'groups': groups,
        # 多端点列表：mask 后的版本，界面用来渲染可增删的模型列表
        'endpoints': endpoints.mask(endpoints.parse(current)),
    }


def write(payload: dict) -> dict:
    """只更新传进来的键，其余行（含注释、顺序）原样保留。"""
    if not isinstance(payload, dict) or not payload:
        return {'ok': False, 'message': '没有要保存的内容'}

    payload = dict(payload)

    # 多端点列表单独处理：界面传的是「key 留空 = 不改」，
    # 而显示出来的是掩码（…f9a2），绝不能把掩码当真实 key 写回去。
    if 'endpoints' in payload:
        incoming = payload.pop('endpoints')
        if isinstance(incoming, list):
            old = endpoints.parse(_parse())
            by_sig = {(e['baseUrl'], e['model']): e['apiKey'] for e in old}
            # 用户只改了模型名时，签名对不上；按 baseUrl 兜底复用原 key，
            # 否则这条端点会因为「空 key」被 dump 掉，看起来像是被删了。
            by_base, by_model, by_name = {}, {}, {}
            for endpoint in old:
                by_base.setdefault(endpoint['baseUrl'], endpoint['apiKey'])
                by_model.setdefault(endpoint['model'], endpoint['apiKey'])
                by_name.setdefault(endpoint['name'], endpoint['apiKey'])
            merged = []
            for ep in incoming:
                if not isinstance(ep, dict):
                    continue
                item = dict(ep)
                key = str(item.get('apiKey') or '').strip()
                # 空值或以省略号开头的都是「没改」
                if not key or key.startswith(('…', '...')):
                    base = str(item.get('baseUrl') or '').rstrip('/')
                    model = str(item.get('model') or '').strip()
                    name = str(item.get('name') or '').strip()
                    item['apiKey'] = (by_sig.get((base, model)) or by_base.get(base, '')
                                      or by_model.get(model, '') or by_name.get(name, ''))
                merged.append(item)
            payload['DEEPSEEK_ENDPOINTS'] = endpoints.dump(merged)

    # 值校验：选择型字段必须是允许的选项，别让手滑写坏配置
    for key, allowed in CHOICES.items():
        if key in payload and payload[key] not in allowed:
            return {'ok': False, 'message': f'{key} 只能是 {"/".join(allowed)}'}

    known = {f[0] for f in FIELDS} | {'DEEPSEEK_ENDPOINTS'}
    secret_keys = {f[0] for f in FIELDS if f[3]}
    updates = {}
    for k, v in payload.items():
        if k not in known:
            continue
        val = str(v).strip()
        # 密钥留空 = 不修改；非密钥留空 = 清除（让用户能改错后清空）。
        if not val and k in secret_keys:
            continue
        updates[k] = val
    if not updates:
        return {'ok': False, 'message': '没有有效改动'}

    lines = []
    if ENV_PATH.is_file():
        try:
            lines = ENV_PATH.read_text(encoding='utf-8').splitlines()
        except OSError as exc:
            return {'ok': False, 'message': f'读不到 .env：{exc}'}

    seen = set()
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith('#') or '=' not in s:
            continue
        key = s.partition('=')[0].strip()
        if key.startswith('export '):
            key = key[7:].strip()
        if key in updates:
            lines[i] = f'{key}={updates[key]}'
            seen.add(key)

    for key, val in updates.items():
        if key not in seen:
            lines.append(f'{key}={val}')

    try:
        # 写之前先备份：cookie / key 这类值一旦写错，恢复成本很高。
        # 注意不能用 with_suffix——`.env` 的 suffix 是空串，会拼成 `.env.env.bak`。
        if ENV_PATH.is_file():
            try:
                backup = ENV_PATH.parent / (ENV_PATH.name + '.bak')
                backup.write_bytes(ENV_PATH.read_bytes())
            except OSError:
                pass
        # .env 的 suffix 是空串，with_suffix 会写成 .env.env.tmp；直接按文件名拼。
        tmp = ENV_PATH.parent / (ENV_PATH.name + '.tmp')
        tmp.write_text('\n'.join(lines).rstrip() + '\n', encoding='utf-8')
        os.replace(tmp, ENV_PATH)
    except OSError as exc:
        return {'ok': False, 'message': f'写入失败：{exc}'}

    # .env 是启动时读的，改完必须重启主播程序才生效
    return {'ok': True, 'message': '已保存。重启主播程序后生效。'}
