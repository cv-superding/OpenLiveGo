import { connect } from '/shared/socket.js';
import { CANVAS, resolveLayout, place, applyCanvas } from '/shared/layout.js';

const ocean = document.getElementById('ocean');
const frame = document.getElementById('frame');
const spotlight = document.querySelector('.spotlight');
const RADIUS = 14;

// 用偶奇填充把游戏区域从背景里挖成圆角透明洞
function applyLayout(layout) {
  const { game: g, canvas, avatar } = resolveLayout(layout);
  applyCanvas(canvas);
  document.documentElement.style.setProperty('--bubble-rise', `${-Math.round(canvas.height * 1.08)}px`);
  if (spotlight && avatar) {
    const width = Math.round(Math.max(260, avatar.width * 0.8));
    const height = Math.round(Math.max(160, avatar.height * 0.28));
    spotlight.style.width = `${width}px`;
    spotlight.style.height = `${height}px`;
    spotlight.style.left = `${Math.round(avatar.left + avatar.width / 2 - width / 2)}px`;
    spotlight.style.top = `${Math.round(avatar.top + avatar.height - height * 0.85)}px`;
  }
  const r = RADIUS;
  const right = g.left + g.width;
  const bottom = g.top + g.height;
  const hole = `M${g.left + r} ${g.top} H${right - r} A${r} ${r} 0 0 1 ${right} ${g.top + r} V${bottom - r} A${r} ${r} 0 0 1 ${right - r} ${bottom} H${g.left + r} A${r} ${r} 0 0 1 ${g.left} ${bottom - r} V${g.top + r} A${r} ${r} 0 0 1 ${g.left + r} ${g.top} Z`;
  ocean.style.clipPath = `path(evenodd, "M0 0 H${CANVAS.width} V${CANVAS.height} H0 Z ${hole}")`;
  place(frame, g);
}

function spawnBubbles(count) {
  const box = document.getElementById('bubbles');
  for (let i = 0; i < count; i += 1) {
    const b = document.createElement('span');
    b.className = 'bubble';
    const size = 6 + Math.random() * 16;
    b.style.width = `${size}px`;
    b.style.height = `${size}px`;
    b.style.left = `${Math.random() * 100}%`;
    b.style.animationDuration = `${14 + Math.random() * 16}s`;
    b.style.animationDelay = `${-Math.random() * 30}s`;
    box.appendChild(b);
  }
}

applyLayout(null);
spawnBubbles(22);
connect((d) => {
  if (d.type === 'status') applyLayout(d.layout);
});
