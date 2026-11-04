'use strict';
// 按 OBS 里的叠放顺序把各页面叠起来：舞台背景 → 状态 → 弹幕 → 字幕 → 形象 → 点歌台
// 加 ?avatar 才叠形象页；其余查询参数（如 renderer=rig&pack=...&debug）原样转给形象页
const params = new URLSearchParams(location.search);
const pages = ['stage', 'status', 'danmaku', 'subtitle'];
if (params.has('avatar')) pages.push('avatar');
pages.push('music');
params.delete('avatar');
const avatarQuery = params.toString();
const viewport = document.getElementById('viewport');
const game = document.getElementById('game');
const meta = document.getElementById('previewMeta');
let avatarFrame = null;
const frames = [];
for (const name of pages) {
  const frame = document.createElement('iframe');
  frame.src = `/overlay/${name}/${name === 'avatar' && avatarQuery ? `?${avatarQuery}` : ''}`;
  frame.allow = 'autoplay';
  viewport.appendChild(frame);
  frames.push(frame);
  if (name === 'avatar') avatarFrame = frame;
}

let canvas = { width: 1920, height: 1080 };

function layoutGame(status) {
  const rect = status && status.layout && status.layout.game;
  if (!rect) return;
  for (const [key, css] of [['left', 'left'], ['top', 'top'], ['width', 'width'], ['height', 'height']]) {
    game.style[css] = `${Number(rect[key]) || 0}px`;
  }
}

function applyCanvas() {
  viewport.style.width = `${canvas.width}px`;
  viewport.style.height = `${canvas.height}px`;
  game.style.width = `${canvas.width}px`;
  game.style.height = `${canvas.height}px`;
  for (const frame of frames) {
    frame.style.width = `${canvas.width}px`;
    frame.style.height = `${canvas.height}px`;
  }
}

// 画布尺寸来自主播程序保存的 OBS 预设（横屏 1920×1080 / 竖屏 1080×1920）；
// 读不到时沿用横屏。预览页在普通浏览器里按窗口等比缩放并居中。
function fit() {
  const scale = Math.min(window.innerWidth / canvas.width, window.innerHeight / canvas.height);
  const x = (window.innerWidth - canvas.width * scale) / 2;
  const y = (window.innerHeight - canvas.height * scale) / 2;
  viewport.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
  if (meta) meta.textContent = `预览 ${canvas.width}×${canvas.height} · ${Math.round(scale * 100)}%`;
}
window.addEventListener('resize', fit);

async function refreshLayout() {
  try {
    const res = await fetch('/api/status', { cache: 'no-store' });
    const status = await res.json();
    const next = (status.layout && status.layout.canvas) || {};
    if (next.width && next.height
        && (Number(next.width) !== canvas.width || Number(next.height) !== canvas.height)) {
      canvas = { width: Number(next.width), height: Number(next.height) };
      applyCanvas();
      fit();
    }
    layoutGame(status);
  } catch {
    // 主播程序刚启动时读不到就保持默认画布
  }
}

applyCanvas();
fit();
refreshLayout();
// 布局在主播程序启动后才会写进状态；低频率轮询足够，预览页不需要实时。
setInterval(refreshLayout, 5000);

// 键盘焦点在本页时，把按键转给形象页（形象页的 debug 快捷键监听在它自己的 window 上）
window.addEventListener('keydown', (e) => {
  if (!avatarFrame || !avatarFrame.contentWindow) return;
  if (e.code === 'Space') e.preventDefault();
  const Ev = avatarFrame.contentWindow.KeyboardEvent;
  avatarFrame.contentWindow.dispatchEvent(new Ev('keydown', { key: e.key, code: e.code, shiftKey: e.shiftKey, repeat: e.repeat }));
});
