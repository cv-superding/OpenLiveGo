"""本地曲库点歌：弹幕点名，OBS 点歌台播放。

为什么用本地曲库而不是音乐平台接口：
  - 直播场景不能接受第三方接口限流、版权下架或解析失效；
  - 观众点的歌由主播自己准备，放什么、能不能放都可控；
  - 播放端是 OBS 浏览器源，音频通过 reroute_audio 直接进推流。

歌放在 dafeiyu-vtuber/music/（可在 config.yaml 的 music.dir 改）。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections import deque
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger('host.music')

AUDIO_EXTS = {'.mp3', '.flac', '.wav', '.ogg', '.m4a', '.aac', '.opus', '.webm'}
TRIGGERS = ('点歌', '点播', '来首', '来一首', '放首')
CANCEL_TRIGGERS = ('取消点歌', '退歌')
MAX_QUERY = 40
MATCH_THRESHOLD = 0.55
USER_GAP = 120.0
USER_PENDING = 2


def _norm(text: str) -> str:
    return re.sub(r'[\s\W_]+', '', str(text or '').lower(), flags=re.UNICODE)


def pick_query(text: str) -> str:
    raw = (text or '').strip()
    for trigger in TRIGGERS:
        if raw.startswith(trigger):
            body = raw[len(trigger):].strip(' ：:，,。！!~、')
            return body[:MAX_QUERY]
    return ''


def is_cancel(text: str) -> bool:
    raw = (text or '').strip()
    return any(raw.startswith(trigger) for trigger in CANCEL_TRIGGERS)


def _track_names(track: dict) -> list[str]:
    names = [track.get('name', ''), track.get('title', '')]
    artist = track.get('artist', '')
    if artist:
        names.append(f'{artist}{track.get("title", "")}')
        names.append(artist)
    return [n for n in names if n]


def match_track(query: str, tracks: list[dict]):
    """返回 (track, score)。中文歌名直接比对；英文/数字按相似度兜底。"""
    q = _norm(query)
    if not q:
        return None, 0.0
    best, best_score = None, 0.0
    for track in tracks:
        for name in _track_names(track):
            c = _norm(name)
            if not c:
                continue
            if q == c:
                score = 1.0
            elif q in c:
                score = 0.92 - 0.2 * (len(c) - len(q)) / max(1, len(c))
            elif c in q:
                score = 0.82
            else:
                score = SequenceMatcher(None, q, c).ratio()
            if score > best_score:
                best, best_score = track, score
    return (best, best_score) if best_score >= MATCH_THRESHOLD else (None, best_score)


class MusicPlayer:
    def __init__(self, folder: Path, hub, scheduler, *, enabled=True, volume=0.7,
                 max_queue=8, user_gap=USER_GAP, rescan_seconds=20.0,
                 max_track_seconds=900.0):
        self.folder = Path(folder)
        self.hub = hub
        self.scheduler = scheduler
        self.enabled = bool(enabled)
        try:
            self.volume = max(0.0, min(1.0, float(volume)))
        except (TypeError, ValueError):
            self.volume = 0.7
        try:
            self.max_queue = max(1, min(50, int(max_queue)))
        except (TypeError, ValueError):
            self.max_queue = 8
        try:
            self.user_gap = max(0.0, float(user_gap))
        except (TypeError, ValueError):
            self.user_gap = USER_GAP
        try:
            self.rescan_seconds = max(5.0, float(rescan_seconds))
        except (TypeError, ValueError):
            self.rescan_seconds = 20.0
        try:
            self.max_track_seconds = max(30.0, float(max_track_seconds))
        except (TypeError, ValueError):
            self.max_track_seconds = 900.0
        self.tracks: list[dict] = []
        self.queue: deque[dict] = deque()
        self.current: dict | None = None
        self.paused = False
        self._paths: dict[str, Path] = {}
        self._scan_at = 0.0
        self._users: dict[str, float] = {}
        self._watchdog: asyncio.Task | None = None
        self._broadcast_task: asyncio.Task | None = None
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log.warning('点歌目录创建失败：%s', exc)

    # ---------- 曲库 ----------

    def refresh(self, force=False) -> list[dict]:
        now = time.monotonic()
        if not force and now - self._scan_at < self.rescan_seconds:
            return self.tracks
        self._scan_at = now
        found: list[dict] = []
        paths: dict[str, Path] = {}
        try:
            files = sorted(self.folder.rglob('*'))
        except OSError:
            files = []
        for path in files:
            if not path.is_file() or path.suffix.lower() not in AUDIO_EXTS:
                continue
            rel = path.relative_to(self.folder).as_posix()
            track_id = hashlib.sha1(rel.encode('utf-8')).hexdigest()[:12]
            stem = path.stem.strip()
            artist, title = '', stem
            for sep in (' - ', ' – ', '—', ' -'):
                if sep in stem:
                    left, right = stem.split(sep, 1)
                    if left.strip() and right.strip():
                        artist, title = left.strip(), right.strip()
                    break
            item = {'id': track_id, 'name': stem, 'title': title or stem,
                    'artist': artist, 'url': f'/music/{quote(rel)}'}
            paths[track_id] = path
            found.append(item)
        changed = len(found) != len(self.tracks)
        self.tracks, self._paths = found, paths
        if changed or force:
            log.info('点歌曲库：%s 首（%s）', len(found), self.folder)
        return self.tracks

    def find(self, query: str):
        return match_track(query, self.refresh())

    def _track(self, track_id: str):
        for track in self.refresh():
            if track['id'] == track_id:
                return track
        return None

    # ---------- 队列 ----------

    def _announce(self, text: str, key: str, priority=45, ttl=20):
        self.scheduler.offer(text, 'chat', priority, key, ttl=ttl)

    def _entry(self, track: dict, user: str) -> dict:
        return {'id': track['id'], 'name': track['name'], 'title': track['title'],
                'artist': track.get('artist', ''), 'url': track['url'],
                'user': user, 'requested_at': time.time()}

    def accept(self, name: str, text: str) -> bool:
        """弹幕入口：同步入队，广播异步做。"""
        if not self.enabled:
            return False
        if is_cancel(text):
            if self.cancel_user(name):
                self._announce(f'{name} 取消了自己的点歌。', f'music-cancel:{name}', 40, 12)
                return True
            return False
        query = pick_query(text)
        if not query:
            return False
        self.refresh()
        now = time.monotonic()
        if now - self._users.get(name, 0.0) < self.user_gap:
            return False
        self._users[name] = now
        if len(self._users) > 500:
            self._users = {k: v for k, v in self._users.items() if now - v < self.user_gap}
        if not self.tracks:
            self._announce('点歌台还没放歌，先让主播往 music 文件夹里放几首吧。', 'music-empty', 35, 20)
            return True
        pending = sum(1 for item in self.queue if item['user'] == name)
        if self.current and self.current['user'] == name:
            pending += 1
        if pending >= USER_PENDING:
            self._announce(f'{name} 已经点了 {USER_PENDING} 首，先听完再点吧。', f'music-limit:{name}', 35, 15)
            return True
        if len(self.queue) >= self.max_queue:
            self._announce('点歌队列满了，等下一首放完再点。', 'music-queue-full', 35, 15)
            return True
        track, score = self.find(query)
        if not track:
            suggestions = '、'.join(t['title'] for t in self.tracks[:3])
            hint = f'没找到「{query}」；曲库里比较接近的有：{suggestions}。' if suggestions else ''
            self._announce(hint or f'没找到「{query}」，换个歌名试试。', f'music-miss:{name}', 35, 15)
            return True
        if (self.current and self.current['id'] == track['id']) or any(
                item['id'] == track['id'] for item in self.queue):
            self._announce(f'《{track["title"]}》已经在点歌队列里了。', f'music-dup:{name}', 35, 15)
            return True
        entry = self._entry(track, name)
        self.queue.append(entry)
        if self.current is None:
            self._advance()
            self._announce(f'{name} 点了《{track["title"]}》，马上放。', f'music-play:{name}', 50, 20)
        else:
            position = len(self.queue)
            self._announce(f'{name} 点了《{track["title"]}》，排在第 {position} 首。', f'music-queue:{name}', 45, 20)
        self._note(f'{name} 点歌：{track["title"]}（匹配度 {score:.0%}）')
        self._broadcast_soon()
        return True

    def add_manual(self, query: str, user: str = '控制台') -> dict:
        """控制台点歌：跳过单人冷却，但仍然遵守队列上限。"""
        if not self.enabled:
            return {'ok': False, 'message': '点歌台未启用'}
        query = (query or '').strip()[:MAX_QUERY]
        if not query:
            return {'ok': False, 'message': '先写歌名'}
        if not self.tracks:
            self.refresh(force=True)
        if not self.tracks:
            return {'ok': False, 'message': f'曲库是空的，先把歌放进 {self.folder}'}
        if len(self.queue) >= self.max_queue:
            return {'ok': False, 'message': '点歌队列满了'}
        track, score = self.find(query)
        if not track:
            self.refresh(force=True)   # 刚放进来的新歌不用等缓存过期
            track, score = self.find(query)
        if not track:
            return {'ok': False, 'message': f'没找到「{query}」'}
        entry = self._entry(track, user)
        self.queue.append(entry)
        if self.current is None:
            self._advance()
        self._broadcast_soon()
        self._note(f'{user} 点歌：{track["title"]}')
        return {'ok': True, 'message': f'已加入队列：{track["title"]}（匹配度 {score:.0%}）',
                'track': track}

    def cancel_user(self, name: str) -> bool:
        before = len(self.queue)
        self.queue = deque(item for item in self.queue if item['user'] != name)
        changed = len(self.queue) != before
        if changed:
            self._broadcast_soon()
        return changed

    def remove(self, track_id: str) -> bool:
        before = len(self.queue)
        self.queue = deque(item for item in self.queue if item['id'] != track_id)
        if len(self.queue) != before:
            self._broadcast_soon()
            return True
        return False

    def clear(self) -> None:
        self.queue.clear()
        self._broadcast_soon()

    def next(self) -> dict | None:
        previous = self.current['title'] if self.current else ''
        self._advance()
        self._broadcast_soon()
        return {'previous': previous, 'current': self.current['title'] if self.current else ''}

    def play(self, track_id: str) -> dict:
        if not self.enabled:
            return {'ok': False, 'message': '点歌台未启用'}
        track = self._track(track_id)
        if not track:
            return {'ok': False, 'message': '曲库里没有这首歌'}
        entry = self._entry(track, '控制台')
        self.current = entry
        self.paused = False
        self._arm_watchdog()
        self._broadcast_soon()
        return {'ok': True, 'message': f'正在播放：{track["title"]}'}

    def pause(self, paused=None) -> bool:
        if self.current is None:
            return False
        was_paused = self.paused
        self.paused = not self.paused if paused is None else bool(paused)
        if self.paused:
            self._cancel_watchdog()
        elif was_paused:
            # 暂停期间不能按播放时长自动切歌；恢复时重新起计时。
            self._arm_watchdog()
        self._broadcast_soon()
        return self.paused

    def set_volume(self, value) -> float:
        try:
            self.volume = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            pass
        self._broadcast_soon()
        return self.volume

    # ---------- 播放状态 ----------

    def _advance(self):
        self._cancel_watchdog()
        if self.queue:
            self.current = self.queue.popleft()
            self.current['started_at'] = time.time()
            self.paused = False
            self._arm_watchdog()
            self._note(f'正在播放：{self.current["title"]}')
        else:
            self.current = None
            self.paused = False

    def _cancel_watchdog(self):
        if self._watchdog and not self._watchdog.done():
            self._watchdog.cancel()
        self._watchdog = None

    def _arm_watchdog(self):
        self._cancel_watchdog()
        if self.current is None or self.paused:
            return
        duration = self.current.get('duration')
        limit = max(5.0, float(duration) + 15.0) if duration else self.max_track_seconds
        track_id = self.current['id']

        async def watch():
            try:
                await asyncio.sleep(limit)
                if self.current and self.current['id'] == track_id:
                    log.warning('点歌台没有回报播放结束，自动切歌：%s', track_id)
                    await self.ended(track_id)
            except asyncio.CancelledError:
                pass

        self._watchdog = asyncio.create_task(watch())

    async def loaded(self, track_id: str, duration) -> None:
        if not self.current or self.current['id'] != track_id:
            return
        try:
            seconds = float(duration)
        except (TypeError, ValueError):
            return
        if 1.0 <= seconds <= 3600.0:
            self.current['duration'] = seconds
            if not self.paused:
                self._arm_watchdog()

    async def ended(self, track_id: str) -> None:
        if not self.current or self.current['id'] != track_id:
            return
        self._advance()
        await self.broadcast()

    def state(self) -> dict:
        def public(item):
            return {key: item.get(key) for key in ('id', 'title', 'name', 'artist', 'user')} if item else None

        return {
            'enabled': self.enabled,
            'ready': bool(self.tracks),
            'library': len(self.tracks),
            'folder': str(self.folder),
            'volume': self.volume,
            'paused': self.paused,
            'current': {**public(self.current), 'url': self.current.get('url')} if self.current else None,
            'queue': [public(item) for item in self.queue],
        }

    async def broadcast(self) -> None:
        if self.hub is None:
            return
        await self.hub.broadcast('music_state', **self.state())

    def _broadcast_soon(self) -> None:
        if self._broadcast_task and not self._broadcast_task.done():
            return
        self._broadcast_task = asyncio.create_task(self.broadcast())

    async def sync(self, peer) -> None:
        if self.hub is None:
            return
        await self.hub.send(peer, self.hub.packet('music_state', **self.state()))

    async def close(self) -> None:
        self._cancel_watchdog()
        task = self._broadcast_task
        self._broadcast_task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def _note(self, text: str) -> None:
        if self.hub is None:
            return
        try:
            asyncio.create_task(self.hub.note_activity('music', text))
        except RuntimeError:
            pass
