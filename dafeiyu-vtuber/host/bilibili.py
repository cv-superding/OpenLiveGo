"""Pinned upstream blivedm 1.1.7, receive-only. No send-danmaku APIs."""
import asyncio
from http.cookies import SimpleCookie
import logging
import sys
import time
import uuid
import aiohttp
from yarl import URL
from .config import ROOT
from .ingress import ChatIngress  # 平台无关入口；保留旧导入路径兼容

sys.path.insert(0, str(ROOT / 'vendor'))
import blivedm  # noqa: E402

# Upstream logs entire unknown command payloads; disable those to protect user data.
logging.getLogger('blivedm').disabled = True


class Handler(blivedm.BaseHandler):
    def __init__(self, queue):
        self.queue = queue
        self.last_heartbeat = 0
        self.parse_errors = 0

    def handle(self, client, command):
        # 开播/下播信号：只取命令名，不读其他字段。
        cmd = command.get('cmd') if isinstance(command, dict) else None
        if cmd in ('LIVE', 'PREPARING'):
            try:
                self.queue.put_nowait({'kind': 'live' if cmd == 'LIVE' else 'offline'})
            except asyncio.QueueFull:
                pass
            return
        # Fail closed on format changes: do not dump raw commands or cookies.
        try:
            super().handle(client, command)
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            self.parse_errors += 1

    def emit(self, kind, message, text, ident=None):
        item = {
            'id': str(ident or uuid.uuid4().hex), 'kind': kind,
            'uid': str(getattr(message, 'uid', '')),
            'name': getattr(message, 'uname', '') or getattr(message, 'username', '') or '观众',
            'avatar': getattr(message, 'face', ''),
            'medal': {'name': getattr(message, 'medal_name', ''), 'level': getattr(message, 'medal_level', 0)},
            'time': time.time(), 'text': text,
        }
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def _on_heartbeat(self, client, message):
        self.last_heartbeat = time.monotonic()

    def _on_danmaku(self, client, message):
        self.emit('danmaku', message, message.msg)

    def _on_gift(self, client, message):
        self.emit('gift', message, f'送出 {message.gift_name} × {message.num}')

    def _on_super_chat(self, client, message):
        self.emit('sc', message, message.message, f'sc-{message.id}')

    def _on_super_chat_delete(self, client, message):
        try:
            self.queue.put_nowait({'kind': 'delete', 'ids': [f'sc-{i}' for i in message.ids]})
        except asyncio.QueueFull:
            pass

    def _on_buy_guard(self, client, message):
        self.emit('guard', message, '开通了大航海支持')

    def _on_interact_word_v2(self, client, message):
        if message.msg_type == 1:
            self.emit('enter', message, '来到直播间')


async def room_live(session, secrets):
    """只读查询直播间是否在播：True/False，查不到返回 None。"""
    room = secrets.get('BILI_ROOM_ID', '')
    if not room.isdigit():
        return None
    try:
        async with session.get('https://api.live.bilibili.com/room/v1/Room/get_info', params={'room_id': room},
                               timeout=aiohttp.ClientTimeout(total=10), allow_redirects=False) as r:
            data = await r.json(content_type=None)
        return data['data']['live_status'] == 1 if data.get('code') == 0 else None
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError):
        return None


async def listen(secrets, config, queue, hub, proxy=True):
    room = secrets.get('BILI_ROOM_ID', '')
    if not room.isdigit() or int(room) <= 0 or not secrets.get('BILI_SESSDATA'):
        await hub.status_update(bilibili='disabled')
        logging.getLogger('host.bili').warning('Bilibili disabled: set BILI_ROOM_ID and run QR login')
        return
    jar = aiohttp.CookieJar()
    cookies = SimpleCookie()
    for name, key in [('SESSDATA', 'BILI_SESSDATA'), ('bili_jct', 'BILI_JCT'), ('buvid3', 'BILI_BUVID3')]:
        if secrets.get(key):
            cookies[name] = secrets[key]
            cookies[name]['domain'] = '.bilibili.com'
            cookies[name]['path'] = '/'
            cookies[name]['secure'] = True
    jar.update_cookies(cookies, response_url=URL('https://www.bilibili.com/'))
    async with aiohttp.ClientSession(cookie_jar=jar, timeout=aiohttp.ClientTimeout(total=15), trust_env=proxy) as session:
        handler = Handler(queue)
        client = blivedm.BLiveClient(int(room), session=session)
        client.set_handler(handler)
        client.set_reconnect_policy(lambda retry, total: min(60, config['reconnect_seconds'] * (1 + retry)))
        await hub.status_update(platform='bilibili')
        await hub.status_update(bilibili='connecting')
        client.start()
        try:
            while True:
                await asyncio.sleep(5)
                fresh = handler.last_heartbeat and time.monotonic() - handler.last_heartbeat < config['heartbeat_stale_seconds']
                await hub.status_update(bilibili='connected' if fresh else 'reconnecting')
                if not client.is_running:
                    client.start()
        finally:
            await client.stop_and_close()
