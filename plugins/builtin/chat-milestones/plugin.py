"""Count bounded-TTL-deduplicated chat events, not viewers or spending.

SPDX-License-Identifier: MIT
Receiving an event commits its count; only successful offers commit notification
cooldown. A rejected/raising offer leaves the current notification retryable.
"""
from collections import OrderedDict
import time

MILESTONES = (25, 100, 250, 500, 1000)
DEDUP_TTL_SECONDS = 600
MAX_MESSAGE_IDS = 4096
MAX_ID_LENGTH = 256
WINDOW_SECONDS = 120
COOLDOWN_SECONDS = 300
RETRY_SECONDS = 30
TOPIC_TTL_SECONDS = 60


def setup(ctx):
    active = False
    session = 0
    received = 0
    messages = OrderedDict()
    pending = None
    last_accepted = float('-inf')
    retry_at = float('-inf')
    attempt = 0

    def prune(at):
        while messages and next(iter(messages.values())) <= at:
            messages.popitem(last=False)

    def on_stream_start(source, ctx):
        nonlocal active, session, received, pending, retry_at
        if active:
            return
        active = True
        session += 1
        received = 0
        messages.clear()
        pending = None
        retry_at = float('-inf')

    def on_stream_end(source, ctx):
        nonlocal active, pending
        active = False
        pending = None
        messages.clear()

    def on_danmaku(item, ctx):
        nonlocal received, pending
        if not active or received >= MILESTONES[-1] or not isinstance(item, dict):
            return
        if item.get('kind') != 'danmaku':
            return
        text = item.get('text')
        raw_id = item.get('id')
        if not isinstance(text, str) or not text.strip() or type(raw_id) not in (str, int):
            return
        message_id = str(raw_id).strip()
        if not message_id or len(message_id) > MAX_ID_LENGTH:
            return
        at = time.monotonic()
        prune(at)
        if message_id in messages or len(messages) >= MAX_MESSAGE_IDS:
            return
        # Fail closed when full: do not evict an unexpired replay protection key.
        messages[message_id] = at + DEDUP_TTL_SECONDS
        received += 1
        if received in MILESTONES:
            # A burst replaces one pending milestone, never builds a second queue.
            pending = (received, at + WINDOW_SECONDS)

    def on_tick(now, ctx):
        nonlocal pending, last_accepted, retry_at, attempt
        if not active:
            return
        at = time.monotonic()
        prune(at)
        if pending is None:
            return
        milestone, expires = pending
        if at >= expires:
            pending = None
            return
        if at < retry_at or at - last_accepted < COOLDOWN_SECONDS:
            return
        attempt += 1
        retry_at = at + RETRY_SECONDS
        accepted = ctx.offer(
            f'本场直播收到的弹幕在消息 ID 限时去重后达到了 {milestone} 条。'
            '用当前人设简短感谢大家聊天；只说一句，不把条数说成人数，'
            '不邀请刷屏，也不引导消费。',
            kind='plugin', priority=75,
            key=f'chat-milestones:{session}:{milestone}:{attempt}',
            ttl=min(TOPIC_TTL_SECONDS, expires - at),
        )
        if accepted:
            pending = None
            last_accepted = at

    return {'on_stream_start': on_stream_start, 'on_stream_end': on_stream_end,
            'on_tick': on_tick, 'on_danmaku': on_danmaku}
