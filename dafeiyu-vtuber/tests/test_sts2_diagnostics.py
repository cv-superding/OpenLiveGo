"""Offline STS2 contract regressions: real loopback HTTP/SSE, no game process."""
from __future__ import annotations

import asyncio
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

import aiohttp
from aiohttp import web

HERE = Path(__file__).resolve()
MAIN = HERE.parents[1].name == 'dafeiyu-vtuber'
ROOT = HERE.parents[2] if MAIN else HERE.parents[1]
PLUGIN = ROOT / ('plugins/builtin/game-sts2' if MAIN else 'plugins/games/game-sts2')
CONFIG = {'topic_ttl_seconds': 30, 'decision_cooldown_seconds': 0,
          'low_hp_ratio': 0.25, 'snapshot_seconds': 0.05, 'reconnect_seconds': 0.02}
HEALTH = {'service': 'sts2-ai-agent', 'process_id': 77, 'mod_version': 'fixture',
          'protocol_version': 1, 'play_running': True, 'companion_process_alive': False}
STATE = {'run_id': 'fixture-run', 'screen': 'COMBAT', 'turn': 2,
         'run': {'floor': 4, 'current_hp': 40, 'max_hp': 80, 'character_name': 'Ironclad'},
         'combat': {'player': {'current_hp': 40, 'max_hp': 80},
                    'enemies': [{'name': 'Slime', 'is_alive': True}]}}
DECISION = {'id': 8, 'timestamp': '2026-09-11T12:45:53Z', 'source': 'http_api',
            'action': 'choose_map_node', 'reason': '走精英', 'state_fingerprint': 'fixture',
            'requests_spent': 1, 'total_tokens': 50, 'run_id': 'fixture-run'}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {name: module}):
        spec.loader.exec_module(module)
    return module


def game_module():
    # Scope the market-only host substitute to import time; never poison the suite.
    try:
        from host.scheduler import Gate
    except ImportError:
        scheduler = ModuleType('host.scheduler')
        scheduler.Gate = type('Gate', (), {})
        with patch.dict(sys.modules, {'host.scheduler': scheduler}):
            return load('sts2_diagnostics', PLUGIN / 'game.py')
    return load('sts2_diagnostics', PLUGIN / 'game.py')


game = game_module()


class Clock:
    now = 100.0
    def __call__(self):
        return self.now


class Queue:
    def __init__(self):
        self.queue = []
        self.seen = set()
    def offer(self, text, kind='game', priority=30, key=None, ttl=None, **kw):
        if key in self.seen:
            return False
        self.seen.add(key)
        self.queue.append(SimpleNamespace(text=text, kind=kind, priority=priority,
                                          key=key, gate=kw.get('gate'), screen=kw.get('screen')))
        return True


class Safety:
    def classify(self, text):
        return 'safe'
    def public_text(self, text, limit=200, fallback=''):
        return str(text)[:limit]


class Hub:
    def __init__(self):
        self.status = {'game': {}}
    async def status_update(self, **updates):
        self.status.update(updates)


class DiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = Clock()
        self.topics = game.GameTopics(Queue(), Safety(), CONFIG, self.clock)
        self.hub = Hub()
        self.health = copy.deepcopy(HEALTH)
        self.state = copy.deepcopy(STATE)
        self.decisions = []
        self.http_failures = {}
        self.calls = []
        self.events = []
        self.sse_mode = 'eof'
        self.release = asyncio.Event()
        app = web.Application()
        app.router.add_get('/events/stream', self.sse)
        app.router.add_get('/{path:.*}', self.http)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        self.addAsyncCleanup(self.runner.cleanup)
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.session = aiohttp.ClientSession(trust_env=False)
        self.addAsyncCleanup(self.session.close)
        self.reader = game.GameReader(self.session, f'http://127.0.0.1:{port}',
                                      self.topics, self.hub, CONFIG)

    async def asyncTearDown(self):
        self.release.set()

    async def http(self, request):
        self.calls.append((request.method, request.path))
        if request.path in self.http_failures:
            return web.Response(status=self.http_failures[request.path], text='private response must not be logged')
        data = {'/health': self.health, '/state': self.state,
                '/decisions': self.decisions, '/data/monsters': []}.get(request.path)
        return web.json_response({'ok': True, 'request_id': 'fixture', 'data': data})

    async def sse(self, request):
        self.calls.append((request.method, request.path))
        if self.sse_mode == 'error':
            return web.Response(status=503)
        response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
        await response.prepare(request)
        try:
            await response.write(b': stream opened\r\n\r\n')
            for envelope in self.events:
                raw = f"id: {envelope['event_id']}\nevent: {envelope['type']}\ndata: {json.dumps(envelope)}\n\n"
                await response.write(raw.encode())
            if self.sse_mode == 'hold':
                await self.release.wait()
            await response.write_eof()
        except (ConnectionError, asyncio.CancelledError):
            pass
        return response

    async def until(self, predicate):
        async with asyncio.timeout(2):
            while not predicate():
                await asyncio.sleep(0.005)

    async def stop(self, task):
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_reader_never_overwrites_runtime_owned_diagnostics(self):
        owner = {'kind': 'sts2', 'name': 'Fixture', 'adapter_status': 'ready',
                 'reader_status': 'running', 'reader_tasks': ['snapshots', 'stream']}
        self.hub.status['game_diagnostics'] = dict(owner)
        await self.reader.poll_once()
        await self.reader.stream_once()
        self.assertEqual(self.hub.status['game_diagnostics'], owner)
        self.assertIn('http', self.hub.status['sts2_diagnostics'])

    @unittest.skipUnless(MAIN, 'real GameRuntime contract runs in main repository')
    async def test_adapter_reports_safe_health_through_real_runtime(self):
        from host.game_api import GameContext, GameRuntime
        entry = load('sts2_runtime_diagnostic_entry', PLUGIN / 'plugin.py')
        manager = SimpleNamespace(create_game=lambda kind, ctx: entry.create_game(ctx))
        ctx = GameContext(plugin=manager, config=CONFIG, session=self.session,
                          base_url=self.reader.url, hub=self.hub, scheduler=Queue(),
                          safety=Safety(), guidance=None, life=None)
        runtime = GameRuntime(ctx, {'kind': 'sts2', 'name': 'Fixture'},
                              [{'enabled': True, 'manifest': {'type': 'game', 'game': {'kind': 'sts2'}}}],
                              {'sts2': {}})
        runtime.prepare()
        runtime.reader = self.reader
        await self.reader.poll_once()
        await runtime.publish()
        self.assertEqual(self.hub.status['game_diagnostics']['kind'], 'sts2')
        self.assertEqual(self.hub.status['game_diagnostics']['status'], 'online')
        self.http_failures['/state'] = 503
        await self.reader.poll_once()
        await runtime.publish()
        self.assertEqual(self.hub.status['game_diagnostics']['kind'], 'sts2')
        self.assertEqual(self.hub.status['game_diagnostics']['status'], 'connection_error')
        self.assertFalse(self.hub.status['game_diagnostics']['online'])
        self.assertNotIn('last_error', self.hub.status['game_diagnostics'])

    async def test_http_freshness_and_separate_sse_diagnostic(self):
        state = await self.reader.poll_once()
        self.assertEqual(state['run_id'], 'fixture-run')
        self.assertTrue(self.hub.status['game_online'])
        d = self.hub.status['sts2_diagnostics']
        self.assertEqual(d['http']['status'], 'ok')
        self.assertEqual(d['sse']['status'], 'never_connected')
        self.assertIsInstance(d['http']['updated_at'], float)
        self.assertTrue(d['fresh'])

    async def test_http_loss_clears_projection_topics_and_non_gate_queue(self):
        await self.reader.poll_once()
        self.http_failures['/health'] = 503
        await self.reader.poll_once()
        self.assertFalse(self.hub.status['game_online'])
        self.assertEqual(self.hub.status['game']['screen'], 'UNKNOWN')
        self.assertIsNone(self.hub.status['game']['hp'])
        self.assertIsNone(self.hub.status['game']['run_id'])
        self.assertFalse(self.hub.status['game']['play_running'])
        self.assertEqual(self.topics.brief(), {'画面': '还没连上游戏'})
        self.assertIsNone(self.topics.filler())
        self.assertFalse(self.topics.scheduler.queue)
        self.assertIn('ClientResponseError', self.hub.status['sts2_diagnostics']['http']['last_error'])
        self.assertNotIn('private response', str(self.hub.status))

    async def test_state_error_after_good_health_is_not_fresh(self):
        self.http_failures['/state'] = 503
        await self.reader.poll_once()
        d = self.hub.status['sts2_diagnostics']
        self.assertEqual(d['http']['health'], 'ok')
        self.assertEqual(d['http']['state'], 'error')
        self.assertFalse(d['fresh'])
        self.assertFalse(self.hub.status['game_online'])

    async def test_optional_decisions_error_does_not_hide_good_snapshot(self):
        self.http_failures['/decisions'] = 503
        await self.reader.poll_once()
        self.assertTrue(self.hub.status['game_online'])
        self.assertEqual(self.hub.status['game']['hp'], 40)
        self.assertEqual(self.hub.status['sts2_diagnostics']['http']['decisions'], 'error')

    async def test_partial_state_shapes_degrade_without_crashing(self):
        self.state.update(run=['invalid'], combat={'player': 17, 'enemies': [None, 'x'],
                                                  'hand': 'bad'}, reward='bad', agent_view=[])
        await self.reader.poll_once()
        self.assertTrue(self.hub.status['game_online'])
        self.assertIsNone(self.hub.status['game']['hp'])
        self.assertIsInstance(self.topics.brief(), dict)
        self.assertNotIn('invalid', str(self.topics.brief()))

    async def test_invalid_state_root_clears_snapshot(self):
        await self.reader.poll_once()
        self.state = []
        await self.reader.poll_once()
        self.assertFalse(self.hub.status['game_online'])
        self.assertEqual(self.topics.current_state, {})

    async def test_same_snapshot_and_reconnect_do_not_repeat_combat_hooks(self):
        hooks = []
        self.topics.hook = lambda kind, **kw: hooks.append(kind)
        await self.reader.poll_once()
        await self.reader.poll_once()
        self.http_failures['/state'] = 503
        await self.reader.poll_once()
        del self.http_failures['/state']
        await self.reader.poll_once()
        self.assertEqual(hooks.count('combat'), 1)
        self.assertEqual(hooks.count('run'), 1)

    async def test_existing_decision_dedupe_works_across_sse_and_snapshot(self):
        await self.reader.poll_once()
        envelope = {'event_id': 31, 'type': 'decision_made', 'data': dict(DECISION)}
        self.events = [envelope, envelope]
        await self.reader.stream_once()
        self.topics.decision(dict(DECISION))
        self.assertEqual(sum('choose_map_node' in t.text for t in self.topics.scheduler.queue), 1)

    async def test_new_run_decision_id_can_be_reused_without_old_seen_collision(self):
        self.topics.update(STATE)
        self.topics.decision(dict(DECISION))
        self.topics.update({**STATE, 'run_id': 'other-run'})
        self.topics.decision({**DECISION, 'run_id': 'other-run'})
        self.assertEqual(sum('choose_map_node' in t.text for t in self.topics.scheduler.queue), 1)

    async def test_sse_failure_and_eof_do_not_mark_fresh_http_offline(self):
        await self.reader.poll_once()
        self.sse_mode = 'error'
        await self.reader.stream_once()
        self.assertTrue(self.hub.status['game_online'])
        self.assertFalse(self.hub.status['game_stream'])
        self.assertEqual(self.hub.status['sts2_diagnostics']['sse']['status'], 'error')
        self.sse_mode = 'eof'
        await self.reader.stream_once()
        self.assertEqual(self.hub.status['sts2_diagnostics']['sse']['status'], 'disconnected')

    async def test_sse_heartbeats_do_not_resurrect_failed_http_state(self):
        await self.reader.poll_once()
        self.http_failures['/state'] = 503
        await self.reader.poll_once()
        self.sse_mode = 'hold'
        task = asyncio.create_task(self.reader.stream_once())
        try:
            await self.until(lambda: self.hub.status.get('game_stream'))
            self.assertFalse(self.hub.status['game_online'])
            self.assertFalse(self.hub.status['sts2_diagnostics']['fresh'])
            await self.until(lambda: self.hub.status['sts2_diagnostics']['sse'].get('last_received_at') is not None)
            self.assertIsNone(self.topics.filler())
        finally:
            self.release.set()
            await asyncio.wait_for(task, 1)

    async def test_wrong_service_never_reaches_state_or_sse(self):
        self.health['service'] = 'different-service'
        await self.reader.poll_once()
        await self.reader.stream_once()
        self.assertFalse(self.hub.status['game_online'])
        self.assertNotIn(('GET', '/state'), self.calls)
        self.assertNotIn(('GET', '/events/stream'), self.calls)

    async def test_readonly_allowlist_and_redirects_remain_closed(self):
        for route in ('/action', '/mcp', '/session/control', '/strategy', '/events/stream'):
            with self.assertRaises(ValueError):
                await self.reader.get(route)
        self.assertFalse(self.calls)
        self.http_failures['/health'] = 302
        await self.reader.poll_once()
        self.assertFalse(self.hub.status['game_online'])
        self.assertEqual(self.calls, [('GET', '/health')])

    async def test_snapshots_and_stream_are_cancellable_resident_tasks(self):
        self.sse_mode = 'hold'
        snapshots = asyncio.create_task(self.reader.snapshots())
        stream = asyncio.create_task(self.reader.stream())
        try:
            await self.until(lambda: self.hub.status.get('game_online') and self.hub.status.get('game_stream'))
            self.assertFalse(snapshots.done())
            self.assertFalse(stream.done())
        finally:
            await self.stop(snapshots)
            await self.stop(stream)
            self.release.set()
        self.assertFalse(self.hub.status['game_stream'])

    async def test_brief_and_filler_expire_by_monotonic_receive_age(self):
        self.topics.stale_seconds = 5
        self.topics.update(STATE)
        self.clock.now += 6
        self.assertEqual(self.topics.brief(), {'画面': '游戏状态已过期，等待新快照'})
        self.assertIsNone(self.topics.filler())

    async def test_process_change_via_sse_never_publishes_old_hp_as_fresh(self):
        await self.reader.poll_once()
        self.health['process_id'] = 88
        await self.reader.stream_once()
        self.assertFalse(self.hub.status['game_online'])
        self.assertIsNone(self.hub.status['game']['hp'])
        self.assertFalse(self.topics.current_state)

    async def test_process_restart_accepts_new_decision_with_reused_id(self):
        await self.reader.poll_once()
        self.topics.decision(dict(DECISION))
        self.health['process_id'] = 88
        await self.reader.poll_once()
        self.topics.decision(dict(DECISION))
        self.assertEqual(sum('choose_map_node' in t.text for t in self.topics.scheduler.queue), 1)

    async def test_missing_optional_player_fields_and_nonobject_events(self):
        self.state = {'screen': 'MAIN_MENU'}
        await self.reader.poll_once()
        self.assertTrue(self.hub.status['game_online'])
        self.assertIsNone(self.hub.status['game']['hp'])
        for data in (None, [], 'invalid', {'id': []}):
            self.topics.event('decision_made', {'data': data})
        self.assertFalse(self.topics.decision_ids)

    async def test_sse_multiline_and_bad_frames(self):
        async def lines():
            for line in [b': heartbeat\r\n', b'event: decision_made\r\n', b'data: {"event_id":1,\r\n',
                         b'data: "data":{"id":8}}\n', b'\n', b'data: no-json\n', b'\n']:
                yield line
        frames = [item async for item in game.sse_frames(lines())]
        self.assertEqual(frames, [('decision_made', {'event_id': 1, 'data': {'id': 8}})])


