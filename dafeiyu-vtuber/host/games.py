"""多游戏配置：决定她在直播里解说的是哪款游戏，数据从哪来。

为什么单独一个文件而不是塞 .env：
  游戏是"列表"而不是"几个开关"，还要支持增删和切换，JSON 更合适。
  而且它属于直播内容配置，和密钥/接口地址不是一类东西。

两类适配器：
  游戏插件  由已安装的游戏插件提供（kind 就是插件清单里的 game.kind）
  generic  通用 HTTP——按约定格式读 JSON，只做简单播报，不写死任何游戏逻辑

没有内置默认游戏：games.json 不存在、为空或读不出来时就是「还没配置游戏」，
去插件市场装一个游戏插件，再在游戏页添加配置即可。

想接新游戏时，加一个 adapter 即可：只要它能把游戏状态映射成
{situation, detail} 这种通用描述，解说逻辑不用动。
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

log = logging.getLogger('host.games')

# 游戏类型由已安装的游戏插件提供；这里保留空映射以兼容旧调用。
KINDS = {}
KIND_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')

DEFAULT = {
    'active': '',
    'games': [],
}


def _clean(item: dict, idx: int) -> dict | None:
    if not isinstance(item, dict):
        return None
    kind = str(item.get('kind') or 'generic').strip()[:64]
    if not KIND_RE.match(kind):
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
            active = items[0]['id'] if items else ''
        return {'active': active, 'games': items}

    def write(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {'ok': False, 'message': '格式不对'}
        items = [x for x in (_clean(i, n) for n, i in enumerate(payload.get('games') or [])) if x]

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
            active = unique[0]['id'] if unique else ''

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
        return data['games'][0] if data['games'] else {}
