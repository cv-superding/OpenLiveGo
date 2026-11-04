import { connect } from '/shared/socket.js';

const $ = (id) => document.getElementById(id);
const VIEWS = ['overview', 'chat', 'avatar', 'media', 'config', 'check'];

const PLATFORM_NAME = { bilibili: 'B站', douyin: '抖音' };
const PLATFORM_STATE = {
  connected: ['已连', 'ok'],
  connecting: ['连接中', 'warn'],
  reconnecting: ['重连中', 'warn'],
  offline: ['未开播', 'idle'],
  disabled: ['未接入', 'idle'],
};
const RENDERER_NAME = { layers: '分层图片', video: '视频动画', rig: 'WebGL 网格' };
const ACTIVITY_LABEL = { stream: '直播', speech: '她说', danmaku: '弹幕', media: '素材', avatar: '形象' };
const DANMAKU_KIND = {
  danmaku: '弹幕', enter: '进场', gift: '礼物', sc: '醒目留言', guard: '上舰', like: '点赞', follow: '关注',
};
const GROUP_NAME = { runtime: '运行环境', stream: '直播链路', mod: '游戏 Mod', config: '配置项' };
const GROUP_ORDER = ['runtime', 'stream', 'mod', 'config'];
const STATUS_ORDER = { bad: 0, warn: 1, ok: 2 };
const SPEECH_EMOTION = {
  happy: '开心', excited: '兴奋', surprised: '惊讶', sad: '难过', angry: '生气', shy: '害羞',
  smug: '得意', confused: '疑惑', cry: '哭哭', pout: '鼓脸', starry: '星星眼', dizzy: '晕晕', playful: '调皮',
};

const state = {
  online: false,
  mode: '',
  status: null,
  link: null,
  linkReady: false,
  blockers: [],
  activity: [],
  danmaku: [],
  guidance: { items: [], version: 0 },
  packs: [],
  media: [],
  music: null,
  env: null,
  mod: null,
  modError: '',
  modStatus: null,
  persona: null,
  games: null,
  runtime: null,
  currentView: 'overview',
  videoSizeSynced: false,
  statusTimer: 0,
  packsLoaded: false,
  configLoaded: false,
  chatBusy: false,
  packsSeq: 0,
  mediaSeq: 0,
  musicSeq: 0,
  configSeq: 0,
  configLoading: false,
};

/* ---------- 基础 ---------- */

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function setText(id, text, tone) {
  const node = $(id);
  if (!node) return;
  node.textContent = text;
  if (tone) node.dataset.tone = tone;
  else delete node.dataset.tone;
}

function fmtClock(ts) {
  if (!Number.isFinite(ts)) return '';
  return new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
}