class PluginIsolationTests(unittest.TestCase):
    def test_adapter_ignores_foreign_cached_siblings_and_keeps_paths(self):
        host_api = ModuleType('host.game_api')
        class Adapter:
            def __init__(self, ctx):
                self.ctx = ctx
        host_api.GameAdapter = Adapter
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with patch.dict(sys.modules, {'host.game_api': host_api,
                                         'game': ModuleType('game'),
                                         'modinstall': ModuleType('modinstall'),
                                         'modconfig': ModuleType('modconfig')}):
                first = load('sts2_entry_one', PLUGIN / 'plugin.py')
                copied = root / 'installed'
                shutil.copytree(PLUGIN, copied, ignore=shutil.ignore_patterns('__pycache__'))
                second = load('sts2_entry_two', copied / 'plugin.py')
                self.assertNotEqual(first.modinstall.__file__, second.modinstall.__file__)
                a = first.create_game(SimpleNamespace(host_root=root, settings_path=root / 'a.json'))
                b = second.create_game(SimpleNamespace(host_root=root, settings_path=root / 'b.json'))
                self.assertEqual(a._mod_paths.settings_path, root / 'a.json')
                self.assertEqual(b._mod_paths.settings_path, root / 'b.json')
                self.assertEqual(first.modconfig.modinstall.__file__, first.modinstall.__file__)
                self.assertEqual(second.modconfig.modinstall.__file__, second.modinstall.__file__)
                with patch.object(first.modinstall, 'game_running', return_value=True):
                    self.assertFalse(first.modconfig.write({'model': 'fixture'})['ok'])


if __name__ == '__main__':
    unittest.main()
