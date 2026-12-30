"""大肥鱼桌面宠物（PyQt6）。

形象：Q 版全身立绘（assets/chibi/chibi_base.png），光滑赛璐珞 + 只耳朵带绒。

15 个动作全靠**程序动画**实现：几何变换、旋转、缩放、透明度。
这不是真肢体动作——真挥手/跳舞需要 AI 生成绿幕视频再抠像（MAKE-YOUR-OWN-PET.md 那套），
目前没有视频生成 key。程序动作能让它看起来"活着"，但手臂不会真的抬起来。

透明方案（本项目试过三种，记一下免得重走）：
  1. pywebview/WebView2 → 窗口卡死，E_NOINTERFACE，画面纯色
  2. tkinter 色键透明 → 抗锯齿边缘被合成成色键色，留一圈品红线
  3. **PyQt6 + WA_TranslucentBackground（per-pixel alpha）** ← 当前，无描边
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python-launcher'))
from launcher_paths import BASE as ROOT

from PIL import Image
from PyQt6.QtCore import QPoint, QTimer, Qt, QUrl
from PyQt6.QtGui import QAction, QImage, QPainter, QPixmap
from PyQt6.QtMultimedia import QMediaPlayer, QVideoSink
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

CHIBI = ROOT / 'assets' / 'chibi' / 'chibi_base.png'
ACTIONS_DIR = ROOT / 'assets' / 'actions'
FRAMES_DIR = ROOT / 'assets' / 'frames2'     # 归一化后的动作序列（首帧定标 + 底部对齐）

WIN_W, WIN_H = 380, 570
FPS = 30

# 目录名 → 显示名
CLIP_LABELS = {
    'breath': '待机呼吸',
    'sleep': '小憩沉眠',
    'walk_in_place': '原地踏步',
    'happy_jump': '开心跃动',
    'shy': '害羞捂脸',
    'tsundere': '傲娇生气',
    'dragged': '被拎起来',
    'curtsy': '屈膝礼仪',
    'stretch': '伸个懒腰',
    'spin360': '转圈展示',
    'yawn': '打哈欠',
    'look_around': '东张西望',
    'elegant_dance': '优雅女仆舞',
    'sway_dance': '轻快摇摆舞',
    'bubbles': '吐泡泡',
}

# name, key, duration(帧, 0=常驻), 说明
ACTIONS: list[tuple[str, str, int]] = [
    ('呼吸',   'breath',   0),
    ('点头',   'nod',      45),
    ('摇头',   'shake',    45),
    ('弹跳',   'bounce',   30),
    ('摇摆',   'sway',     60),
    ('转圈',   'spin',     60),
    ('脉冲',   'pulse',    40),
    ('抖动',   'jitter',   30),
    ('漂浮',   'float',    90),
    ('害羞',   'shy',      60),
    ('睡着',   'sleep',    120),
    ('生气',   'angry',    40),
    ('开心',   'happy',    50),
    ('惊讶',   'surprise', 30),
    ('探头',   'peek',     45),
]
ACTION_BY_KEY = {k: (n, d) for n, k, d in ACTIONS}


def load_chibi() -> Image.Image | None:
    if not CHIBI.is_file():
        return None
    im = Image.open(CHIBI).convert('RGBA')
    scale = WIN_H / im.height
    return im.resize((int(im.width * scale), WIN_H), Image.LANCZOS)


def to_qimage(im: Image.Image) -> QImage:
    if im.mode != 'RGBA':
        im = im.convert('RGBA')
    return QImage(im.tobytes('raw', 'RGBA'), im.width, im.height,
                  QImage.Format.Format_RGBA8888).copy()


class Clip:
    """AI 生成的动作：一串透明 PNG 序列。

    为什么不用 webm：ffmpeg 的 libvpx-vp9 编不出 alpha（试过 colorkey→yuva420p，
    pix_fmt 仍是 yuv420p）。PNG 原生带 alpha，Qt 逐帧贴图就行，代价是占空间。

    懒加载：1815 张图全预载要 21 秒，启动太慢。这里只在真正播放某个动作时
    才把它的帧读进 QPixmap，切走时保留缓存方便再次播放。
    """

    def __init__(self, folder: Path):
        self.name = folder.name
        self.files = sorted(folder.glob('*.png'))
        self.count = len(self.files)
        self._cache: dict[int, QPixmap] = {}

    def preload(self):
        for i in range(self.count):
            if i not in self._cache:
                self._cache[i] = QPixmap(str(self.files[i]))

    def frame(self, idx: int) -> QPixmap | None:
        if not self.count:
            return None
        i = idx % self.count
        pix = self._cache.get(i)
        if pix is None:
            pix = QPixmap(str(self.files[i]))
            self._cache[i] = pix
        return pix


def load_clips() -> dict[str, Clip]:
    if not FRAMES_DIR.is_dir():
        return {}
    out = {}
    for d in sorted(FRAMES_DIR.iterdir()):
        if d.is_dir() and any(d.glob('*.png')):
            out[d.name] = Clip(d)
    return out


class Pet(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(WIN_W, WIN_H)
        self.move(1240, 180)

        chibi = load_chibi()
        if chibi is None:
            raise SystemExit(f'找不到形象素材：{CHIBI}')
        self.pix = QPixmap.fromImage(to_qimage(chibi))

        # 选项动作视频（dsh-pet 素材，形象是另一版 chibi，仅作补充）
        self.clips = sorted(ACTIONS_DIR.glob('*.webm')) if ACTIONS_DIR.is_dir() else []
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self.on_frame)
        self.player.mediaStatusChanged.connect(self.on_status)
        self.video_img: QImage | None = None

        # AI 生成的动作（PNG 序列）
        self.seq_clips = load_clips()
        self.seq_name: str | None = None
        self.seq_idx = 0
        self.seq_left = 0          # 剩余播放帧数，0 = 没在播

        self.action = 'breath'
        self.frame = 0
        self.next_switch = random.randint(180, 400)   # 6~13 秒后自己换个动作
        self.bounce_y = 0
        self.bounce_dir = 0
        self.drag_offset: QPoint | None = None

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(int(1000 / FPS))

    # ---------- 视频 ----------
    def on_frame(self, frame):
        if frame.isValid():
            self.video_img = frame.toImage()
            self.update()

    def on_status(self, status):
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.video_img = None
            self.next_switch = random.randint(180, 400)

    def play_clip(self, clip: Path | None = None):
        if not self.clips:
            return
        self.player.setSource(QUrl.fromLocalFile(str(clip or random.choice(self.clips))))
        self.player.play()

    # ---------- 主循环 ----------
    def tick(self):
        # AI 动作序列优先
        if self.seq_left > 0:
            self.seq_idx += 1
            self.seq_left -= 1
            if self.seq_left == 0:
                self.seq_name = None
                self.seq_idx = 0
            self.update()
            return

        self.frame += 1
        _, dur = ACTION_BY_KEY.get(self.action, ('', 0))
        if dur and self.frame >= dur:
            self.action = 'breath'
            self.frame = 0

        self.next_switch -= 1
        if self.next_switch <= 0 and self.video_img is None:
            pool = [k for _, k, d in ACTIONS if d > 0]
            self.action = random.choice(pool)
            self.frame = 0
            self.next_switch = random.randint(180, 400)

        if self.bounce_y != 0:
            self.bounce_y += self.bounce_dir * 2
            if abs(self.bounce_y) > 14:
                self.bounce_dir *= -1
            if abs(self.bounce_y) < 2:
                self.bounce_y = 0
        self.update()

    def set_action(self, key: str):
        self.video_img = None
        self.action = key
        self.frame = 0
        self.update()

    # ---------- 绘制 ----------
    def _transform(self, p: QPainter) -> tuple[float, float]:
        """按当前动作算出 (dx, dy, rot, sx, sy, opacity)，返回给调用方。"""
        f = self.frame
        a = self.action
        dx = dy = rot = 0.0
        sx = sy = 1.0
        op = 1.0

        if a == 'breath':
            s = 1.0 + 0.006 * math.sin(f * 0.05)
            sx = sy = s
        elif a == 'nod':
            dy = 6 * math.sin(f * 0.16)
        elif a == 'shake':
            dx = 7 * math.sin(f * 0.28)
        elif a == 'bounce':
            # 一个抛物线来回，落地时压扁一点
            t = (f % 20) / 20.0
            dy = -26 * math.sin(t * math.pi)
            sy = 1.0 - 0.06 * math.sin(t * math.pi)
            sx = 1.0 + 0.04 * math.sin(t * math.pi)
        elif a == 'sway':
            rot = 2.5 * math.sin(f * 0.09)
        elif a == 'spin':
            rot = 360.0 * (f / 60.0)
        elif a == 'pulse':
            s = 1.0 + 0.06 * math.sin(f * 0.22)
            sx = sy = s
        elif a == 'jitter':
            dx = random.uniform(-2.5, 2.5)
            dy = random.uniform(-2.5, 2.5)
        elif a == 'float':
            dy = 8 * math.sin(f * 0.045)
        elif a == 'shy':
            op = 0.78
            sy = 0.98
        elif a == 'sleep':
            sy = 0.86
            sx = 0.92
            rot = 4.0
            op = 0.82
        elif a == 'angry':
            dx = 4 * math.sin(f * 0.6)
            dy = -1.5
        elif a == 'happy':
            t = (f % 16) / 16.0
            dy = -16 * abs(math.sin(t * math.pi))
        elif a == 'surprise':
            # 先猛放大再回落
            s = 1.0 + 0.12 * max(0.0, 1 - f / 12.0)
            sx = sy = s
            dy = -6 * max(0.0, 1 - f / 12.0)
        elif a == 'peek':
            dy = -14 * min(1.0, f / 12.0)
            sx = sy = 1.04

        return dx, dy + self.bounce_y, rot, sx, sy, op

    def play_sequence(self, name: str):
        clip = self.seq_clips.get(name)
        if not clip or not clip.count:
            return
        clip.preload()          # 首次播放这个动作时把 121 帧读进来，约 1 秒
        self.seq_name = name
        self.seq_idx = 0
        self.seq_left = clip.count
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # 1) AI 生成的动作序列
        if self.seq_name and self.seq_name in self.seq_clips:
            pix = self.seq_clips[self.seq_name].frame(self.seq_idx)
            if pix is not None and pix.width():
                h = WIN_H
                w = int(pix.width() * h / pix.height())
                p.drawPixmap((WIN_W - w) // 2, 0, w, h, pix)
                p.end()
                return

        if self.video_img is not None:
            # 加色混合：黑底(0)加上去等于没加，自动透明
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            scaled = self.video_img.scaled(
                WIN_W, WIN_H,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawImage((WIN_W - scaled.width()) // 2,
                        WIN_H - scaled.height() + self.bounce_y, scaled)
            p.end()
            return

        dx, dy, rot, sx, sy, op = self._transform(p)
        p.setOpacity(op)

        w = int(self.pix.width() * sx)
        h = int(self.pix.height() * sy)
        cx, cy = WIN_W / 2, WIN_H          # 以底部中心为锚点缩放/旋转

        p.translate(cx + dx, cy + dy)
        p.rotate(rot)
        p.translate(-cx, -cy)
        p.drawPixmap(int((WIN_W - w) / 2), WIN_H - h, w, h, self.pix)
        p.end()

    # ---------- 交互 ----------
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.bounce_dir = -1
            self.bounce_y = -2
            pool = [k for _, k, d in ACTIONS if d > 0]
            self.action = random.choice(pool)
            self.frame = 0
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self.drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self.drag_offset = None

    def contextMenuEvent(self, event):
        menu = QMenu(self)

        if self.seq_clips:
            sub_ai = menu.addMenu(f'AI 动作（{len(self.seq_clips)} 个）')
            for name in self.seq_clips:
                a = QAction(CLIP_LABELS.get(name, name), self)
                a.triggered.connect(lambda _=False, n=name: self.play_sequence(n))
                sub_ai.addAction(a)

        sub = menu.addMenu(f'程序动作（{len(ACTIONS)} 个）')
        for name, key, _ in ACTIONS:
            a = QAction(name, self)
            a.triggered.connect(lambda _=False, k=key: self.set_action(k))
            sub.addAction(a)

        if self.clips:
            menu.addSeparator()
            v = QAction(f'播放视频动作（{len(self.clips)} 个）', self)
            v.triggered.connect(lambda: self.play_clip())
            menu.addAction(v)

        menu.addSeparator()
        q = QAction('退出', self)
        q.triggered.connect(QApplication.quit)
        menu.addAction(q)
        menu.exec(event.globalPos())


def main():
    if not CHIBI.is_file():
        raise SystemExit(f'找不到形象素材：{CHIBI}')
    app = QApplication(sys.argv)
    pet = Pet()
    pet.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
