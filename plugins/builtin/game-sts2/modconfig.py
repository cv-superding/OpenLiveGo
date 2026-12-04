"""游戏 Mod（STS2AIAgent）的配置读写。

配置文件在 %APPDATA%\\STS2AIAgent\\settings.json，结构由 Mod 自己定义。
这里只碰三个地方：endpoints[0]（接口地址/密钥）、models[0]（模型名）、
conversationModelId + playModelId（绑定关系）。其他字段原样保留。

两条硬规则：
1. **游戏运行时一律拒绝写入**。实测过：游戏会把内存里的旧配置整个写回，
   盖掉外部修改，用户会以为没生效、反复改。
2. 读接口**绝不返回明文密钥**，只告诉调用方「设没设」和末尾四位。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

if __package__:
    from . import modinstall
else:
    import hashlib
    import importlib.util
    import sys
    _path = Path(__file__).with_name('modinstall.py').resolve()
    modinstall = sys.modules.get('modinstall')
    if not getattr(modinstall, '__file__', None) or Path(modinstall.__file__).resolve() != _path:
        _name = '_sts2_modinstall_' + hashlib.sha256(str(_path).encode() + _path.read_bytes()).hexdigest()[:20]
        if _name not in sys.modules:
            _spec = importlib.util.spec_from_file_location(_name, _path)
            _module = importlib.util.module_from_spec(_spec)
            sys.modules[_name] = _module
            try:
                _spec.loader.exec_module(_module)
            except BaseException:
                sys.modules.pop(_name, None)
                raise
        modinstall = sys.modules[_name]


def game_running():
    return modinstall.game_running()


def configure(*, host_root, settings_path):
    """与 modinstall 共用启动器路径；不把 launcher 配置当作 Mod 配置。"""
    return modinstall.configure(host_root=host_root, settings_path=settings_path)


DEFAULT_MODEL = 'deepseek-flash'
DEFAULT_BASE = 'https://api.deepseek.com/v1'

# 执行层（Jev）的两个默认目标。托管服务要 key；本地 Laya 走 llama-server，没有鉴权。
# 常量放在这里，界面只从读接口取，不在 JS 里再抄一份。
DEFAULT_JEV_BASE = 'https://api.typesafe.ai'
DEFAULT_JEV_MODEL = 'jev-latest'
LOCAL_LAYA_BASE = 'http://127.0.0.1:9931'
LOCAL_LAYA_MODEL = 'local'
# Measured on 2026-12-02 against Laya-Q8_0: confidence on real STS2 combat frames ran 0.06-0.30.
# The hosted default of 0.35 would reject every one of those, so the local preset lowers it.
LOCAL_LAYA_CONFIDENCE = 0.2
JEV_PROTOCOLS = ('systemone', 'chat')


def settings_path() -> Path:
    appdata = os.environ.get('APPDATA')
    if not appdata:
        raise RuntimeError('APPDATA 不可用')
    return Path(appdata) / 'STS2AIAgent' / 'settings.json'


def _load(path: Path) -> dict:
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _tail(secret: str) -> str:
    secret = (secret or '').strip()
    return f'…{secret[-4:]}' if len(secret) > 4 else ('已设置' if secret else '')


def _dual_mode(data: dict) -> str:
    """执行层是否开着。单人和联机是两个独立开关，界面只显示“任一开着”。"""
    if bool(data.get('dualLayerSoloEnabled', False)):
        return 'solo'
    if bool(data.get('dualLayerCoopEnabled', False)):
        return 'coop'
    return 'off'


def read(*, paths=None) -> dict:
    # paths 是宿主/启动器路径，不是 Mod 的 settings.json；后者保持 APPDATA 契约。
    try:
        path = settings_path()
    except RuntimeError as exc:
        return {'ok': False, 'message': str(exc)}
    data = _load(path)
    # 用户手改过 settings.json 时，endpoints/models 可能是字典、字符串或空列表；
    # 读接口不能因此抛异常，否则整个设置页都打不开。
    endpoints = data.get('endpoints')
    if not isinstance(endpoints, list) or not endpoints:
        endpoints = [{}]
    models = data.get('models')
    if not isinstance(models, list) or not models:
        models = [{}]
    ep = endpoints[0] if isinstance(endpoints[0], dict) else {}
    md = models[0] if isinstance(models[0], dict) else {}

    key = str(ep.get('apiKey') or '').strip()
    jev_key = str(data.get('jevApiKey') or '').strip()
    protocol = str(data.get('jevProtocol') or '').strip().lower()
    return {
        'ok': True,
        'path': str(path),
        'exists': path.is_file(),
        'gameRunning': game_running(),
        'endpoint': {
            'name': ep.get('name') or '',
            'baseUrl': ep.get('baseUrl') or '',
            'apiKeySet': bool(key),
            'apiKeyTail': _tail(key),
            'enabled': bool(ep.get('enabled', True)),
        },
        'model': {
            'id': md.get('id') or 'default-model',
            'model': md.get('model') or '',
            'displayName': md.get('displayName') or '',
            'supportsTools': bool(md.get('supportsTools', True)),
            'supportsVision': bool(md.get('supportsVision', False)),
        },
        'conversationModelId': data.get('conversationModelId') or '',
        'playModelId': data.get('playModelId') or '',
        # 执行层单独一组：它决定“这一张牌怎么打”，和上面的规划模型是两套配置。
        'jev': {
            'baseUrl': data.get('jevBaseUrl') or DEFAULT_JEV_BASE,
            'model': data.get('jevModel') or DEFAULT_JEV_MODEL,
            'protocol': protocol if protocol in JEV_PROTOCOLS else JEV_PROTOCOLS[0],
            'apiKeySet': bool(jev_key),
            'apiKeyTail': _tail(jev_key),
            'dualLayerSolo': bool(data.get('dualLayerSoloEnabled', False)),
            'dualLayerCoop': bool(data.get('dualLayerCoopEnabled', False)),
            'dualLayerMode': _dual_mode(data),
            'confidenceThreshold': data.get('jevConfidenceThreshold', 0.35),
        },
        'jevDefaults': {
            'hostedBaseUrl': DEFAULT_JEV_BASE,
            'hostedModel': DEFAULT_JEV_MODEL,
            'localBaseUrl': LOCAL_LAYA_BASE,
            'localModel': LOCAL_LAYA_MODEL,
            'localConfidence': LOCAL_LAYA_CONFIDENCE,
        },
    }


def write(payload: dict, *, paths=None) -> dict:
    try:
        path = settings_path()
    except RuntimeError as exc:
        return {'ok': False, 'message': str(exc)}
    if not isinstance(payload, dict):
        return {'ok': False, 'message': '配置内容必须是对象'}
    if game_running():
        return {'ok': False, 'message': '游戏正在运行，改动会被它覆盖。先完全退出游戏再保存。'}

    data = _load(path)
    if not data:
        data = {'endpoints': [{'id': 'default', 'name': 'OpenAI Compatible',
                               'baseUrl': DEFAULT_BASE, 'apiKey': '', 'enabled': True}],
                'models': [{'id': 'default-model', 'endpointId': 'default',
                            'model': DEFAULT_MODEL, 'displayName': 'DeepSeek-V4.1-Flash',
                            'label': 'DeepSeek-V4.1-Flash', 'supportsVision': True,
                            'supportsTools': True, 'thinkingMode': 'auto',
                            'thinkingIntensity': 'medium'}],
                'conversationModelId': 'default-model', 'playModelId': 'default-model'}

    endpoints = data.get('endpoints')
    if not isinstance(endpoints, list) or not endpoints or not isinstance(endpoints[0], dict):
        endpoints = [{'id': 'default'}]
        data['endpoints'] = endpoints
    ep = endpoints[0]
    models = data.get('models')
    if not isinstance(models, list) or not models or not isinstance(models[0], dict):
        models = [{'id': 'default-model'}]
        data['models'] = models
    md = models[0]

    base = str(payload.get('baseUrl') or '').strip()
    if base:
        if not (base.startswith('http://') or base.startswith('https://')):
            return {'ok': False, 'message': 'Base URL 要以 http:// 或 https:// 开头'}
        ep['baseUrl'] = base.rstrip('/')

    name = str(payload.get('name') or '').strip()
    if name:
        ep['name'] = name[:60]

    # 空字符串 = 不修改。想真的清空请显式传 clearApiKey。
    api_key = str(payload.get('apiKey') or '').strip()
    if payload.get('clearApiKey') is True:
        ep['apiKey'] = ''
    elif api_key:
        ep['apiKey'] = api_key

    model = str(payload.get('model') or '').strip()
    if model:
        md['model'] = model[:120]
        md.setdefault('displayName', model[:120])
        md.setdefault('label', model[:120])

    if 'supportsVision' in payload:
        md['supportsVision'] = bool(payload['supportsVision'])
    if 'supportsTools' in payload:
        md['supportsTools'] = bool(payload['supportsTools'])

    model_id = md.get('id') or 'default-model'
    md['id'] = model_id
    md.setdefault('endpointId', ep.get('id') or 'default')
    if payload.get('bindPlayModel', True):
        data['conversationModelId'] = model_id
        data['playModelId'] = model_id

    error = _apply_jev(data, payload)
    if error:
        return {'ok': False, 'message': error}

    # 原子写：先落临时文件再替换，避免写到一半断电留下半截 JSON
    tmp = path.with_suffix('.json.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return {'ok': False, 'message': f'写入失败：{exc}'}

    return {'ok': True, 'message': '已保存。重新打开游戏后生效。', **read(paths=paths)}


def _apply_jev(data: dict, payload: dict) -> str | None:
    """执行层字段。返回错误文本，或 None 表示通过。

    只写 jev* / dualLayer* 这几项。规划与对话模型走上面的 endpoint/models，
    两个按钮互不影响是硬约束：切执行层不能顺手改掉“谁来规划”。
    """
    preset = str(payload.get('jevPreset') or '').strip().lower()
    if preset:
        if preset == 'local':
            data['jevBaseUrl'] = LOCAL_LAYA_BASE
            data['jevModel'] = LOCAL_LAYA_MODEL
            data['jevProtocol'] = 'systemone'
            # 本地 llama-server 没有鉴权；留一个托管服务的旧 key 只会让人以为配错了。
            data['jevApiKey'] = ''
            # 实测：Laya 在战斗帧上的 confidence 只有 0.06~0.30，托管服务的默认阈值 0.35 会让它
            # 每一手都退回 LLM，看起来像“执行层打开了但没生效”。0.20 是实测里它答对时的上沿，
            # 超过这个数才让它真出手。
            data['jevConfidenceThreshold'] = LOCAL_LAYA_CONFIDENCE
        elif preset == 'hosted':
            data['jevBaseUrl'] = DEFAULT_JEV_BASE
            data['jevModel'] = DEFAULT_JEV_MODEL
            data['jevProtocol'] = 'systemone'
        else:
            return '未知的执行层预设'

    base = str(payload.get('jevBaseUrl') or '').strip()
    if base:
        if not (base.startswith('http://') or base.startswith('https://')):
            return '执行层 Base URL 要以 http:// 或 https:// 开头'
        data['jevBaseUrl'] = base.rstrip('/')

    jev_model = str(payload.get('jevModel') or '').strip()
    if jev_model:
        data['jevModel'] = jev_model[:120]

    protocol = str(payload.get('jevProtocol') or '').strip().lower()
    if protocol:
        if protocol not in JEV_PROTOCOLS:
            return '执行层协议只能是 systemone 或 chat'
        data['jevProtocol'] = protocol

    jev_key = str(payload.get('jevApiKey') or '').strip()
    if payload.get('clearJevApiKey') is True:
        data['jevApiKey'] = ''
    elif jev_key:
        data['jevApiKey'] = jev_key

    if 'dualLayerSoloEnabled' in payload:
        data['dualLayerSoloEnabled'] = bool(payload['dualLayerSoloEnabled'])
    if 'dualLayerCoopEnabled' in payload:
        data['dualLayerCoopEnabled'] = bool(payload['dualLayerCoopEnabled'])

    if 'jevConfidenceThreshold' in payload:
        try:
            threshold = float(payload['jevConfidenceThreshold'])
        except (TypeError, ValueError):
            return '置信度阈值必须是 0 到 1 之间的数字'
        data['jevConfidenceThreshold'] = min(1.0, max(0.0, threshold))

    return None
