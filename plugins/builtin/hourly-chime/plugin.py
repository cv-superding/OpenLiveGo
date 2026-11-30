"""整点报时：每次跨到新的整点，让大肥鱼说一句时间。"""
_last_hour = None


def on_stream_start(source, ctx):
    global _last_hour
    _last_hour = None


def on_tick(now, ctx):
    global _last_hour
    if now.minute != 0 or now.hour == _last_hour:
        return
    _last_hour = now.hour
    ctx.offer(
        f"现在是{now.hour}点整。用你的语气跟直播间说一句整点报时，顺口提醒大家喝水或活动一下；只说一两句。",
        kind="plugin",
        priority=60,
        key=f"hourly:{now:%Y-%m-%d-%H}",
        ttl=90,
    )
