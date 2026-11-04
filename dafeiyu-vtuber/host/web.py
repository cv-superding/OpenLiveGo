import asyncio
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
import subprocess
import time
import uuid
import zlib
from urllib.parse import urlsplit
from aiohttp import web, WSMsgType
from .config import ROOT

log = logging.getLogger('host.web')


@dataclass
class Peer:
    ws: object
    role: str = 'viewer'
    ready: bool = False
    ack_timeouts: int = 0
    retry_at: float = 0
    manual_required: bool = False


class Hub:
    def __init__(self, banner, mode, audio_config, layout=None):
        self.peers = {}
        self.player_id = None
        self.player_ready = asyncio.Event()
        self.pending = None
        self.ack = None
        self.history = []
        self.audio_config = audio_config
        self.status = {'banner': banner, 'mode': mode, 'game_online': False, 'game_stream': False,
                       'bilibili': 'disabled', 'platform': '', 'viewers': 0,
                       'avatar_ready': False, 'speaking': False, 'game': {}, 'layout': layout or {},
                       'stream': {'live': False, 'since': None, 'diary': None, 'dynamic': None}}

    @staticmethod
    def packet(kind, **data):
        return {'type': kind, 'v': 1, 'ts': time.time(), **data}

    async def send(self, peer, packet):
        try:
            await asyncio.wait_for(peer.ws.send_json(packet, dumps=lambda d: json.dumps(d, ensure_ascii=False)), 2)
            return True
        except (ConnectionError, RuntimeError, asyncio.TimeoutError):
            await peer.ws.close()
            return False

    async def broadcast(self, kind, **data):
        packet = self.packet(kind, **data)
        peers = list(self.peers.values())
        if peers:
            await asyncio.gather(*(self.send(p, packet) for p in peers))

    async def status_update(self, **updates):
        if any(self.status.get(k) != v for k, v in updates.items()):
            self.status.update(updates)
            await self.broadcast('status', **self.status)

    async def elect(self):
        old = self.player_id
        eligible = [i for i, p in self.peers.items() if p.role == 'avatar' and p.ready and not p.ws.closed]
        if old not in eligible:
            self.player_id = eligible[0] if eligible else None
        if self.player_id:
            self.player_ready.set()
        else:
            self.player_ready.clear()
        for ident, p in list(self.peers.items()):
            if p.role == 'avatar':
                await self.send(p, self.packet('player', active=ident == self.player_id, client_id=ident))
        await self.status_update(avatar_ready=bool(self.player_id))

    async def receive(self, ident, value):
        peer = self.peers.get(ident)
        if not peer or not isinstance(value, dict):
            return
        if value.get('type') == 'hello':
            peer.role = 'avatar' if value.get('role') == 'avatar' else 'viewer'
            wants_ready = value.get('ready') is True and peer.role == 'avatar'
            if wants_ready and value.get('recovery') == 'manual':
                peer.ack_timeouts, peer.retry_at, peer.manual_required = 0, 0, False
            peer.ready = wants_ready and not peer.manual_required and time.monotonic() >= peer.retry_at
            if wants_ready and not peer.ready:
                await self.send(peer, self.packet('ready_reset', reason='ack_timeout',
                                                 retry_after_s=None if peer.manual_required else max(1, round(peer.retry_at - time.monotonic())),
                                                 manual_required=peer.manual_required))
            await self.elect()
        elif value.get('type') == 'speech_done' and self.pending:
            if (ident == self.pending['player_id'] and value.get('id') == self.pending['id']
                    and value.get('status') in ('ended', 'error') and self.ack and not self.ack.done()):
                self.ack.set_result(value['status'])
        elif value.get('type') == 'audio_started':
            # 形象那边音频真的出声了：放行字幕，让字和声同时出现。
            pending_id = self.pending.get('id') if self.pending else None
            log.info('audio_started id=%s pending=%s lag_ms=%s', value.get('id'), pending_id, value.get('lag_ms'))
            if self.pending and value.get('id') == pending_id:
                await self.broadcast('subtitle_go', id=value.get('id'))
                if isinstance(value.get('lag_ms'), int) and value['lag_ms'] > 1200:
                    log.warning('Audio start lag %sms — subtitles waited for it', value['lag_ms'])

    async def play(self, speech):
        # One caller (host worker) owns play; keep protocol defensive for future extensions.
        if self.pending:
            raise RuntimeError('Concurrent speech prohibited')
        if not self.player_id or self.player_id not in self.peers:
            return 'no_player'
        timeout = speech['duration_s'] + self.audio_config['playback_grace_seconds']
        self.pending = {**speech, 'player_id': self.player_id, 'timeout_s': timeout}
        self.ack = asyncio.get_running_loop().create_future()
        reason = 'error'
        try:
            await self.status_update(speaking=True)
            await self.broadcast('emotion', emotion=speech['emotion'], speech_id=speech['id'])
            await self.broadcast('speech', **self.pending)
            try:
                reason = await asyncio.wait_for(self.ack, timeout)
            except asyncio.TimeoutError:
                reason = 'timeout'
            owner = self.peers.get(self.pending['player_id'])
            if reason != 'ended':
                await self.broadcast('speech_cancel', id=speech['id'], reason=reason)
                if owner:
                    owner.ready = False
                    if reason == 'timeout':
                        owner.ack_timeouts += 1
                        owner.manual_required = owner.ack_timeouts >= 3
                        delay = None if owner.manual_required else 30 * owner.ack_timeouts
                        owner.retry_at = time.monotonic() + (delay or 0)
                        await self.send(owner, self.packet('ready_reset', reason='ack_timeout', retry_after_s=delay,
                                                          manual_required=owner.manual_required))
                await self.elect()
            elif owner:
                owner.ack_timeouts, owner.retry_at, owner.manual_required = 0, 0, False
            return reason
        finally:
            self.pending, self.ack = None, None
            await self.status_update(speaking=False)
            await self.broadcast('emotion', emotion='neutral', speech_id=speech['id'])
            await self.broadcast('idle', last_speech_id=speech['id'], reason=reason, emotion='neutral')

    async def websocket(self, request):
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=16384)
        await ws.prepare(request)
        ident = uuid.uuid4().hex
        peer = Peer(ws)
        self.peers[ident] = peer
        await self.send(peer, self.packet('hello', client_id=ident))
        await self.send(peer, self.packet('status', **self.status))
        await self.send(peer, self.packet('history', items=list(self.history)))
        try:
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    try:
                        await self.receive(ident, json.loads(message.data))
                    except (ValueError, TypeError, KeyError):
                        continue
        finally:
            self.peers.pop(ident, None)
            await self.elect()
            # Do not ACK on disconnect. Wait duration+grace before starting anything else.
        return ws


