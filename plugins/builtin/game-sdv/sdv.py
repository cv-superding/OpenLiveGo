"""Read-only NagiBridge polling and SDV-specific, sanitized commentary.

Only /state and /status are requested. No SSE, actions or event-consuming query.
The upstream bridge carries Game1.timeOfDay (HHMM, not elapsed minutes).
Numeric weather codes are intentionally not translated across bridge versions.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
import unicodedata
from urllib.parse import urlsplit

import aiohttp

log = logging.getLogger('host.sdv')
DEFAULT_URL = 'http://localhost:7842'
POLL_SECONDS = 4.0
MAX_STATE_BYTES = 1024 * 1024
ALLOWED_PATHS = frozenset(('/state', '/status'))
SEASONS = {'spring': '春', 'summer': '夏', 'fall': '秋', 'winter': '冬'}
PLACES = {
    'FarmHouse': '农舍', 'Farm': '农场', 'Town': '镇上', 'Beach': '海滩',
    'Forest': '森林', 'Mountain': '山区', 'Mine': '矿洞', 'UndergroundMine': '矿洞',
    'SeedShop': '杂货店', 'Saloon': '酒吧', 'CommunityCenter': '社区中心',
    'BusStop': '巴士站', 'Backwoods': '后山', 'Desert': '沙漠', 'Greenhouse': '温室',
    'AnimalShop': '牧场', 'ScienceHouse': '山木屋', 'FishShop': '鱼店',
}
TOOLS = {'Axe': '斧头', 'Hoe': '锄头', 'Pickaxe': '镐子', 'Watering Can': '喷壶',
         'Fishing Rod': '钓竿', 'Scythe': '镰刀'}


def _seconds(config, key, default, minimum=0.01, maximum=3600.0):
    value = config.get(key, default)
    if isinstance(value, bool):
        return default
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return value if math.isfinite(value) and minimum <= value <= maximum else default


def _value(state, path):
    for part in path.split('.'):
        if not isinstance(state, dict):
            return None
        state = state.get(part)
    return state


def _text_of(value, safety=None, limit=80, depth=0):
    """Check the entire normalized value before shortening; fail closed without policy."""
    if isinstance(value, dict) and depth < 3:
        for key in ('name', 'displayName', 'display_name', 'id', 'text', 'label'):
            result = _text_of(value.get(key), safety, limit, depth + 1)
            if result:
                return result
        return ''
    if not isinstance(value, str) or len(value) > 4096 or safety is None:
        return ''
    text = unicodedata.normalize('NFKC', value)
    text = ''.join(' ' if c.isspace() else c for c in text)
    text = ''.join(c for c in text if unicodedata.category(c) not in ('Cc', 'Cf', 'Cs'))
    if safety.classify(text) != 'safe':
        return ''
    text = re.sub(r'<[^>]*>|\[/?[a-zA-Z][^\]]*\]', '', text)
    text = ''.join(' ' if unicodedata.category(c) == 'So' or c in '·•※' else c for c in text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:limit] if safety.classify(text) == 'safe' else ''


def _number(value, maximum=None, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return ''
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return ''
    if not math.isfinite(number) or number < 0 or (maximum is not None and number > maximum):
        return ''
    if integer and not number.is_integer():
        return ''
    return str(int(number)) if number.is_integer() else f'{number:g}'


def _clock(value):
    """Game1.timeOfDay: 650 -> 6:50; preserve after-midnight 2400..2600."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ''
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ''
        value = int(value)
    text = str(value)
    if not re.fullmatch(r'[0-9]{1,4}', text):
        return ''
    hour, minute = divmod(int(text), 100)
    if minute >= 60 or hour > 26 or (hour == 26 and minute != 0):
        return ''
    return f'{hour}:{minute:02d}'


