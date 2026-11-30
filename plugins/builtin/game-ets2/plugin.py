"""Independent read-only Funbit HTTP client; no upstream server code is bundled."""
from __future__ import annotations

import asyncio
from datetime import datetime
import heapq
import json
import math
from pathlib import Path
import time
from urllib.parse import urlsplit

import aiohttp

from host.game_api import GameAdapter, SilentTopics

KIND = 'ets2'
GAME_NAME = 'ETS2'
NAME = '欧洲卡车模拟 2'
DEFAULT_URL = 'http://127.0.0.1:25555'
TELEMETRY_PATH = '/api/ets2/telemetry'
MAX_BODY_BYTES = 128 * 1024


def _number(value, low, high):
    if type(value) not in (int, float):
        return None
    if not low <= value <= high or not math.isfinite(value):
        return None
    return float(value)


def _setting(config, key, default, low, high):
    value = _number(config.get(key), low, high)
    return default if value is None else value


def _text(value, safety, limit=80):
    # Check the ENTIRE input, not a truncated prefix that might hide instructions.
    if not isinstance(value, str) or len(value) > limit:
        return ''
    return safety.public_text(value, limit, '')


def _game_time(value):
    if not isinstance(value, str) or len(value) != 20 or not value.endswith('Z'):
        return ''
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return ''
    return value


def _empty(status, reason=''):
    return {'kind': KIND, 'game_name': GAME_NAME, 'status': status, 'reason': reason,
            'demo': False, 'game_time': '', 'truck': '', 'source_city': '',
            'destination_city': '', 'cargo': '', 'speed_kmh': None,
            'speed_limit_kmh': None, 'distance_km': None, 'fuel_percent': None,
            'fuel_warning': False, 'rpm': None, 'damage': None}


def normalize_telemetry(body, safety):
    """Consume only documented Funbit fields. Unknown data never reaches the host."""
    if not isinstance(body, dict) or not isinstance(body.get('game'), dict):
        raise ValueError('Invalid telemetry object')
    game = body['game']
    if type(game.get('connected')) is not bool:
        raise ValueError('Invalid connection flag')
    if not game['connected']:
        return _empty('disconnected', 'game_disconnected')
    if type(game.get('paused')) is not bool:
        raise ValueError('Invalid pause flag')
    if game.get('gameName') != GAME_NAME:
        return _empty('disconnected', 'wrong_game' if game.get('gameName') else 'unknown_game')
    if game['paused']:
        return _empty('paused')
    state = _empty('online')
    truck = body.get('truck') if isinstance(body.get('truck'), dict) else {}
    job = body.get('job') if isinstance(body.get('job'), dict) else {}
    nav = body.get('navigation') if isinstance(body.get('navigation'), dict) else {}
    trailer = body.get('trailer') if isinstance(body.get('trailer'), dict) else {}
    state.update(game_time=_game_time(game.get('time')),
                 truck=' '.join(filter(None, (_text(truck.get('make'), safety, 40),
                                              _text(truck.get('model'), safety, 40)))),
                 source_city=_text(job.get('sourceCity'), safety),
                 destination_city=_text(job.get('destinationCity'), safety),
                 cargo=_text(trailer.get('name'), safety) if trailer.get('attached') is True else '',
                 speed_kmh=_number(truck.get('speed'), -300, 400),
                 speed_limit_kmh=_number(nav.get('speedLimit'), 0, 300),
                 rpm=_number(truck.get('engineRpm'), 0, 10000),
                 fuel_warning=truck.get('fuelWarningOn') is True)
    distance = _number(nav.get('estimatedDistance'), 0, 100_000_000)
    state['distance_km'] = None if distance is None else distance / 1000
    fuel = _number(truck.get('fuel'), 0, 10000)
    capacity = _number(truck.get('fuelCapacity'), 0.001, 10000)
    if fuel is not None and capacity is not None and fuel <= capacity:
        state['fuel_percent'] = round(100 * fuel / capacity, 2)
    wear = [_number(truck.get(key), 0, 1) for key in
            ('wearEngine', 'wearTransmission', 'wearCabin', 'wearChassis', 'wearWheels')]
    valid_wear = [value for value in wear if value is not None]
    state['damage'] = max(valid_wear) if valid_wear else None
    return state


def project_state(state):
    """Clear live metrics on every unavailable transition, including pause/stale."""
    active = state.get('status') == 'online'
    result = _empty(state.get('status', 'disconnected'), state.get('reason', ''))
    if active:
        result.update(state)
    result.update(screen='DEMO' if state.get('demo') else state.get('status', 'disconnected').upper(),
                  demo=state.get('demo') is True, character=state.get('truck', '') if active else '',
                  location=state.get('destination_city', '') if active else '',
                  hp=None, max_hp=None, turn=None, teammate_online=False, play_running=False)
    return result