_OBS_CACHE = {'at': 0.0, 'running': False}


def _obs_running() -> bool:
    """OBS 是否在跑。

    tasklist 一次要几百毫秒，而 /api/status 每秒都被轮询一次，
    所以这里做 5 秒缓存，否则光是查进程就会把 CPU 吃掉一块。
    """
    now = time.monotonic()
    if now - _OBS_CACHE['at'] < 5.0:
        return bool(_OBS_CACHE['running'])
    running = False
    try:
        out = subprocess.run(
            ['tasklist', '/FI', 'IMAGENAME eq obs64.exe', '/NH'],
            capture_output=True, timeout=3,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        # 中文 Windows 的 tasklist 输出是 GBK，用 text=True 会按 UTF-8 解码直接抛
        # UnicodeDecodeError（在 subprocess 的读线程里，主流程看不见，只在日志里冒出来）
        raw = out.stdout or b''
        running = 'obs64.exe' in raw.decode('gbk', errors='replace')
    except Exception:
        running = False
    _OBS_CACHE.update(at=now, running=running)
    return running


def create_app(hub, audio_store, life=None, test_chat=None, narrate=None, guidance=None, tts=None, media=None):
    @web.middleware
    async def local_only(request, handler):
        try:
            hostname = urlsplit('http://' + request.host).hostname
        except ValueError:
            raise web.HTTPForbidden()
        if hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise web.HTTPForbidden(text='Local host only')
        origin = request.headers.get('Origin')
        if origin and origin != f'{request.scheme}://{request.host}':
            raise web.HTTPForbidden(text='Same origin only')
        response = await handler(request)
        if not isinstance(response, web.WebSocketResponse):
            response.headers.update({'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
                                     'Cache-Control': 'no-store'})
            response.headers['Content-Security-Policy'] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: https://*.hdslb.com; media-src 'self' blob:; "
                "connect-src 'self'; object-src 'none'; frame-ancestors 'self'"
            )
        return response

    app = web.Application(middlewares=[local_only], client_max_size=16384)
    app.router.add_get('/ws', hub.websocket)

    async def health(request):
        return web.json_response({'ok': True, 'service': 'xiaojingyu-host', 'protocol': 1,
                                  'mode': hub.status['mode'], 'avatar_ready': bool(hub.player_id)})
    app.router.add_get('/health', health)

    async def favicon(request):
        return web.Response(status=204)
    app.router.add_get('/favicon.ico', favicon)

    async def audio(request):
        name = request.match_info['name']
        if not re.fullmatch(r'[a-f0-9]{32}\.(mp3|wav)', name):
            raise web.HTTPNotFound()
        path = audio_store.directory / name
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={'Content-Type': 'audio/mpeg' if name.endswith('.mp3') else 'audio/wav'})
    app.router.add_get('/audio/{name}', audio)

    async def overlay(request):
        page = request.match_info['page']
        if page not in ('stage', 'danmaku', 'subtitle', 'status', 'avatar', 'avatar-placeholder', 'preview', 'control'):
            raise web.HTTPNotFound()
        if not request.path.endswith('/') and 'resource' not in request.match_info:
            raise web.HTTPFound(request.path + '/')
        relative = request.match_info.get('resource') or 'index.html'
        directory = (ROOT / 'overlay' / page).resolve()
        path = (directory / relative).resolve()
        if not path.is_relative_to(directory) or not path.is_file():
            raise web.HTTPNotFound(text='Overlay not installed')
        headers = {'Content-Type': 'video/webm'} if path.suffix.lower() == '.webm' else None
        return web.FileResponse(path, headers=headers)
    app.router.add_get('/overlay/{page}', overlay)
    app.router.add_get('/overlay/{page}/', overlay)
    app.router.add_get('/overlay/{page}/{resource:.*}', overlay)
    app.router.add_static('/shared/', ROOT / 'overlay' / 'shared', show_index=False)

    jobs = set()

    async def stream(request):
        # 控制页的开播/下播按钮。只接受本机同源页面发来的请求。
        if life is None or request.headers.get('Origin') != f'{request.scheme}://{request.host}':
            raise web.HTTPForbidden()
        try:
            action = (await request.json()).get('action')
        except (ValueError, AttributeError):
            raise web.HTTPBadRequest()
        if action == 'start':
            await life.start('控制页')
        elif action == 'end':
            job = asyncio.create_task(life.end('控制页'))  # 要等道别说完，后台跑
            jobs.add(job)
            job.add_done_callback(jobs.discard)
        else:
            raise web.HTTPBadRequest()
        return web.json_response({'ok': True})
    app.router.add_post('/api/stream', stream)

    async def narrate_move(request):
        # 游戏 Mod 出手前来问一声（先说后打）：值得说就等她说完再回，不值得立刻回。
        # 浏览器跨站请求带 Origin，已被中间件挡掉；这里只收本机程序的 JSON。
        if narrate is None or request.content_type != 'application/json':
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest()
        if not isinstance(body, dict) or not isinstance(body.get('action'), str):
            raise web.HTTPBadRequest()
        return web.json_response({'ok': True, 'said': await narrate(body)})
    app.router.add_post('/api/narrate', narrate_move)

    async def viewer_guidance(request):
        # 游戏 Mod 每次决策前来读一眼最近的观众建议；只读，浏览器跨站请求已被中间件挡掉。
        if guidance is None:
            raise web.HTTPNotFound()
        return web.json_response({'ok': True, **guidance.snapshot()})
    app.router.add_get('/api/guidance', viewer_guidance)

    async def status_snapshot(request):
        # 给桌面启动器用的只读快照。桌面端在 file:// 下拿不到 location.host，
        # 复用不了 shared/socket.js 的 WebSocket，所以给一个轮询端点代替。
        snapshot = dict(hub.status)
        # 桌面端四个链路卡片要一眼看出通没通。统一在这里算好，
        # 免得前端各自猜 bilibili / avatar_ready / game_online 该怎么组合。
        snapshot['link'] = {
            'obs': _obs_running(),
            'platform': str(snapshot.get('bilibili') or '') == 'connected',
            'avatar': bool(snapshot.get('avatar_ready')),
            'game': bool(snapshot.get('game_online') or snapshot.get('game_stream')),
        }
        return web.json_response({'ok': True, **snapshot})
    app.router.add_get('/api/status', status_snapshot)

    async def preflight_check(request):
        # 环境自检：把散在 .env / requirements / 外部工具里的前置条件汇成一份清单。
        # 只报「有没有」，不回显任何密钥；跨站请求已被 local_only 中间件挡掉。
        from . import preflight
        from .config import load_secrets
        try:
            secrets = load_secrets() or {}
        except Exception:  # 配置本身坏了也要能打开这页，否则用户没有地方自查
            secrets = {}
        data = preflight.collect(secrets, bool(hub.status.get('game_online')), hub.status.get('bilibili') or 'disabled')
        return web.json_response({'ok': True, **data})
    app.router.add_get('/api/preflight', preflight_check)

    def _same_origin(request):
        return request.headers.get('Origin') == f'{request.scheme}://{request.host}'

    async def mod_status(request):
        from . import modinstall
        return web.json_response({'ok': True, **modinstall.status()})

    async def install_mod(request):
        # 复制 DLL 是同步磁盘操作，放 executor；游戏在跑时 install() 自己会拒绝。
        if not _same_origin(request):
            raise web.HTTPForbidden()
        from . import modinstall
        result = await asyncio.get_running_loop().run_in_executor(None, modinstall.install)
        return web.json_response(result)

    async def mod_config(request):
        from . import modconfig
        if request.method == 'GET':
            try:
                return web.json_response(modconfig.read())
            except (OSError, RuntimeError) as exc:
                return web.json_response({'ok': False, 'message': str(exc)})
        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        result = await asyncio.get_running_loop().run_in_executor(None, modconfig.write, body)
        return web.json_response(result)

    app.router.add_get('/api/mod-status', mod_status)
    app.router.add_post('/api/install-mod', install_mod)
    app.router.add_get('/api/mod-config', mod_config)
    app.router.add_post('/api/mod-config', mod_config)

    async def env_config(request):
        # 用户级配置（模型 key / 语音 / 房间号）。读脱敏，写空值不覆盖。
        from . import envconfig
        if request.method == 'GET':
            return web.json_response(envconfig.read())
        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        result = await asyncio.get_running_loop().run_in_executor(None, envconfig.write, body)
        return web.json_response(result)

    app.router.add_get('/api/env-config', env_config)
    app.router.add_post('/api/env-config', env_config)

    async def douyin_check(request):
        """试解析一个直播间地址，返回内部 room_id。

        用户可能粘贴分享链接（v.douyin.com/xxx）、房间号，或者直接把整段
        分享文案贴进来——resolve_room 都能处理。这里回一个明确的结果，
        省得保存完重启才发现连错地方。
        """
        from .douyin_room import DouyinOffline, DouyinUnavailable, resolve_room
        from .envconfig import _parse

        value = (request.query.get('value') or '').strip()
        if not value:
            return web.json_response({'ok': False, 'message': '没有内容'})

        def _resolve():
            import requests
            session = requests.Session()
            session.trust_env = False          # 抖音必须直连，走代理会被风控
            session.headers.update({
                'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                              'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
            })
            for pair in (_parse().get('DOUYIN_COOKIE', '') or '').split(';'):
                if '=' in pair:
                    key, val = pair.strip().split('=', 1)
                    if key:
                        session.cookies.set(key, val, domain='.douyin.com')
            try:
                return {'ok': True, 'roomId': resolve_room(session, value)}
            except DouyinOffline:
                return {'ok': False, 'message': '这个直播间当前不在播'}
            except DouyinUnavailable as exc:
                return {'ok': False, 'message': f'认不出直播间：{exc}'}
            except Exception as exc:
                return {'ok': False, 'message': f'解析失败：{type(exc).__name__}'}

        try:
            result = await asyncio.get_running_loop().run_in_executor(None, _resolve)
        except Exception as exc:
            result = {'ok': False, 'message': f'解析出错：{type(exc).__name__}'}
        return web.json_response(result)

    app.router.add_get('/api/douyin-check', douyin_check)

    async def persona_card(request):
        """读写人格卡（决定她性格和说话方式的系统提示词）。

        PersonaCard 按 mtime 热重载，所以这里保存后**下一句就生效**，不用重启。
        """
        from .config import ROOT, load_config

        try:
            card = (load_config().get('persona') or {}).get('card')
        except Exception:
            card = None
        path = ROOT / (card or 'memory/角色卡.md')

        if request.method == 'GET':
            text = ''
            try:
                # 去掉编辑器用的 HTML 注释不删，原样返回给人看
                text = path.read_text(encoding='utf-8-sig')
            except (OSError, UnicodeDecodeError):
                text = ''
            return web.json_response({'ok': True, 'path': str(path), 'text': text,
                                      'exists': path.is_file()})

        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        text = (body or {}).get('text')
        if not isinstance(text, str):
            raise web.HTTPBadRequest()
        if len(text) > 40000:
            return web.json_response({'ok': False, 'message': '内容太长（上限 4 万字符）'})

        def _write():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                backup = path.with_suffix(path.suffix + '.bak')
                if path.is_file():
                    backup.write_text(path.read_text(encoding='utf-8'), encoding='utf-8')
                tmp = path.with_suffix(path.suffix + '.tmp')
                tmp.write_text(text, encoding='utf-8')
                import os as _os
                _os.replace(tmp, path)
                return {'ok': True, 'message': '已保存，下一句就生效'}
            except OSError as exc:
                return {'ok': False, 'message': f'写入失败：{exc}'}

        result = await asyncio.get_running_loop().run_in_executor(None, _write)
        return web.json_response(result)

    app.router.add_get('/api/persona', persona_card)
    app.router.add_post('/api/persona', persona_card)

    async def test_endpoint(request):
        """试打一个模型端点，返回能否连通和耗时。body 可传 index 或完整参数。"""
        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()

        base = str(body.get('baseUrl') or '').strip().rstrip('/')
        key = str(body.get('apiKey') or '').strip()
        model = str(body.get('model') or '').strip()
        if not base or not model:
            return web.json_response({'ok': False, 'message': '需要接口地址和模型名'})

        # Key 留空 = 用已保存的那个（界面上的 Key 框是掩码，不能拿来打请求）
        if not key:
            from . import endpoints as _epm
            from .envconfig import _parse as _parse_env
            for e in _epm.parse(_parse_env()):
                if e['baseUrl'].rstrip('/') == base and e['model'] == model:
                    key = e['apiKey']
                    break
        if not key:
            return web.json_response({'ok': False, 'message': '这个端点还没有 API Key，先填上再测'})

        def _probe():
            import time as _t

            import requests
            started = _t.monotonic()
            try:
                r = requests.post(
                    base + '/chat/completions',
                    headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'},
                    json={'model': model,
                          'messages': [{'role': 'user', 'content': '回复 ok'}],
                          'max_tokens': 8, 'stream': False},
                    timeout=30, proxies={'http': None, 'https': None},
                )
            except Exception as exc:
                return {'ok': False, 'message': f'连不上：{type(exc).__name__}', 'latency': None}
            ms = int((_t.monotonic() - started) * 1000)
            if r.status_code != 200:
                detail = ''
                try:
                    detail = (r.json().get('error') or {}).get('message') or ''
                except ValueError:
                    detail = (r.text or '')[:120]
                return {'ok': False, 'latency': ms,
                        'message': f'HTTP {r.status_code}{"：" + detail if detail else ""}'}
            reply = ''
            try:
                reply = ((r.json().get('choices') or [{}])[0].get('message') or {}).get('content') or ''
            except (ValueError, IndexError, AttributeError):
                pass
            return {'ok': True, 'latency': ms, 'message': f'连通，{ms} ms',
                    'reply': reply[:60]}

        result = await asyncio.get_running_loop().run_in_executor(None, _probe)
        return web.json_response(result)

    app.router.add_post('/api/test-endpoint', test_endpoint)

    async def tts_preview(request):
        """用当前语音配置合成一句，返回音频。改完音色想立刻听效果时用。"""
        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        text = str((body or {}).get('text') or '').strip()[:100] or '大家好，我是大肥鱼，今天也要一起爬塔呀。'
        if tts is None:
            return web.json_response({'ok': False, 'message': '语音模块没接入'})
        try:
            payload = await tts.synthesize(text)
        except Exception as exc:
            return web.json_response({'ok': False, 'message': f'合成失败：{type(exc).__name__}: {exc}'})
        url = (payload or {}).get('audio_url')
        if not url:
            return web.json_response({'ok': False, 'message': '没有拿到音频'})
        return web.json_response({'ok': True, 'audioUrl': url,
                                  'duration': (payload or {}).get('duration_s')})

    app.router.add_post('/api/tts-preview', tts_preview)

    async def avatar_action(request):
        """手动触发一次形象动作（跳舞等），不用等它自己定时触发。"""
        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        action = str((body or {}).get('action') or '').strip()
        if not action:
            return web.json_response({'ok': False, 'message': '缺少动作名'})
        await hub.broadcast('action', action=action)
        return web.json_response({'ok': True, 'message': f'已触发 {action}'})

    app.router.add_post('/api/avatar/action', avatar_action)

    def _avatar_base():
        return ROOT / 'overlay' / 'avatar'

    def _avatar_cfg():
        try:
            return json.loads((_avatar_base() / 'avatar.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}

    async def avatar_packs(request):
        """列出可用形象包，供界面切换。"""
        base = _avatar_base()
        current = str(_avatar_cfg().get('pack') or '')
        items = []
        packs_dir = base / 'packs'
        for folder in sorted(packs_dir.iterdir()) if packs_dir.is_dir() else []:
            meta_path = folder / 'pack.json'
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            rel = f'packs/{folder.name}/pack.json'
            # 渲染器由包的内容决定：有 layers 走分层，有 video 走视频，其余当 rig
            if meta.get('layers'):
                renderer = 'layers'
            elif meta.get('video'):
                renderer = 'video'
            else:
                renderer = 'rig'
            items.append({
                'id': folder.name,
                'pack': rel,
                'name': meta.get('name') or folder.name,
                'commercial': bool(meta.get('commercialUse')),
                'renderer': renderer,
                'actions': sorted((meta.get('actions') or {}).keys()),
                'emotions': sorted((meta.get('emotions') or {}).keys()),
                'current': rel == current,
            })
        return web.json_response({'ok': True, 'items': items, 'current': current})

    app.router.add_get('/api/avatar/packs', avatar_packs)

    async def avatar_pack(request):
        """切换形象包：改写 avatar.json 并让形象页重新加载。"""
        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        rel = str((body or {}).get('pack') or '').strip()

        # 只允许切到 packs/ 下真实存在的包，挡住路径穿越
        if not rel.startswith('packs/') or '..' in rel or not rel.endswith('/pack.json'):
            return web.json_response({'ok': False, 'message': '形象包路径不合法'})
        meta_path = _avatar_base() / rel
        if not meta_path.is_file():
            return web.json_response({'ok': False, 'message': '找不到这个形象包'})
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return web.json_response({'ok': False, 'message': '形象包配置读不出来'})

        renderer = 'layers' if meta.get('layers') else ('video' if meta.get('video') else 'rig')

        def _write():
            cfg_path = _avatar_base() / 'avatar.json'
            try:
                cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                cfg = {}
            cfg['pack'] = rel
            cfg['renderer'] = renderer
            tmp = cfg_path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
            import os as _os
            _os.replace(tmp, cfg_path)
            return {'ok': True, 'message': f'已切换到「{meta.get("name") or rel}」', 'renderer': renderer}

        result = await asyncio.get_running_loop().run_in_executor(None, _write)
        if result.get('ok'):
            await hub.broadcast('avatar_reload')
        return web.json_response(result)

    app.router.add_post('/api/avatar/pack', avatar_pack)

    async def media_generate(request):
        """让 AI 画一张图 / 出一段视频，并直接贴到画面上。"""
        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        if media is None or not media.enabled:
            return web.json_response({'ok': False, 'message': '还没配置生成模型，去设置页填 Agnes API Key'})

        kind = 'video' if body.get('kind') == 'video' else 'image'
        prompt = str(body.get('prompt') or '').strip()
        if not prompt:
            return web.json_response({'ok': False, 'message': '先写点什么'})

        place = {
            'x': body.get('x', 0.70), 'y': body.get('y', 0.14),
            'w': body.get('w', 0.26), 'h': body.get('h', 0.30),
            'ttl': body.get('ttl', 25),
        }

        try:
            async with aiohttp.ClientSession() as session:
                if kind == 'video':
                    result = await media.video(session, prompt)
                else:
                    result = await media.image(session, prompt, str(body.get('size') or '1024x768'))
        except Exception as exc:
            log.warning('生成失败：%s', exc)
            return web.json_response({'ok': False, 'message': f'生成失败：{exc}'})

        await hub.broadcast('media_show', url=result['url'], mediaKind=kind, **place)
        return web.json_response({'ok': True, 'url': result['url'], 'kind': kind,
                                  'name': result.get('name'), 'message': '已生成并贴到画面'})

    app.router.add_post('/api/media/generate', media_generate)

    async def media_show(request):
        """把已经生成过的素材重新贴上去（不重新生成，不花钱）。"""
        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        url = str((body or {}).get('url') or '').strip()
        if not url.startswith('/overlay/media/'):
            return web.json_response({'ok': False, 'message': '素材地址不合法'})
        place = {
            'x': body.get('x', 0.70), 'y': body.get('y', 0.14),
            'w': body.get('w', 0.26), 'h': body.get('h', 0.30),
            'ttl': body.get('ttl', 25),
        }
        kind = 'video' if url.lower().endswith(('.mp4', '.webm')) else 'image'
        await hub.broadcast('media_show', url=url, mediaKind=kind, **place)
        return web.json_response({'ok': True, 'message': '已贴上画面'})

    app.router.add_post('/api/media/show', media_show)

    async def media_hide(request):
        if not _same_origin(request):
            raise web.HTTPForbidden()
        await hub.broadcast('media_hide')
        return web.json_response({'ok': True})

    app.router.add_post('/api/media/hide', media_hide)

    async def media_list(request):
        """已生成的素材，按时间倒序，供界面重新贴或清空。"""
        if media is None:
            return web.json_response({'ok': True, 'items': []})
        def _scan():
            items = []
            for p in sorted(media.out.glob('*'), key=lambda x: x.stat().st_mtime, reverse=True)[:40]:
                if p.suffix.lower() not in ('.png', '.jpg', '.jpeg', '.mp4', '.webm'):
                    continue
                items.append({'url': f'/overlay/media/{p.name}', 'name': p.name,
                              'kind': 'video' if p.suffix.lower() in ('.mp4', '.webm') else 'image',
                              'size': p.stat().st_size, 'mtime': int(p.stat().st_mtime)})
            return items
        items = await asyncio.get_running_loop().run_in_executor(None, _scan)
        return web.json_response({'ok': True, 'items': items})

    app.router.add_get('/api/media/list', media_list)

    async def games_config(request):
        """多游戏配置：读/写游戏列表和当前选中的游戏。"""
        from .games import GameStore, KINDS
        store = GameStore(ROOT / 'games.json')

        if request.method == 'GET':
            data = store.read()
            return web.json_response({'ok': True, 'kinds': KINDS, **data})

        if not _same_origin(request):
            raise web.HTTPForbidden()
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        result = await asyncio.get_running_loop().run_in_executor(None, store.write, body)
        return web.json_response(result)

    app.router.add_get('/api/games', games_config)
    app.router.add_post('/api/games', games_config)

    async def fake_chat(request):
        # 只有 --manual-chat 测试模式才注册：控制页手动模拟弹幕/进场/礼物，走和真弹幕一样的过滤。
        if request.headers.get('Origin') != f'{request.scheme}://{request.host}':
            raise web.HTTPForbidden()
        try:
            body = await request.json()
            name, text, kind = str(body['name'])[:24].strip() or '测试观众', str(body.get('text', ''))[:200], body.get('kind')
        except (ValueError, KeyError, TypeError, AttributeError):
            raise web.HTTPBadRequest()
        if kind not in ('danmaku', 'enter', 'gift'):
            raise web.HTTPBadRequest()
        text = {'enter': '来到直播间', 'gift': f'送出 {text or "小花花"} × 1'}.get(kind, text)
        if not text:
            raise web.HTTPBadRequest()
        uid = str(zlib.crc32(name.encode('utf-8')) % 10**8 + 1)  # 同一个昵称就是同一个人，方便测熟人
        try:
            test_chat.put_nowait({'id': uuid.uuid4().hex, 'kind': kind, 'uid': uid, 'name': name, 'text': text,
                                  'medal': {}, 'time': time.time()})
        except asyncio.QueueFull:
            raise web.HTTPServiceUnavailable()
        return web.json_response({'ok': True})
    if test_chat is not None:
        app.router.add_post('/api/test-chat', fake_chat)
        hub.status['manual_chat'] = True

    async def shutdown(app):
        await asyncio.gather(*(p.ws.close(code=1001, message=b'Host shutting down') for p in list(hub.peers.values())))
    app.on_shutdown.append(shutdown)
    return app
