"""Core game integration: real adapters, controlled tasks, no live I/O or state writes."""
import asyncio
import copy
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
import yaml

from host import app, game_api
from host.game_api import GameAdapter, GameContext, SilentTopics
from host.safety import Safety
from host.scheduler import Scheduler

ROOT = Path(__file__).resolve().parents[2]
CONFIG = yaml.safe_load((ROOT / 'dafeiyu-vtuber/config.yaml').read_text(encoding='utf-8'))


class Hub:
    def __init__(self):
        self.status = {'game': {}, 'game_online': False, 'game_stream': False}
        self.player_ready = asyncio.Event()
        self.player_ready.set()
        self.updates = []

    async def status_update(self, **updates):
        self.status.update(updates)
        self.updates.append(updates)


class Topics(SilentTopics):
    def __init__(self):
        self.states, self.events = [], []

    def update(self, state):
        self.states.append(state)

    def event(self, kind, envelope):
        self.events.append((kind, envelope))


class Reader:
    def __init__(self):
        self.entered, self.cancelled = asyncio.Event(), asyncio.Event()
        self.stream_called = False
        self.diagnostics = {'status': 'pending'}

    async def snapshots(self):
        self.entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.cancelled.set()

    async def stream(self):
        self.stream_called = True  # Legacy no-op, never an actual connection.


class Adapter(GameAdapter):
    kind = 'sdv'
    name = 'Fixture'

    def __init__(self, ctx):
        super().__init__(ctx)
        self.topics = Topics()
        self.reader = Reader()
        self.reader_created = 0

    def create_topics(self):
        return self.topics

    def create_reader(self, topics):
        self.reader_created += 1
        return self.reader

    def demo_state(self, cycle, chat=True):
        return {'state': {'cycle': cycle}, 'projection': {'screen': 'DEMO'}}


