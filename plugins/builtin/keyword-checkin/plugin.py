"""打卡回应：只认几个明确的签到词，避免误触正常聊天。"""
KEYWORDS = ("打卡", "签到", "报到", "来了")


def on_danmaku(item, ctx):
    text = str(item.get("text") or "")
    if not any(word in text for word in KEYWORDS):
        return
    name = str(item.get("name") or "观众")
    uid = str(item.get("uid") or "")
    ctx.offer(
        f"观众 {name} 在弹幕里打卡/签到。用你的语气回应一下，叫出昵称，别太客套，一两句就够。",
        kind="chat",
        priority=30,
        key=f"checkin:{uid}:{item.get('id')}",
        ttl=30,
        reply_uid=uid,
        reply_names=(name,),
        reply_text=text[:200],
    )
