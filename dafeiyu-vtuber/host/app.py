import argparse
import asyncio
import logging
import signal
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse
import aiohttp
from aiohttp import web
from .config import ROOT, ConfigError, load_config, load_secrets, validate_secrets
from .media import MediaGen
from .media_trigger import MediaTrigger
from .music import MusicPlayer
from .games import GameStore
from . import plugin_market
from .safety import Safety
from .scheduler import Scheduler, ChatBatcher
from .providers import Brain, TTS, AudioStore, ProviderError
from .game_api import GameContext, GameRuntime, SilentTopics
from .guidance import Guidance
from .plugins import PluginManager
from .ingress import ChatIngress
from .web import Hub, create_app
from .memory import Memory
from .social import Social
from .aggregate import EventAggregator
from .lifecycle import StreamLife

log = logging.getLogger('host')


async def worker(hub, scheduler, batcher, brain, tts, max_speeches=0, social=None, life=None, game_view=None, filler=None, plugins=None):
    completed = 0
    last_activity = time.monotonic()
    while True:
        batcher.flush()
        if max_speeches and completed >= max_speeches:
            await asyncio.sleep(0.5)
            continue
        if not hub.player_id:
            await asyncio.sleep(0.5)
            continue
        if not scheduler.queue and time.monotonic() - last_activity > scheduler.c['idle_seconds']:
            scheduler.offer(social.idle() if social else '直播间暂时安静，轻松聊一句爬塔的心情或邀请大家聊游戏。不编造刚发生的战况。',
                            'idle', 90, 'idle', ttl=15)
        if filler and hub.status['game_online'] and scheduler.game_due(scheduler.c.get('game_lines_min_per_minute', 0)):
            text = filler()  # 每分钟至少说几句牌局：没有新事件也找个角度聊
            if text:
                scheduler.offer(text, 'game', 40, f'fill:{time.monotonic():.0f}', ttl=10, screen=hub.status['game'].get('screen'))
        topic = scheduler.pop_ready()
        if not topic:
            await asyncio.sleep(0.3)
            continue
        last_activity = picked = time.monotonic()
        speech, spoken = None, None
        # 牌局台词绑定产生时的画面：打完仗还在讲战斗就不对了。先说后打的那句游戏在等，画面不会变；通关/阵亡不受影响。
        moved = lambda: (topic.kind == 'game' and not topic.gate and topic.priority > 0 and topic.screen
                         and hub.status['game'].get('screen') not in (None, topic.screen))
        try:
            if moved():
                continue
            game = game_view() if game_view and hub.status['game_online'] else hub.status['game']
            line = await brain.generate(topic, game, social.context() if social else None)
            thought = time.monotonic()
            if topic.kind == 'game' and topic.priority > 7 and time.monotonic() - topic.created > 25:
                continue  # 想好的时候画面早过去了：不念，也不花TTS的钱
            if moved():
                log.info('Dropped a %s line: the game screen changed while she was thinking', topic.kind)
                continue
            if not hub.player_id:
                continue  # Don't spend TTS credit if the avatar disappeared while thinking.
            gate = topic.gate
            overlap = gate is not None and getattr(gate, 'overlap', False)
            if overlap:
                # 起播窗口从「开始合成」才收紧：想台词的几秒（2-5s）不该吃掉给语音的预算。
                gate.begin_speaking()
                if gate.expired():
                    log.info('Narration window closed before synthesis id=%s', gate.action_id)
                    continue
            audio = await tts.synthesize(line['text'])
            voiced = time.monotonic()
            if overlap and (gate.expired() or gate.cancel_event.is_set()):
                # 合成期间窗口到点：这段音频作废，绝不晚播。动作那边早已放行，不会再等。
                tts.store.protected.discard(audio['id'])
                log.info('Discarded expired narration audio id=%s status=%s', gate.action_id, gate.status)
                continue
            speech = {**line, **audio, 'topic_kind': topic.kind, 'source_ids': tuple(getattr(topic, 'source_ids', ()))}
            # 形象页真的出声时才放行动作：起播回执只通知一次，不是播放完成。
            hub.on_audio_started = gate.audio_onset if overlap else None
            try:
                reason = await hub.play(speech)
            finally:
                hub.on_audio_started = None
            spoken = line['text'] if reason == 'ended' else None
            if spoken and plugins:
                await plugins.on_speech(spoken)
            completed += 1
            # 延迟分解（只记数字）：排队、想台词、合成语音、念完。
            log.info('Speech completed id=%s kind=%s outcome=%s queued=%.1fs llm=%.1fs tts=%.1fs duration=%.2fs',
                     speech['id'], topic.kind, reason, picked - topic.created, thought - picked, voiced - thought, speech['duration_s'])
        except (ProviderError, aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            # Do not log exception bodies, URLs, prompts or generated text.
            detail = str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
            log.warning('Speech pipeline failed (%s); retry only on next budgeted topic', detail)
        finally:
            if topic.gate:
                topic.gate.done.set()  # 说完、跳过或失败都放行，游戏不会因为她卡住
            if speech:
                tts.store.protected.discard(speech['id'])
            if life:
                life.said(spoken, topic.kind)
            last_activity = time.monotonic()


async def demo(queue, topics, hub, adapter=None, live_game=False, chat=True, runtime=None):
    await hub.player_ready.wait()
    is_sts2 = getattr(adapter, 'kind', '') == 'sts2'
    examples = [('海盐汽水', '大肥鱼，为什么这次先叠格挡呀？' if is_sts2 else '大肥鱼，今天一起轻松聊游戏吧'),
                ('深海潜水员', '这张牌看起来好厉害！' if is_sts2 else '这个演示看起来很有意思'),
                ('鲸落', '加油，慢慢来就好'), ('珍珠泡泡', '送出 小花花 × 1')]
    cycle = 0
    while True:
        demo_ready = False
        if not live_game and adapter is not None:
            try:
                demo_data = adapter.demo_state(cycle, chat=chat)
                if demo_data is not None:
                    if (not isinstance(demo_data, dict) or not isinstance(demo_data.get('state'), dict)
                            or not isinstance(demo_data.get('projection'), dict)):
                        raise ValueError('Invalid demo contract')
                    topics.update(demo_data['state'])
                    projection = {**demo_data['projection'], 'demo': True}
                    await hub.status_update(game_online=False, game_stream=False, game=projection)
                    if runtime is not None:
                        runtime.mark_demo()
                        await runtime.publish()
                    demo_ready = True
            except Exception as exc:
                log.warning('Game plugin demo failed (%s)', type(exc).__name__)
        for index, (name, text) in enumerate(examples if chat else []):
            await queue.put({'id': uuid.uuid4().hex, 'kind': 'gift' if index == 3 else 'danmaku', 'uid': str(index),
                             'name': name, 'text': text, 'medal': {'name': '深海', 'level': 6}, 'time': time.time()})
            await asyncio.sleep(6)
        if not chat:
            await asyncio.sleep(3600)  # 手动弹幕测试：局面固定，不刷出牌事件，免得盖过弹幕
            continue
        if not live_game and is_sts2 and demo_ready:
            topics.event('decision_made', {'data': {'id': cycle + 1, 'action': 'play_card', 'reason': '先用防御挡住这回合的伤害，再等下一轮找关键攻击牌。'}})
        await asyncio.sleep(30)
        cycle += 1


async def run(args):
    config = load_config(args.config)
    if args.port:
        if not 1024 <= args.port <= 65535:
            raise ValueError('Invalid port')
        config['server']['port'] = args.port
    secrets = load_secrets()
    validate_secrets(secrets, args.offline)
    safety = Safety(secrets, config['safety']['extra_blocked_words'])
    mode = 'offline' if args.offline else 'dry-run' if args.dry_run else 'live'
    hub = Hub(config['server']['banner'], mode, config['audio'], config.get('overlay', {}))
    scheduler = Scheduler(config['brain'])
    memory = Memory()
    memory.ensure()
    social = Social(memory, config=config.get('social'))
    batcher = ChatBatcher(scheduler, social)
    store = AudioStore(ROOT / 'runtime' / 'audio', config['audio'])
    ingress_queue = asyncio.Queue(maxsize=300)
    platform_name = (config.get('platform') or 'bilibili').strip().lower()
    platform_cfg = config.get(platform_name) or {}
    # 平台 SDK 按需导入：只播 B站 就不必装抖音那套 JS 引擎/签名依赖，反之亦然。
    if platform_name == 'douyin':
        from . import douyin as platform
    else:
        from . import bilibili as platform
    room_live = platform.room_live
    # 生成模型要早于 ChatIngress 建好：弹幕点单需要在收弹幕时就可用
    media = MediaGen(secrets, ROOT / 'overlay' / 'media')
    canvas = (config.get('overlay') or {}).get('canvas') or {}
    try:
        portrait = int(canvas.get('height') or 0) > int(canvas.get('width') or 0)
    except (TypeError, ValueError):
        portrait = False
    video_size = (720, 1280) if portrait else (1280, 720)
    media_trigger = MediaTrigger(media, hub, scheduler,
                                 gap=config['game'].get('draw_gap_seconds', 150),
                                 user_gap=config['game'].get('draw_user_gap_seconds', 600),
                                 video_gap=config['game'].get('video_gap_seconds', 300),
                                 video_user_gap=config['game'].get('video_user_gap_seconds', 1200),
                                 default_video_size=video_size)
    active_game = GameStore(ROOT / 'games.json').active_game()
    game_kind = str(active_game.get('kind') or '')
    # Host startup never installs/enables a missing game; the launcher owns migration.
    plugins = PluginManager(scheduler, hub, memory).load()
    music_cfg = config.get('music') or {}
    music_dir = Path(str(music_cfg.get('dir') or 'music'))
    if not music_dir.is_absolute():
        music_dir = ROOT / music_dir
    music = MusicPlayer(
        music_dir, hub, scheduler,
        enabled=music_cfg.get('enabled', True),
        volume=music_cfg.get('volume', 0.7),
        max_queue=music_cfg.get('max_queue', 8),
        user_gap=music_cfg.get('user_gap_seconds', 120),
    )
    hub.music = music
    ingress = ChatIngress(ingress_queue, safety, batcher, hub, social,
                          label='抖音' if platform_name == 'douyin' else 'B站',
                          trigger=media_trigger, plugins=plugins, music=music,
                          aggregator=EventAggregator(config.get('social')))
    hub.status['game_kind'] = game_kind
    hub.status['game_name'] = active_game.get('name') or ''
    hub.game_kinds = plugins.game_kinds()
    hub.game_adapter = None
    adapter = None
    topics = SilentTopics()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop.set)
        except (NotImplementedError, RuntimeError):
            pass  # Windows: asyncio.run handles Ctrl+C; TaskGroup cancellation runs cleanup.
    # 代理来自 launcher_settings.json（启动器/控制台可改）：system / proxy / direct。
    # 本机 LLM 网关（Ollama / LM Studio / magpie 等）不能被代理接走：
    # NO_PROXY 始终包含回环地址；手动代理模式和 pip/requests 共用同一套环境变量。
    from . import runtime_settings
    default_network_mode = 'system' if config.get('network', {}).get('use_system_proxy', True) else 'direct'
    runtime = runtime_settings.read(default_mode=default_network_mode)
    network = runtime['network']
    network_mode = network['mode']
    runtime_settings.apply_env(network_mode, network)
    proxy = network_mode != 'direct'
    loopback = ('127.0.0.1', 'localhost', '::1')

    legacy_host = (urlparse(secrets.get('DEEPSEEK_BASE_URL') or 'https://api.deepseek.com').hostname or '').lower()
    try:
        from .endpoints import parse as _parse_endpoints
        llm_hosts = {(urlparse(e['baseUrl']).hostname or '').lower() for e in _parse_endpoints(secrets)}
    except Exception:
        llm_hosts = set()
    # 只有全部端点都是本机时才完全关掉代理；混用时保留代理，靠 NO_PROXY 分流。
    local_llm = bool(llm_hosts) and llm_hosts <= set(loopback)
    if not llm_hosts:
        local_llm = legacy_host in loopback
    # LLM 和语音/动态分开建会话：本机网关（Ollama 等）必须直连，
    # 而 ElevenLabs、B 站动态这些公网服务仍然要跟着系统代理走。
    # 以前共用一个 trust_env 会话，用本机模型时 ElevenLabs 也会被直连掉。
    session_timeout = aiohttp.ClientTimeout(total=35)
    async with (
        aiohttp.ClientSession(timeout=session_timeout,
                              trust_env=proxy and not local_llm) as llm_session,
        aiohttp.ClientSession(timeout=session_timeout, trust_env=proxy) as net_session,
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15),
                              trust_env=False) as local_session,
    ):
        brain = Brain(llm_session, secrets, config, safety, args.offline, memory=memory)
        brain.extra_persona = plugins.persona_text()
        tts = TTS(net_session, secrets, store, args.offline)
        life = StreamLife(memory, social, scheduler, hub, brain, safety, config['diary'], net_session, secrets, mode,
                          plugins=plugins)
        if mode == 'live':
            brain.on_viewer_memory = life.remember_viewer
        def game_hook(kind, **data):
            life.event(kind, **data)
            plugins.spawn('on_game_event', kind, data)
            if adapter is not None:
                try:
                    adapter.on_event(kind, data)
                except Exception as exc:
                    log.warning('Game plugin event hook failed (%s)', type(exc).__name__)
        guidance = Guidance(config['brain'])
        game_runtime = GameRuntime(GameContext(
            plugin=plugins, config=config['game'], session=local_session,
            base_url=active_game.get('baseUrl') or '',
            hub=hub, scheduler=scheduler, safety=safety, guidance=guidance, life=life,
            host_root=ROOT.parent, settings_path=runtime_settings.PATH),
            active_game, plugin_market.installed_plugins(), hub.game_kinds,
            dry_run=args.dry_run, live_game=args.live_game, offline=args.offline)
        game_runtime.prepare()
        adapter, topics = game_runtime.adapter, game_runtime.topics
        hub.game_adapter = adapter
        await game_runtime.publish()
        ingress.life, topics.hook = life, game_hook
        def advise(name, text):
            if guidance.add(name, text):
                log.info('Viewer advice queued for the game (v%s)', guidance.version)
        brain.on_advice = advise
        topics.guidance = guidance
        async def narrate(payload):
            # 形象页没开就没人能说话：直接放行，别让游戏白等。
            return await topics.narrate(payload) if hub.player_id else False
        # 模拟弹幕队列始终传进去：桌面端要靠它做「不接平台也能验证 AI 会不会回」。
        # 以前只在 --manual-chat 时传，但那个模式会切断真实平台，想测一次就得停播。
        runner = web.AppRunner(create_app(hub, store, life, ingress_queue, narrate, guidance, tts, media,
                                          music=music, stop_event=stop), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, config['server']['host'], config['server']['port']).start()
        port_file = ROOT / 'runtime' / 'host-port.txt'
        try:
            port_file.parent.mkdir(parents=True, exist_ok=True)
            port_file.write_text(str(config['server']['port']), encoding='utf-8')
        except OSError:
            log.warning('Could not write runtime/host-port.txt; launcher may not find this instance')
        log.info('Host ready http://127.0.0.1:%s mode=%s (no game write operations)', config['server']['port'], mode)
        tasks = []
        try:
            async with asyncio.TaskGroup() as group:
                for coro in (worker(hub, scheduler, batcher, brain, tts, args.max_speeches, social, life,
                                    topics.brief, topics.filler, plugins=plugins),
                             ingress.run(), store.sweep(), plugins.tick_loop()):
                    tasks.append(group.create_task(coro))
                live_check = mode == 'live' and platform_cfg['enabled']
                tasks.append(group.create_task(life.recover(await room_live(net_session, secrets) if live_check else None)))
                tasks.extend(await game_runtime.start(group))
                if not args.dry_run and platform_cfg['enabled']:
                    tasks.append(group.create_task(platform.listen(secrets, platform_cfg, ingress_queue, hub, proxy)))
                if args.dry_run:
                    tasks.append(group.create_task(demo(ingress_queue, topics, hub, adapter, game_runtime.live_game, not args.manual_chat, game_runtime)))
                await stop.wait()
                for task in tasks:
                    task.cancel()
        finally:
            try:
                (ROOT / 'runtime' / 'host-port.txt').unlink(missing_ok=True)
            except OSError:
                pass
            await runner.cleanup()


