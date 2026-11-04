"""把 VideoGen 生成的绿幕 mp4 批量处理成对齐的透明 PNG 序列。

为什么要重做一版：
  第一版用固定 crop=1040:640:120:60 处理全部 15 个视频，但每个视频是单独生成的，
  人物在画幅里的位置和大小都不一样，固定裁剪必然错位——表现出来就是
  「大小不对」「抠不干净」（其实是裁偏了，边缘的绿背景被当成人物留下）。

这一版的做法：
  1. 抠绿（colorkey + despill）
  2. 用**首帧**（标准站立姿态）的 bbox 作为整段视频的统一裁剪窗口
     ——不能每帧各自算 bbox，那样动作一变窗口就跳，播起来会抖
  3. 按首帧站立高度缩放，让 15 个动作的人物一样高
  4. 底部中心对齐到固定画布，这样切换动作时脚不会跳

跑法：python tools/normalize_actions.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / 'assets' / 'raw_videos'
OUT = ROOT / 'assets' / 'frames2'      # 新目录，避开批量删除时的安全拦截
TMP = ROOT / 'assets' / '_tmp'

CANVAS_W, CANVAS_H = 760, 760     # 统一画布，够放跳跃和挥舞
TARGET_H = 620                     # 站立高度统一到 620px
BOTTOM_MARGIN = 40                 # 脚底距画布底边

NAMES = ['breath', 'sleep', 'walk_in_place', 'happy_jump', 'shy', 'tsundere', 'dragged',
         'curtsy', 'stretch', 'spin360', 'yawn', 'look_around', 'elegant_dance',
         'sway_dance', 'bubbles']


def key_out_green(src: Path, dst_dir: Path) -> int:
    """绿幕抠成透明 PNG 序列，返回帧数。"""
    dst_dir.mkdir(parents=True, exist_ok=True)
    # 水印在左上角，先切掉 120px 宽 60px 高
    vf = ('crop=iw-140:ih-70:140:70,'
          'colorkey=0x00FF00:0.28:0.02,'
          'despill=type=green:mix=0.7')
    r = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(src),
                        '-vf', vf, '-pix_fmt', 'rgba', '-y', str(dst_dir / '%04d.png')])
    if r.returncode != 0:
        raise RuntimeError(f'ffmpeg 失败: {src.name}')
    return len(list(dst_dir.glob('*.png')))


def standing_bbox(frame_path: Path, thresh: int = 8) -> tuple[int, int, int, int]:
    """取一帧里不透明内容的边界。"""
    a = np.array(Image.open(frame_path).convert('RGBA'))[:, :, 3]
    ys, xs = np.where(a > thresh)
    if not len(xs):
        raise ValueError(f'空帧: {frame_path}')
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def normalize(name: str, src: Path) -> None:
    # 每次用独立临时目录，不做任何删除（批量 unlink 会被安全机制拦）
    import time as _t
    tmp = TMP / f'{name}_{int(_t.time() * 1000) % 1000000}'
    tmp.mkdir(parents=True, exist_ok=True)
    n = key_out_green(src, tmp)
    files = sorted(tmp.glob('*.png'))
    if not files:
        print(f'{name:16} 无帧，跳过')
        return

    # 用首帧（标准站立）定标：裁剪窗口和缩放比例都按它来
    x0, y0, x1, y1 = standing_bbox(files[0])
    # 留一点余量，避免动作摆出去被切
    pad = 24
    win = (max(0, x0 - pad), max(0, y0 - pad), x1 + pad, y1 + pad)
    cur_h = win[3] - win[1]
    scale = TARGET_H / cur_h if cur_h else 1.0

    out_dir = OUT / name
    out_dir.mkdir(parents=True, exist_ok=True)

    for f in files:
        im = Image.open(f).convert('RGBA')
        im = im.crop(win)
        nw, nh = max(1, int(im.width * scale)), max(1, int(im.height * scale))
        im = im.resize((nw, nh), Image.LANCZOS)

        canvas = Image.new('RGBA', (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
        x = (CANVAS_W - nw) // 2
        y = CANVAS_H - BOTTOM_MARGIN - nh
        if y < 0:                      # 太高了，压缩一下
            shrink = (CANVAS_H - BOTTOM_MARGIN) / nh
            nw, nh = int(nw * shrink), int(nh * shrink)
            im = im.resize((nw, nh), Image.LANCZOS)
            x, y = (CANVAS_W - nw) // 2, CANVAS_H - BOTTOM_MARGIN - nh
        canvas.paste(im, (x, y), im)
        canvas.save(out_dir / f.name)

    print(f'{name:16} {n} 帧  裁剪窗{win}  缩放{scale:.2f}x  → {CANVAS_W}x{CANVAS_H}')


def main():
    TMP.mkdir(parents=True, exist_ok=True)
    clips = sorted(RAW.glob('*.mp4'), key=lambda p: p.stat().st_mtime)
    if len(clips) != len(NAMES):
        print(f'警告：视频数 {len(clips)} 与动作名数 {len(NAMES)} 不匹配')

    for src, name in zip(clips, NAMES):
        try:
            normalize(name, src)
        except Exception as e:
            print(f'{name:16} 失败: {e}')

    print('\n完成（临时帧留在 assets/_tmp，可手动清理）')


if __name__ == '__main__':
    main()
