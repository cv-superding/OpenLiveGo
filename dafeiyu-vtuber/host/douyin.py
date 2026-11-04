"""抖音直播弹幕接入（只读）。

基于 vendored 的 DouyinLiveWebFetcher（AGPL-3.0，见 vendor/douyin_live/LICENSE）。
上游是同步的 requests + websocket-client，这里包一层：抓取在后台线程跑，
消息通过 call_soon_threadsafe 丢进 asyncio 队列，对外接口与 host/bilibili.py 完全一致。

房间解析走 host/douyin_room.py（解析直播页，不碰需要 a_bogus 的 enter 接口）。
抖音必须直连，走代理会被风控，所以强制 session.trust_env = False。
"""
import asyncio
import gzip
import logging
import re
import sys
import threading
import time
import uuid

from .config import ROOT
from .douyin_room import DouyinOffline, DouyinUnavailable, resolve_room

sys.path.insert(0, str(ROOT / 'vendor'))

import websocket  # noqa: E402
from douyin_live.douyin_pb.douyin import PushFrame, Response  # noqa: E402
from douyin_live.fetcher import (  # noqa: E402
    ChatMessage, ControlMessage, DouyinLiveWebFetcher, EmojiChatMessage, GiftMessage, LikeMessage,
    MemberMessage, RoomUserSeqMessage, SocialMessage,
)

log = logging.getLogger('host.douyin')

MAX_COMBO_KEYS = 2000
# 连击礼物等不到 repeat_end 时的兜底：这么久没有新帧就当连击结束
COMBO_IDLE_SECONDS = 15.0
# 点赞少于这么多就先攒着，别为 2 个赞单独占一条台词
LIKE_MIN_COUNT = 5
# 抖音关注消息的 action 值
SOCIAL_FOLLOW = 1


def _avatar(user):
    try:
        urls = getattr(getattr(user, 'avatar_thumb', None), 'url_list', None) or []
        return urls[0] if urls else ''
    except (AttributeError, TypeError, IndexError):
        return ''


def _medal(user):
    """抖音粉丝团等级。User.fans_club.data 里带团名和等级，B站叫「粉丝勋章」。"""
    try:
        data = getattr(getattr(user, 'fans_club', None), 'data', None)
        name = str(getattr(data, 'club_name', '') or '')
        level = int(getattr(data, 'level', 0) or 0)
    except (AttributeError, TypeError, ValueError):
        return {'name': '', 'level': 0}
    return {'name': name, 'level': max(0, level)}


def _to_count(raw):
    """把 "1.2万" / "12345" / 12345 归一成整数。认不出返回 0。"""
    text = str(raw or '').strip()
    if not text:
        return 0
    match = re.match(r'^([\d.]+)\s*(万|w|W|亿)?', text)
    if not match:
        return 0
    try:
        value = float(match.group(1))
    except ValueError:
        return 0
    unit = match.group(2)
    if unit in ('万', 'w', 'W'):
        value *= 10000
    elif unit == '亿':
        value *= 100000000
    return int(value)


def _msg_id(message):
    try:
        value = getattr(getattr(message, 'common', None), 'msg_id', None)
        return str(value) if value else None
    except (AttributeError, TypeError):
        return None


