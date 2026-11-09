"""离线彩排实验室：零联网、零付费，把脚本化的观众事件喂进真实管线
（ChatIngress → Scheduler/ChatBatcher → worker → Brain/TTS(offline) → Hub.play），
用假形象页模拟播放回执，并可注入回执丢失/延迟/错误、形象断连、限流、队列洪泛等故障。

产出可断言的报告，供 scripts/rehearsal.py 和单测复用。形象页/平台/付费模型都是边界，
用假件替换；中间的 ingress、scheduler、worker、hub 全是线上同一套代码。
"""
import asyncio
from collections import Counter
import random
import tempfile
import time
import uuid
import zlib

from .ingress import ChatIngress
from .aggregate import EventAggregator
from .config import load_config
from .memory import Memory
from .providers import AudioStore, Brain, TTS
from .safety import Safety
from .scheduler import ChatBatcher, Scheduler
from .social import Social
from .web import Hub, Peer

# 彩排要快速看到结果：去掉句间隔和批量窗口、放宽预算、关掉冷场自言自语。
# 场景可以用 config 覆盖其中任意一项（例如限流场景把 requests_per_minute 调回 1）。
DEFAULT_OVERRIDES = {
    'min_gap_seconds': 0, 'chat_batch_seconds': 0, 'requests_per_minute': 120,
    'requests_per_hour': 100000, 'chat_replies_per_minute': 120, 'chat_user_replies_per_minute': 120,
    'idle_seconds': 100000, 'game_lines_per_minute': 999,
}
DEFAULT_TEXT = {'enter': '来到直播间', 'like': '点赞了直播间', 'follow': '关注了主播'}


