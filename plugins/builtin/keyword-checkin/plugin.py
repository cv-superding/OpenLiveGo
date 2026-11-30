"""关键词打卡：按观众冷却，成功入队后才记录；缓存有期限和数量上限。"""
from collections import OrderedDict
from itertools import count
import time

KEYWORDS = ("打卡", "签到", "报到", "来了")
COOLDOWN_SECONDS = 60
DEDUP_TTL_SECONDS = 300
MAX_USERS = 4096
MAX_MESSAGE_IDS = 4096

_users = OrderedDict()
_messages = OrderedDict()
_sequence = count()


def _prune(cache, now, ttl, limit):
    while cache and (now - next(iter(cache.values())) >= ttl or len(cache) > limit):
        cache.popitem(last=False)


def on_danmaku(item, ctx):
    text = str(item.get("text") or "")
    if not any(word in text for word in KEYWORDS):
        return
    name = str(item.get("name") or "观众").strip() or "观众"
    uid = str(item.get("uid") if item.get("uid") is not None else "").strip()
    user = ("uid", uid) if uid else ("name", name)
    raw_id = item.get("id")
    message_id = str(raw_id) if raw_id is not None and str(raw_id) else None
    now = time.monotonic()
    _prune(_users, now, COOLDOWN_SECONDS, MAX_USERS)
    _prune(_messages, now, DEDUP_TTL_SECONDS, MAX_MESSAGE_IDS)
    if user in _users or (message_id is not None and message_id in _messages):
        return

    # 无 ID 时每次成功候选使用独立调度 key，不会永远撞上 ':None'。
    event_key = message_id if message_id is not None else f"local-{next(_sequence)}"
    accepted = ctx.offer(
        f"观众 {name} 在弹幕里打卡/签到。用你的语气回应一下，叫出昵称，别太客套，一两句就够。",
        kind="chat",
        priority=30,
        key=f"checkin:{user}:{event_key}",
        ttl=30,
        reply_uid=uid,
        reply_names=(name,),
        reply_text=text[:200],
    )
    if not accepted:
        return
    _users[user] = now
    if message_id is not None:
        _messages[message_id] = now
    _prune(_users, now, COOLDOWN_SECONDS, MAX_USERS)
    _prune(_messages, now, DEDUP_TTL_SECONDS, MAX_MESSAGE_IDS)