class Bridge(DouyinLiveWebFetcher):
    """把上游的 print 回调改成结构化事件。"""

    def __init__(self, live_id, loop, queue, cookie='', resolved=None, like_seconds=180):
        super().__init__(live_id)
        # 抖音直连，不吃环境里的 HTTP_PROXY
        self.session.trust_env = False
        # 直播页对没有 UA 的请求直接返回空 body（200 但长度 0），必须带上
        self.session.headers.update({'User-Agent': self.user_agent})
        self.loop = loop
        self.queue = queue
        self.last_message = 0.0
        self.connected_at = 0.0
        self.closed = False
        self._resolved = resolved
        self._combos = {}
        # 点赞按窗口聚合：抖音点赞是每秒好几条的高频消息，逐条播报会把台词队列冲爆
        self.like_seconds = max(0, int(like_seconds or 0))
        self.viewers = 0
        self._likes = 0
        self._like_users = set()
        self._last_like_flush = time.monotonic()
        # 连击礼物待播报：等 repeat_end 或超时兜底，避免「送出 X × 1」刷屏
        self._combo_pending = {}
        if cookie:
            for pair in cookie.split(';'):
                if '=' in pair:
                    key, value = pair.strip().split('=', 1)
                    if key and value:
                        self.session.cookies.set(key, value, domain='.douyin.com')

    # ---------- 房间解析 ----------

    @property
    def room_id(self):
        # 覆盖上游的「请求页面 + 正则」实现：支持链接/短链，并区分没开播与认不出
        if self._resolved is None:
            raw = str(self.live_id or '').strip()
            # 外显房间号（web_rid，就是 live.douyin.com/<这串数字>）和内部 room_id
            # 都是 19 位纯数字，长得一模一样，靠位数区分不了。
            # 之前这里对 19 位数字直接短路返回，结果拿 web_rid 去连 WebSocket：
            # 连接能建立、心跳正常，但订阅的是个空房间，一条弹幕都收不到。
            # 所以一律走页面解析拿真正的 room_id，解析不了才退回原值兜底。
            try:
                self._resolved = resolve_room(self.session, raw)
            except DouyinOffline:
                raise
            except Exception as error:
                log.warning('Douyin resolve failed, fallback to raw id: %s', type(error).__name__)
                self._resolved = raw
        return self._resolved

    def resolve(self):
        return self.room_id

    # ---------- 出队 ----------

    def _offer(self, item):
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def _emit(self, kind, text, user=None, ident=None):
        item = {
            'id': str(ident or uuid.uuid4().hex), 'kind': kind,
            'uid': str(getattr(user, 'id', '') or ''),
            'name': getattr(user, 'nick_name', '') or '观众',
            'avatar': _avatar(user),
            'medal': _medal(user),
            'time': time.time(), 'text': text,
        }
        self._push(item)

    def _push(self, item):
        """统一出口：更新活跃时间并投递到 asyncio 队列（停播后 loop 可能已关闭）。"""
        self.last_message = time.monotonic()
        try:
            self.loop.call_soon_threadsafe(self._offer, item)
        except (RuntimeError, AttributeError):  # 事件循环已关闭 / 探测模式没有 loop
            pass

    def _emit_control(self, kind):
        self._push({'kind': kind})

    # ---------- 收包 ----------

    def _wsOnMessage(self, ws, message):
        """覆盖上游实现：加 gzip 判断（上游无条件解压，非 gzip 帧会直接抛异常）。"""
        try:
            frame = PushFrame().parse(message)
            if not frame.payload:
                return
            payload = gzip.decompress(frame.payload) if frame.payload[:2] == b'\x1f\x8b' else frame.payload
            response = Response().parse(payload)
            if not getattr(self, '_frame_seen', False):
                # 只记一次：确认连接建立后到底有没有数据帧进来。
                # 协议参数（cursor / signature）一旦被抖音判旧，表现就是「连上了但永远不推」，
                # 没有这条日志就只能靠猜。
                self._frame_seen = True
                log.info('Douyin first frame received (%s messages)', len(response.messages_list))
            if response.need_ack:
                ack = PushFrame(log_id=frame.log_id, payload_type='ack',
                                payload=response.internal_ext.encode('utf-8')).SerializeToString()
                ws.send(ack, websocket.ABNF.OPCODE_BINARY)
            for item in response.messages_list:
                # 记录抖音实际推了哪些消息类型（每种只记一次）。
                # 如果弹幕收不到，这行日志能立刻区分是「抖音没推聊天消息」
                # 还是「推了但方法名变了、下面这张表没匹配上」。
                seen = self.__dict__.setdefault('_methods_seen', set())
                if item.method not in seen and len(seen) < 40:
                    seen.add(item.method)
                    log.info('Douyin method seen: %s', item.method)
                handler = {
                    'WebcastChatMessage': self._parseChatMsg,
                    'WebcastEmojiChatMessage': self._parseEmojiChatMsg,
                    'WebcastGiftMessage': self._parseGiftMsg,
                    'WebcastMemberMessage': self._parseMemberMsg,
                    'WebcastLikeMessage': self._parseLikeMsg,
                    'WebcastSocialMessage': self._parseSocialMsg,
                    'WebcastRoomUserSeqMessage': self._parseRoomUserSeqMsg,
                    'WebcastControlMessage': self._parseControlMsg,
                }.get(item.method)
                if handler:
                    try:
                        handler(item.payload)
                    except Exception as error:  # 单条消息坏掉不能拖垮整条连接
                        log.debug('Douyin message parse failed (%s): %s', item.method, type(error).__name__)
        except Exception as error:
            log.warning('Douyin frame dropped: %s', type(error).__name__)

    # ---------- 上游回调 ----------

    def _wsOnOpen(self, ws):
        self.connected_at = time.monotonic()
        log.info('Douyin websocket connected (room %s)', self.live_id)
        threading.Thread(target=self._sendHeartbeat, daemon=True).start()

    def _wsOnError(self, ws, error):
        log.warning('Douyin websocket error: %s', error)

    def _wsOnClose(self, ws, *args):
        self.closed = True
        log.info('Douyin websocket closed')

    # ---------- 消息解析 ----------

    def _parseChatMsg(self, payload):
        message = ChatMessage().parse(payload)
        # 前几条弹幕记下来：用来区分「抖音没推聊天消息」和「推了但被下游过滤」
        logged = getattr(self, '_chat_logged', 0)
        if logged < 5:
            self._chat_logged = logged + 1
            log.info('Douyin chat #%s from %s: %s', logged + 1,
                     getattr(message.user, 'nick_name', '?'), (message.content or '')[:40])
        self._emit('danmaku', message.content, message.user, _msg_id(message))

    def _parseEmojiChatMsg(self, payload):
        message = EmojiChatMessage().parse(payload)
        text = message.default_content or ''
        self._emit('danmaku', f'[表情] {text}'.strip(), message.user, _msg_id(message))

    def _parseGiftMsg(self, payload):
        message = GiftMessage().parse(payload)
        gift = getattr(message, 'gift', None)
        name = getattr(gift, 'name', '') or '礼物'
        count = message.repeat_count or message.combo_count or message.group_count or 1
        group = str(getattr(message, 'group_id', '') or '')
        uid = str(getattr(message.user, 'id', '') or '')
        combo = bool(getattr(gift, 'combo', False)) and group not in ('', '0')
        if not combo:
            self._emit('gift', f'送出 {name} × {count}', message.user, _msg_id(message))
            return
        # 连击礼物会连发多条、每条都带累计值。逐条报会把「送出 X × 1/2/3」念成好几句，
        # 所以先攒着，等 repeat_end 再一次性报总量；repeat_end 丢了就靠心跳线程超时兜底。
        key = (uid, str(message.gift_id or name), group)
        entry = self._combo_pending.get(key) or {'count': 0, 'at': 0.0}
        entry.update(count=max(entry['count'], count), at=time.monotonic(),
                     name=name, user=message.user, ident=_msg_id(message))
        self._combo_pending[key] = entry
        if len(self._combo_pending) > MAX_COMBO_KEYS:
            oldest = min(self._combo_pending, key=lambda k: self._combo_pending[k]['at'])
            self._flush_combo(oldest)
        if getattr(message, 'repeat_end', 0):
            self._flush_combo(key)

    def _flush_combo(self, key):
        entry = self._combo_pending.pop(key, None)
        if not entry or entry['count'] <= 0:
            return
        self._emit('gift', f'送出 {entry["name"]} × {entry["count"]}', entry['user'], entry['ident'])

    def _flush_stale_combos(self):
        cutoff = time.monotonic() - COMBO_IDLE_SECONDS
        for key in [k for k, v in self._combo_pending.items() if v['at'] < cutoff]:
            self._flush_combo(key)

    def _parseLikeMsg(self, payload):
        """点赞：只累计不给上一条，按 like_seconds 窗口汇总成一条，避免冲爆台词队列。"""
        message = LikeMessage().parse(payload)
        self._likes += max(1, message.count or 1)
        uid = str(getattr(message.user, 'id', '') or '')
        if uid:
            self._like_users.add(uid)
        self.last_message = time.monotonic()
        if self.like_seconds and time.monotonic() - self._last_like_flush >= self.like_seconds:
            self._flush_likes()

    def _flush_likes(self, force=False):
        # 数量太少就先攒着（窗口指针不动），等下个窗口凑够再一起报
        if self._likes < LIKE_MIN_COUNT and not force:
            return
        count, people = self._likes, len(self._like_users)
        self._likes, self._like_users = 0, set()
        self._last_like_flush = time.monotonic()
        if count <= 0:
            return
        text = f'连点了 {count} 个赞' + (f'（{people} 人）' if people > 1 else '')
        self._push({'id': f'like-{int(time.time() * 1000)}', 'kind': 'like', 'uid': '',
                    'name': '观众', 'avatar': '', 'medal': {'name': '', 'level': 0},
                    'time': time.time(), 'text': text})

    def _parseSocialMsg(self, payload):
        """关注等社交动作。抖音的 action=1 是关注，其余（分享等）忽略。"""
        message = SocialMessage().parse(payload)
        if getattr(message, 'action', 0) != SOCIAL_FOLLOW:
            return
        self._emit('follow', '关注了主播', message.user, _msg_id(message))

    def _parseRoomUserSeqMsg(self, payload):
        """在线人数：不投队列（不是台词），只更新 self.viewers 供状态卡读。"""
        message = RoomUserSeqMessage().parse(payload)
        for field in ('online_user_for_anchor', 'total_str', 'total_user', 'total'):
            value = _to_count(getattr(message, field, None))
            if value > 0:
                self.viewers = value
                break
        self.last_message = time.monotonic()

    def _parseMemberMsg(self, payload):
        message = MemberMessage().parse(payload)
        self._emit('enter', '来到直播间', message.user, _msg_id(message))

    def _parseControlMsg(self, payload):
        message = ControlMessage().parse(payload)
        if message.status == 3:
            self._emit_control('offline')
            self.stop()

    # 上游这些回调只会 print 一大坨（排行榜单条上千字符），全部静音。
    def _parseFansclubMsg(self, payload):
        pass

    def _parseRoomMsg(self, payload):
        pass

    def _parseRoomStatsMsg(self, payload):
        pass

    def _parseRankMsg(self, payload):
        pass

    def _parseRoomStreamAdaptationMsg(self, payload):
        pass

    def _sendHeartbeat(self):
        while True:
            try:
                heartbeat = PushFrame(payload_type='hb').SerializeToString()
                self.ws.send(heartbeat, websocket.ABNF.OPCODE_PING)
            except Exception:
                break
            # 顺带做两件定时活：连击礼物超时兜底、点赞窗口到点汇总。
            try:
                self._flush_stale_combos()
                if (self.like_seconds and self._likes
                        and time.monotonic() - self._last_like_flush >= self.like_seconds):
                    self._flush_likes()
            except Exception:
                pass
            time.sleep(5)


