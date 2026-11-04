"""星露谷物语适配器（NagiBridge-Remix 模组）。

两条硬约束，踩过就知道：
  1. 地址必须是 http://localhost:7842，**不能用 127.0.0.1**。
     mod 的 HttpListener 只注册了 localhost 前缀，127.0.0.1 会被系统直接 400 拒掉。
  2. 没有 SSE，只能轮询 /state。

定位：只读不写。这里不解说"该不该种这块地"，也不操作角色——那是 Junimo-MCP
那类工具的事。我们只把游戏里正在发生的变化变成可以顺口说的一句。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time

import aiohttp

log = logging.getLogger('host.sdv')

DEFAULT_URL = 'http://localhost:7842'
POLL_SECONDS = 4.0


def _text_of(value) -> str:
    """把任意值压成一行短文本，用于比较和播报。"""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ('name', 'displayName', 'display_name', 'id', 'text', 'label'):
            if key in value:
                inner = _text_of(value[key])
                if inner:
                    return inner
    return ''


def _dig(state: dict, *paths) -> str:
    """按候选路径逐个找，返回第一个非空文本。"""
    for path in paths:
        cur = state
        ok = True
        for part in path.split('.'):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                ok = False
                break
        if ok:
            got = _text_of(cur)
            if got:
                return got
    return ''


SEASONS = {'spring': '春', 'summer': '夏', 'fall': '秋', 'winter': '冬'}
# SDV 的天气是数字枚举
WEATHERS = {0: '晴', 1: '雨', 2: '暴风雨', 3: '雪', 4: '小雨', 5: '绿雨', 6: '节日'}
# 常见地点中文化，没收录的原样保留
PLACES = {
    'FarmHouse': '农舍', 'Farm': '农场', 'Town': '镇上', 'Beach': '海滩',
    'Forest': '森林', 'Mountain': '山区', 'Mine': '矿洞', 'UndergroundMine': '矿洞',
    'SeedShop': '杂货店', 'Saloon': '酒吧', 'CommunityCenter': '社区中心',
    'BusStop': '巴士站', 'Backwoods': '后山', 'Desert': '沙漠', 'Greenhouse': '温室',
    'AnimalShop': '牧场', 'ScienceHouse': '山木屋', 'FishShop': '鱼店',
}
# 常用工具中文化
TOOLS = {'Axe': '斧头', 'Hoe': '锄头', 'Pickaxe': '镐子', 'Watering Can': '喷壶',
         'Fishing Rod': '钓竿', 'Scythe': '镰刀'}


def _clock(value: str) -> str:
    """650 → 6:50。SDV 的 timeOfDay 是「当天第几分钟」，不是时间戳。"""
    try:
        total = int(float(value))
    except (TypeError, ValueError):
        return ''
    if total < 0 or total >= 1440:
        return ''
    return f'{total // 60}:{total % 60:02d}'


def summarize(state: dict) -> dict:
    """从 /state 的返回里抽出用于解说的关键点。

    字段路径按 NagiBridge 1.0.13 实测校准（2026-11-03）：
      player.money / location.name / time.timeOfDay /
      time.dayOfMonth / time.season / time.weather / activeMenu
    注意 timeOfDay 是「当天第几分钟」的整数（650 = 6:50），季节和天气都是枚举。
    """
    if not isinstance(state, dict):
        return {}
    time_of_day = _dig(state, 'time.timeOfDay')
    season = _dig(state, 'time.season').lower()
    weather = _dig(state, 'time.weather')
    player = state.get('player') if isinstance(state.get('player'), dict) else {}

    try:
        weather_text = WEATHERS.get(int(float(weather)), f'天气{weather}')
    except (TypeError, ValueError):
        weather_text = ''

    place = _dig(state, 'location.name')
    tool = _dig(player, 'currentTool') if player else ''
    return {
        'ready': bool(state.get('worldReady')),
        'time': _clock(time_of_day),
        'day': _dig(state, 'time.dayOfMonth'),
        'season': SEASONS.get(season, season),
        'weather': weather_text,
        'location': PLACES.get(place, place),
        'money': _dig(state, 'player.money'),
        'menu': _dig(state, 'activeMenu'),
        'farm': _dig(state, 'farmTypeName'),
        'tool': TOOLS.get(tool, tool),
        'stamina': _dig(player, 'stamina') if player else '',
        'recent': _recent(state),
    }


def _recent(state: dict) -> str:
    """取最近一条事件文案，比如刚播完种、刚捡到东西。"""
    events = state.get('recent_events')
    if not isinstance(events, list) or not events:
        return ''
    last = events[-1]
    if not isinstance(last, dict):
        return ''
    content = str(last.get('content') or '')
    # 事件文案里全是 emoji、项目符号和换行，直接念会卡壳，先洗成纯文本
    content = re.sub(r'[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F·•※]', ' ', content)
    content = re.sub(r'\s+', ' ', content).strip(' ，。')
    return content[:50]


class StardewReader:
    """轮询星露谷状态，把有意义的变化交给调度器。"""

    def __init__(self, session, base_url, scheduler, config, hub=None):
        self.session = session
        self.base = (base_url or DEFAULT_URL).strip().rstrip('/')
        self.scheduler = scheduler
        self.c = config
        self.hub = hub
        self.last = {}
        self.last_key = ''
        self.last_spoke = 0.0
        self.ready = False

    async def _get(self, path: str) -> dict | None:
        # 关键：必须直连。主会话开了系统代理，localhost 的请求会被代理端拦掉，
        # 表现就是「一点反应都没有、也不报错」，很难查。
        try:
            async with aiohttp.ClientSession(trust_env=False) as session:
                async with session.get(self.base + path,
                                       timeout=aiohttp.ClientTimeout(total=6)) as r:
                    if r.status != 200:
                        return None
                    return await r.json()
        except Exception:
            return None

    async def status(self) -> dict:
        body = await self._get('/status')
        return body if isinstance(body, dict) else {}

    def _line(self, info: dict) -> str:
        """把状态拼成一句能顺口说的话。"""
        parts = []
        if info.get('time'):
            parts.append(info['time'])
        if info.get('season'):
            parts.append(f"{info['season']}季第{info.get('day') or '?'}天")
        if info.get('location'):
            parts.append(f"在{info['location']}")
        if info.get('weather'):
            parts.append(info['weather'])
        if info.get('menu'):
            parts.append(f"开着{info['menu']}")
        line = '，'.join(parts)
        # 刚发生的���情比静态状态更有意思，能带上就带上
        if info.get('recent'):
            line = line + '。' + info['recent'] if line else info['recent']
        return line

    def _speak(self, text: str, key: str):
        if not text:
            return
        self.scheduler.offer(text, 'game', 25, key, self.c.get('topic_ttl_seconds'))

    async def stream(self):
        """常驻循环：状态变了就播报，按节流避免刷屏。"""
        gap = float(self.c.get('sdv_gap_seconds') or 90)
        while True:
            await asyncio.sleep(POLL_SECONDS)
            body = await self._get('/state')
            if not isinstance(body, dict):
                self.ready = False
                if self.hub:
                    await self.hub.status_update(game_online=False, game_stream=False)
                continue
            self.ready = True
            started = bool(body.get('worldReady'))
            info = summarize(body)
            # 必须走 status_update：直接改 hub.status 不会广播，控制台和状态卡
            # 永远看不到星露谷的变化。game 也给一份通用投影，状态卡能显示地点。
            if self.hub:
                projection = {
                    'screen': 'FARMING', 'character': '农夫',
                    'location': info.get('location') or '', 'time': info.get('time') or '',
                    'season': info.get('season') or '', 'day': info.get('day') or '',
                    'hp': None, 'max_hp': None, 'turn': None,
                    'teammate_online': False, 'play_running': False,
                }
                await self.hub.status_update(game_online=True, game_stream=started, game=projection)

            # 实测 /state 在没进存档时只回 {"ok":true,"worldReady":false}
            if body.get('worldReady') is False:
                continue

            line = self._line(info)
            if not line or line == self.last_key:
                continue
            self.last_key = line

            now = time.monotonic()
            # 时间/地点级别的变化很频繁，间隔太短会一直叨叨
            if now - self.last_spoke < gap:
                self.last = info
                continue
            self.last_spoke = now
            self.last = info
            self._speak(line, f'sdv:{int(now // gap)}')

    async def snapshots(self):
        """给上层做一次即时读取（前端「测试」按钮之类的场景）。"""
        body = await self._get('/state')
        return summarize(body if isinstance(body, dict) else {})
