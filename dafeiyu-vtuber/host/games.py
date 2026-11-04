"""多游戏配置：决定她在直播里解说的是哪款游戏，数据从哪来。

为什么单独一个文件而不是塞 .env：
  游戏是"列表"而不是"几个开关"，还要支持增删和切换，JSON 更合适。
  而且它属于直播内容配置，和密钥/接口地址不是一类东西。

两类适配器：
  sts2     内置完整支持——能读牌局状态，按「该不该出这张牌」生成解说
  generic  通用 HTTP——按约定格式读 JSON，只做简单播报，不写死任何游戏逻辑

想接新游戏时，加一个 adapter 即可：只要它能把游戏状态映射成
{situation, detail} 这种通用描述，解说逻辑不用动。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger('host.games')

# kind -> 展示名。新增适配器时在这里登记。
KINDS = {
    'sts2': '杀戮尖塔 2（内置完整支持）',
    'sdv': '星露谷物语（NagiBridge-Remix）',
    'generic': '通用 HTTP（读 JSON 状态）',
}

DEFAULT = {
    'active': 'sts2',
    'games': [
        {
            'id': 'sts2',
            'name': '杀戮尖塔 2',
            'kind': 'sts2',
            'baseUrl': 'http://127.0.0.1:8080',
            'enabled': True,
            'note': '内置 Mod：读牌局状态，能按每一手解说',
        }
    ],
}


def _clean(item: dict, idx: int) -> dict | None:
    if not isinstance(item, dict):
        return None
    kind = str(item.get('kind') or 'generic').strip()
    if kind not in KINDS:
        kind = 'generic'
    base = str(item.get('baseUrl') or '').strip().rstrip('/')
    gid = str(item.get('id') or '').strip() or f'game{idx + 1}'
    return {
        'id': gid,
        'name': str(item.get('name') or '').strip() or f'游戏 {idx + 1}',
        'kind': kind,
        'baseUrl': base,
        'enabled': bool(item.get('enabled', True)),
        'note': str(item.get('note') or '').strip()[:120],
    }


class GameStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> dict:
        raw = None
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raw = None
        if not isinstance(raw, dict):
            return json.loads(json.dumps(DEFAULT))      # 深拷贝，调用方改了不污染默认值
        items = [x for x in (_clean(i, n) for n, i in enumerate(raw.get('games') or [])) if x]
        if not items:
            items = json.loads(json.dumps(DEFAULT))['games']
        active = str(raw.get('active') or '').strip()
        if active not in {g['id'] for g in items}:
            active = items[0]['id']
        return {'active': active, 'games': items}

    def write(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {'ok': False, 'message': '格式不对'}
        items = [x for x in (_clean(i, n) for n, i in enumerate(payload.get('games') or [])) if x]
        if not items:
            return {'ok': False, 'message': '至少要保留一个游戏'}

        # id 冲突会让"当前游戏"指错，保存前直接顶掉重复的
        seen = set()
        unique = []
        for g in items:
            if g['id'] in seen:
                continue
            seen.add(g['id'])
            unique.append(g)

        active = str(payload.get('active') or '').strip()
        if active not in seen:
            active = unique[0]['id']

        data = {'active': active, 'games': unique}
        try:
            tmp = self.path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            import os
            os.replace(tmp, self.path)
        except OSError as exc:
            return {'ok': False, 'message': f'写入失败：{exc}'}
        return {'ok': True, 'message': '已保存，重启主播程序后生效', **data}

    def active_game(self) -> dict:
        data = self.read()
        for g in data['games']:
            if g['id'] == data['active']:
                return g
        return data['games'][0]