function fmtDateTime(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

let toastTimer = 0;
let toastHideTimer = 0;
let previewAudio = null;
function toast(text, tone = 'ok') {
  const box = $('toast');
  if (!box) return;
  box.textContent = text;
  box.dataset.tone = tone;
  box.hidden = false;
  box.classList.remove('show');
  clearTimeout(toastTimer);
  clearTimeout(toastHideTimer);
  requestAnimationFrame(() => box.classList.add('show'));
  toastTimer = setTimeout(() => {
    box.classList.remove('show');
    toastHideTimer = setTimeout(() => { box.hidden = true; }, 220);
  }, 3400);
}

async function api(path, options = {}) {
  const response = await fetch(path, { cache: 'no-store', ...options });
  let data = null;
  try { data = await response.json(); } catch { /* 非 JSON 响应下面统一报错 */ }
  if (!response.ok) {
    throw new Error((data && (data.message || data.error)) || `HTTP ${response.status}`);
  }
  return data;
}

function post(path, body) {
  return api(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
}

/* ---------- 状态合并与渲染 ---------- */

function applyStatus(data) {
  if (!data || data.ok === false) return;
  state.status = { ...(state.status || {}), ...data };
  if (data.mode) state.mode = data.mode;
  if (Array.isArray(data.activity)) {
    state.activity = data.activity.slice(-60);
  }
  if (data.guidance) state.guidance = data.guidance;
  if (data.link) state.link = data.link;
  if (typeof data.link_ready === 'boolean') state.linkReady = data.link_ready;
  if (Array.isArray(data.blockers)) state.blockers = data.blockers;
  const canvas = data.layout && data.layout.canvas;
  if (!state.videoSizeSynced && canvas && $('mediaVideoSize')) {
    $('mediaVideoSize').value = Number(canvas.height) > Number(canvas.width) ? '720x1280' : '1280x720';
    state.videoSizeSynced = true;
  }
  updatePlacePreview();
  renderAll();
}

function renderAll() {
  renderHero();
  renderMetrics();
  renderButtons();
  renderReady();
  renderRecord();
  renderChatSide();
  renderRuntime();
  renderActivity();
  renderGuidance();
  renderDanmaku();
}

function renderRuntime() {
  const mode = state.mode || '';
  setText('checkMode', mode === 'live' ? '正式直播' : mode === 'dry-run' ? '彩排' : mode === 'offline' ? '离线测试' : '—');
  setText('checkHost', state.online ? '运行中' : '没连上', state.online ? 'ok' : 'bad');
  setText('checkPort', location.port || '80');
  const envPath = state.env && state.env.path ? state.env.path : '—';
  setText('checkEnvPath', envPath);
  if ($('checkEnvPath')) $('checkEnvPath').title = envPath;
}

function streamInfo() {
  return (state.status && state.status.stream) || {};
}

function renderHero() {
  const s = state.status || {};
  const stream = streamInfo();
  const live = Boolean(stream.live);
  const mode = s.mode || state.mode || '';
  const alert = live && mode === 'live' && s.bilibili !== 'connected';

  $('hero').dataset.live = live ? 'true' : 'false';
  $('hero').dataset.alert = alert ? 'true' : 'false';

  if (!state.online) $('state').textContent = '主播程序没连上';
  else if (live) $('state').textContent = alert ? '直播中 · 链路有缺口' : '直播中';
  else $('state').textContent = '未开播';

  const modeText = mode === 'live' ? '正式直播' : mode === 'dry-run' ? '彩排（会调用真实模型）' : mode === 'offline' ? '离线测试（不调用付费接口）' : '';
  $('heroNote').textContent = !state.online
    ? '与主播程序的连接已断开'
    : (live ? modeText : (modeText ? `${modeText} · 等待开播` : ''));

  const hint = $('startHint');
  if (!state.online) {
    hint.textContent = '没收到主播程序的心跳，先确认它在运行。';
  } else if (live && alert) {
    hint.textContent = '这场直播还在继续，但平台或形象页没连上，观众可能看不到画面。';
  } else if (mode === 'live' && !state.linkReady) {
    const names = { obs: 'OBS', platform: '弹幕平台', avatar: '形象页' };
    hint.textContent = `开播前还差：${(state.blockers.length ? state.blockers : ['obs', 'platform', 'avatar']).map((k) => names[k] || k).join('、')}。`;
  } else if (mode === 'live') {
    hint.textContent = 'OBS、平台、形象页三环齐全，可以开播。开播/下播也会跟着平台信号自动走。';
  } else {
    hint.textContent = '测试模式：开播只走会话流程，不连平台；按钮仍然可以用来验证道别、日记和动态。';
  }
  tick();
}

function tick() {
  const node = $('since');
  if (!node) return;
  const stream = streamInfo();
  if (!stream.live) {
    node.textContent = stream.since ? `上次开播：${fmtDateTime(stream.since)}` : '—';
    return;
  }
  const started = stream.since ? new Date(stream.since) : null;
  if (!started || Number.isNaN(started.getTime())) {
    node.textContent = '刚刚开播';
    return;
  }
  const minutes = Math.max(0, Math.floor((Date.now() - started.getTime()) / 60000));
  node.textContent = minutes < 1 ? '刚刚开播' : `已经播了 ${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}
setInterval(tick, 30000);

function renderMetrics() {
  const s = state.status || {};
  const platformState = s.bilibili || 'disabled';
  const platformName = PLATFORM_NAME[s.platform] || s.platform || '';
  const [pText, pTone] = PLATFORM_STATE[platformState] || ['断开', 'bad'];
  setText('mPlatform', platformState === 'disabled' ? pText : `${platformName} ${pText}`.trim(),
    state.online ? pTone : 'idle');

  const viewers = Number(s.viewers);
  if (platformState === 'connected' && Number.isFinite(viewers) && viewers > 0) {
    setText('mViewers', String(viewers), null);
  } else {
    setText('mViewers', '—', 'idle');
  }

  if (s.game_stream && s.game_online) setText('mGame', '游戏中', 'ok');
  else if (s.game_online) setText('mGame', '已连接', 'warn');
  else setText('mGame', '未连接', 'idle');

  if (s.avatar_ready) setText('mAvatar', s.speaking ? '说话中' : '就位', 'ok');
  else setText('mAvatar', '等待', 'idle');

  if (s.speaking) setText('mVoice', '说话中', 'ok');
  else if (s.avatar_ready) setText('mVoice', '就位', 'ok');
  else setText('mVoice', '等待形象', 'idle');

  const mode = s.mode || '';
  setText('mMode', mode === 'live' ? '正式直播' : mode === 'dry-run' ? '彩排' : mode === 'offline' ? '离线测试' : '—',
    mode === 'live' ? 'ok' : 'idle');
}

function renderButtons() {
  const online = state.online;
  const live = Boolean(streamInfo().live);
  const mode = state.mode || (state.status && state.status.mode) || '';
  const canStart = online && !live && (mode !== 'live' || state.linkReady);
  const start = $('start');
  const end = $('end');
  if (!start || !end) return;
  start.disabled = !canStart;
  if (live) start.textContent = '直播中';
  else if (mode === 'live' && online && state.link === null) start.textContent = '检测链路…';
  else if (mode === 'live' && online && !state.linkReady) start.textContent = '链路未就绪';
  else start.textContent = '开播';
  end.disabled = !online || !live;
}

function renderReady() {
  const box = $('readyList');
  if (!box) return;
  if (!state.online) {
    box.replaceChildren(el('p', 'note', '主播程序没连上，无法检测链路。'));
    setText('readyHint', '重新连接后会自动刷新。');
    return;
  }
  const link = state.link;
  if (!link) {
    box.replaceChildren(el('p', 'note', '正在读取 OBS / 平台 / 形象状态…'));
    setText('readyHint', '');
    return;
  }
  const s = state.status || {};
  const platformState = s.bilibili || 'disabled';
  const rows = [
    ['obs', 'OBS', link.obs, link.obs ? '运行中' : '没开'],
    ['platform', '弹幕平台', link.platform, platformState === 'disabled' ? '未接入' : (PLATFORM_STATE[platformState] || ['未接入'])[0]],
    ['avatar', '形象页', link.avatar, link.avatar ? '就位' : '没连上'],
    ['game', '游戏数据', link.game, link.game ? '已连接' : '未连接'],
  ];
  box.replaceChildren();
  for (const [key, label, ok, detail] of rows) {
    const row = el('div', 'ready-row');
    const idle = key === 'game' || (key === 'platform' && platformState === 'disabled');
    row.dataset.tone = ok ? 'ok' : idle ? 'idle' : 'bad';
    row.append(el('span', 'ready-dot'), el('span', '', label), el('b', '', detail));
    box.appendChild(row);
  }

  const mode = state.mode || '';
  const names = { obs: 'OBS', platform: '弹幕平台', avatar: '形象页' };
  if (mode === 'live') {
    setText('readyHint', state.linkReady ? '三环齐全，可以开播。'
      : `开播前还差：${(state.blockers.length ? state.blockers : ['obs', 'platform', 'avatar']).map((k) => names[k] || k).join('、')}。`);
  } else {
    setText('readyHint', '测试模式不要求平台链路；OBS 和形象页仍然决定观众能不能看到画面。');
  }
}

function renderRecord() {
  const stream = streamInfo();
  setText('rSince', stream.since ? fmtDateTime(stream.since) : '—');
  setText('rDiary', stream.diary || '—');
  setText('rDynamic', stream.dynamic || '—');
  const gifts = state.activity.filter((item) => item.danmaku_kind === 'gift').length;
  const enters = state.activity.filter((item) => item.danmaku_kind === 'enter').length;
  setText('rInteract', gifts || enters ? `礼物 ${gifts} · 进场 ${enters}` : '—');
}

function renderChatSide() {
  const s = state.status || {};
  const live = Boolean(streamInfo().live);
  setText('chatLive', !state.online ? '主播程序没连上' : live ? '直播中' : '未开播', !state.online ? 'bad' : live ? 'ok' : 'idle');
  setText('chatVoice', s.speaking ? '说话中' : s.avatar_ready ? '就位' : '等待形象', s.avatar_ready ? 'ok' : 'idle');
  setText('chatGame', s.game_online ? (s.game_stream ? '游戏中' : '已连接') : '未连接', s.game_online ? 'ok' : 'idle');
  const platformState = s.bilibili || 'disabled';
  const [pText, pTone] = PLATFORM_STATE[platformState] || ['断开', 'bad'];
  const platformName = PLATFORM_NAME[s.platform] || s.platform || '';
  setText('chatPlatform', platformState === 'disabled' ? pText : `${platformName} ${pText}`.trim(),
    platformState === 'disabled' ? 'idle' : pTone);
}

/* ---------- 活动流 / 弹幕 / 建议 ---------- */

let activitySig = null;
function renderActivity() {
  const feed = $('activityFeed');
  if (!feed) return;
  const sig = state.activity.map((item) => `${item.ts || 0}:${item.kind || ''}:${item.text || ''}`).join('|');
  if (sig === activitySig) return;
  activitySig = sig;
  const scroll = feed.scrollTop;
  feed.replaceChildren();
  const items = state.activity.slice(-40).reverse();
  if (!items.length) {
    feed.appendChild(el('li', 'feed-empty', '还没有动态。开播后这里会显示弹幕、她说过的话、素材生成和形象动作。'));
  } else {
    for (const item of items) {
      const row = el('li', 'feed-row');
      row.dataset.kind = item.kind || '';
      row.append(el('span', 'feed-badge', ACTIVITY_LABEL[item.kind] || item.kind || '动态'),
                 el('span', 'feed-text', item.text || ''),
                 el('time', 'feed-time', fmtClock(item.ts)));
      feed.appendChild(row);
    }
  }
  feed.scrollTop = scroll;
  setText('activityCount', `${state.activity.length} 条`);

  const speech = $('speechFeed');
  if (speech) {
    const spoken = state.activity.filter((item) => item.kind === 'speech').slice(-12).reverse();
    speech.replaceChildren();
    if (!spoken.length) {
      speech.appendChild(el('li', 'feed-empty', '她说过的话会显示在这里。'));
    } else {
      for (const item of spoken) {
        const row = el('li', 'feed-row');
        row.dataset.kind = 'speech';
        const emotion = SPEECH_EMOTION[item.emotion] || '';
        row.append(el('span', 'feed-badge', '她说'),
                   el('span', 'feed-text', item.text || ''),
                   el('time', 'feed-time', emotion || fmtClock(item.ts)));
        speech.appendChild(row);
      }
    }
  }
}

let guidanceSig = null;
function renderGuidance() {
  const box = $('guidanceList');
  if (!box) return;
  const items = (state.guidance && state.guidance.items) || [];
  const sig = JSON.stringify(items);
  if (sig === guidanceSig) return;
  guidanceSig = sig;
  box.replaceChildren();
  setText('guidanceCount', `${items.length} 条`);
  if (!items.length) {
    box.appendChild(el('p', 'empty-inline', '暂时没有观众建议。她回弹幕时听出的打法主意会摆在这里，打牌的 AI 会参考。'));
    return;
  }
  for (const item of items) {
    const node = el('div', 'guidance-item');
    const head = el('div', 'guidance-head');
    head.append(el('span', 'guidance-name', item.name || '观众'),
                el('span', 'guidance-age', Number.isFinite(item.age) ? `${item.age} 秒前` : ''));
    node.append(head, el('p', 'guidance-text', item.text || ''));
    box.appendChild(node);
  }
}

let danmakuSig = null;
function renderDanmaku() {
  const box = $('danmakuList');
  if (!box) return;
  const sig = state.danmaku.map((item) => item.id || item.time).join('|');
  if (sig === danmakuSig) return;
  danmakuSig = sig;
  box.replaceChildren();
  setText('danmakuCount', `${state.danmaku.length} 条`);
  if (!state.danmaku.length) {
    box.appendChild(el('p', 'empty-inline', '还没有弹幕。'));
    return;
  }
  for (const item of [...state.danmaku].reverse()) {
    const row = el('div', 'danmaku-row');
    const name = el('span', 'dm-name', item.name || '观众');
    const text = el('span', 'dm-text', item.text || '');
    const kind = el('span', 'dm-kind', DANMAKU_KIND[item.kind] || item.kind || '');
    kind.dataset.kind = item.kind || '';
    row.append(name, text, kind);
    box.appendChild(row);
  }
  renderRecord();
}

function addDanmaku(item) {
  if (!item || !item.id) return;
  if (state.danmaku.some((row) => row.id === item.id)) return;
  state.danmaku.push(item);
  if (state.danmaku.length > 30) state.danmaku.splice(0, state.danmaku.length - 30);
  renderDanmaku();
}

/* ---------- 开播 / 下播 ---------- */

async function streamAction(action) {
  if (action === 'end' && !window.confirm('确定下播？她会先道别，然后整理记忆、写日记、发动态。')) return;
  const start = $('start');
  const end = $('end');
  if (start) start.disabled = true;
  if (end) end.disabled = true;
  try {
    const result = await post('/api/stream', { action });
    toast(action === 'end' ? (result.message || '已下播') : '已开播', 'ok');
  } catch (error) {
    toast(`操作失败：${error.message}`, 'bad');
  } finally {
    setTimeout(() => pollStatus(), 700);
  }
}

/* ---------- 轮询 ---------- */

let statusSeq = 0;
async function pollStatus(silent = true) {
  const seq = ++statusSeq;
  try {
    const data = await api('/api/status');
    if (seq !== statusSeq) return;
    applyStatus(data);
  } catch (error) {
    if (seq === statusSeq && !silent) toast(`读取状态失败：${error.message}`, 'bad');
  }
}

function startPoll() {
  stopPoll();
  pollStatus();
  state.statusTimer = setInterval(() => pollStatus(), 5000);
}

function stopPoll() {
  if (state.statusTimer) {
    clearInterval(state.statusTimer);
    state.statusTimer = 0;
  }
}

/* ---------- 页签 ---------- */

function showView(name, updateHash = true) {
  if (!VIEWS.includes(name)) name = 'overview';
  if (name !== 'config' && previewAudio) {
    previewAudio.pause();
    previewAudio = null;
  }
  state.currentView = name;
  document.querySelectorAll('.tab').forEach((tab) => tab.classList.toggle('is-active', tab.dataset.view === name));
  document.querySelectorAll('.view').forEach((view) => view.classList.toggle('is-active', view.id === `view-${name}`));
  if (updateHash && location.hash !== `#${name}`) history.replaceState(null, '', `#${name}`);
  // 从很长的配置页切回概览时，浏览器会保留原来的滚动位置，看起来像一片空白。
  document.scrollingElement.scrollTop = 0;
  enterView(name);
}

function enterView(name) {
  if (name === 'avatar') loadPacks();
  else if (name === 'media') {
    loadMedia();
    loadMusic();
    updatePlacePreview();
  } else if (name === 'config') loadConfig();
  else if (name === 'check') {
    loadPreflight();
    loadCheckMod();
    if (!state.env) loadConfig();
  } else if (name === 'overview') {
    renderAll();
    if (!state.statusTimer) startPoll();
  }
}

/* ---------- 互动 ---------- */

async function sendFake(kind) {
  if (state.chatBusy) return;
  const name = ($('chatName').value || '').trim() || '测试观众';
  const text = ($('chatText').value || '').trim();
  if (kind === 'danmaku' && !text) {
    toast('先写一条弹幕内容', 'bad');
    $('chatText').focus();
    return;
  }
  const buttons = ['sendDanmaku', 'sendEnter', 'sendGift', 'sendLike'].map($).filter(Boolean);
  state.chatBusy = true;
  buttons.forEach((button) => { button.disabled = true; });
  try {
    await post('/api/test-chat', { kind, name, text: kind === 'gift' ? '小花花' : text });
    const log = $('chatLog');
    if (log) {
      const line = el('li', '', `${name}：${kind === 'enter' ? '（进场）' : kind === 'gift' ? '（送礼）' : kind === 'like' ? '（点赞）' : text}`);
      log.prepend(line);
      while (log.children.length > 30) log.lastElementChild.remove();
    }
    if (kind === 'danmaku') $('chatText').value = '';
    toast('已投递，等她回应', 'ok');
  } catch (error) {
    toast(`发送失败：${error.message}`, 'bad');
  } finally {
    state.chatBusy = false;
    buttons.forEach((button) => { button.disabled = false; });
  }
}

/* ---------- 形象 ---------- */

async function loadPacks() {
  const grid = $('packGrid');
  if (!grid) return;
  const seq = ++state.packsSeq;
  try {
    const data = await api('/api/avatar/packs');
    if (seq !== state.packsSeq) return;
    state.packs = data.items || [];
    state.packsLoaded = true;
    renderPacks();
  } catch (error) {
    if (seq === state.packsSeq) {
      state.packs = [];
      setText('packName', '—');
      renderActions(null);
      grid.replaceChildren(el('p', 'note', `读不到形象列表：${error.message}`));
    }
  }
}

function renderPacks() {
  const grid = $('packGrid');
  if (!grid) return;
  grid.replaceChildren();
  const items = state.packs || [];
  if (!items.length) {
    grid.appendChild(el('p', 'note', '没有可用的形象包。检查 overlay/avatar/packs/ 下是否有 pack.json。'));
    return;
  }
  const current = items.find((item) => item.current) || items[0];
  setText('packName', current ? current.name : '—');
  for (const item of items) {
    const card = el('div', `pack-card${item.current ? ' is-current' : ''}`);
    const top = el('div', 'pack-top');
    top.append(el('span', 'pack-name', item.name || item.id));
    top.append(el('span', `tag${item.commercial ? ' ok' : ' warn'}`, item.commercial ? '可商用' : '仅限非商用'));
    const meta = el('div', 'pack-meta',
      `${RENDERER_NAME[item.renderer] || item.renderer} · 表情 ${(item.emotions || []).length} · 动作 ${(item.actions || []).length}`);
    const foot = el('div', 'pack-foot');
    foot.append(el('span', 'tag', item.current ? '使用中' : ''));
    const button = el('button', 'btn btn-small', item.current ? '使用中' : '使用这个形象');
    button.type = 'button';
    button.disabled = Boolean(item.current);
    button.addEventListener('click', async () => {
      button.disabled = true;
      button.textContent = '切换中…';
      try {
        const result = await post('/api/avatar/pack', { pack: item.pack });
        toast(result.message || '已切换形象', result.ok ? 'ok' : 'bad');
        await loadPacks();
      } catch (error) {
        toast(`切换失败：${error.message}`, 'bad');
        button.disabled = false;
        button.textContent = '使用这个形象';
      }
    });
    foot.appendChild(button);
    card.append(top, meta, foot);
    grid.appendChild(card);
  }
  renderActions(current);
}

function renderActions(pack) {
  const box = $('avatarActions');
  if (!box) return;
  box.replaceChildren();
  const actions = (pack && pack.actions) || [];
  if (!actions.length) {
    box.appendChild(el('p', 'empty-inline', '当前形象没有可手动触发的动作。'));
    return;
  }
  for (const action of actions) {
    const button = el('button', 'btn btn-small', action === 'dance' ? '跳舞' : action);
    button.type = 'button';
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const result = await post('/api/avatar/action', { action });
        toast(result.message || `已触发 ${action}`, result.ok ? 'ok' : 'bad');
      } catch (error) {
        toast(`触发失败：${error.message}`, 'bad');
      } finally {
        button.disabled = false;
      }
    });
    box.appendChild(button);
  }
}