def main():
    parser = argparse.ArgumentParser(description='大肥鱼 AI 直播主持；游戏 API 严格只读')
    parser.add_argument('--config', help='optional YAML overrides')
    parser.add_argument('--port', type=int)
    parser.add_argument('--dry-run', action='store_true', help='synthetic chat/game, real paid DeepSeek + ElevenLabs')
    parser.add_argument('--offline', action='store_true', help='implies dry-run; fixed text + test tone, zero paid APIs')
    parser.add_argument('--live-game', action='store_true', help='in dry-run read real STS2 instead of fake game')
    parser.add_argument('--manual-chat', action='store_true',
                        help='implies dry-run; no fake danmaku, send your own from the desktop launcher')
    parser.add_argument('--max-speeches', type=int, default=0, help='stop generating after N speeches, 0 = unlimited')
    args = parser.parse_args()
    if args.offline or args.manual_chat:
        args.dry_run = True
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    for logger in ('aiohttp.access', 'aiohttp.client'):
        logging.getLogger(logger).setLevel(logging.CRITICAL)
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
    except ConfigError as exc:
        # 配置错误的消息由我们自己生成，不含密钥，直接给用户看。
        log.error('Host stopped: %s', exc)
        raise SystemExit(1) from None
    except Exception as exc:
        # Keep keys out even if an upstream library attaches a URL/header to its exception.
        log.error('Host stopped (%s); check configuration and connectivity; no secret details logged', type(exc).__name__)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
