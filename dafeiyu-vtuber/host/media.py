"""Agnes 图片/视频生成：调用接口、下载到本地、按配置去掉水印。

为什么落盘而不是直接用返回的 URL：
  1. 生成结果的链接有有效期，直播回放或重贴时要还能用
  2. 水印要在本地处理
  3. 贴图层和 OBS 都从本机的 `/overlay/media/` 取，不依赖外网
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path

import aiohttp

log = logging.getLogger('host.media')

DEFAULT_BASE = 'https://apihub.agnes-ai.com'
VIDEO_TIMEOUT = 240          # 视频是异步任务，留给它足够的出片时间
POLL_INTERVAL = 5.0


class MediaError(Exception):
    pass


def _pick_url(body: dict) -> str:
    """从各家可能的返回结构里捞出媒体地址。"""
    if not isinstance(body, dict):
        return ''
    # OpenAI 兼容的图片结构
    for item in body.get('data') or []:
        if isinstance(item, dict) and isinstance(item.get('url'), str):
            return item['url']
    # 视频任务结构
    if body.get('status') == 'completed' or body.get('video_url') or body.get('url'):
        for key in ('video_url', 'url', 'remixed_from_video_id'):
            value = body.get(key)
            if isinstance(value, str) and value.startswith('http'):
                return value
    return ''


class MediaGen:
    def __init__(self, secrets: dict, out_dir: Path):
        self.key = (secrets.get('AGNES_API_KEY') or '').strip()
        self.base = (secrets.get('AGNES_BASE_URL') or DEFAULT_BASE).strip().rstrip('/')
        self.image_model = (secrets.get('AGNES_IMAGE_MODEL') or 'agnes-image-2.1-flash').strip()
        self.video_model = (secrets.get('AGNES_VIDEO_MODEL') or 'agnes-video-v2.0').strip()
        self.crop = (secrets.get('AGNES_WATERMARK_CROP') or '').strip()
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    async def _request(self, session, method: str, path: str, payload=None, timeout=180):
        if not self.key:
            raise MediaError('还没填 Agnes API Key，去设置页的「生成模型」里填')
        headers = {'Authorization': 'Bearer ' + self.key}
        if payload is not None:
            headers['Content-Type'] = 'application/json'
        async with session.request(
            method, self.base + path, headers=headers, json=payload,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as r:
            text = await r.text()
            if r.status != 200:
                # 只回状态码和服务端错误正文，绝不回显 key
                raise MediaError(f'HTTP {r.status}：{text[:200]}')
            try:
                return json.loads(text)
            except ValueError:
                raise MediaError('接口返回的不是 JSON') from None

    async def image(self, session, prompt: str, size: str = '1024x768') -> dict:
        body = await self._request(session, 'POST', '/v1/images/generations', {
            'model': self.image_model,
            'prompt': prompt,
            'size': size,
            'extra_body': {'response_format': 'url'},
        })
        url = _pick_url(body)
        if not url:
            raise MediaError('接口没返回图片地址')
        return await self._download(session, url, 'image')

    async def video(self, session, prompt: str, width: int = 1152, height: int = 768) -> dict:
        if not self.enabled:
            raise MediaError('还没填 Agnes API Key')
        created = await self._request(session, 'POST', '/v1/videos', {
            'model': self.video_model,
            'prompt': prompt,
            'width': width,
            'height': height,
            'num_frames': 121,
            'frame_rate': 24,
        })
        video_id = created.get('video_id') or created.get('task_id') or ''
        url = _pick_url(created)
        if not url and video_id:
            url = await self._poll(session, str(video_id))
        if not url:
            raise MediaError('视频任务没有产出结果')
        return await self._download(session, url, 'video')

    async def _poll(self, session, video_id: str) -> str:
        deadline = asyncio.get_running_loop().time() + VIDEO_TIMEOUT
        last = ''
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(POLL_INTERVAL)
            try:
                body = await self._request(
                    session, 'GET',
                    f'/agnesapi?video_id={video_id}&model_name={self.video_model}', timeout=30)
            except MediaError as exc:
                last = str(exc)
                continue
            status = str(body.get('status') or '')
            if status == 'failed':
                raise MediaError(body.get('error') or '生成失败')
            url = _pick_url(body)
            if url:
                return url
            last = status or '等待中'
        raise MediaError(f'视频生成超时（最后状态：{last}）')

    async def _download(self, session, url: str, kind: str) -> dict:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=180)) as r:
            if r.status != 200:
                raise MediaError(f'下载失败 HTTP {r.status}')
            data = await r.read()
        suffix = '.mp4' if kind == 'video' else '.png'
        name = f'{kind}-{uuid.uuid4().hex[:12]}{suffix}'
        path = self.out / name
        path.write_bytes(data)

        if kind == 'image':
            await asyncio.get_running_loop().run_in_executor(None, self._crop_watermark, path)

        return {'url': f'/overlay/media/{name}', 'path': str(path), 'name': name, 'kind': kind}

    def _crop_watermark(self, path: Path) -> None:
        """按 AGNES_WATERMARK_CROP（"右%,下%"）裁掉右下角的水印。

        水印位置由服务端决定，不同套餐可能不同，所以做成配置而不是写死。
        留空表示不处理。
        """
        if not self.crop:
            return
        try:
            right, bottom = [float(x) for x in self.crop.replace('，', ',').split(',')[:2]]
        except (ValueError, TypeError):
            log.warning('AGNES_WATERMARK_CROP 格式不对，应写成 "右%,下%"，本次跳过')
            return
        if right <= 0 and bottom <= 0:
            return
        try:
            from PIL import Image
            with Image.open(path) as im:
                w, h = im.size
                box = (0, 0, max(1, int(w * (1 - right))), max(1, int(h * (1 - bottom))))
                cropped = im.crop(box)
                fmt = 'JPEG' if path.suffix.lower() in ('.jpg', '.jpeg') else 'PNG'
                cropped.save(path, format=fmt)
            log.info('已裁剪水印 %s → %s', self.crop, path.name)
        except Exception as exc:      # 裁剪失败不该让整次生成作废
            log.warning('去水印失败（原图保留）：%s', exc)
