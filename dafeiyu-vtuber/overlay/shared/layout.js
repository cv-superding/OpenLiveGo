// 整套画面的布局。画布默认 1920×1080，竖屏预设是 1080×1920；
// 后端把 config.yaml 的 overlay 段原样放进 status.layout，启动器保存的
// canvas / game / danmaku / components 会覆盖它。各页面都从这里取坐标，保证对齐。
export const CANVAS = { width: 1920, height: 1080 };
export const MARGIN = 24;
export const GAP = 18;
// 字幕右边给形象留出的宽度
export const AVATAR_ZONE = 400;

const DEFAULTS = {
  game: { left: 456, top: 24, width: 1440, height: 810 },
  danmaku: { left: 24, top: 300, width: 408, height: 756 },
};

export function canvasOf(layout) {
  const raw = (layout && layout.canvas) || {};
  const width = Number(raw.width);
  const height = Number(raw.height);
  if (Number.isFinite(width) && Number.isFinite(height)
      && width >= 320 && height >= 320 && width <= 3840 && height <= 3840) {
    return { width: Math.round(width), height: Math.round(height) };
  }
  return { ...CANVAS };
}

function readRect(source, fallback, canvas) {
  const rect = { ...fallback };
  if (!source || typeof source !== 'object') return rect;
  for (const key of ['left', 'top', 'width', 'height']) {
    const value = Number(source[key]);
    const limit = key === 'left' || key === 'width' ? canvas.width : canvas.height;
    if (Number.isFinite(value) && value >= 0 && value <= limit) rect[key] = value;
  }
  return rect;
}

function autoComponents(canvas, game, danmaku) {
  if (canvas.width > canvas.height) {
    const statusTop = MARGIN;
    const status = {
      left: danmaku.left,
      top: statusTop,
      width: danmaku.width,
      height: Math.max(120, danmaku.top - statusTop - GAP),
    };
    // 游戏全屏预设时 game 底边已经到画布底部：字幕改为浮在画面底部，别跑到画布外。
    const subtitleTop = Math.min(game.top + game.height + GAP + 4, canvas.height - 190);
    const subtitle = {
      left: game.left,
      top: subtitleTop,
      width: Math.max(480, game.width - AVATAR_ZONE),
      height: Math.max(110, canvas.height - MARGIN - subtitleTop),
    };
    const scale = canvas.width / 1920;
    const avatar = { left: 1390 * scale, top: 370 * scale, width: 600 * scale, height: 720 * scale };
    const music = { left: Math.max(0, canvas.width / 2 - 300), top: MARGIN, width: 600, height: 220 };
    return { status, subtitle, avatar, music };
  }

  // 竖屏没有左右两栏：状态卡和点歌台放顶部，字幕贴底，形象占左下。
  const statusHeight = Math.max(160, Math.min(240, Math.round(canvas.height * 0.115)));
  const status = {
    left: Math.round(canvas.width * 0.022), top: MARGIN,
    width: Math.round(canvas.width * 0.48), height: statusHeight,
  };
  const subtitleHeight = Math.max(90, Math.round(canvas.height * 0.075));
  const subtitle = {
    left: MARGIN, top: canvas.height - 24 - subtitleHeight,
    width: Math.max(1, canvas.width - 48), height: subtitleHeight,
  };
  const avatarHeight = Math.round(canvas.height * 0.453);
  const avatar = {
    left: 0, top: subtitle.top - 20 - avatarHeight,
    width: Math.round(canvas.width * 0.5), height: avatarHeight,
  };
  const music = {
    left: status.left + status.width + 24, top: MARGIN,
    width: Math.max(1, canvas.width - status.left - status.width - 48), height: statusHeight,
  };
  return { status, subtitle, avatar, music };
}

export function resolveLayout(layout) {
  const canvas = canvasOf(layout);
  const game = readRect(layout && layout.game, DEFAULTS.game, canvas);
  const danmaku = readRect(layout && layout.danmaku, DEFAULTS.danmaku, canvas);
  const auto = autoComponents(canvas, game, danmaku);
  const components = (layout && layout.components) || {};
  return {
    canvas,
    game,
    danmaku,
    status: readRect(components.status, auto.status, canvas),
    subtitle: readRect(components.subtitle, auto.subtitle, canvas),
    avatar: readRect(components.avatar, auto.avatar, canvas),
    music: readRect(components.music, auto.music, canvas),
  };
}

// 画布尺寸同步到整页（OBS 浏览器源按 canvas 宽高创建）。
export function applyCanvas(canvas) {
  CANVAS.width = canvas.width;
  CANVAS.height = canvas.height;
  for (const el of [document.documentElement, document.body]) {
    if (!el) continue;
    el.style.width = `${canvas.width}px`;
    el.style.height = `${canvas.height}px`;
  }
}

export function place(el, rect) {
  for (const key of ['left', 'top', 'width', 'height']) el.style[key] = `${rect[key]}px`;
}

// 形象包的锚点是脚底中心；把它映射到组件矩形的底边中点，高度决定缩放。
export function avatarTransform(rect, display) {
  const charHeight = Number(display && display.charHeight) || 720;
  const anchorX = Number(display && display.anchorX) || 1690;
  const anchorY = Number(display && display.anchorY) || 1090;
  const scale = Math.max(0.05, rect.height / charHeight);
  const dx = rect.left + rect.width / 2 - anchorX * scale;
  const dy = rect.top + rect.height - anchorY * scale;
  return `translate(${dx.toFixed(2)}px, ${dy.toFixed(2)}px) scale(${scale.toFixed(4)})`;
}