def summarize(state, safety=None):
    """Project only known paths; missing fields are unknown, not guessed defaults."""
    if not isinstance(state, dict):
        return {}
    info = dict.fromkeys(('time', 'day', 'season', 'weather', 'location', 'money',
                          'menu', 'farm', 'tool', 'stamina', 'recent'), '')
    info['ready'] = state.get('worldReady') is True
    if not info['ready']:
        return info
    clean = lambda path, limit=80: _text_of(_value(state, path), safety, limit)
    season, place, tool = clean('time.season'), clean('location.name'), clean('player.currentTool')
    day = _number(_value(state, 'time.dayOfMonth'), maximum=28, integer=True)
    info.update(time=_clock(_value(state, 'time.timeOfDay')), day='' if day == '0' else day,
                season=SEASONS.get(season.lower(), season), location=PLACES.get(place, place),
                money=_number(_value(state, 'player.money'), integer=True),
                menu=clean('activeMenu'), farm=clean('farmTypeName'),
                tool=TOOLS.get(tool, tool), stamina=_number(_value(state, 'player.stamina')))
    # These flags are explicit in upstream HandleState. Never infer clear weather
    # from absent/false flags, nor reuse an unpinned numeric weather enum.
    for flag, label in (('isGreenRain', '绿雨'), ('isLightning', '雷雨'),
                        ('isSnowing', '雪'), ('isRaining', '雨')):
        if _value(state, 'time.' + flag) is True:
            info['weather'] = label
            break
    events = state.get('recent_events')
    if isinstance(events, list) and events and isinstance(events[-1], dict):
        info['recent'] = _text_of(events[-1].get('content'), safety, 50)
    return info


def _line(info):
    parts = []
    if info.get('time'):
        parts.append(info['time'])
    season, day = info.get('season'), info.get('day')
    if season or day:
        parts.append((f'{season}季' if season else '') + (f'第{day}天' if day else ''))
    if info.get('location'):
        parts.append('在' + info['location'])
    if info.get('weather'):
        parts.append(info['weather'])
    if info.get('menu'):
        parts.append('开着' + info['menu'])
    line = '，'.join(parts)
    if info.get('recent'):
        line = line + '。' + info['recent'] if line else info['recent']
    return line


def project_state(info, *, online=True, age=None, stale=False, demo=False):
    ready = info.get('ready') is True and not stale and (online or demo)
    return {
        'screen': 'DEMO' if demo else 'OFFLINE' if not online else 'STALE' if stale else 'FARMING' if ready else 'TITLE',
        'character': '农夫' if ready else '',
        **{key: info.get(key, '') if ready else '' for key in ('location', 'time', 'season', 'day', 'weather')},
        'hp': None, 'max_hp': None, 'turn': None,
        'teammate_online': False, 'play_running': False,
        'world_ready': ready, 'data_age_seconds': age, 'stale': stale, 'demo': demo,
    }


class SdvTopics:
    """SDV-only brief/filler and throttled observations; no gameplay actions."""
    hook = None
    guidance = None

    def __init__(self, scheduler, safety, config, clock=time.monotonic):
        self.scheduler, self.safety, self.clock = scheduler, safety, clock
        self.c = config if isinstance(config, dict) else {}
        self.gap = _seconds(self.c, 'sdv_gap_seconds', 90.0)
        self.stale_after = _seconds(self.c, 'sdv_stale_seconds', 30.0)
        self.ttl = min(_seconds(self.c, 'topic_ttl_seconds', 15.0), self.stale_after)
        self.info = {}
        self.received_at = None
        self.online = self.demo = False
        self.last_spoke = None
        self.last_key = ''
        self.sequence = 0

    def age(self):
        return None if self.received_at is None else round(max(0, self.clock() - self.received_at), 1)

    def fresh(self):
        age = self.age()
        return (self.online or self.demo) and age is not None and age <= self.stale_after

    def _expire_pending(self):
        # Only expire this plugin's queued observations. Scheduler.purge owns the
        # shared heap; chat/other-game topics and already playing speech are untouched.
        for topic in getattr(self.scheduler, 'queue', ()):
            if str(getattr(topic, 'key', '')).startswith('sdv:'):
                topic.expires = min(topic.expires, self.clock())

    def offline(self):
        self.online = self.demo = False
        self._expire_pending()

    def update(self, state):
        self.info = summarize(state, self.safety)
        self.received_at = self.clock()
        self.demo = isinstance(state, dict) and state.get('_sdv_demo') is True
        self.online = not self.demo
        if not self.info.get('ready'):
            self._expire_pending()
            return
        line = _line(self.info)
        if self.demo and line:
            line = '离线演示：' + line
        now = self.clock()
        if not line or line == self.last_key or (self.last_spoke is not None and now - self.last_spoke < self.gap):
            return
        if self.safety is None or self.safety.classify(line) != 'safe' or self.scheduler is None:
            return
        # Scheduler records even rejected keys; every attempt needs a new key.
        self.sequence += 1
        key = f'sdv:{self.sequence}'
        if self.scheduler.offer(line, 'game', 25, key, self.ttl):
            self.last_key, self.last_spoke = line, now

    def brief(self):
        age = self.age()
        if self.received_at is None:
            status = '还没连上星露谷'
        elif not (self.online or self.demo):
            status = '星露谷已断线'
        elif not self.fresh():
            status = '星露谷数据已过期'
        elif not self.info.get('ready'):
            status = '星露谷尚未进入存档'
        else:
            status = '离线演示（非真实游戏）' if self.demo else '星露谷只读状态'
        card = {'状态': status, '数据年龄秒': age}
        if self.fresh() and self.info.get('ready'):
            for field, label in (('time', '时间'), ('season', '季节'), ('day', '日期'),
                                 ('location', '地点'), ('weather', '天气'), ('money', '金币'),
                                 ('menu', '菜单'), ('tool', '工具'), ('stamina', '体力'), ('recent', '最近事件')):
                if self.info.get(field):
                    card[label] = self.info[field]
        return card

    def filler(self):
        if not self.fresh() or not self.info.get('ready'):
            return None
        line = _line(self.info)
        return ('离线演示：' if self.demo else '星露谷当前：') + line if line else None

    def event(self, kind, envelope):
        return None

    async def narrate(self, payload):
        return False