def _origin(base_url):
    if not isinstance(base_url, str) or not base_url or any(c.isspace() for c in base_url):
        raise ValueError('Expected a local HTTP origin')
    if '\\' in base_url or any(ord(c) < 32 or ord(c) == 127 for c in base_url):
        raise ValueError('Invalid local HTTP origin')
    try:
        parsed = urlsplit(base_url)
        port = parsed.port
        if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1')
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment
                or '?' in base_url or '#' in base_url or port == 0):
            raise ValueError('Expected an uncredentialed loopback HTTP origin')
    except (ValueError, TypeError):
        raise ValueError('Expected an uncredentialed loopback HTTP origin') from None
    return 'http://' + parsed.netloc + ''


def _reject_constant(_value):
    raise ValueError('Non-finite JSON value')


class TelemetryTopics(SilentTopics):
    """Only observed differences generate topics; unavailable data is silent."""
    def __init__(self, scheduler, safety, config, clock=time.monotonic):
        self.scheduler, self.safety, self.clock = scheduler, safety, clock
        self.current_state = _empty('disconnected')
        self.previous = None
        self.last_spoke = float('-inf')
        self.sequence = 0
        self.gap = _setting(config, 'telemetry_topic_gap_seconds', 30, 1, 300)
        self.ttl = _setting(config, 'topic_ttl_seconds', 12, 1, 15)

    def _clear(self):
        if self.scheduler is not None:
            prefix = KIND + ':telemetry:'
            self.scheduler.queue[:] = [t for t in self.scheduler.queue if not t.key.startswith(prefix)]
            heapq.heapify(self.scheduler.queue)

    @staticmethod
    def _low(state):
        fuel = state.get('fuel_percent')
        return state.get('fuel_warning') is True or (fuel is not None and fuel <= 15)

    @staticmethod
    def _overspeed(state):
        speed, limit = state.get('speed_kmh'), state.get('speed_limit_kmh')
        return speed is not None and limit is not None and limit > 0 and speed > limit + 5

    def update(self, state):
        self.current_state = dict(state)
        if state.get('status') != 'online':
            self.previous = None
            self._clear()
            return
        previous, self.previous = self.previous, dict(state)
        if previous is None:
            return
        text = ''
        if ((state.get('source_city'), state.get('destination_city')) !=
                (previous.get('source_city'), previous.get('destination_city'))
                and state.get('destination_city')):
            text = '路线信息变化，当前目的地：' + state['destination_city'] + '。'
        elif self._low(state) and not self._low(previous):
            text = '遥测显示燃油进入低油量范围。'
        elif (state.get('damage') is not None and previous.get('damage') is not None
              and state['damage'] - previous['damage'] >= 0.02):
            text = '遥测显示车辆损伤有所增加。'
        elif (state.get('speed_kmh') is not None and previous.get('speed_kmh') is not None
              and abs(state['speed_kmh']) <= 1 < abs(previous['speed_kmh'])):
            text = '车辆已停车。'
        elif (state.get('speed_kmh') is not None and previous.get('speed_kmh') is not None
              and abs(previous['speed_kmh']) <= 1 < abs(state['speed_kmh'])):
            text = '车辆重新起步。'
        elif (state.get('distance_km') is not None and previous.get('distance_km') is not None
              and state['distance_km'] <= 1 < previous['distance_km']):
            text = '导航显示剩余距离不足一公里；这不代表已经交付。'
        elif self._overspeed(state) and not self._overspeed(previous):
            text = '遥测车速已超过当前导航限速。'
        now = self.clock()
        if (not text or now - self.last_spoke < self.gap or self.scheduler is None
                or self.safety.classify(text) != 'safe'):
            return
        self.sequence += 1
        prefix = '离线演示：' if state.get('demo') else NAME + '：'
        if self.scheduler.offer(prefix + text, 'game', 25,
                                f'{KIND}:telemetry:{self.sequence}', self.ttl):
            self.last_spoke = now

    def brief(self):
        state = self.current_state
        status = state.get('status')
        labels = {'disconnected': '遥测未连接', 'paused': '游戏已暂停', 'stale': '遥测数据已过期'}
        result = {'游戏': NAME, '状态': '离线演示（合成数据）' if state.get('demo')
                  else labels.get(status, '只读遥测在线')}
        if status != 'online':
            return result
        for key, label in [('truck', '卡车'), ('source_city', '出发地'), ('destination_city', '目的地'),
                           ('cargo', '货物')]:
            value = _text(state.get(key), self.safety)
            if value:
                result[label] = value
        for key, label, unit in [('speed_kmh', '车速', 'km/h'),
                                 ('speed_limit_kmh', '导航限速', 'km/h'),
                                 ('distance_km', '导航剩余距离', 'km'), ('fuel_percent', '燃油', '%')]:
            if state.get(key) is not None:
                result[label] = f'{state[key]:.1f} {unit}'
        return result

    def filler(self):
        if self.current_state.get('status') != 'online':
            return None
        return ('离线演示：' if self.current_state.get('demo') else '') + '继续看路况；只根据当前遥测描述，不猜测交付或事故。'


