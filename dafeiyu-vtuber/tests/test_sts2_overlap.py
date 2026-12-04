"""STS2 overlap contract; no real providers, config writes or live services."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer
from host.safety import Safety
from host.scheduler import Gate, Scheduler
from host.web import Hub, Peer, create_app


PLUGIN = Path(__file__).resolve().parents[2] / 'plugins' / 'builtin' / 'game-sts2' / 'game.py'
spec = importlib.util.spec_from_file_location('sts2_overlap_game', PLUGIN)
game_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(game_module)

BRAIN = {'dedupe_seconds': 60, 'topic_ttl_seconds': 30, 'queue_size': 20,
         'min_gap_seconds': 0, 'requests_per_minute': 100, 'requests_per_hour': 100,
         'chat_replies_per_minute': 10, 'idle_seconds': 10000}
GAME = {'topic_ttl_seconds': 15, 'decision_cooldown_seconds': 60,
        'combat_gap_seconds': 20, 'low_hp_ratio': 0.2}


class Socket:
    closed = False

    def __init__(self):
        self.packets = []

    async def send_json(self, packet, **kwargs):
        self.packets.append(packet)

    async def close(self, **kwargs):
        self.closed = True


def make_hub():
    hub = Hub('test', 'offline', {'playback_grace_seconds': 0.1})
    hub.peers = {name: Peer(Socket(), role, True) for name, role in
                 (('owner', 'avatar'), ('other', 'avatar'), ('viewer', 'viewer'))}
    hub.player_id = 'owner'
    hub.player_ready.set()
    return hub


def make_topics():
    scheduler = Scheduler(dict(BRAIN))
    topics = game_module.GameTopics(scheduler, Safety(), dict(GAME))
    topics.current_state = {'screen': 'COMBAT', 'run_id': 'run-a', 'turn': 1,
                            'run': {'floor': 3}, 'combat': {
                                'hand': [{'card_id': 'new-card', 'name': '防御'}],
                                'enemies': [{'enemy_id': 'new-target', 'name': '酸液史莱姆'}]}}
    return scheduler, topics


def payload(action_id='opaque/action:1', **updates):
    return {'protocol_version': 1, 'mode': 'overlap', 'action_id': action_id,
            'run_id': 'run-a', 'state_fingerprint': 'snapshot-17', 'start_budget_ms': 300,
            'expires_at_utc_ms': int(time.time() * 1000) + 1000, 'action': 'play_card',
            'card_id': 'old-card', 'card_name': '痛击', 'target_id': 'old-target',
            'target_name': '噬尸蛞蝓', 'card_index': 0, 'target_index': 0,
            'screen': 'COMBAT', 'turn': 1, 'reason': 'This is lethal.', **updates}


async def stop(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def spin_until(predicate):
    for _ in range(100):
        if predicate():
            return
        await asyncio.sleep(0.001)
    raise AssertionError('Expected asynchronous state was not reached')


class OnsetTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_owning_elected_peer_can_signal_audio_onset(self):
        hub, gate = make_hub(), Gate()
        # The callback is private host state, never serialized into a speech packet.
        gate.audio_started = asyncio.Event()
        hub.on_audio_started = gate.audio_started.set
        hub.pending = {'id': 'speech-1', 'player_id': 'owner'}
        for peer, speech_id in (('viewer', 'speech-1'), ('other', 'speech-1'), ('owner', 'old')):
            await hub.receive(peer, {'type': 'audio_started', 'id': speech_id})
        self.assertFalse(gate.audio_started.is_set())
        self.assertFalse(any(p['type'] == 'subtitle_go' for p in hub.peers['owner'].ws.packets))
        await hub.receive('owner', {'type': 'audio_started', 'id': 'speech-1'})
        self.assertTrue(gate.audio_started.is_set(), 'Real audio onset must reach the waiting gate')
        self.assertFalse(gate.done.is_set(), 'Onset is not playback completion')

    async def test_audio_onset_reaches_gate_without_completion_ack(self):
        hub, gate = make_hub(), Gate()
        gate.audio_started = asyncio.Event()
        hub.on_audio_started = gate.audio_started.set
        hub.pending = {'id': 'speech-1', 'player_id': 'owner'}
        hub.ack = asyncio.get_running_loop().create_future()
        await hub.receive('owner', {'type': 'audio_started', 'id': 'speech-1'})
        self.assertTrue(gate.audio_started.is_set())
        self.assertFalse(hub.ack.done())


class OverlapTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.scheduler, self.topics = make_topics()
        self.tasks = []
        self.deadlines = patch.object(game_module, 'GATE_START', 0.04)
        self.deadlines.start()

    async def asyncTearDown(self):
        for task in self.tasks:
            await stop(task)
        self.deadlines.stop()

    async def enqueue(self, body=None):
        task = asyncio.create_task(self.topics.narrate(body or payload()))
        self.tasks.append(task)
        await spin_until(lambda: bool(self.scheduler.queue) or task.done())
        return task

    async def test_scheduler_dequeue_is_not_audio_onset_and_timeout_is_expired(self):
        task = await self.enqueue(payload(start_budget_ms=20))
        topic = self.scheduler.pop_ready()
        self.assertTrue(topic.gate.started.is_set())
        topic.gate.done.set()  # completion/abandonment must not invent an onset
        # 取队不是起播。起播窗口从「开始合成」计时（begin_speaking），所以这里要先进入那一段，
        # 再确认 20ms 内没出声就是 expired——原来的写法依赖「入队即计时」，那会让 LLM 想台词的
        # 几秒把窗口吃光，实测每句话都在合成前过期。
        topic.gate.begin_speaking()
        result = await asyncio.wait_for(task, 0.2)
        self.assertEqual(result, {'status': 'expired', 'action_id': 'opaque/action:1'})

    async def test_overlap_ack_is_onset_not_end_and_uses_snapshot_card_names(self):
        task = await self.enqueue()
        topic = self.scheduler.pop_ready()
        self.assertIn('痛击', topic.text)
        self.assertIn('噬尸蛞蝓', topic.text)
        self.assertNotIn('防御', topic.text)
        self.assertNotIn('酸液史莱姆', topic.text)
        self.assertTrue(hasattr(topic.gate, 'audio_started'), 'Gate needs separate onset and completion events')
        topic.gate.audio_started.set()
        result = await asyncio.wait_for(task, 0.1)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(result['action_id'], 'opaque/action:1')
        self.assertFalse(topic.gate.done.is_set())

    async def test_expired_request_never_enters_generation_queue(self):
        result = await self.topics.narrate(payload(expires_at_utc_ms=int(time.time() * 1000) - 1))
        self.assertEqual(result, {'status': 'expired', 'action_id': 'opaque/action:1'})
        self.assertEqual(self.scheduler.queue, [])

    async def test_cancel_is_exact_action_and_run_and_removes_pending(self):
        task = await self.enqueue()
        wrong = await self.topics.narrate({'mode': 'cancel', 'action_id': 'opaque/action:1', 'run_id': 'other-run'})
        self.assertEqual(wrong, {'status': 'skipped', 'action_id': 'opaque/action:1'})
        self.assertEqual(len(self.scheduler.queue), 1)
        result = await self.topics.narrate({'mode': 'cancel', 'action_id': 'opaque/action:1', 'run_id': 'run-a'})
        self.assertEqual(result, {'status': 'cancelled', 'action_id': 'opaque/action:1'})
        self.assertEqual(await asyncio.wait_for(task, 0.1), result)
        self.assertEqual(self.scheduler.queue, [])

    async def test_only_latest_pending_survives_while_active_is_owned(self):
        first = await self.enqueue(payload('first'))
        active = self.scheduler.pop_ready()
        second = await self.enqueue(payload('second'))
        third = await self.enqueue(payload('third'))
        self.assertEqual(await asyncio.wait_for(second, 0.1), {'status': 'cancelled', 'action_id': 'second'})
        self.assertEqual(len(self.scheduler.queue), 1)
        self.assertFalse(active.gate.done.is_set())
        # Preserve the active line; its normal onset can still ACK independently.
        self.assertTrue(hasattr(active.gate, 'audio_started'))
        active.gate.audio_started.set()
        self.assertEqual((await asyncio.wait_for(first, 0.1))['status'], 'started')
        latest = self.scheduler.pop_ready()
        latest.gate.audio_started.set()
        self.assertEqual((await asyncio.wait_for(third, 0.1))['status'], 'started')

    async def test_ordinary_later_card_is_skipped_without_queue_or_llm(self):
        self.topics.planned_turn = self.topics.turn_key()
        result = await self.topics.narrate(payload(reason='Deal more damage.'))
        self.assertEqual(result, {'status': 'skipped', 'action_id': 'opaque/action:1'})
        self.assertEqual(self.scheduler.queue, [])

    async def test_legacy_boolean_still_waits_for_done(self):
        task = await self.enqueue({'action': 'play_card', 'card_index': 0, 'reason': 'This is lethal.'})
        topic = self.scheduler.pop_ready()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        topic.gate.done.set()
        self.assertIs(await asyncio.wait_for(task, 0.1), True)


class WorkerExpiryTests(unittest.IsolatedAsyncioTestCase):
    async def test_expiry_during_generation_discards_before_tts(self):
        await self.check_expiry('generation')

    async def test_expiry_during_tts_discards_audio_and_releases_protection(self):
        await self.check_expiry('tts')

    async def check_expiry(self, stage):
        from host.app import worker
        scheduler, topics = make_topics()
        hub = make_hub()
        entered, release = asyncio.Event(), asyncio.Event()
        said = []
        class Brain:
            async def generate(self, topic, game, context=None):
                if stage == 'generation':
                    entered.set()
                    await release.wait()
                return {'text': '收掉它。', 'emotion': 'neutral'}
        store = SimpleNamespace(protected=set())
        async def synthesize(text):
            said.append(text)
            if stage == 'generation':
                # 生成已放行，但合成要真的卡过起播窗口（20ms）：否则同一 tick 里就发布完了。
                entered.set()
                await release.wait()
                await asyncio.sleep(0.05)
            if stage == 'tts':
                entered.set()
                await release.wait()
            store.protected.add('voice-1')
            return {'id': 'voice-1', 'duration_s': 1, 'audio_url': '/audio/voice-1.wav'}
        tts = SimpleNamespace(synthesize=synthesize, store=store)
        # 起播窗口从合成那一刻计时，所以这里给一个足够长的入队窗口、一个很短的合成窗口：
        # 过期的仍然是「合成阶段超时」，这正是这两条用例要证明的。
        narration = asyncio.create_task(topics.narrate(payload(start_budget_ms=20)))
        await spin_until(lambda: bool(scheduler.queue))
        job = asyncio.create_task(worker(hub, scheduler, SimpleNamespace(flush=lambda: None), Brain(), tts))
        try:
            await asyncio.wait_for(entered.wait(), 0.2)
            if stage == 'generation':
                # 想台词不占起播窗口（LLM 2-5 秒，和这句该不该说无关）。所以「生成阶段过期」
                # 现在表达为：生成放行、合成卡住，短窗口在合成期间到点，音频即被丢弃。
                release.set()
                await asyncio.sleep(0.06)
                self.assertIsNone(hub.pending, 'An expired gate must never publish late speech')
                self.assertEqual(store.protected, set())
                self.assertEqual((await asyncio.wait_for(narration, 0.2))['status'], 'expired')
            else:
                # 合成阶段卡住：窗口到点，音频必须丢弃并解除保护。
                await asyncio.sleep(0.04)
                release.set()
                await asyncio.sleep(0.02)
                self.assertIsNone(hub.pending, 'An expired gate must never publish late speech')
                self.assertEqual(store.protected, set())
                self.assertEqual((await asyncio.wait_for(narration, 0.2))['status'], 'expired')
        finally:
            release.set()
            await stop(job)
            await stop(narration)


class NarrateEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_overlap_status_is_flat_json_and_cancel_needs_no_action(self):
        async def narrate(body):
            return {'status': 'cancelled' if body['mode'] == 'cancel' else 'started', 'action_id': body['action_id']}
        with tempfile.TemporaryDirectory() as directory:
            store = SimpleNamespace(directory=Path(directory))
            async with TestClient(TestServer(create_app(make_hub(), store, narrate=narrate))) as client:
                response = await client.post('/api/narrate', json=payload())
                body = await response.json()
                self.assertEqual(body.get('status'), 'started')
                self.assertEqual(body.get('action_id'), 'opaque/action:1')
                response = await client.post('/api/narrate', json={
                    'protocol_version': 1, 'mode': 'cancel', 'action_id': 'opaque/action:1', 'run_id': 'run-a'})
                self.assertEqual(response.status, 200)
                self.assertEqual((await response.json())['status'], 'cancelled')


if __name__ == '__main__':
    unittest.main()