class GameCoreTests(unittest.IsolatedAsyncioTestCase):
    def runtime(self, *, kind='sdv', global_enabled=True, game_enabled=True,
                plugin_enabled=True, installed=True, registered=True,
                dry_run=False, live_game=False, offline=False, factory=Adapter):
        self.assertTrue(hasattr(game_api, 'GameRuntime'), 'core game integration is missing')
        hub = Hub()
        scheduler = Scheduler(CONFIG['brain'])
        manager = SimpleNamespace(create_game=Mock(side_effect=lambda kind, ctx: factory(ctx)))
        ctx = GameContext(plugin=manager, config={**CONFIG['game'], 'enabled': global_enabled}, session=None,
                          base_url='', hub=hub, scheduler=scheduler, safety=Safety(),
                          guidance=None, life=None)
        rows = [{'enabled': plugin_enabled, 'manifest': {'id': 'game-' + kind,
                 'type': 'game', 'game': {'kind': kind}}}] if installed else []
        registry = {kind: {'plugin': 'game-' + kind}} if registered else {}
        runtime = game_api.GameRuntime(ctx, {'kind': kind, 'name': 'Fixture',
                                            'enabled': game_enabled}, rows, registry,
                                       dry_run=dry_run, live_game=live_game, offline=offline)
        runtime.prepare()
        return runtime, manager, hub

    async def start(self, runtime):
        tasks = []
        group = SimpleNamespace(create_task=lambda coro: tasks.append(asyncio.create_task(coro)) or tasks[-1])
        await runtime.start(group)
        self.addAsyncCleanup(self.stop, tasks)
        return tasks

    async def stop(self, tasks):
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def test_each_disable_gate_prevents_factory_topics_and_reader(self):
        for changes in ({'global_enabled': False}, {'game_enabled': False}, {'plugin_enabled': False}):
            with self.subTest(changes=changes):
                runtime, manager, hub = self.runtime(**changes)
                self.assertIsNone(runtime.adapter)
                self.assertIsInstance(runtime.topics, SilentTopics)
                self.assertEqual(await self.start(runtime), [])
                manager.create_game.assert_not_called()
                diag = hub.status['game_diagnostics']
                self.assertEqual(diag['adapter_status'], 'disabled')
                self.assertFalse(diag['enabled'])
                self.assertEqual(diag['reader_tasks'], [])

    async def test_missing_and_failed_loaded_plugins_never_fall_back_to_builtin(self):
        for changes, status in (({'installed': False, 'registered': False}, 'not-installed'),
                                ({'registered': False}, 'create-failed')):
            with self.subTest(changes=changes):
                runtime, manager, hub = self.runtime(**changes)
                await self.start(runtime)
                self.assertIsNone(runtime.adapter)
                manager.create_game.assert_not_called()
                self.assertEqual(hub.status['game_diagnostics']['adapter_status'], status)

    async def test_demo_modes_and_offline_live_game_override_do_not_create_reader(self):
        for changes in ({'dry_run': True}, {'dry_run': True, 'live_game': True, 'offline': True}):
            with self.subTest(changes=changes):
                runtime, _, hub = self.runtime(**changes)
                self.assertEqual(await self.start(runtime), [])
                self.assertEqual(runtime.adapter.reader_created, 0)
                self.assertFalse(runtime.live_game)
                self.assertEqual(hub.status['game_diagnostics']['reader_status'], 'not-started')

    async def test_live_reader_starts_once_and_noop_stream_is_not_connection(self):
        runtime, _, hub = self.runtime(dry_run=True, live_game=True)
        tasks = await self.start(runtime)
        await asyncio.wait_for(runtime.reader.entered.wait(), 1)
        await asyncio.sleep(0)
        await runtime.publish()
        diag = hub.status['game_diagnostics']
        self.assertEqual(diag['reader_status'], 'running')
        self.assertEqual(diag['reader_tasks'], ['snapshots'])
        self.assertFalse(hub.status['game_stream'])
        self.assertFalse(diag['online'])
        await runtime.start(SimpleNamespace(create_task=Mock(side_effect=AssertionError('duplicate task'))))
        self.assertEqual(runtime.adapter.reader_created, 1)
        await self.stop(tasks)
        self.assertTrue(runtime.reader.cancelled.is_set())
        self.assertEqual(hub.status['game_diagnostics']['reader_tasks'], [])

    async def test_reader_failure_isolated_from_host_and_exception_body_is_private(self):
        def factory(ctx):
            adapter = Adapter(ctx)
            async def fail():
                raise RuntimeError('https://private.example/?key=TOKEN')
            adapter.reader.snapshots = fail
            return adapter
        runtime, _, hub = self.runtime(factory=factory)
        with self.assertLogs('host.game_api', level='WARNING') as logs:
            await self.start(runtime)
            for _ in range(5):
                await asyncio.sleep(0)
        diag = hub.status['game_diagnostics']
        self.assertEqual(diag['reader_status'], 'failed')
        self.assertEqual(diag['error'], 'reader-task-failed')
        self.assertNotIn('TOKEN', json.dumps(hub.status) + ''.join(logs.output))
        self.assertFalse(hub.status['game_online'])

    async def test_factory_topics_and_reader_failures_publish_safe_diagnostics(self):
        for stage in ('factory', 'topics', 'reader'):
            def factory(ctx):
                if stage == 'factory':
                    raise RuntimeError('TOKEN')
                adapter = Adapter(ctx)
                setattr(adapter, 'create_' + stage,
                        Mock(side_effect=RuntimeError('TOKEN')))
                return adapter
            with self.subTest(stage=stage), self.assertLogs('host.game_api', level='WARNING'):
                runtime, _, hub = self.runtime(factory=factory)
                await self.start(runtime)
                diag = hub.status['game_diagnostics']
                self.assertTrue(diag['error'])
                self.assertEqual(diag['reader_tasks'], [])
                self.assertNotIn('TOKEN', json.dumps(hub.status))

    async def test_optional_diagnostics_method_and_reader_property_are_filtered(self):
        for source in ('adapter', 'reader'):
            with self.subTest(source=source):
                runtime, _, hub = self.runtime()
                raw = {'status': 'online', 'reason': 'timeout', 'latency_ms': 12.5,
                       'players_online': 3, 'players_max': 20, 'query_enabled': True,
                       'query_status': 'disabled', 'online': True, 'stale': False,
                       'url': 'https://private/?token=TOKEN', 'detail': 'TOKEN',
                       'object': object(), 'kind': 'TOKEN', 'error': 'TOKEN'}
                if source == 'adapter':
                    runtime.adapter.diagnostics = lambda reader: raw
                else:
                    runtime.adapter.reader.diagnostics = raw
                await self.start(runtime)
                await runtime.publish()
                diag = hub.status['game_diagnostics']
                self.assertEqual(diag['status'], 'online')
                self.assertEqual(diag['latency_ms'], 12.5)
                self.assertEqual(diag['players_online'], 3)
                self.assertEqual(diag['kind'], 'sdv')
                self.assertEqual(diag['query_status'], 'disabled')
                self.assertFalse(diag['online'], 'optional metadata is not a verified connection')
                self.assertNotIn('TOKEN', json.dumps(diag))

    async def test_malformed_diagnostics_do_not_break_runtime_or_leak_data(self):
        runtime, _, hub = self.runtime()
        runtime.adapter.diagnostics = Mock(side_effect=RuntimeError('TOKEN'))
        runtime.adapter.reader.diagnostics = {'status': 'https://TOKEN', 'latency_ms': float('nan'),
                                             'players_online': True, 'query_enabled': 'TOKEN'}
        await self.start(runtime)
        await runtime.publish()
        diag = hub.status['game_diagnostics']
        self.assertEqual(diag['reader_status'], 'running')
        self.assertNotIn('latency_ms', diag)
        self.assertNotIn('players_online', diag)
        self.assertNotIn('query_enabled', diag)
        self.assertNotIn('TOKEN', json.dumps(diag))

    async def test_legacy_adapter_without_diagnostics_or_reader_degrades_quietly(self):
        runtime, _, hub = self.runtime(factory=lambda ctx: SimpleNamespace(create_topics=Topics,
                                                                           create_reader=lambda t: None))
        self.assertEqual(await self.start(runtime), [])
        self.assertEqual(hub.status['game_diagnostics']['adapter_status'], 'ready')
        self.assertEqual(hub.status['game_diagnostics']['reader_status'], 'not-started')
        self.assertEqual(hub.status['game_diagnostics']['error'], '')

    async def test_real_adapters_have_independent_demo_and_reader_protocol(self):
        for kind in ('sts2', 'sdv', 'ets2', 'ats', 'minecraft'):
            with self.subTest(kind=kind), patch.dict(sys.modules):
                old_path = list(sys.path)
                try:
                    entry = ROOT / 'plugins/builtin' / ('game-' + kind) / 'plugin.py'
                    spec = importlib.util.spec_from_file_location('core_fixture_' + kind, entry)
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    runtime, _, hub = self.runtime(kind=kind, dry_run=True, factory=module.create_game)
                    with patch('aiohttp.ClientSession', side_effect=AssertionError('real network')), \
                            patch('asyncio.open_connection', side_effect=AssertionError('real socket')):
                        await self.start(runtime)
                        data = runtime.adapter.demo_state(0, chat=False)
                        runtime.topics.update(data['state'])
                    self.assertIsInstance(data['projection'], dict)
                    self.assertEqual(runtime.diagnostics()['kind'], kind)
                    self.assertEqual(hub.status['game_diagnostics']['reader_tasks'], [])
                    if kind != 'sts2':
                        self.assertTrue(data['projection']['demo'])
                finally:
                    sys.path[:] = old_path