class TelemetryReader:
    """Single bounded GET loop. No SSE, control route, process access or installation."""
    def __init__(self, base_url, topics, hub, config, clock=time.monotonic):
        self.base = _origin(base_url)
        self.topics, self.hub, self.clock = topics, hub, clock
        self.timeout = _setting(config, 'telemetry_timeout_seconds', 5, 0.1, 5)
        self.interval = _setting(config, 'telemetry_poll_seconds', 2, 0.25, 30)
        self.stale_after = _setting(config, 'telemetry_stale_seconds', 30, 5, 300)
        self.fingerprint = None
        self.changed_at = clock()

    async def get(self, path=TELEMETRY_PATH):
        if path != TELEMETRY_PATH:
            raise ValueError('Only the verified telemetry GET route is allowed')
        timeout = aiohttp.ClientTimeout(total=self.timeout, connect=min(2, self.timeout),
                                       sock_read=min(2, self.timeout))
        # Do not reuse ctx.session: it may carry system proxies, credentials or cookies.
        async with asyncio.timeout(self.timeout):
            async with aiohttp.ClientSession(trust_env=False, cookie_jar=aiohttp.DummyCookieJar(),
                                             auto_decompress=False, timeout=timeout) as session:
                async with session.get(self.base + path, allow_redirects=False,
                                       headers={'Accept': 'application/json', 'Accept-Encoding': 'identity'}) as response:
                    if response.status != 200:
                        raise ValueError('Telemetry HTTP status rejected')
                    if response.content_type != 'application/json':
                        raise ValueError('Expected JSON telemetry')
                    if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                        raise ValueError('Compressed telemetry rejected')
                    if response.content_length is not None and response.content_length > MAX_BODY_BYTES:
                        raise ValueError('Telemetry body too large')
                    body = bytearray()
                    async for chunk in response.content.iter_chunked(8192):
                        if len(body) + len(chunk) > MAX_BODY_BYTES:
                            raise ValueError('Telemetry body too large')
                        body.extend(chunk)
                    return json.loads(body.decode('utf-8-sig'), parse_constant=_reject_constant)

    async def poll_once(self):
        try:
            body = await self.get()
            state = normalize_telemetry(body, self.topics.safety)
            now = self.clock()
            if state['status'] == 'online':
                fingerprint = json.dumps(state, sort_keys=True, ensure_ascii=True)
                if fingerprint != self.fingerprint:
                    self.fingerprint, self.changed_at = fingerprint, now
                elif now - self.changed_at >= self.stale_after:
                    state = _empty('stale', 'frozen')
            else:
                self.fingerprint, self.changed_at = None, now
        except asyncio.TimeoutError:
            self.fingerprint = None
            state = _empty('disconnected', 'timeout')
        except (aiohttp.ClientError, OSError, ValueError, TypeError, RecursionError):
            self.fingerprint = None
            state = _empty('disconnected', 'unavailable')
        self.topics.update(state)
        if self.hub is not None:
            await self.hub.status_update(game_online=state['status'] in ('online', 'paused'),
                                         game_stream=False, game=project_state(state))
        return state

    async def snapshots(self):
        while True:
            await self.poll_once()
            await asyncio.sleep(self.interval)


class TruckGame(GameAdapter):
    kind = KIND
    name = NAME
    default_base_url = DEFAULT_URL
    capabilities = ()

    def create_topics(self):
        return TelemetryTopics(self.scheduler, self.safety, self.config)

    def create_reader(self, topics):
        return TelemetryReader(self.ctx.base_url or self.default_base_url, topics, self.hub, self.config)

    def demo_state(self, cycle, chat=True):
        # This is an authored fixture, not a recording or upstream server test data.
        body = json.loads((Path(__file__).parent / 'fixtures' / 'telemetry.json').read_text(encoding='utf-8'))
        body['truck']['speed'] = 64 if int(cycle) % 2 == 0 else 0
        state = normalize_telemetry(body, self.safety)
        state['demo'] = True
        return {'state': state, 'projection': project_state(state)}


def create_game(ctx):
    return TruckGame(ctx)