/* ---------- 素材 ---------- */

function readPlace() {
  const value = (id, fallback) => {
    const node = $(id);
    const number = node ? Number(node.value) : NaN;
    return Number.isFinite(number) ? Math.min(100, Math.max(0, number)) : fallback;
  };
  return {
    x: value('mpX', 70) / 100,
    y: value('mpY', 14) / 100,
    w: Math.max(5, value('mpW', 26)) / 100,
    h: Math.max(5, value('mpH', 30)) / 100,
    ttl: Math.max(3, Math.min(120, Number($('mediaTtl').value) || 25)),
  };
}

function savePlace() {
  try {
    localStorage.setItem('mediaPlace', JSON.stringify({
      x: $('mpX').value, y: $('mpY').value, w: $('mpW').value, h: $('mpH').value,
    }));
  } catch { /* 缓存损坏不影响使用 */ }
}

function loadPlace() {
  try {
    const raw = localStorage.getItem('mediaPlace');
    if (!raw) return;
    const place = JSON.parse(raw);
    for (const key of ['x', 'y', 'w', 'h']) {
      const node = $(`mp${key.toUpperCase()}`);
      if (node && place[key] != null && place[key] !== '') node.value = place[key];
    }
  } catch { /* 忽略损坏的缓存 */ }
}

function updatePlacePreview() {
  const box = $('placeBox');
  const preview = $('placePreview');
  if (!box) return;
  const canvas = state.status && state.status.layout && state.status.layout.canvas;
  if (preview) {
    const width = Number(canvas && canvas.width) || 1920;
    const height = Number(canvas && canvas.height) || 1080;
    preview.style.aspectRatio = `${width} / ${height}`;
  }
  const place = readPlace();
  box.style.left = `${place.x * 100}%`;
  box.style.top = `${place.y * 100}%`;
  box.style.width = `${place.w * 100}%`;
  box.style.height = `${place.h * 100}%`;
}

async function loadMedia() {
  const grid = $('mediaGrid');
  if (!grid) return;
  const seq = ++state.mediaSeq;
  try {
    const data = await api('/api/media/list');
    if (seq !== state.mediaSeq) return;
    state.media = data.items || [];
    renderMedia();
  } catch (error) {
    if (seq === state.mediaSeq) {
      grid.replaceChildren(el('p', 'note', `读不到素材：${error.message}`));
    }
  }
}

function renderMedia() {
  const grid = $('mediaGrid');
  if (!grid) return;
  grid.replaceChildren();
  if (!state.media.length) {
    grid.appendChild(el('p', 'note', '还没有生成过素材。上面的「生成并贴上画面」会保存在本机。'));
    return;
  }
  for (const item of state.media) {
    const card = el('div', 'media-card');
    let thumb;
    if (item.kind === 'video') {
      thumb = document.createElement('video');
      thumb.className = 'media-thumb';
      thumb.src = item.url;
      thumb.muted = true;
      thumb.loop = true;
      thumb.playsInline = true;
      thumb.preload = 'metadata';
      thumb.controls = true;
    } else {
      thumb = document.createElement('img');
      thumb.className = 'media-thumb';
      thumb.src = item.url;
      thumb.alt = '';
      thumb.loading = 'lazy';
    }
    const info = el('div', 'media-info');
    const label = el('span', 'media-name', `${item.kind === 'video' ? '视频' : '图片'} · ${new Date(item.mtime * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}`);
    const button = el('button', 'btn btn-mini', '贴上');
    button.type = 'button';
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const result = await post('/api/media/show', { url: item.url, ...readPlace() });
        toast(result.message || '已贴上画面', result.ok ? 'ok' : 'bad');
      } catch (error) {
        toast(`贴图失败：${error.message}`, 'bad');
      } finally {
        button.disabled = false;
      }
    });
    info.append(label, button);
    card.append(thumb, info);
    grid.appendChild(card);
  }
}

