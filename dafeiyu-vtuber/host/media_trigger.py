"""从弹幕里识别「帮我生成」请求，生成后贴到画面。

设计上的取舍：
  - 只认**句首**触发词。中间出现"画"字太容易误判（"我画了个图"），
    句首命中率低但准确，宁可少接几条也不要在正常聊天时乱调接口。
  - 生成是异步的：视频要一两分钟，绝不能卡住弹幕处理。
  - 双重限流：全局 + 单人。否则一个人刷十条就把配额烧光了。
"""

from __future__ import annotations

import asyncio
import logging

log = logging.getLogger('host.media')

# 句首触发词。越靠前越优先匹配。
# 故意不收单字「画」——"画质真好""画风不错"都会误判。
TRIGGERS = (
    '帮我画', '帮我生成',
    '画：', '画:', '画 ',
    '画一', '画个', '画张', '画只', '画条',
    '生成一', '生成个',
    '来张', '来个图', '求画',
)

MAX_PROMPT = 60        # 太长的多半是在聊天，不是在点单
# 单字也收：「画个龙」剩下的「龙」完全能出图，卡在 2 会白白漏掉这类短指令
MIN_PROMPT = 1


def pick_prompt(text: str) -> str:
    """判断这条弹幕是不是生成请求；是就返回要画的内容，否则返回空串。"""
    raw = (text or '').strip()
    if not raw:
        return ''
    for trigger in TRIGGERS:
        if raw.startswith(trigger):
            body = raw[len(trigger):].strip(' ：:，,。！!~、')
            # 这里不能再 lstrip 量词：「画一只猫」剩「只猫」还要留着当提示词，
            # 剥掉就只剩「猫」一个字，直接低于下限被丢掉。
            if MIN_PROMPT <= len(body) <= MAX_PROMPT:
                return body
            return ''
    return ''


class MediaTrigger:
    def __init__(self, media, hub, scheduler, gap=150.0, user_gap=600.0):
        self.media = media
        self.hub = hub
        self.scheduler = scheduler
        self.gap = gap              # 全局最小间隔（秒）
        self.user_gap = user_gap    # 同一个人的最小间隔
        self.last_at = 0.0
        self.users = {}
        self.clock = None

    def _now(self) -> float:
        return asyncio.get_running_loop().time()

    def hit(self, name: str, text: str) -> str:
        """命中返回提示词。这里只做判断，不触发生成。"""
        prompt = pick_prompt(text)
        if not prompt:
            return ''
        if self.media is None or not getattr(self.media, 'enabled', False):
            return ''
        now = self._now()
        if now - self.last_at < self.gap:
            return ''
        if now - self.users.get(name, 0.0) < self.user_gap:
            return ''
        return prompt

    def accept(self, name: str, text: str) -> bool:
        """命中就登记并排一个后台生成任务，立刻返回。"""
        prompt = self.hit(name, text)
        if not prompt:
            return False
        now = self._now()
        self.last_at = now
        self.users[name] = now
        # 人数不会太多，顺手清一下过期记录
        if len(self.users) > 500:
            self.users = {k: v for k, v in self.users.items() if now - v < self.user_gap}
        asyncio.create_task(self._run(name, prompt))
        return True

    async def _run(self, name: str, prompt: str):
        import aiohttp
        # 先应一声，别让人干等
        self.scheduler.offer(f'{name} 让我画「{prompt}」，我先记下了。', 'chat', 40,
                             f'draw-ack:{name}:{prompt[:12]}', ttl=20)
        try:
            async with aiohttp.ClientSession() as session:
                result = await self.media.image(session, prompt)
        except Exception as exc:
            log.warning('弹幕点单生成失败：%s', exc)
            self.scheduler.offer(f'「{prompt}」这张没画成，等下再试。', 'chat', 45,
                                 f'draw-fail:{prompt[:12]}', ttl=15)
            return
        await self.hub.broadcast('media_show', url=result['url'], mediaKind='image',
                                 x=0.70, y=0.14, w=0.26, h=0.30, ttl=30)
        self.scheduler.offer(f'{name} 要的那张画好了，看看像不像。', 'chat', 35,
                             f'draw-done:{name}:{prompt[:12]}', ttl=25)
