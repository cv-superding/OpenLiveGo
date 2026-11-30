"""Optional delayed welcome; duration clock and all state are instance-local.

SPDX-License-Identifier: MIT
Only ctx.offer is used; the host owns scheduling, queueing and playback.
"""
import time

DELAY_SECONDS = 30
WINDOW_SECONDS = 180
COOLDOWN_SECONDS = 300
RETRY_SECONDS = 30
TOPIC_TTL_SECONDS = 45


def setup(ctx):
    started = None
    session = 0
    offered = False
    last_accepted = float('-inf')
    retry_at = float('-inf')
    attempt = 0

    def on_stream_start(source, ctx):
        nonlocal started, session, offered, retry_at
        if started is not None:
            return
        started = time.monotonic()
        session += 1
        offered = False
        retry_at = float('-inf')

    def on_stream_end(source, ctx):
        nonlocal started
        started = None

    def on_tick(now, ctx):
        nonlocal offered, last_accepted, retry_at, attempt
        if started is None or offered:
            return
        at = time.monotonic()
        age = at - started
        if not DELAY_SECONDS <= age < WINDOW_SECONDS:
            return
        if at < retry_at or at - last_accepted < COOLDOWN_SECONDS:
            return
        # A rejected Scheduler.offer may already have reserved the previous key.
        # Record an attempt before calling, but commit delivery state only on True.
        attempt += 1
        retry_at = at + RETRY_SECONDS
        accepted = ctx.offer(
            '用当前人设简短欢迎刚进入直播间的大家，邀请轻松聊天；'
            '只说一句，不重复自我介绍，不引导消费。',
            kind='plugin', priority=65,
            key=f'stream-welcome:{session}:{attempt}',
            ttl=min(TOPIC_TTL_SECONDS, WINDOW_SECONDS - age),
        )
        if accepted:
            offered = True
            last_accepted = at

    return {'on_stream_start': on_stream_start, 'on_stream_end': on_stream_end,
            'on_tick': on_tick}
