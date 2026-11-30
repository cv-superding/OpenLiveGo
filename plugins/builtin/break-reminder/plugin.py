"""Low-frequency break reminders using host ticks, never a timer task.

SPDX-License-Identifier: MIT
Only the current due slot is considered; stale slots are never replayed.
"""
import time

INTERVAL_SECONDS = 2700
GRACE_SECONDS = 180
COOLDOWN_SECONDS = 1800
RETRY_SECONDS = 30
TOPIC_TTL_SECONDS = 60


def setup(ctx):
    started = None
    session = 0
    accepted_slot = 0
    last_accepted = float('-inf')
    retry_at = float('-inf')
    attempt = 0

    def on_stream_start(source, ctx):
        nonlocal started, session, accepted_slot, retry_at
        if started is not None:
            return
        started = time.monotonic()
        session += 1
        accepted_slot = 0
        retry_at = float('-inf')

    def on_stream_end(source, ctx):
        nonlocal started
        started = None

    def on_tick(now, ctx):
        nonlocal accepted_slot, last_accepted, retry_at, attempt
        if started is None:
            return
        at = time.monotonic()
        elapsed = at - started
        slot = int(elapsed // INTERVAL_SECONDS)
        if slot < 1 or slot <= accepted_slot:
            return
        remaining = started + slot * INTERVAL_SECONDS + GRACE_SECONDS - at
        if remaining <= 0 or at < retry_at or at - last_accepted < COOLDOWN_SECONDS:
            return
        attempt += 1
        retry_at = at + RETRY_SECONDS
        accepted = ctx.offer(
            '直播已经持续了一段时间。用当前人设简短提醒大家按自己的情况'
            '喝口水、看看远处或活动一下；只说一句，不做医疗建议。',
            kind='plugin', priority=70,
            key=f'break-reminder:{session}:{slot}:{attempt}',
            ttl=min(TOPIC_TTL_SECONDS, remaining),
        )
        if accepted:
            accepted_slot = slot
            last_accepted = at

    return {'on_stream_start': on_stream_start, 'on_stream_end': on_stream_end,
            'on_tick': on_tick}
