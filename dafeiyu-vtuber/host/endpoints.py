"""多个大模型端点的池化与故障切换。

用户可能有多个 key / 多个模型，某个限流了就换下一个。这里负责：
  1. 从配置里解析端点列表（没有就回退到 `.env` 的单组配置）
  2. 按顺序尝试，失败的跳过并记住成功的那个，下次直接从它开始

存哪：`.env` 的 `DEEPSEEK_ENDPOINTS`，单行 JSON 数组：
    DEEPSEEK_ENDPOINTS=[{"name":"主号","baseUrl":"...","apiKey":"...","model":"..."}]

为什么塞 .env 而不是新开文件：envconfig 已经能读写 .env，少一个要维护的路径，
也不会出现「配置分散在两处、改了一处不生效」的问题。
"""

from __future__ import annotations

import json
import logging
import uuid

log = logging.getLogger('host.brain')

MAX_ENDPOINTS = 8          # 再多也没意义，只会拖慢一次请求的最坏耗时
KEY = 'DEEPSEEK_ENDPOINTS'


def _clean(raw: dict, position: int = 0) -> dict | None:
    if not isinstance(raw, dict):
        return None
    base = str(raw.get('baseUrl') or '').strip().rstrip('/')
    api_key = str(raw.get('apiKey') or '').strip()
    model = str(raw.get('model') or '').strip()
    if not base or not api_key or not model or api_key.startswith(('…', '...')):
        return None
    if not base.startswith(('http://', 'https://')):
        return None
    identity = str(raw.get('id') or '').strip()
    if not identity:
        # 旧数据尚未落盘 ID 时，两次读取必须得到同一值。使用原数据而非
        # 清理后的字段，并保留原列表位置，让完全相同的旧端点也各有身份。
        source = json.dumps([position, raw], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        identity = str(uuid.uuid5(uuid.NAMESPACE_URL, 'dafeiyu-vtuber:endpoint:' + source))
    return {
        'id': identity,
        'name': str(raw.get('name') or '').strip() or model,
        'baseUrl': base,
        'apiKey': api_key,
        'model': model,
    }


def parse(env: dict) -> list[dict]:
    """从 .env 字典里读出端点列表；没有或格式不对就回退到单组配置。"""
    raw = (env.get(KEY) or '').strip()
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            log.warning('DEEPSEEK_ENDPOINTS 不是合法 JSON，回退到单组配置')
            data = None
        if isinstance(data, list):
            items = [x for x in (_clean(item, pos) for pos, item in enumerate(data)) if x][:MAX_ENDPOINTS]
            if items:
                return items

    # 单组配置兜底，保证老配置继续能用
    model = env.get('DEEPSEEK_HOST_MODEL') or 'deepseek-chat'
    item = _clean({
        'name': model,
        'baseUrl': env.get('DEEPSEEK_BASE_URL') or 'https://api.deepseek.com',
        'apiKey': env.get('DEEPSEEK_HOST_API_KEY') or '',
        'model': model,
    })
    return [item] if item else []


def dump(items: list[dict]) -> str:
    """序列化回 .env 里存的形式（去掉非法项）。"""
    clean = [x for x in (_clean(item, pos) for pos, item in enumerate(items or [])) if x][:MAX_ENDPOINTS]
    return json.dumps(clean, ensure_ascii=False, separators=(',', ':'))


def mask(items: list[dict]) -> list[dict]:
    """给界面用的版本：密钥只留末四位。"""
    out = []
    for i in items:
        key = i.get('apiKey', '')
        out.append({
            'id': i.get('id', ''),
            'name': i.get('name', ''),
            'baseUrl': i.get('baseUrl', ''),
            'model': i.get('model', ''),
            'apiKeySet': bool(key),
            'apiKeyTail': f'…{key[-4:]}' if len(key) > 4 else ('已设置' if key else ''),
        })
    return out


class EndpointPool:
    """按顺序试，谁先成功就用谁，并记住位置避免每次都先撞限流的那个。"""

    def __init__(self, items: list[dict]):
        self.items = list(items or [])
        self.index = 0

    def __len__(self):
        return len(self.items)

    def order(self):
        """从上次成功的位置开始，环形遍历一轮。"""
        if not self.items:
            return
        total = len(self.items)
        for step in range(total):
            pos = (self.index + step) % total
            yield pos, self.items[pos]

    def succeeded(self, pos: int):
        self.index = pos

    def describe(self) -> str:
        if not self.items:
            return '(未配置)'
        return ' → '.join(f"{i['name']}" for i in self.items)
