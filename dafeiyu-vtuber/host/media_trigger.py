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

# 句首触发词。越靠前越优先匹配。视频必须排在「帮我生成」前面，
# 否则「帮我生成视频」会先被当成图片请求。
# 故意不收单字「画」——"画质真好""画风不错"都会误判。
IMAGE_TRIGGERS = (
    '帮我画', '帮我生成',
    '画：', '画:', '画 ',
    '画一', '画个', '画张', '画只', '画条',
    '生成一', '生成个',
    '来张', '来个图', '求画',
)
VIDEO_TRIGGERS = (
    '帮我生成视频', '帮我拍', '生成视频', '生成一段视频', '来段视频', '视频：', '视频:', '视频 ',
)
# 弹幕里写在描述前面的格式词；没有就跟随当前 OBS 画布方向（横屏/竖屏）。
VIDEO_FORMATS = {
    '竖屏': (720, 1280),
    '9:16': (720, 1280),
    '横屏': (1280, 720),
    '16:9': (1280, 720),
    '方形': (1024, 1024),
    '正方形': (1024, 1024),
    '1:1': (1024, 1024),
}

MAX_PROMPT = 60        # 太长的多半是在聊天，不是在点单
# 单字也收：「画个龙」剩下的「龙」完全能出图，卡在 2 会白白漏掉这类短指令
MIN_PROMPT = 1


def _trim(body: str) -> str:
    return body.strip(' ：:，,。！!~、')


def _video_format(body: str, default_size) -> tuple[str, int, int]:
    for word, (width, height) in VIDEO_FORMATS.items():
        if body.startswith(word):
            return _trim(body[len(word):]), width, height
    width, height = default_size or (1280, 720)
    return body, int(width), int(height)


def pick_request(text: str, default_video_size=None) -> dict:
    """判断弹幕是不是生成请求。

    返回 {'kind': 'image'|'video', 'prompt': ..., 'width': ..., 'height': ...}；
    不是请求时返回空字典。
    """
    raw = (text or '').strip()
    if not raw:
        return {}
    for trigger in VIDEO_TRIGGERS:
        if raw.startswith(trigger):
            body, width, height = _video_format(_trim(raw[len(trigger):]), default_video_size)
            if MIN_PROMPT <= len(body) <= MAX_PROMPT:
                return {'kind': 'video', 'prompt': body, 'width': width, 'height': height}
            return {}
    for trigger in IMAGE_TRIGGERS:
        if raw.startswith(trigger):
            body = _trim(raw[len(trigger):])
            # 这里不能再 lstrip 量词：「画一只猫」剩「只猫」还要留着当提示词，
            # 剥掉就只剩「猫」一个字，直接低于下限被丢掉。
            if MIN_PROMPT <= len(body) <= MAX_PROMPT:
                return {'kind': 'image', 'prompt': body}
            return {}
    return {}


def pick_prompt(text: str) -> str:
    """兼容旧调用：只返回提示词。"""
    return pick_request(text).get('prompt', '')