def _cookie(secrets):
    return (secrets.get('DOUYIN_COOKIE') or '').strip()


async def room_live(session, secrets):
    """只读查询直播间是否在播：True/False，查不到返回 None。"""
    raw = (secrets.get('DOUYIN_ROOM_ID') or '').strip()
    if not raw:
        return None
    cookie = _cookie(secrets)

    def probe():
        bridge = Bridge(raw, None, None, cookie=cookie)
        try:
            bridge.resolve()
            return True
        except DouyinOffline:
            return False
        except (DouyinUnavailable, OSError, ValueError, KeyError, TypeError):
            return None
        finally:
            try:
                bridge.session.close()
            except Exception:
                pass

    try:
        return await asyncio.get_running_loop().run_in_executor(None, probe)
    except (OSError, ValueError, TypeError):
        return None


async def listen(secrets, config, queue, hub, proxy=True):
    """长驻协程：解析房间 → 连弹幕 → 断了按指数退避重连。"""
    raw = (secrets.get('DOUYIN_ROOM_ID') or '').strip()
    if not raw:
        await hub.status_update(bilibili='disabled')
        log.warning('Douyin disabled: set DOUYIN_ROOM_ID in .env')
        return
    cookie = _cookie(secrets)
    like_seconds = config.get('like_seconds', 180)
    loop = asyncio.get_running_loop()
    attempt = 0
    await hub.status_update(platform='douyin', viewers=0)
    while True:
        bridge = Bridge(raw, loop, queue, cookie=cookie, like_seconds=like_seconds)
        await hub.status_update(bilibili='connecting')
        try:
            await loop.run_in_executor(None, bridge.resolve)
        except DouyinOffline:
            await hub.status_update(bilibili='offline')
            log.info('Douyin room not live yet; retrying')
            attempt = 0
            await asyncio.sleep(config['reconnect_seconds'])
            continue
        except DouyinUnavailable as error:
            await hub.status_update(bilibili='disabled')
            log.warning('Douyin room unavailable: %s', error)
            await asyncio.sleep(config['reconnect_seconds'])
            continue
        except Exception as error:
            log.warning('Douyin resolve failed: %s', type(error).__name__)
            await asyncio.sleep(config['reconnect_seconds'])
            continue

        thread = threading.Thread(target=_run_bridge, args=(bridge,), daemon=True)
        thread.start()
        try:
            while thread.is_alive():
                await asyncio.sleep(5)
                last = max(bridge.last_message, bridge.connected_at)
                idle = time.monotonic() - last if last else 0
                fresh = last and idle < config['heartbeat_stale_seconds']
                if not fresh:
                    # 抖音的 WebSocket 会「静默死亡」：TCP 没断、心跳照发，但服务器
                    # 不再推任何消息（连在线人数都不推）。原来这里只把状态标成
                    # reconnecting 却不重建连接，于是弹幕从此永久丢失、界面还显示
                    # 「重连中」。必须主动断开让下面的重连逻辑接管。
                    log.warning('Douyin silent for %.0fs, forcing reconnect', idle)
                    try:
                        bridge.stop()
                    except Exception:
                        pass
                    break
                await hub.status_update(bilibili='connected', viewers=bridge.viewers)
        finally:
            try:
                bridge.stop()
            except Exception:
                pass
            try:
                await hub.status_update(viewers=0)
            except Exception:
                pass

        attempt += 1
        delay = min(60, config['reconnect_seconds'] * (2 ** min(attempt, 4)))
        log.info('Douyin reconnecting in %ss (attempt %s)', delay, attempt)
        await asyncio.sleep(delay)


def _run_bridge(bridge):
    try:
        bridge.start()
    except Exception as error:  # 上游会抛各种 requests/websocket 异常
        log.warning('Douyin bridge stopped: %s', type(error).__name__)