class RecordingScheduler(Scheduler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.popped = []
        self.peak_queue = 0

    def offer(self, *args, **kwargs):
        accepted = super().offer(*args, **kwargs)
        self.peak_queue = max(self.peak_queue, len(self.queue))
        return accepted

    def pop_ready(self):
        topic = super().pop_ready()
        if topic:
            self.popped.append({'kind': topic.kind, 'priority': topic.priority, 'text': topic.text})
        return topic


class RecordingHub(Hub):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.accepted = 0
        self.plays = []
        self.receipts = []

    async def note_activity(self, kind, text, **extra):
        if kind == 'danmaku':
            self.accepted += 1
        return await super().note_activity(kind, text, **extra)

    async def broadcast(self, kind, **data):
        if kind == 'speech_receipt':
            self.receipts.append(data)
        return await super().broadcast(kind, **data)

    async def play(self, speech):
        reason = await super().play(speech)
        self.plays.append({'id': speech.get('id'), 'text': speech.get('text'), 'emotion': speech.get('emotion'),
                           'duration_s': speech.get('duration_s'), 'reason': reason})
        return reason


class RehearsalAvatar:
    """假形象页：收到 speech 包后按故障设定回执（正常/丢失/延迟/错误）。"""

    def __init__(self, hub, ident, fault='ok', delay=0.0):
        self.hub, self.ident, self.fault, self.delay = hub, ident, fault, delay
        self.closed = False
        self.messages = []
        self.speech_ids = []
        self._tasks = set()

    async def send_json(self, value, **kwargs):
        self.messages.append(value)
        if value.get('type') == 'speech':
            self.speech_ids.append(value.get('id'))
            task = asyncio.get_running_loop().create_task(self._respond(value))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _respond(self, speech):
        if self.fault == 'drop':
            return
        status = 'error' if self.fault == 'error' else 'ended'
        delay = self.delay if self.fault == 'delay' else 0.0
        if delay > 0:
            await asyncio.sleep(delay)
        await self.hub.receive(self.ident, {'type': 'speech_done', 'id': speech.get('id'), 'status': status})

    async def close(self, **kwargs):
        self.closed = True

    def cancel(self):
        for task in list(self._tasks):
            task.cancel()


def make_item(ev):
    kind = ev['kind']
    name = str(ev.get('name') or '观众')
    if kind == 'gift':
        text = ev.get('text') or f'送出 {ev.get("gift") or "小花花"} × {ev.get("num", 1)}'
    elif kind == 'sc':
        text = ev.get('text') or '醒目留言'
    else:
        text = ev.get('text') or DEFAULT_TEXT.get(kind, '')
    uid = str(ev.get('uid') or (zlib.crc32(name.encode('utf-8')) % 10**8 + 1))
    return {'id': str(ev.get('id') or uuid.uuid4().hex), 'kind': kind, 'uid': uid, 'name': name,
            'text': text, 'medal': ev.get('medal') or {}, 'time': time.time()}


class Rehearsal:
    def __init__(self, *, scheduler_overrides=None, audio_grace=0.05, fault='ok', delay=0.0,
                 queue_size=300, seed=12345, brain=None, tts=None):
        config = load_config()
        self._tmp_memory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._tmp_audio = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        brain_cfg = {**config['brain'], **DEFAULT_OVERRIDES, **(scheduler_overrides or {})}
        audio_cfg = {**config['audio'], 'playback_grace_seconds': audio_grace}
        self.hub = RecordingHub('rehearsal', 'offline', audio_cfg, config.get('overlay', {}))
        self.scheduler = RecordingScheduler(brain_cfg)
        self.memory = Memory(self._tmp_memory.name)
        self.memory.ensure()
        self.social = Social(self.memory, rng=random.Random(seed), config=config.get('social'))
        self.batcher = ChatBatcher(self.scheduler, self.social)
        self.store = AudioStore(self._tmp_audio.name, audio_cfg)
        self.queue = asyncio.Queue(maxsize=queue_size)
        self.safety = Safety()
        self.ingress = ChatIngress(self.queue, self.safety, self.batcher, self.hub, self.social,
                                   label='彩排', trigger=None, plugins=None, music=None,
                                   aggregator=EventAggregator(config.get('social')))
        self.brain = brain if brain is not None else Brain(None, {}, config, self.safety, offline=True, memory=self.memory)
        self.tts = tts if tts is not None else TTS(None, {}, self.store, offline=True)
        self.ident = 'rehearsal-avatar'
        self.avatar = RehearsalAvatar(self.hub, self.ident, fault, delay)
        self.injected = 0
        self.dropped_full = 0
        self.peak_ingress = 0
        self._worker = None
        self._ingress_task = None
        self._started = time.monotonic()

    async def start(self):
        from .app import worker
        self.hub.peers[self.ident] = Peer(self.avatar)
        await self.hub.receive(self.ident, {'type': 'hello', 'role': 'avatar', 'ready': True})
        self._worker = asyncio.create_task(worker(self.hub, self.scheduler, self.batcher, self.brain,
                                                  self.tts, 0, self.social, None, None, None, None))
        self._ingress_task = asyncio.create_task(self.ingress.run())

    async def inject(self, events, gap=0.0, burst=False):
        for ev in events:
            self.injected += 1
            try:
                self.queue.put_nowait(make_item(ev))
            except asyncio.QueueFull:
                self.dropped_full += 1
            self.peak_ingress = max(self.peak_ingress, self.queue.qsize())
            if gap and not burst:
                await asyncio.sleep(gap)

    async def disconnect(self):
        self.hub.peers.pop(self.ident, None)
        await self.hub.elect()

    async def reconnect(self):
        self.avatar.cancel()
        self.avatar.closed = False
        self.hub.peers[self.ident] = Peer(self.avatar)
        await self.hub.receive(self.ident, {'type': 'hello', 'role': 'avatar', 'ready': True})

    async def run(self, steps):
        for step in steps:
            action = step.get('action')
            if action == 'inject':
                await self.inject(step.get('events', []), step.get('gap', 0.0), step.get('burst', False))
            elif action == 'flood':
                count, kind = step.get('count', 100), step.get('kind', 'danmaku')
                events = [{'kind': kind, 'name': f'观众{i}', 'text': f'flood {i}', 'uid': str(i + 1)}
                          for i in range(count)]
                await self.inject(events, burst=True)
            elif action == 'wait':
                await asyncio.sleep(step.get('seconds', 0.5))
            elif action == 'disconnect':
                await self.disconnect()
            elif action == 'reconnect':
                await self.reconnect()
            elif action == 'set_fault':
                self.avatar.fault = step.get('fault', 'ok')
                self.avatar.delay = step.get('delay', 0.0)
            else:
                raise ValueError(f'Unknown rehearsal action: {action}')

    def report(self):
        peer = self.hub.peers.get(self.ident)
        return {
            'injected': self.injected,
            'dropped_full': self.dropped_full,
            'accepted': self.hub.accepted,
            'peak_ingress_queue': self.peak_ingress,
            'peak_scheduler_queue': self.scheduler.peak_queue,
            'popped_total': len(self.scheduler.popped),
            'popped_by_kind': dict(Counter(t['kind'] for t in self.scheduler.popped)),
            'plays': self.hub.plays,
            'receipts': self.hub.receipts,
            'outcomes': dict(Counter(p['reason'] for p in self.hub.plays)),
            'avatar': {'ack_timeouts': peer.ack_timeouts if peer else None,
                       'manual_required': peer.manual_required if peer else None,
                       'player_id': self.hub.player_id},
            'fault': self.avatar.fault,
            'elapsed_s': round(time.monotonic() - self._started, 3),
        }

    async def close(self):
        self.avatar.cancel()
        tasks = [t for t in (self._worker, self._ingress_task) if t]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tmp_memory.cleanup()
        self._tmp_audio.cleanup()


def resolve(report, path):
    cur = report
    for part in path.split('.'):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def matches(actual, cond):
    if isinstance(cond, bool):
        return bool(actual) == cond
    if isinstance(cond, (int, float)):
        return actual == cond
    if isinstance(cond, str):
        for op in ('>=', '<=', '==', '!=', '>', '<'):
            if cond.startswith(op):
                try:
                    bound = float(cond[len(op):].strip())
                except ValueError:
                    return False
                a = float(actual) if actual is not None else float('nan')
                return {'>=': a >= bound, '<=': a <= bound, '>': a > bound,
                        '<': a < bound, '==': a == bound, '!=': a != bound}[op]
        try:
            return actual == float(cond)
        except (ValueError, TypeError):
            return str(actual) == cond
    return False


def evaluate(report, expect):
    failures = []
    for path, cond in (expect or {}).items():
        actual = resolve(report, path)
        if not matches(actual, cond):
            failures.append(f'{path}: expected {cond!r}, got {actual!r}')
    return failures


async def run_scenario(scenario):
    harness = Rehearsal(scheduler_overrides=scenario.get('config'),
                        audio_grace=scenario.get('audio_grace', 0.05),
                        fault=scenario.get('fault', 'ok'), delay=scenario.get('delay', 0.0),
                        queue_size=scenario.get('queue_size', 300), seed=scenario.get('seed', 12345))
    await harness.start()
    try:
        await harness.run(scenario.get('steps', []))
        await asyncio.sleep(scenario.get('settle', 0.6))
        report = harness.report()
    finally:
        await harness.close()
    report['scenario'] = scenario.get('name', 'unnamed')
    report['failures'] = evaluate(report, scenario.get('expect'))
    report['ok'] = not report['failures']
    return report