async function generateMedia() {
  const prompt = ($('mediaPrompt').value || '').trim();
  if (!prompt) {
    toast('先写想让她画什么', 'bad');
    $('mediaPrompt').focus();
    return;
  }
  const kind = $('mediaKind').value === 'video' ? 'video' : 'image';
  const [videoWidth, videoHeight] = String($('mediaVideoSize').value || '1280x720')
    .split('x').map((value) => Number(value) || 0);
  const button = $('generateMedia');
  const status = $('mediaStatus');
  const label = button.textContent;
  button.disabled = true;
  button.textContent = kind === 'video' ? '生成中（1~2 分钟）…' : '生成中…';
  status.textContent = kind === 'video' ? '视频生成中，可能要一两分钟，可以先去别的页签。' : '图片生成中…';
  savePlace();
  try {
    const result = await post('/api/media/generate', {
      kind,
      prompt,
      size: $('mediaSize').value,
      width: videoWidth,
      height: videoHeight,
      ...readPlace(),
    });
    toast(result.message || '已生成并贴到画面', result.ok ? 'ok' : 'bad');
    status.textContent = result.message || '已生成并贴到画面';
    await loadMedia();
  } catch (error) {
    status.textContent = `生成失败：${error.message}`;
    toast(`生成失败：${error.message}`, 'bad');
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

/* ---------- 点歌台 ---------- */

function renderMusic() {
  const music = state.music;
  const badge = $('musicBadge');
  const now = $('musicNow');
  const queue = $('musicQueue');
  if (!badge || !now || !queue) return;
  if (!music) {
    badge.textContent = '读取中…';
    return;
  }
  if (!music.enabled) {
    badge.textContent = '未启用';
    now.replaceChildren(el('p', 'note', '点歌台在 config.yaml 的 music.enabled 关闭了。'));
    queue.replaceChildren();
    return;
  }
  badge.textContent = music.ready ? `曲库 ${music.library} 首` : '曲库为空';
  now.replaceChildren();
  if (music.current) {
    const row = el('div', 'music-title');
    row.append(el('b', '', music.current.title || music.current.name || '未知曲目'));
    if (music.current.artist) row.append(el('span', '', music.current.artist));
    const meta = el('p', '', `${music.current.user || '控制台'} 点的${music.paused ? ' · 已暂停' : ''}`);
    now.append(row, meta);
  } else {
    now.append(el('p', 'note', '还没有点歌。弹幕发「点歌 歌名」，或在这里手动点。'));
  }
  queue.replaceChildren();
  (music.queue || []).forEach((item, index) => {
    const row = el('div', 'mq-item');
    row.append(el('i', '', String(index + 1)), el('span', '', item.title || item.name || '未知曲目'),
      el('em', '', item.user || ''));
    queue.append(row);
  });
  $('musicBadge').title = music.folder || '';
  if ($('musicPause')) $('musicPause').textContent = music.paused ? '继续' : '暂停';
  if ($('musicVolume') && document.activeElement !== $('musicVolume')) {
    $('musicVolume').value = String(Math.round((Number(music.volume) || 0) * 100));
  }
}

async function loadMusic() {
  const seq = ++state.musicSeq;
  try {
    const data = await api('/api/music/state');
    if (seq !== state.musicSeq) return;
    state.music = { ...(state.music || {}), ...data };
    renderMusic();
  } catch (error) {
    if (seq === state.musicSeq && $('musicBadge')) $('musicBadge').textContent = '读取失败';
  }
}

async function musicAction(action, extra = {}) {
  try {
    const data = await post('/api/music/action', { action, ...extra });
    if (data && data.ok === false) {
      toast(data.message || '点歌操作失败', 'bad');
      return null;
    }
    if (data) {
      const { ok, message, tracks, ...rest } = data;
      state.music = { ...(state.music || {}), ...rest };
      renderMusic();
      if (message) toast(message, 'ok');
    }
    return data;
  } catch (error) {
    toast(`点歌操作失败：${error.message}`, 'bad');
    return null;
  }
}

function addMusic() {
  const node = $('musicQuery');
  const query = (node && node.value || '').trim();
  if (!query) {
    toast('先写歌名', 'bad');
    if (node) node.focus();
    return;
  }
  musicAction('add', { query }).then((data) => {
    if (node && data && data.ok !== false) node.value = '';
  });
}

/* ---------- 配置 ---------- */

async function loadConfig(force = false) {
  // 已经渲染过就保留用户正在编辑的内容；切页签回来不该把输入重置。
  if (!force && (state.configLoaded || state.configLoading)) return;
  const seq = ++state.configSeq;
  state.configLoading = true;
  try {
    const fail = (error) => ({ ok: false, message: error.message });
    const [env, mod, persona, games, runtime] = await Promise.all([
      api('/api/env-config').catch(fail),
      api('/api/mod-config').catch(fail),
      api('/api/persona').catch(fail),
      api('/api/games').catch(fail),
      api('/api/runtime-config').catch(fail),
    ]);
    // 重新读取/并发加载时，只让最后一次结果落地。
    if (seq !== state.configSeq) return;
    state.env = env && env.ok ? env : null;
    state.mod = mod && mod.ok ? mod : null;
    state.modError = mod && mod.ok === false ? (mod.message || '') : '';
    state.persona = persona && persona.ok ? persona : null;
    state.games = games && games.ok ? games : null;
    state.runtime = runtime && runtime.ok ? runtime : null;
    state.configLoaded = Boolean(state.env);
    renderConfig();
  } finally {
    if (seq === state.configSeq) state.configLoading = false;
  }
}

function renderConfig() {
  const env = state.env;
  if (!env) {
    for (const id of ['endpointList', 'ttsFields', 'liveFields', 'mediaFields']) {
      const box = $(id);
      if (box) box.replaceChildren(el('p', 'note', '读不到配置：主播程序可能没启动。'));
    }
    const personaBox = $('personaText');
    if (personaBox) personaBox.placeholder = '读不到人格卡，主播程序可能没启动。';
    return;
  }
  renderEndpoints(env.endpoints || []);
  renderFieldGroup('tts', 'ttsFields');
  renderFieldGroup('live', 'liveFields');
  renderFieldGroup('media', 'mediaFields');
  renderPersona();
  renderGames();
  renderModFields();
  renderRuntimeFields();
  snapshotEnvFields();
}

function runtimeField(label, id, value, key, type = 'text') {
  const wrap = el('label', 'cfg-field');
  wrap.appendChild(el('span', '', label));
  const input = document.createElement('input');
  input.id = id;
  input.dataset.runtime = key;
  input.type = type;
  input.value = String(value);
  if (type === 'number') {
    input.min = key === 'serverPort' ? '1024' : '1';
    input.max = '65535';
  }
  wrap.appendChild(input);
  return wrap;
}

function renderRuntimeFields() {
  const box = $('runtimeFields');
  if (!box) return;
  box.replaceChildren();
  const runtime = state.runtime;
  if (!runtime) {
    box.appendChild(el('p', 'note', '读不到网络与服务配置。'));
    setText('runtimeBadge', '读取失败', 'bad');
    return;
  }
  const net = runtime.network || {};
  const server = runtime.server || {};
  const modeWrap = el('label', 'cfg-field');
  modeWrap.appendChild(el('span', '', '代理模式'));
  const select = document.createElement('select');
  select.id = 'rtMode';
  select.dataset.runtime = 'mode';
  select.append(new Option('跟随系统代理', 'system'), new Option('手动代理', 'proxy'), new Option('直连', 'direct'));
  select.value = net.mode || 'system';
  modeWrap.appendChild(select);
  box.appendChild(modeWrap);
  box.appendChild(runtimeField('代理地址', 'rtHost', net.host || '127.0.0.1', 'host'));
  box.appendChild(runtimeField('代理端口', 'rtPort', net.port || 7897, 'port', 'number'));
  box.appendChild(runtimeField('服务端口', 'rtServerPort', server.port || location.port || 8765, 'serverPort', 'number'));

  const refreshMode = () => {
    const proxy = select.value === 'proxy';
    for (const id of ['rtHost', 'rtPort']) {
      const node = $(id);
      if (node) node.disabled = !proxy;
    }
  };
  select.addEventListener('change', refreshMode);
  refreshMode();

  const currentPort = runtime.currentPort || location.port;
  if (runtime.restartRequired) setText('runtimeBadge', `已保存 ${server.port}，重启后生效`, 'warn');
  else setText('runtimeBadge', `当前端口 ${currentPort}`, 'ok');
  setText('runtimeResult', '');
}

function readRuntimeForm() {
  if (!$('rtMode') || !$('rtServerPort')) return null;
  return {
    server: { port: Number($('rtServerPort').value) },
    network: {
      mode: $('rtMode').value,
      host: ($('rtHost').value || '').trim(),
      port: Number($('rtPort').value),
    },
  };
}

function validateRuntimeForm(payload) {
  if (!payload) return '网络配置还没读取';
  const mode = payload.network.mode;
  if (!['system', 'proxy', 'direct'].includes(mode)) return '代理模式不合法';
  if (mode === 'proxy') {
    if (!payload.network.host) return '手动代理需要填地址';
    if (!Number.isInteger(payload.network.port) || payload.network.port < 1 || payload.network.port > 65535) {
      return '代理端口要在 1~65535 之间';
    }
  }
  if (!Number.isInteger(payload.server.port) || payload.server.port < 1024 || payload.server.port > 65535) {
    return '服务端口要在 1024~65535 之间';
  }
  if (mode === 'proxy' && payload.network.port === payload.server.port) {
    return '代理端口不能和服务端口相同';
  }
  return '';
}

function runtimeUnchanged(payload) {
  const saved = state.runtime;
  if (!saved || !saved.server || !saved.network) return false;
  return Number(saved.server.port) === payload.server.port
    && saved.network.mode === payload.network.mode
    && saved.network.host === payload.network.host
    && Number(saved.network.port) === payload.network.port;
}

function snapshotEnvFields() {
  // 只提交用户真正改过的非密钥字段：打开配置页再点保存，
  // 不应该顺手把「没填 TTS_PROVIDER」写成 elevenlabs 这种隐式改动。
  state.origEnv = {};
  document.querySelectorAll('#view-config [data-scope="env"][data-key]').forEach((node) => {
    state.origEnv[node.dataset.key] = node.type === 'password' ? null : node.value;
  });
}

function fieldNode(field, scope) {
  const wrap = el('label', `cfg-field${field.key === 'DOUYIN_ROOM_ID' ? ' is-wide' : ''}`);
  const head = el('span', '', field.name || field.key);
  if (field.secret && field.set) {
    const hint = el('em', 'hint', `已设置 ${field.value || ''}`);
    head.appendChild(hint);
  }
  wrap.appendChild(head);

  if (field.kind === 'select') {
    const select = document.createElement('select');
    select.dataset.scope = scope;
    select.dataset.key = field.key;
    for (const choice of field.choices || []) select.appendChild(new Option(choice, choice));
    // 没写 TTS_PROVIDER 时运行时的实际默认是 elevenlabs，别让界面显示成 edge。
    const fallback = field.key === 'TTS_PROVIDER' ? 'elevenlabs' : ((field.choices && field.choices[0]) || '');
    select.value = field.value || fallback;
    wrap.appendChild(select);
  } else {
    const input = document.createElement('input');
    input.dataset.scope = scope;
    input.dataset.key = field.key;
    input.type = field.secret ? 'password' : 'text';
    input.value = field.secret ? '' : (field.value || '');
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.placeholder = field.secret ? (field.set ? '留空则不修改' : '还没设置，粘贴到这里') : '';
    if (field.key === 'DOUYIN_ROOM_ID') {
      const row = el('div', 'inline-test');
      row.appendChild(input);
      const button = el('button', 'btn btn-small', '验证');
      button.type = 'button';
      button.addEventListener('click', async () => {
        const help = wrap.querySelector('.field-help');
        if (!input.value.trim()) {
          if (help) { help.textContent = '先填内容再验证'; help.dataset.tone = 'bad'; }
          return;
        }
        button.disabled = true;
        button.textContent = '解析中…';
        if (help) { help.textContent = '正在请求抖音…'; delete help.dataset.tone; }
        try {
          const result = await api(`/api/douyin-check?value=${encodeURIComponent(input.value.trim())}`);
          if (result.ok) {
            if (help) { help.textContent = `内部房间 ID：${result.roomId}`; help.dataset.tone = 'ok'; }
            toast('直播间识别成功', 'ok');
          } else {
            if (help) { help.textContent = result.message || '识别失败'; help.dataset.tone = 'bad'; }
            toast(result.message || '识别失败', 'bad');
          }
        } catch (error) {
          if (help) { help.textContent = error.message; help.dataset.tone = 'bad'; }
        } finally {
          button.disabled = false;
          button.textContent = '验证';
        }
      });
      row.appendChild(button);
      wrap.appendChild(row);
      const help = el('em', 'field-help', '分享文案整段粘进来也行，会自动摘出链接');
      wrap.appendChild(help);
      return wrap;
    }
    wrap.appendChild(input);
  }
  return wrap;
}

function renderFieldGroup(groupId, containerId) {
  const box = $(containerId);
  if (!box) return;
  box.replaceChildren();
  const group = state.env && (state.env.groups || []).find((item) => item.id === groupId);
  if (!group || !(group.fields || []).length) {
    box.appendChild(el('p', 'note', '这一组没有可编辑项。'));
    return;
  }
  for (const field of group.fields) box.appendChild(fieldNode(field, 'env'));
}

function renderEndpoints(items) {
  const box = $('endpointList');
  if (!box) return;
  box.replaceChildren();
  const list = items && items.length ? items : [{ name: '', baseUrl: '', model: '', apiKeySet: false, apiKeyTail: '' }];
  list.forEach((endpoint, index) => {
    const row = el('div', 'ep-row');
    const keySet = Boolean(endpoint.apiKeySet || endpoint.keySet);
    row.dataset.keySet = keySet ? '1' : '0';
    const head = el('div', 'ep-head');
    head.append(el('span', 'ep-index', String(index + 1)));
    const name = document.createElement('input');
    name.className = 'ep-name';
    name.dataset.ep = 'name';
    name.value = endpoint.name || '';
    name.placeholder = '备注名（自定义）';
    head.appendChild(name);
    const remove = el('button', 'btn btn-mini', '删除');
    remove.type = 'button';
    remove.addEventListener('click', () => {
      const current = readEndpoints();
      if (current.length <= 1) {
        toast('至少保留一个模型端点', 'bad');
        return;
      }
      current.splice(index, 1);
      renderEndpoints(current);
    });
    head.appendChild(remove);
    row.appendChild(head);

    const fields = el('div', 'ep-fields');
    fields.appendChild(epField('接口地址', 'baseUrl', endpoint.baseUrl || '', 'https://api.deepseek.com/v1'));
    fields.appendChild(epField('API Key', 'apiKey', endpoint.apiKey || '',
      keySet ? `已设置 ${endpoint.apiKeyTail || ''}，留空不改` : '还没设置，粘贴 Key', true));
    fields.appendChild(epField('模型', 'model', endpoint.model || '', 'deepseek-chat'));
    row.appendChild(fields);

    const actions = el('div', 'ep-actions');
    const test = el('button', 'btn btn-mini', '测试连通');
    test.type = 'button';
    const result = el('p', 'ep-result');
    result.hidden = true;
    test.addEventListener('click', async () => {
      const values = readEndpointRow(row);
      if (!values.baseUrl || !values.model) {
        result.hidden = false;
        result.dataset.tone = 'bad';
        result.textContent = '先填接口地址和模型';
        return;
      }
      test.disabled = true;
      test.textContent = '测试中…';
      result.hidden = false;
      result.dataset.tone = 'idle';
      result.textContent = '正在请求…';
      try {
        const data = await post('/api/test-endpoint', values);
        result.dataset.tone = data.ok ? 'ok' : 'bad';
        result.textContent = `${data.message || ''}${data.reply ? '　回复：' + data.reply : ''}`;
      } catch (error) {
        result.dataset.tone = 'bad';
        result.textContent = error.message;
      } finally {
        test.disabled = false;
        test.textContent = '测试连通';
      }
    });
    actions.append(test, result);
    row.appendChild(actions);
    box.appendChild(row);
  });
}

function epField(label, key, value, placeholder, secret = false) {
  const wrap = document.createElement('label');
  wrap.appendChild(el('span', '', label));
  const input = document.createElement('input');
  input.dataset.ep = key;
  input.type = secret ? 'password' : 'text';
  // 服务端下发的是掩码/空值；界面内部重绘（增删行）时把用户刚输入的 key 带上。
  input.value = value || '';
  input.placeholder = placeholder || '';
  input.autocomplete = secret ? 'new-password' : 'off';
  input.spellcheck = false;
  wrap.appendChild(input);
  return wrap;
}

function readEndpointRow(row) {
  return {
    name: row.querySelector('[data-ep="name"]').value.trim(),
    baseUrl: row.querySelector('[data-ep="baseUrl"]').value.trim(),
    apiKey: row.querySelector('[data-ep="apiKey"]').value.trim(),
    model: row.querySelector('[data-ep="model"]').value.trim(),
    keySet: row.dataset.keySet === '1',
    apiKeySet: row.dataset.keySet === '1',
  };
}

function readEndpoints() {
  return [...document.querySelectorAll('#endpointList .ep-row')].map(readEndpointRow);
}

function renderPersona() {
  const area = $('personaText');
  if (!area) return;
  const persona = state.persona;
  if (!persona) {
    area.placeholder = '读不到人格卡，主播程序可能没启动。';
    setText('personaPath', '');
    return;
  }
  area.value = persona.text || '';
  setText('personaPath', persona.path || '');
  setText('personaResult', persona.exists ? '' : '文件还不存在，保存后会创建');
}

function renderModFields() {
  const box = $('modFields');
  if (!box) return;
  box.replaceChildren();
  const mod = state.mod;
  if (!mod) {
    box.appendChild(el('p', 'note', state.modError || '当前游戏插件不提供 Mod 工具。'));
    setText('modState', state.modError && state.modError.includes('不提供') ? '未提供' : '读取失败');
    for (const id of ['installMod', 'checkInstallMod']) {
      const button = $(id);
      if (button) button.disabled = true;
    }
    return;
  }
  const endpoint = mod.endpoint || {};
  const model = mod.model || {};
  const base = document.createElement('label');
  base.className = 'cfg-field';
  base.appendChild(el('span', '', '接口地址'));
  const baseInput = document.createElement('input');
  baseInput.dataset.scope = 'mod';
  baseInput.dataset.key = 'baseUrl';
  baseInput.value = endpoint.baseUrl || '';
  baseInput.placeholder = 'https://api.deepseek.com/v1';
  base.appendChild(baseInput);
  box.appendChild(base);

  const key = document.createElement('label');
  key.className = 'cfg-field';
  const keyHead = el('span', '', 'API Key');
  if (endpoint.apiKeySet) keyHead.appendChild(el('em', 'hint', `已设置 ${endpoint.apiKeyTail || ''}`));
  key.appendChild(keyHead);
  const keyInput = document.createElement('input');
  keyInput.dataset.scope = 'mod';
  keyInput.dataset.key = 'apiKey';
  keyInput.type = 'password';
  keyInput.placeholder = endpoint.apiKeySet ? '留空则不修改' : '还没设置，粘贴 Key';
  keyInput.autocomplete = 'new-password';
  key.appendChild(keyInput);
  box.appendChild(key);

  const modelLabel = document.createElement('label');
  modelLabel.className = 'cfg-field is-wide';
  modelLabel.appendChild(el('span', '', '模型名'));
  const modelInput = document.createElement('input');
  modelInput.dataset.scope = 'mod';
  modelInput.dataset.key = 'model';
  modelInput.value = model.model || '';
  modelInput.placeholder = 'deepseek-flash';
  modelLabel.appendChild(modelInput);
  box.appendChild(modelLabel);

  setText('modState', mod.gameRunning ? '游戏运行中，改动会被覆盖' : '可以修改');
  setText('modPath', mod.path ? `配置文件：${mod.path}` : '');
  setModLocked(Boolean(mod.gameRunning));

  state.origMod = {};
  box.querySelectorAll('[data-scope="mod"][data-key]').forEach((node) => {
    state.origMod[node.dataset.key] = node.type === 'password' ? null : node.value;
  });
}

function setModLocked(locked) {
  document.querySelectorAll('#modFields input').forEach((node) => { node.disabled = locked; });
  for (const id of ['installMod', 'checkInstallMod']) {
    const button = $(id);
    if (button) button.disabled = locked;
  }
}

function gamesEqual(payload, saved) {
  if (!saved || !Array.isArray(saved.games)) return false;
  if (payload.active !== saved.active) return false;
  const left = payload.games || [];
  const right = saved.games || [];
  if (left.length !== right.length) return false;
  const keys = ['id', 'name', 'kind', 'baseUrl', 'note'];
  return left.every((game, index) => keys.every((key) => String(game[key] || '') === String(right[index][key] || '')));
}

function renderGames() {
  const box = $('gameList');
  if (!box) return;
  box.replaceChildren();
  const data = state.games;
  if (!data || !(data.games || []).length) {
    box.appendChild(el('p', 'note', '读不到游戏配置。'));
    renderCurrentGame();
    return;
  }
  const kinds = data.kinds || {};
  for (const game of data.games) {
    const card = el('div', `game-card${game.id === data.active ? ' is-active' : ''}`);
    card.dataset.id = game.id;
    const top = el('div', 'game-top');
    top.appendChild(el('span', `tag${game.id === data.active ? ' ok' : ''}`, game.id === data.active ? '当前' : '备用'));
    const name = document.createElement('input');
    name.dataset.g = 'name';
    name.value = game.name || '';
    name.placeholder = '游戏名';
    top.appendChild(name);
    const activeButton = el('button', 'btn btn-mini', game.id === data.active ? '使用中' : '设为当前');
    activeButton.type = 'button';
    activeButton.disabled = game.id === data.active;
    activeButton.addEventListener('click', () => {
      const current = readGamesFromDom();
      current.active = card.dataset.id;
      state.games = { ...(state.games || {}), ...current };
      renderGames();
    });
    const remove = el('button', 'btn btn-mini', '删除');
    remove.type = 'button';
    remove.addEventListener('click', () => {
      const current = readGamesFromDom();
      if (current.games.length <= 1) {
        toast('至少保留一个游戏', 'bad');
        return;
      }
      current.games = current.games.filter((item) => item.id !== card.dataset.id);
      if (current.active === card.dataset.id) current.active = current.games[0].id;
      state.games = { ...(state.games || {}), ...current };
      renderGames();
    });
    top.append(activeButton, remove);
    card.appendChild(top);

    const fields = el('div', 'game-fields');
    fields.appendChild(gameSelect('适配器', game.kind, kinds));
    fields.appendChild(gameInput('数据地址', 'baseUrl', game.baseUrl || '', 'http://127.0.0.1:8080'));
    fields.appendChild(gameInput('备注', 'note', game.note || '', '比如：需要先装对应 Mod'));
    card.appendChild(fields);
    box.appendChild(card);
  }
  renderCurrentGame();
}

function gameSelect(label, value, kinds) {
  const wrap = document.createElement('label');
  wrap.appendChild(el('span', '', label));
  const select = document.createElement('select');
  select.dataset.g = 'kind';
  const entries = Object.entries(kinds || {});
  const installed = new Set(entries.map(([key]) => key));
  for (const [key, name] of entries) select.appendChild(new Option(name, key));
  if (value && !installed.has(value)) {
    select.appendChild(new Option(`未安装游戏插件：${value}（去插件市场安装）`, value));
  }
  if (!entries.length && !value) {
    select.appendChild(new Option('未安装游戏插件（去插件市场安装）', ''));
  }
  select.value = value || (entries[0] && entries[0][0]) || '';
  if (!entries.length) select.disabled = true;
  wrap.appendChild(select);
  return wrap;
}

function gameInput(label, key, value, placeholder) {
  const wrap = document.createElement('label');
  wrap.appendChild(el('span', '', label));
  const input = document.createElement('input');
  input.dataset.g = key;
  input.value = value;
  input.placeholder = placeholder || '';
  input.spellcheck = false;
  wrap.appendChild(input);
  return wrap;
}

function readGamesFromDom() {
  const cards = [...document.querySelectorAll('#gameList .game-card')];
  const active = document.querySelector('#gameList .game-card.is-active');
  return {
    active: active ? active.dataset.id : (cards[0] && cards[0].dataset.id),
    games: cards.map((card, index) => ({
      id: card.dataset.id || `game${index + 1}`,
      name: card.querySelector('[data-g="name"]').value.trim(),
      kind: card.querySelector('[data-g="kind"]').value,
      baseUrl: card.querySelector('[data-g="baseUrl"]').value.trim(),
      note: card.querySelector('[data-g="note"]').value.trim(),
      enabled: true,
    })),
  };
}

function renderCurrentGame() {
  const box = $('currentGame');
  if (!box) return;
  box.replaceChildren();
  const data = state.games;
  if (!data || !(data.games || []).length) {
    box.appendChild(el('p', 'note', '读不到当前游戏。'));
    return;
  }
  const active = data.games.find((item) => item.id === data.active) || data.games[0];
  const add = (label, value) => {
    const row = el('div', 'record-row');
    row.append(el('span', '', label), el('b', '', value || '—'));
    box.appendChild(row);
  };
  add('名称', active.name);
  add('适配器', (data.kinds || {})[active.kind] || active.kind);
  add('数据地址', active.baseUrl);
  add('备注', active.note);
}

/* ---------- 保存配置 ---------- */

async function savePersona(silent = false) {
  const area = $('personaText');
  if (!area) return null;
  const text = area.value;
  if (!text.trim()) {
    const message = '角色卡内容是空的，已跳过保存';
    setText('personaResult', message, 'bad');
    if (!silent) toast(message, 'bad');
    return { ok: false, skipped: true };
  }
  if (state.persona && state.persona.ok && state.persona.text === text) {
    if (!silent) toast('人格卡没有改动', 'ok');
    return { ok: true, skipped: true };
  }
  try {
    const result = await post('/api/persona', { text });
    setText('personaResult', result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) state.persona = { ...(state.persona || {}), ok: true, text, exists: true };
    if (!silent) toast(result.message || '人格卡已保存', result.ok ? 'ok' : 'bad');
    return { ...result, skipped: false };
  } catch (error) {
    setText('personaResult', error.message, 'bad');
    if (!silent) toast(`人格卡保存失败：${error.message}`, 'bad');
    return { ok: false, skipped: false, message: error.message };
  }
}

function configFormSignature() {
  const fields = [...document.querySelectorAll('#view-config [data-scope][data-key]')]
    .map((node) => [node.dataset.scope, node.dataset.key, node.value]);
  return JSON.stringify({
    fields,
    endpoints: readEndpoints().map((item) => ({
      name: item.name, baseUrl: item.baseUrl, model: item.model, apiKey: item.apiKey,
    })),
    games: state.games ? readGamesFromDom() : null,
    persona: $('personaText') ? $('personaText').value : '',
    runtime: readRuntimeForm(),
  });
}

async function saveConfig() {
  const button = $('saveConfig');
  if (!button) return;
  if (!state.env) {
    toast('配置还没读取，先点「重新读取」', 'bad');
    return;
  }
  const runtimePayload = readRuntimeForm();
  const runtimeError = runtimePayload ? validateRuntimeForm(runtimePayload) : '';
  if (runtimeError) {
    toast(runtimeError, 'bad');
    return;
  }
  const env = {};
  document.querySelectorAll('#view-config [data-scope="env"][data-key]').forEach((node) => {
    const key = node.dataset.key;
    const value = node.value.trim();
    if (node.type === 'password') {
      if (value) env[key] = value;   // 空 = 不修改
      return;
    }
    if (!value) return;
    const original = state.origEnv ? state.origEnv[key] : undefined;
    if (original !== undefined && value === original) return;
    env[key] = value;
  });

  const endpoints = readEndpoints();
  const existingEndpoints = (state.env && state.env.endpoints) || [];
  const touched = endpoints.some((item) => item.baseUrl || item.model || item.apiKey);
  // 还没有模型端点、用户也没碰这一段时，不因为它是空的而挡住其他配置保存。
  if (touched || existingEndpoints.length) {
    const valid = endpoints.filter((item) => item.baseUrl && item.model);
    if (!valid.length) {
      toast('至少要有一个填好接口地址和模型的端点', 'bad');
      return;
    }
    for (const item of valid) {
      if (!item.baseUrl.startsWith('http://') && !item.baseUrl.startsWith('https://')) {
        toast('接口地址要以 http:// 或 https:// 开头', 'bad');
        return;
      }
      if (!item.apiKey && !item.keySet) {
        toast('新端点必须填 API Key', 'bad');
        return;
      }
    }
    env.endpoints = valid.map(({ name, baseUrl, apiKey, model }) => ({ name, baseUrl, apiKey, model }));
  }

  const mod = {};
  document.querySelectorAll('#modFields [data-scope="mod"][data-key]').forEach((node) => {
    const key = node.dataset.key;
    const value = node.value.trim();
    if (node.type === 'password') {
      if (value) mod[key] = value;   // 空 = 不修改
      return;
    }
    if (!value) return;
    const original = state.origMod ? state.origMod[key] : undefined;
    if (original !== undefined && value === original) return;
    mod[key] = value;
  });

  const beforeSignature = configFormSignature();
  button.disabled = true;
  button.textContent = '保存中…';
  const messages = [];
  let failed = false;
  try {
    if (Object.keys(env).length) {
      try {
        const result = await post('/api/env-config', env);
        if (!result.ok) failed = true;
        messages.push(result.message || (result.ok ? '用户配置已保存' : '用户配置保存失败'));
      } catch (error) {
        failed = true;
        messages.push(`用户配置：${error.message}`);
      }
    }
    if (Object.keys(mod).length) {
      try {
        const result = await post('/api/mod-config', mod);
        if (!result.ok) failed = true;
        messages.push(result.message || (result.ok ? 'Mod 配置已保存' : 'Mod 配置保存失败'));
      } catch (error) {
        failed = true;
        messages.push(`Mod 配置：${error.message}`);
      }
    }
    if (state.games) {
      const payload = readGamesFromDom();
      if (payload.games.length && !gamesEqual(payload, state.games)) {
        try {
          const result = await post('/api/games', payload);
          if (!result.ok) failed = true;
          if (result.ok) state.games = { ...state.games, ...result };
          messages.push(result.message || '游戏配置已保存');
        } catch (error) {
          failed = true;
          messages.push(`游戏配置：${error.message}`);
        }
      }
    }
    if (runtimePayload && !runtimeUnchanged(runtimePayload)) {
      try {
        const result = await post('/api/runtime-config', runtimePayload);
        if (!result.ok) failed = true;
        if (result.ok) state.runtime = { ...(state.runtime || {}), ...result };
        messages.push(result.message || (result.ok ? '网络与服务已保存' : '网络与服务保存失败'));
      } catch (error) {
        failed = true;
        messages.push(`网络与服务：${error.message}`);
      }
    }
    const persona = await savePersona(true);
    if (persona && persona.ok && !persona.skipped) messages.push('人格卡已保存，下一句生效');
    if (persona && !persona.ok && !persona.skipped) failed = true;
    if (failed) messages.push('保存未全部成功，当前输入已保留');
    const unchanged = !failed && configFormSignature() === beforeSignature;
    if (!failed && !unchanged) messages.push('保存期间表单有新改动，未自动刷新');
    if (!messages.length) messages.push(failed ? '保存失败' : '没有改动');
    setText('configResult', messages.join('；'), failed ? 'bad' : 'ok');
    toast(messages.join('；') || '已保存', failed ? 'bad' : 'ok');
    // 全部成功且保存期间没有新输入时才重读，避免覆盖用户刚改的内容。
    if (unchanged) await loadConfig(true);
  } finally {
    button.disabled = false;
    button.textContent = '保存全部配置';
  }
}

async function saveGames() {
  const button = $('saveGames');
  if (!button) return;
  const payload = readGamesFromDom();
  if (!payload.games.length) {
    toast('至少要保留一个游戏', 'bad');
    return;
  }
  button.disabled = true;
  try {
    const result = await post('/api/games', payload);
    setText('gamesResult', result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) {
      state.games = { ...(state.games || {}), ...result };
      // 保存期间用户又改了游戏卡片时，别用旧结果重建 DOM。
      if (gamesEqual(readGamesFromDom(), payload)) {
        renderGames();
        toast(result.message || '游戏配置已保存', 'ok');
      } else {
        toast('游戏配置已保存；保存期间又有改动，表单保留', 'ok');
      }
    } else {
      toast(result.message || '保存失败', 'bad');
    }
  } catch (error) {
    setText('gamesResult', error.message, 'bad');
    toast(`保存失败：${error.message}`, 'bad');
  } finally {
    button.disabled = false;
  }
}

function addGame() {
  if (!state.games) state.games = { active: '', games: [], kinds: {} };
  const current = state.games.games && state.games.games.length ? readGamesFromDom() : { active: '', games: [] };
  const firstKind = Object.keys((state.games && state.games.kinds) || {})[0] || '';
  current.games.push({
    id: `game${Date.now().toString(36)}`,
    name: '新游戏',
    kind: firstKind,
    baseUrl: '',
    note: '',
    enabled: true,
  });
  current.active = current.active || current.games[0].id;
  state.games = { ...state.games, ...current };
  renderGames();
}

async function testRuntimeNetwork() {
  const button = $('testRuntimeNetwork');
  const payload = readRuntimeForm();
  const error = validateRuntimeForm(payload);
  if (error) {
    setText('runtimeResult', error, 'bad');
    return;
  }
  button.disabled = true;
  button.textContent = '测试中…';
  setText('runtimeResult', '正在测试 DeepSeek / ElevenLabs（最多约 20 秒）…');
  try {
    const [deepseek, elevenlabs] = await Promise.all([
      post('/api/network-test', { target: 'deepseek', network: payload.network }),
      post('/api/network-test', { target: 'elevenlabs', network: payload.network }),
    ]);
    const lines = [
      `DeepSeek：${deepseek.reachable ? deepseek.message : deepseek.message}`,
      `ElevenLabs：${elevenlabs.reachable ? elevenlabs.message : elevenlabs.message}`,
    ];
    setText('runtimeResult', lines.join('；'), deepseek.reachable && elevenlabs.reachable ? 'ok' : 'bad');
  } catch (err) {
    setText('runtimeResult', `测试失败：${err.message}`, 'bad');
  } finally {
    button.disabled = false;
    button.textContent = '测试连通';
  }
}

async function previewTts() {
  const button = $('ttsPreview');
  const result = $('ttsResult');
  if (!button || !result) return;
  button.disabled = true;
  button.textContent = '合成中…';
  result.hidden = false;
  result.dataset.tone = 'idle';
  result.textContent = '正在合成…';
  try {
    const data = await post('/api/tts-preview', { text: ($('ttsText').value || '').trim() });
    if (data.ok && data.audioUrl) {
      result.dataset.tone = 'ok';
      result.textContent = `合成完成${data.duration ? `，${Number(data.duration).toFixed(1)} 秒` : ''}`;
      if (previewAudio) previewAudio.pause();
      previewAudio = new Audio(data.audioUrl);
      const audio = previewAudio;
      audio.addEventListener('ended', () => { if (previewAudio === audio) previewAudio = null; });
      audio.play().catch(() => { result.textContent += '（点击页面后可播放）'; });
    } else {
      result.dataset.tone = 'bad';
      result.textContent = data.message || '合成失败';
    }
  } catch (error) {
    result.dataset.tone = 'bad';
    result.textContent = error.message;
  } finally {
    button.disabled = false;
    button.textContent = '试听';
  }
}

/* ---------- 自检 / Mod ---------- */

const PREFLIGHT_GROUP = { runtime: '运行环境', stream: '直播链路', mod: '游戏 Mod', config: '配置项' };
const PREFLIGHT_ORDER = ['runtime', 'stream', 'mod', 'config'];
const PREFLIGHT_STATUS = { bad: 0, warn: 1, ok: 2 };

async function loadPreflight() {
  const badge = $('envBadge');
  const body = $('envBody');
  if (!badge || !body) return;
  badge.textContent = '检查中…';
  badge.dataset.tone = 'idle';
  const seq = (state.preflightSeq = (state.preflightSeq || 0) + 1);
  let data = null;
  try {
    data = await api('/api/preflight');
  } catch { /* 下面统一兜底 */ }
  if (seq !== state.preflightSeq) return;
  if (!data) {
    badge.textContent = '读取失败';
    badge.dataset.tone = 'warn';
    body.replaceChildren(el('p', 'note', '自检接口没响应，主播程序可能没起来。'));
    return;
  }
  const items = data.items || [];
  const counts = data.counts || {};
  const bad = counts.bad || 0;
  const warn = counts.warn || 0;
  badge.textContent = bad ? `${items.length} 项 · ${bad} 项待处理`
    : warn ? `${items.length} 项 · ${warn} 项提醒`
    : `${items.length} 项全部就绪`;
  badge.dataset.tone = bad ? 'bad' : warn ? 'warn' : 'ok';

  const groups = new Map();
  for (const item of items) {
    const key = item.group || 'other';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  }
  const order = [...PREFLIGHT_ORDER.filter((key) => groups.has(key)),
                 ...[...groups.keys()].filter((key) => !PREFLIGHT_ORDER.includes(key))];
  body.replaceChildren();
  for (const key of order) {
    body.appendChild(el('p', 'env-group', PREFLIGHT_GROUP[key] || key));
    const list = groups.get(key).slice().sort((a, b) => (PREFLIGHT_STATUS[a.status] ?? 9) - (PREFLIGHT_STATUS[b.status] ?? 9));
    for (const item of list) {
      const row = el('div', 'env-item');
      row.dataset.status = item.status || '';
      row.append(el('span', 'env-dot'), el('span', 'env-label', item.label || ''),
                 el('span', 'env-value', item.detail || ''));
      if (item.fix) row.appendChild(el('span', 'env-fix', item.fix));
      body.appendChild(row);
    }
  }
  setText('checkEnvPath', state.env && state.env.path ? state.env.path : '—');
}

async function loadCheckMod() {
  const seq = (state.checkModSeq = (state.checkModSeq || 0) + 1);
  try {
    const status = await api('/api/mod-status');
    if (seq !== state.checkModSeq) return;
    state.modStatus = status;
    setText('checkGameDir', status.game_dir || '没找到游戏');
    setText('checkBuild', status.build_ready ? status.build_path : '没有编译产物');
    const stateText = !status.installed ? '未安装'
      : status.up_to_date ? '已是最新'
      : '有更新未安装';
    setText('checkMod', stateText, !status.installed ? 'bad' : status.up_to_date ? 'ok' : 'warn');
    setModLocked(Boolean(status.running));
    if (status.missing_static && status.missing_static.length) {
      setText('checkModMsg', `缺少 ${status.missing_static.join('、')}；游戏可能不认这个 Mod。`, 'bad');
    } else if (status.running) {
      setText('checkModMsg', '游戏正在运行，改动会被覆盖；先完全退出游戏。', 'warn');
    } else {
      setText('checkModMsg', '');
    }
  } catch (error) {
    if (seq !== state.checkModSeq) return;
    setText('checkGameDir', '—');
    setText('checkBuild', '—');
    setText('checkMod', '读取失败', 'bad');
    setText('checkModMsg', error.message);
  }
}

async function installMod() {
  const buttons = [$('installMod'), $('checkInstallMod')].filter(Boolean);
  buttons.forEach((button) => { button.disabled = true; });
  const target = state.currentView === 'check' ? $('checkModMsg') : $('modResult');
  if (target) target.textContent = '正在安装…';
  try {
    const result = await post('/api/install-mod', {});
    if (target) {
      target.textContent = result.message || '';
      target.dataset.tone = result.ok ? 'ok' : 'bad';
    }
    toast(result.message || (result.ok ? 'Mod 已安装' : '安装失败'), result.ok ? 'ok' : 'bad');
    await loadCheckMod();
    // 只刷新 Mod 配置，不重读整个配置页——否则会把用户没保存的
    // 模型/语音/直播间修改一起清掉。
    try {
      const mod = await api('/api/mod-config');
      if (mod && mod.ok) {
        state.mod = mod;
        renderModFields();
      }
    } catch { /* 安装结果已经显示，Mod 配置读不到不影响 */ }
  } catch (error) {
    if (target) target.textContent = error.message;
    toast(`安装失败：${error.message}`, 'bad');
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
    // 安装失败时别把「游戏运行中不可操作」的锁也解掉。
    if (state.modStatus && state.modStatus.running) setModLocked(true);
  }
}

/* ---------- 连接与启动 ---------- */

let everConnected = false;

connect((packet) => {
  if (!packet || typeof packet.type !== 'string') return;
  switch (packet.type) {
    case 'status':
      applyStatus(packet);
      break;
    case 'history':
      state.danmaku = (packet.items || []).slice(-30);
      danmakuSig = null;
      renderDanmaku();
      break;
    case 'danmaku':
      addDanmaku(packet.item);
      break;
    case 'danmaku_delete': {
      const ids = new Set(packet.ids || []);
      state.danmaku = state.danmaku.filter((item) => !ids.has(item.id));
      state.activity = state.activity.filter((item) => !item.danmaku_id || !ids.has(item.danmaku_id));
      danmakuSig = null;
      activitySig = null;
      renderDanmaku();
      renderActivity();
      renderRecord();
      break;
    }
    case 'music_state':
      state.music = { ...(state.music || {}), ...packet };
      renderMusic();
      break;
    case 'activity':
      if (Array.isArray(packet.items)) {
        state.activity = packet.items.slice(-60);
      } else if (packet.item) {
        state.activity.push(packet.item);
        if (state.activity.length > 60) state.activity.splice(0, state.activity.length - 60);
      }
      activitySig = null;
      renderActivity();
      renderRecord();
      break;
    case 'speech':
      if (state.status) state.status.speaking = true;
      renderHero();
      renderMetrics();
      renderChatSide();
      break;
    case 'idle':
    case 'speech_cancel':
      if (state.status) state.status.speaking = false;
      renderHero();
      renderMetrics();
      renderChatSide();
      break;
    default:
      break;
  }
}, {
  onConnection(online) {
    state.online = online;
    const box = $('conn');
    if (box) box.dataset.state = online ? 'ok' : 'bad';
    setText('connText', online ? '已连接' : '没连上');
    if (online) {
      everConnected = true;
      pollStatus();
      if (state.currentView === 'media') loadMusic();
    } else if (everConnected) {
      // 断线时清掉旧的就绪/游戏状态，别让断开的页面还显示“游戏中、形象就位”。
      state.status = {
        ...(state.status || {}),
        bilibili: 'disabled', viewers: 0, avatar_ready: false, speaking: false,
        game_online: false, game_stream: false, game: {},
        stream: { ...((state.status && state.status.stream) || {}), live: false, since: null },
      };
      state.link = null;
      state.linkReady = false;
      state.blockers = [];
    }
    renderAll();
  },
});

function bind() {
  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => showView(tab.dataset.view));
  });
  window.addEventListener('hashchange', () => {
    const name = location.hash.replace('#', '');
    if (name && name !== state.currentView) showView(name, false);
  });

  $('start').addEventListener('click', () => streamAction('start'));
  $('end').addEventListener('click', () => streamAction('end'));
  $('refreshStatus').addEventListener('click', () => pollStatus(false));

  $('sendDanmaku').addEventListener('click', () => sendFake('danmaku'));
  $('sendEnter').addEventListener('click', () => sendFake('enter'));
  $('sendGift').addEventListener('click', () => sendFake('gift'));
  $('sendLike').addEventListener('click', () => sendFake('like'));
  $('chatText').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) sendFake('danmaku');
  });

  $('reloadPacks').addEventListener('click', () => loadPacks());

  $('generateMedia').addEventListener('click', generateMedia);
  $('hideMedia').addEventListener('click', async () => {
    try {
      await post('/api/media/hide', {});
      toast('已收起贴图', 'ok');
    } catch (error) {
      toast(`收起失败：${error.message}`, 'bad');
    }
  });
  $('reloadMedia').addEventListener('click', () => loadMedia());
  $('musicPrev').addEventListener('click', () => musicAction('next'));
  $('musicPause').addEventListener('click', () => musicAction(state.music && state.music.paused ? 'resume' : 'pause'));
  $('musicClear').addEventListener('click', () => musicAction('clear'));
  $('musicRescan').addEventListener('click', () => musicAction('rescan'));
  $('musicAdd').addEventListener('click', addMusic);
  $('musicQuery').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) addMusic();
  });
  $('musicVolume').addEventListener('change', () => {
    musicAction('volume', { volume: Number($('musicVolume').value) / 100 });
  });
  ['mpX', 'mpY', 'mpW', 'mpH'].forEach((id) => {
    const node = $(id);
    if (node) node.addEventListener('input', () => { savePlace(); updatePlacePreview(); });
  });
  $('mediaKind').addEventListener('change', () => {
    const video = $('mediaKind').value === 'video';
    $('mediaSize').disabled = video;
    $('videoSizeField').hidden = !video;
    $('mediaSize').title = video ? '图片尺寸只对图片生效' : '';
  });

  $('addEndpoint').addEventListener('click', () => {
    const current = readEndpoints();
    current.push({ name: '', baseUrl: '', model: '', apiKey: '', keySet: false });
    renderEndpoints(current);
    const rows = document.querySelectorAll('#endpointList .ep-row');
    const last = rows[rows.length - 1];
    if (last) last.querySelector('[data-ep="baseUrl"]').focus();
  });
  $('ttsPreview').addEventListener('click', previewTts);
  $('testRuntimeNetwork').addEventListener('click', testRuntimeNetwork);
  $('savePersona').addEventListener('click', () => savePersona(false));
  $('saveConfig').addEventListener('click', saveConfig);
  $('reloadConfig').addEventListener('click', () => { state.configLoaded = false; loadConfig(true); });
  $('installMod').addEventListener('click', installMod);
  $('checkInstallMod').addEventListener('click', installMod);
  $('addGame').addEventListener('click', addGame);
  $('saveGames').addEventListener('click', saveGames);
  $('reloadPreflight').addEventListener('click', loadPreflight);

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopPoll();
    else startPoll();
  });
}

loadPlace();
updatePlacePreview();
bind();
const initial = location.hash.replace('#', '');
showView(VIEWS.includes(initial) ? initial : 'overview', false);
startPoll();