class StardewReader:
    """One cancellable snapshot loop owns one direct HTTP session; no stream task."""
    def __init__(self, session, base_url, scheduler, config, hub=None, *, topics=None, clock=time.monotonic):
        self.base = (base_url or DEFAULT_URL).strip().rstrip('/')
        parsed = urlsplit(self.base)
        if (parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1', '::1')
                or parsed.username is not None or parsed.password is not None
                or parsed.path or parsed.query or parsed.fragment or not 1 <= (parsed.port or 80) <= 65535):
            raise ValueError('SDV requires a loopback HTTP bridge URL without credentials or path')
        self.c = config if isinstance(config, dict) else {}
        self.topics = topics if topics is not None else SdvTopics(scheduler, None, self.c, clock)
        self.hub, self.clock = hub, clock
        self.ready = False
        self._http = None
        self._polling = False

    async def _request(self, session, path):
        async with session.get(self.base + path, timeout=aiohttp.ClientTimeout(total=6), allow_redirects=False) as response:
            if response.status != 200:
                raise ValueError('Bridge HTTP status unavailable')
            payload = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                payload.extend(chunk)
                if len(payload) > MAX_STATE_BYTES:
                    raise ValueError('Bridge response exceeds size limit')
            return json.loads(payload)

    async def _get(self, path):
        if path not in ALLOWED_PATHS:
            raise ValueError('Read-only SDV allowlist violation')
        if self._http is not None:
            return await self._request(self._http, path)
        async with aiohttp.ClientSession(trust_env=False) as session:
            return await self._request(session, path)

    async def status(self):
        try:
            body = await self._get('/status')
            return body if isinstance(body, dict) else {}
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, UnicodeError, RecursionError):
            return {}

    async def _publish(self):
        if self.hub is not None:
            await self.hub.status_update(
                game_online=self.ready, game_stream=False,
                game=project_state(self.topics.info, online=self.ready, age=self.topics.age(),
                                   stale=not self.topics.fresh()))

    async def snapshots(self):
        if self._polling:
            raise RuntimeError('SDV snapshot loop is already running')
        self._polling = True
        poll = _seconds(self.c, 'sdv_poll_seconds', POLL_SECONDS)
        retry = _seconds(self.c, 'reconnect_seconds', 4.0)
        try:
            async with aiohttp.ClientSession(trust_env=False) as session:
                self._http = session
                while True:
                    try:
                        body = await self._get('/state')
                        if (not isinstance(body, dict) or body.get('ok') is False
                                or not isinstance(body.get('worldReady'), bool)):
                            raise ValueError('Bridge state is not ready')
                        self.topics.update(body)
                        self.ready = True
                        delay = poll
                    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, UnicodeError, RecursionError) as exc:
                        self.ready = False
                        self.topics.offline()
                        log.warning('SDV snapshot unavailable (%s); reconnecting', type(exc).__name__)
                        delay = retry
                    await self._publish()
                    await asyncio.sleep(delay)
        finally:
            self._http = None
            self._polling = self.ready = False
            self.topics.offline()