class MediaTrigger:
    def __init__(self, media, hub, scheduler, gap=150.0, user_gap=600.0,
                 video_gap=300.0, video_user_gap=1200.0, default_video_size=None):
        self.media = media
        self.hub = hub
        self.scheduler = scheduler
        self.gap = gap              # 全局最小间隔（秒）
        self.user_gap = user_gap    # 同一个人的最小间隔
        self.video_gap = video_gap
        self.video_user_gap = video_user_gap
        self.default_video_size = default_video_size or (1280, 720)
        self.last_at = 0.0
        self.video_last_at = 0.0
        self.users = {}
        self.video_users = {}
        self.clock = None

    def _now(self) -> float:
        return asyncio.get_running_loop().time()

    def hit(self, name: str, text: str) -> dict:
        """命中返回请求信息。这里只做判断，不触发生成。"""
        request = pick_request(text, self.default_video_size)
        if not request:
            return {}
        if self.media is None or not getattr(self.media, 'enabled', False):
            return {}
        now = self._now()
        if request['kind'] == 'video':
            if now - self.video_last_at < self.video_gap:
                return {}
            if now - self.video_users.get(name, 0.0) < self.video_user_gap:
                return {}
        else:
            if now - self.last_at < self.gap:
                return {}
            if now - self.users.get(name, 0.0) < self.user_gap:
                return {}
        return request

    def accept(self, name: str, text: str) -> bool:
        """命中就登记并排一个后台生成任务，立刻返回。"""
        request = self.hit(name, text)
        if not request:
            return False
        now = self._now()
        if request['kind'] == 'video':
            self.video_last_at = now
            self.video_users[name] = now
            if len(self.video_users) > 500:
                self.video_users = {k: v for k, v in self.video_users.items() if now - v < self.video_user_gap}
        else:
            self.last_at = now
            self.users[name] = now
            # 人数不会太多，顺手清一下过期记录
            if len(self.users) > 500:
                self.users = {k: v for k, v in self.users.items() if now - v < self.user_gap}
        asyncio.create_task(self._run(name, request))
        return True

    def _place(self, request=None):
        """按画布方向和视频比例摆放，避免竖屏视频被塞进横屏框里裁掉。"""
        request = request or {}
        if request.get('kind') != 'video':
            return {'x': 0.70, 'y': 0.14, 'w': 0.26, 'h': 0.30}
        canvas_w, canvas_h = self.default_video_size
        canvas_portrait = canvas_h > canvas_w
        width = request.get('width') or canvas_w
        height = request.get('height') or canvas_h
        if width == height:
            video_shape = 'square'
        else:
            video_shape = 'portrait' if height > width else 'landscape'
        if canvas_portrait:
            if video_shape == 'portrait':
                return {'x': 0.10, 'y': 0.12, 'w': 0.80, 'h': 0.80}
            if video_shape == 'square':
                return {'x': 0.24, 'y': 0.24, 'w': 0.52, 'h': 0.30}
            return {'x': 0.08, 'y': 0.30, 'w': 0.84, 'h': 0.27}
        if video_shape == 'portrait':
            return {'x': 0.37, 'y': 0.10, 'w': 0.26, 'h': 0.80}
        if video_shape == 'square':
            return {'x': 0.74, 'y': 0.12, 'w': 0.20, 'h': 0.36}
        return {'x': 0.70, 'y': 0.14, 'w': 0.26, 'h': 0.30}

    async def _run(self, name: str, request: dict):
        import aiohttp
        prompt, kind = request['prompt'], request['kind']
        noun = '视频' if kind == 'video' else '画'
        # 先应一声，别让人干等
        self.scheduler.offer(f'{name} 让我{"拍" if kind == "video" else "画"}「{prompt}」，我先记下了。', 'chat', 40,
                             f'draw-ack:{name}:{prompt[:12]}', ttl=20)
        try:
            from . import runtime_settings
            try:
                mode = runtime_settings.read()['network']['mode']
            except Exception:
                mode = 'system'
            async with aiohttp.ClientSession(trust_env=mode != 'direct') as session:
                if kind == 'video':
                    result = await self.media.video(session, prompt,
                                                    width=request.get('width', 1280),
                                                    height=request.get('height', 720))
                else:
                    result = await self.media.image(session, prompt)
        except Exception as exc:
            log.warning('弹幕点单生成失败：%s', exc)
            self.scheduler.offer(f'「{prompt}」这{"段" if kind == "video" else "张"}没生成成，等下再试。', 'chat', 45,
                                 f'draw-fail:{prompt[:12]}', ttl=15)
            return
        await self.hub.broadcast('media_show', url=result['url'], mediaKind=kind,
                                 ttl=30, **self._place(request))
        done = '一起看看。' if kind == 'video' else '看看像不像。'
        self.scheduler.offer(f'{name} 要的{noun}好了，{done}', 'chat', 35,
                             f'draw-done:{name}:{prompt[:12]}', ttl=25)