class AppRunTests(unittest.IsolatedAsyncioTestCase):
    async def scenario(self, *, enabled=True, global_enabled=True, plugin_enabled=True,
                       installed=True, offline=False):
        import host
        from host import runtime_settings
        hub, created, captured = Hub(), [], {}
        async def hold(*args, **kwargs):
            await asyncio.Event().wait()
        async def worker(*args, **kwargs):
            await asyncio.sleep(0)
            captured['stop'].set()
            await hold()
        def factory(kind, ctx):
            adapter = Adapter(ctx)
            created.append(adapter)
            return adapter
        manager = SimpleNamespace(load=lambda: manager, persona_text=lambda: '',
                                  game_kinds=lambda: {'sdv': {'plugin': 'game-sdv'}} if installed else {},
                                  create_game=Mock(side_effect=factory), tick_loop=hold,
                                  spawn=Mock())
        rows = [{'enabled': plugin_enabled, 'manifest': {'id': 'game-sdv', 'type': 'game',
                                                       'game': {'kind': 'sdv'}}}] if installed else []
        def create_app(*args, **kwargs):
            captured['stop'] = kwargs['stop_event']
            return object()
        class Session:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *exc):
                return False
        config = copy.deepcopy(CONFIG)
        config['game']['enabled'] = global_enabled
        config['platform'] = 'bilibili'
        config['bilibili']['enabled'] = False
        runner = SimpleNamespace(setup=AsyncMock(), cleanup=AsyncMock())
        site = SimpleNamespace(start=AsyncMock())
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            replacements = {
                'ROOT': Path(temp), 'load_config': lambda p: config, 'load_secrets': lambda: {},
                'validate_secrets': Mock(), 'Hub': Mock(return_value=hub),
                'Memory': Mock(return_value=SimpleNamespace(ensure=Mock())),
                'Social': Mock(), 'MediaGen': Mock(), 'MediaTrigger': Mock(), 'MusicPlayer': Mock(),
                'AudioStore': Mock(return_value=SimpleNamespace(sweep=hold)),
                'ChatIngress': Mock(return_value=SimpleNamespace(run=hold)),
                'Brain': Mock(), 'TTS': Mock(),
                'StreamLife': Mock(return_value=SimpleNamespace(recover=AsyncMock(), event=Mock())),
                'GameStore': Mock(return_value=SimpleNamespace(active_game=lambda: {
                    'kind': 'sdv', 'name': 'Fixture', 'enabled': enabled, 'baseUrl': ''})),
                'PluginManager': Mock(return_value=manager), 'worker': worker, 'demo': hold,
                'create_app': create_app,
            }
            for key, value in replacements.items():
                stack.enter_context(patch.object(app, key, value))
            stack.enter_context(patch.object(app.web, 'AppRunner', return_value=runner))
            stack.enter_context(patch.object(app.web, 'TCPSite', return_value=site))
            stack.enter_context(patch.object(app.aiohttp, 'ClientSession', return_value=Session()))
            stack.enter_context(patch.object(host, 'bilibili', SimpleNamespace(room_live=AsyncMock()), create=True))
            stack.enter_context(patch.object(runtime_settings, 'read', return_value={'network': {'mode': 'direct'}}))
            stack.enter_context(patch.object(runtime_settings, 'apply_env'))
            stack.enter_context(patch.object(app.plugin_market, 'installed_plugins', return_value=rows))
            migration = stack.enter_context(patch.object(app.plugin_market, 'ensure_game_plugin',
                                                         side_effect=AssertionError('implicit install')))
            args = SimpleNamespace(config=None, port=None, offline=offline, dry_run=True,
                                   live_game=True, manual_chat=True, max_speeches=0)
            await asyncio.wait_for(app.run(args), 2)
            self.assertFalse((Path(temp) / 'runtime/host-port.txt').exists())
            migration.assert_not_called()
        return hub, manager, created

    async def test_real_run_respects_saved_per_game_and_global_and_plugin_gates(self):
        for options in ({'enabled': False}, {'global_enabled': False},
                        {'plugin_enabled': False}, {'installed': False}):
            with self.subTest(options=options):
                hub, manager, created = await self.scenario(**options)
                self.assertEqual(created, [])
                manager.create_game.assert_not_called()
                self.assertIsNone(hub.game_adapter)
                self.assertFalse(hub.status['game_diagnostics']['enabled'])
                self.assertEqual(hub.status['game_diagnostics']['reader_tasks'], [])

    async def test_real_run_wires_selected_reader_and_cancels_it_on_stop(self):
        hub, _, created = await self.scenario()
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].reader_created, 1)
        self.assertTrue(created[0].reader.entered.is_set())
        self.assertTrue(created[0].reader.cancelled.is_set())
        self.assertIs(hub.game_adapter, created[0])

    async def test_real_run_offline_live_game_does_not_read_game(self):
        _, _, created = await self.scenario(offline=True)
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].reader_created, 0)


class DemoTests(unittest.IsolatedAsyncioTestCase):
    async def cycle(self, adapter, *, live=False, chat=True):
        hub, topics, queue = Hub(), Topics(), asyncio.Queue()
        runtime = game_api.GameRuntime(SimpleNamespace(hub=hub, config={'enabled': True}),
                                       {'kind': getattr(adapter, 'kind', '')}, [], {}, dry_run=True)
        runtime.adapter = adapter
        calls = []
        async def sleep(delay):
            calls.append(delay)
            if delay in (30, 3600):
                raise asyncio.CancelledError
        with patch.object(app.asyncio, 'sleep', side_effect=sleep):
            with self.assertRaises(asyncio.CancelledError):
                await app.demo(queue, topics, hub, adapter, live_game=live, chat=chat, runtime=runtime)
        return hub, topics, queue

    async def test_non_sts2_demos_use_selected_adapter_without_card_events(self):
        for kind in ('sdv', 'ets2', 'ats', 'minecraft'):
            with self.subTest(kind=kind):
                adapter = SimpleNamespace(kind=kind, demo_state=lambda c, chat: {
                    'state': {'game': kind}, 'projection': {'screen': 'DEMO', 'kind': kind}})
                hub, topics, queue = await self.cycle(adapter)
                self.assertEqual(topics.states, [{'game': kind}])
                self.assertEqual(topics.events, [])
                self.assertFalse(hub.status['game_online'])
                self.assertFalse(hub.status['game_stream'])
                self.assertTrue(hub.status['game'].get('demo'), 'host must label every synthetic projection')
                self.assertTrue(hub.status['game_diagnostics']['demo'])
                self.assertFalse(hub.status['game_diagnostics']['online'])
                texts = ' '.join(x['text'] for x in queue._queue)
                self.assertNotIn('格挡', texts)
                self.assertNotIn('张牌', texts)

    async def test_sts2_demo_preserves_existing_decision_event(self):
        adapter = SimpleNamespace(kind='sts2', demo_state=lambda c, chat: {
            'state': {'screen': 'COMBAT'}, 'projection': {'screen': 'COMBAT'}})
        _, topics, _ = await self.cycle(adapter)
        self.assertEqual(topics.events[0][0], 'decision_made')
        self.assertEqual(topics.events[0][1]['data']['action'], 'play_card')

    async def test_no_adapter_no_demo_and_real_reader_mode_emit_no_synthetic_decision(self):
        for adapter, live in ((None, False), (SimpleNamespace(kind='sts2', demo_state=lambda *a, **k: None), False),
                              (SimpleNamespace(kind='sts2', demo_state=Mock(side_effect=AssertionError())), True)):
            _, topics, _ = await self.cycle(adapter, live=live)
            self.assertEqual(topics.events, [])
            self.assertEqual(topics.states, [])

    async def test_invalid_or_raising_demo_is_isolated_and_not_an_sts2_event(self):
        for value in (None, [], {'state': {}}, {'state': [], 'projection': {}}, RuntimeError('TOKEN')):
            factory = Mock(side_effect=value) if isinstance(value, Exception) else Mock(return_value=value)
            adapter = SimpleNamespace(kind='sdv', demo_state=factory)
            hub, topics, _ = await self.cycle(adapter)
            self.assertEqual(topics.events, [])
            self.assertEqual(topics.states, [])
            self.assertNotIn('TOKEN', json.dumps(hub.status))


if __name__ == '__main__':
    unittest.main()
