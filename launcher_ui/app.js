/* 启动器外壳的交互。
   Python 侧通过 evaluate_js 调 window.setProgress / appendLog / applyCheck 推结果，
   反方向用 pywebview.api.* 发起动作——两边都不轮询。 */

const $ = (id) => document.getElementById(id);

let state = { modOk: false, hostAlive: false, primary: 'install' };
let api = null;

/* ---------- 渲染 ---------- */

function setStatus(tone, text) {
  $('status').dataset.tone = tone;
  $('statusText').textContent = text;
}

function setRow(key, status, value) {
  const row = document.querySelector(`.card[data-key="${key}"]`);
  // 值和卡片的类名一旦对不上就跳过，别让一个元素缺失把整页渲染打断
  const val = row ? row.querySelector('.card-value') : null;
  if (!row || !val) return;
  row.dataset.status = status;
  val.textContent = value;
}

function appendLog(text, tone) {
  const line = document.createElement('div');
  line.className = 'log-line';
  if (tone) line.dataset.tone = tone;
  const t = document.createElement('time');
  t.textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  const s = document.createElement('span');
  s.textContent = text;
  line.append(t, s);
  $('log').appendChild(line);
  $('log').scrollTop = $('log').scrollHeight;
}

function setProgress(pct, text) {
  $('progressWrap').hidden = false;
  $('progressFill').style.width = `${Math.max(0, Math.min(100, pct))}%`;
  $('progressText').textContent = text || '';
}

function hideProgress(delay = 0) {
  setTimeout(() => { $('progressWrap').hidden = true; }, delay);
}

function setBusy(busy) {
  $('btnRefresh').disabled = busy;
  if (busy) $('btnPrimary').disabled = true;
}

function renderCheck(d) {
  if (!d || d.error) {
    setStatus('bad', '检查失败');
    appendLog(d?.error || '检查没有返回结果', 'bad');
    setBusy(false);
    return;
  }
  for (const key of ['python', 'packages', 'game', 'mod', 'host']) {
    const item = d.items[key];
    if (item) setRow(key, item.ok ? 'ok' : 'bad', item.text);
  }

  state.modOk = Boolean(d.items.mod?.ok);
  state.hostAlive = Boolean(d.items.host?.ok);

  if (state.modOk && state.hostAlive) {
    state.primary = 'idle';
    $('btnPrimary').textContent = '一切就绪';
    $('btnPrimary').disabled = true;
  } else if (!state.modOk) {
    state.primary = 'install';
    $('btnPrimary').textContent = '安装 / 更新 Mod';
    $('btnPrimary').disabled = false;
  } else {
    state.primary = 'start';
    $('btnPrimary').textContent = '启动直播';
    $('btnPrimary').disabled = false;
  }

  setStatus(state.hostAlive ? 'ok' : 'idle', state.hostAlive ? '主播程序运行中' : '未启动');
  setBusy(false);
  appendLog('环境检查完成', 'ok');
  loadPaths();
  if (document.getElementById("panel-console").classList.contains("is-active")) startPolling();
}

/* ---------- 外部程序路径 ---------- */

async function loadPaths() {
  if (!api) return;
  let d = null;
  try { d = await api.detect_paths(); } catch { return; }
  if (!d || !d.ok) return;

  for (const [kind, item] of Object.entries(d.items || {})) {
    const row = document.querySelector(`.path[data-kind="${kind}"]`);
    if (!row) continue;
    const val = row.querySelector('[data-role="path"]');
    const btn = row.querySelector('.ghost-btn');
    row.dataset.status = item.ok ? 'ok' : 'bad';

    if (item.ok) {
      val.textContent = item.path;
      val.title = item.path;
      btn.textContent = '更换';
      btn.dataset.action = 'pick';
    } else {
      val.textContent = '没找到';
      val.title = '';
      btn.textContent = '去下载';
      btn.dataset.action = 'download';
      btn.dataset.url = item.download || '';
    }
  }
}

function bindPaths() {
  document.querySelectorAll('.ghost-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      // 找不到时按钮变成「去下载」，点它开官网而不是弹选择框
      if (btn.dataset.action === 'download') {
        if (btn.dataset.url) api.open_url(btn.dataset.url);
        return;
      }
      const kind = btn.dataset.kind;
      btn.disabled = true;
      try {
        const r = await api.choose_folder(kind);
        if (r.ok) {
          appendLog(`已记住：${r.path}`, 'ok');
          await loadPaths();
          refresh();
        } else if (!r.cancelled) {
          appendLog(r.message || '选择失败', 'bad');
        }
      } finally {
        btn.disabled = false;
      }
    });
  });
}

/* ---------- 控制台：本地渲染，不嵌任何页面 ---------- */

const PLATFORM_STATE = {
  connected: ['已连', 'ok'],
  connecting: ['连接中', 'warn'],
  reconnecting: ['重连中', 'warn'],
  offline: ['未开播', 'idle'],
  disabled: ['未接入', 'idle'],
};

let statusTimer = 0;
let liveNow = false;

function mini(id, text, tone) {
  const el = $(id);
  if (!el) return;
  el.textContent = text;
  if (tone) el.dataset.tone = tone; else delete el.dataset.tone;
  // 卡片上的状态点也要跟着变，否则文字变绿了点还是灰的
  const card = el.closest('.card');
  if (card) {
    if (tone) card.dataset.tone = tone; else delete card.dataset.tone;
  }
}

const BLOCKER_NAME = { obs: 'OBS 没开', platform: '平台没连上', avatar: '形象页没连上' };

async function pollStatus() {
  const card = document.querySelector('.live-card');
  const empty = $('consoleEmpty');
  const body = $('consoleLive');
  if (!api) return;

  let d = null;
  try { d = await api.get_status(); } catch { /* 服务可能刚好断，下一轮再试 */ }

  if (!d || !d.ok) {
    body.hidden = true;
    empty.hidden = false;
    return;
  }
  body.hidden = false;
  empty.hidden = true;

  const s = d.stream || {};
  const link = d.link || {};
  // stream.live 只是会话记录（可能从上次恢复而来），
  // 真正在播还要三环齐全，否则观众其实看不到任何画面。
  const sessionLive = Boolean(s.live);
  liveNow = sessionLive && Boolean(d.linkReady);
  state.linkReady = Boolean(d.linkReady);

  card.dataset.live = liveNow ? 'true' : 'false';

  if (liveNow) {
    $('liveState').textContent = '直播中';
  } else if (sessionLive) {
    $('liveState').textContent = '直播中断';
  } else {
    $('liveState').textContent = '未开播';
  }

  if (liveNow && s.since) {
    const mins = Math.max(0, Math.floor((Date.now() - new Date(s.since).getTime()) / 60000));
    $('liveTime').textContent = mins < 1 ? '刚刚开播' : `已经播了 ${Math.floor(mins / 60)} 小时 ${mins % 60} 分`;
  } else {
    $('liveTime').textContent = '';
  }

  const st = d.bilibili || 'disabled';
  const [ptext, ptone] = PLATFORM_STATE[st] || ['断开', 'bad'];
  const pname = { bilibili: 'B站', douyin: '抖音' }[d.platform] || d.platform || '';

  mini('mObs', link.obs ? '运行中' : '没开', link.obs ? 'ok' : 'bad');
  mini('mPlatform', st === 'disabled' ? ptext : `${pname} ${ptext}`.trim(),
    link.platform ? 'ok' : (st === 'disabled' ? 'idle' : 'bad'));
  mini('mAvatar', d.avatar_ready ? (d.speaking ? '说话中' : '就位') : '没连上', link.avatar ? 'ok' : 'bad');
  mini('mGame', d.game_stream && d.game_online ? '游戏中' : (d.game_online ? '已连接' : '未开'),
    d.game_online ? (d.game_stream ? 'ok' : 'warn') : 'idle');

  // 缺口提示：说清楚到底差哪一环，别让按钮状态成为谜
  const blockers = (d.blockers || []).map((k) => BLOCKER_NAME[k] || k);
  const hint = $('liveHint');
  if (blockers.length) {
    hint.hidden = false;
    hint.textContent = sessionLive
      ? `上次会话还没结束，但现在${blockers.join('、')}——观众看不到画面。`
      : `开播前还差：${blockers.join('、')}`;
  } else {
    hint.hidden = true;
  }

  const btn = $('btnLive');
  if (liveNow) {
    btn.textContent = '下播';
    btn.disabled = false;
  } else if (d.linkReady) {
    btn.textContent = '开播';
    btn.disabled = false;
  } else {
    btn.textContent = '链路未就绪';
    btn.disabled = true;
  }

  $('mDiary').textContent = s.diary ? `memory\\${s.diary.replace('/', '\\')}` : '—';
  $('mDynamic').textContent = s.dynamic || '—';
}

function startPolling() {
  stopPolling();
  pollStatus();
  statusTimer = setInterval(pollStatus, 3000);
}

function stopPolling() {
  if (statusTimer) { clearInterval(statusTimer); statusTimer = 0; }
}

async function toggleLive() {
  if (!api) return;
  if (!liveNow && !state.linkReady) {
    appendLog('链路未就绪，先补齐 OBS / 平台 / 形象页', 'bad');
    return;
  }
  const btn = $('btnLive');
  btn.disabled = true;
  try {
    const r = await api.stream(liveNow ? 'end' : 'start');
    appendLog(r.message || '', r.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`操作失败：${err}`, 'bad');
  }
  btn.disabled = false;
  setTimeout(pollStatus, 900);
}

/* ---------- 形象切换与手动动作 ---------- */

let avatarItems = [];

async function loadAvatarPacks() {
  if (!api) return;
  const sel = $('avatarPack');
  if (!sel) return;
  const r = await api.get_avatar_packs().catch(() => null);
  if (!r || !r.ok) {
    sel.innerHTML = '<option>读不到形象列表</option>';
    sel.disabled = true;
    return;
  }
  avatarItems = r.items || [];
  sel.disabled = false;
  sel.innerHTML = avatarItems.map((it) => {
    // 非商用包必须标明，避免用户拿去做商业直播
    const warn = it.commercial ? '' : '（仅限非商用）';
    return `<option value="${esc(it.pack)}"${it.current ? ' selected' : ''}>${esc(it.name)}${warn}</option>`;
  }).join('');
  renderAvatarActions();
}

function renderAvatarActions() {
  const sel = $('avatarPack');
  const box = $('avatarActions');
  if (!sel || !box) return;
  const cur = avatarItems.find((i) => i.pack === sel.value) || avatarItems.find((i) => i.current);
  const names = (cur && cur.actions) || [];
  if (!names.length) {
    box.innerHTML = '<span class="save-hint">这个形象没有动作</span>';
    return;
  }
  box.innerHTML = names
    .map((n) => `<button type="button" class="ghost-btn" data-avatar-action="${esc(n)}">${n === 'dance' ? '跳舞' : esc(n)}</button>`)
    .join('');
  box.querySelectorAll('[data-avatar-action]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        const r = await api.avatar_action(btn.dataset.avatarAction);
        appendLog((r && r.message) || '', r && r.ok ? 'ok' : 'bad');
      } finally {
        btn.disabled = false;
      }
    });
  });
}

function bindAvatarPicker() {
  const sel = $('avatarPack');
  if (!sel) return;
  sel.addEventListener('change', async () => {
    sel.disabled = true;
    try {
      const r = await api.switch_avatar_pack(sel.value);
      appendLog((r && r.message) || '', r && r.ok ? 'ok' : 'bad');
      await loadAvatarPacks();
    } finally {
      sel.disabled = false;
    }
  });
}

/* ---------- 游戏配置 ---------- */

let gamesCache = null;

function gameCardHtml(g, kinds, isActive) {
  const opts = Object.entries(kinds || {})
    .map(([k, label]) => `<option value="${esc(k)}"${k === g.kind ? ' selected' : ''}>${esc(label)}</option>`)
    .join('');
  return `<div class="game-card${isActive ? ' is-active' : ''}" data-id="${esc(g.id)}">
    <div class="game-top">
      <span class="game-badge" data-kind="${esc(g.kind)}">${isActive ? '当前' : '备用'}</span>
      <input class="game-name" data-g="name" value="${esc(g.name)}" placeholder="游戏名">
      <button type="button" class="ghost-btn" data-g-active ${isActive ? 'disabled' : ''}>${isActive ? '使用中' : '设为当前'}</button>
      <button type="button" class="ghost-btn" data-g-del>删除</button>
    </div>
    <div class="game-fields">
      <label>适配器<select data-g="kind">${opts}</select></label>
      <label>数据地址<input data-g="baseUrl" value="${esc(g.baseUrl || '')}" placeholder="http://127.0.0.1:8080"></label>
      <label class="game-note">备注<input data-g="note" value="${esc(g.note || '')}" placeholder="比如：需要先装对应 Mod"></label>
    </div>
  </div>`;
}

function renderGames(data) {
  const body = $('gamesBody');
  if (!body) return;
  const games = (data && data.games) || [];
  const kinds = (data && data.kinds) || {};
  body.innerHTML = games.map((g) => gameCardHtml(g, kinds, g.id === data.active)).join('');
  bindGameCards();
}

function readGamesFromDom() {
  const activeCard = document.querySelector('.game-card.is-active');
  const games = [...document.querySelectorAll('.game-card')].map((card, i) => ({
    id: card.dataset.id || `game${i + 1}`,
    name: card.querySelector('[data-g="name"]').value.trim(),
    kind: card.querySelector('[data-g="kind"]').value,
    baseUrl: card.querySelector('[data-g="baseUrl"]').value.trim(),
    note: card.querySelector('[data-g="note"]').value.trim(),
    enabled: true,
  }));
  return { active: activeCard ? activeCard.dataset.id : (games[0] && games[0].id), games };
}

/* 每种适配器的默认地址。星露谷必须是 localhost —— 模组的 HttpListener
   只注册了 localhost 前缀，写 127.0.0.1 会被系统直接 400 拒掉。 */
const GAME_DEFAULT_URL = {
  sts2: 'http://127.0.0.1:8080',
  sdv: 'http://localhost:7842',
  generic: '',
};

function bindGameCards() {
  document.querySelectorAll('[data-g-active]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const card = btn.closest('.game-card');
      if (!card) return;
      const current = readGamesFromDom();
      current.active = card.dataset.id;
      gamesCache = { ...(gamesCache || {}), ...current };
      renderGames(gamesCache);
    });
  });

  // 切适配器时把地址补成该游戏的默认值，省得手动查端口
  document.querySelectorAll('[data-g="kind"]').forEach((sel) => {
    sel.addEventListener('change', () => {
      const card = sel.closest('.game-card');
      if (!card) return;
      const urlInput = card.querySelector('[data-g="baseUrl"]');
      const fallback = GAME_DEFAULT_URL[sel.value] || '';
      if (urlInput && fallback && !urlInput.value.trim()) urlInput.value = fallback;
    });
  });

  document.querySelectorAll('[data-g-del]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const card = btn.closest('.game-card');
      if (!card) return;
      if (document.querySelectorAll('.game-card').length <= 1) {
        appendLog('至少保留一个游戏', 'bad');
        return;
      }
      const data = readGamesFromDom();
      data.games = data.games.filter((g) => g.id !== card.dataset.id);
      if (data.active === card.dataset.id) data.active = data.games[0] && data.games[0].id;
      gamesCache = { ...(gamesCache || {}), ...data };
      renderGames(gamesCache);
    });
  });
}

async function loadGames(force = false) {
  const body = $('gamesBody');
  if (!api || !body) return;
  if (!force && gamesCache) {
    renderGames(gamesCache);
    return;
  }
  if (!gamesCache) body.innerHTML = '<p class="empty-note">正在读取游戏列表…</p>';
  const r = await api.get_games().catch(() => null);
  if (!r || !r.ok) {
    body.innerHTML = `<p class="empty-note">${esc((r && r.message) || '读不到游戏配置，主播程序可能没启动。')}</p>`;
    return;
  }
  gamesCache = r;
  renderGames(r);
}

async function saveGames() {
  const btn = $('btnSaveGames');
  const hint = $('gamesHint');
  if (!api || !btn) return;
  btn.disabled = true;
  try {
    const payload = readGamesFromDom();
    const r = await api.save_games(payload).catch(() => null);
    if (hint) {
      hint.textContent = (r && r.message) || '';
      hint.dataset.tone = r && r.ok ? 'ok' : 'bad';
    }
    appendLog((r && r.message) || '保存失败', r && r.ok ? 'ok' : 'bad');
    if (r && r.ok) gamesCache = null;   // 下次进入重新读
  } finally {
    btn.disabled = false;
  }
}

function addGame() {
  const data = readGamesFromDom();
  data.games.push({
    id: `game${Date.now().toString(36)}`,
    name: '新游戏',
    kind: 'generic',
    baseUrl: '',
    note: '',
    enabled: true,
  });
  gamesCache = { ...(gamesCache || {}), ...data };
  renderGames(gamesCache);
}

function bindGames() {
  const save = $('btnSaveGames');
  const add = $('btnAddGame');
  if (save) save.addEventListener('click', saveGames);
  if (add) add.addEventListener('click', addGame);
}

/* ---------- AI 生成（画图 / 视频，贴到画面） ---------- */

function readMediaPlace() {
  const pct = (id, fallback) => {
    const el = $(id);
    const v = el ? Number(el.value) : NaN;
    return Number.isFinite(v) ? Math.min(1, Math.max(0, v / 100)) : fallback;
  };
  return { x: pct('mpX', 0.70), y: pct('mpY', 0.14), w: pct('mpW', 0.26), h: pct('mpH', 0.30), ttl: 25 };
}

function saveMediaPlace() {
  try {
    localStorage.setItem('mediaPlace', JSON.stringify({
      x: $('mpX').value, y: $('mpY').value, w: $('mpW').value, h: $('mpH').value,
    }));
  } catch (err) { /* 存不了也不影响使用 */ }
}

function loadMediaPlace() {
  try {
    const raw = localStorage.getItem('mediaPlace');
    if (!raw) return;
    const p = JSON.parse(raw);
    ['x', 'y', 'w', 'h'].forEach((k) => {
      const el = $(`mp${k.toUpperCase()}`);
      if (el && p[k] != null && p[k] !== '') el.value = p[k];
    });
  } catch (err) { /* 忽略损坏的缓存 */ }
}

async function generateMedia(kind) {
  if (!api) return;
  const input = $('mediaPrompt');
  const prompt = (input.value || '').trim();
  if (!prompt) {
    appendLog('先写想让她画什么', 'bad');
    input.focus();
    return;
  }
  const btn = kind === 'video' ? $('btnGenVideo') : $('btnGenImage');
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = kind === 'video' ? '生成中（1~2 分钟）…' : '生成中…';
  saveMediaPlace();
  try {
    const r = await api.generate_media(kind, prompt, '', readMediaPlace());
    appendLog((r && r.message) || '', r && r.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`生成失败：${err}`, 'bad');
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

function bindMediaGen() {
  loadMediaPlace();
  const image = $('btnGenImage');
  const video = $('btnGenVideo');
  const hide = $('btnHideMedia');
  if (image) image.addEventListener('click', () => generateMedia('image'));
  if (video) video.addEventListener('click', () => generateMedia('video'));
  if (hide) {
    hide.addEventListener('click', async () => {
      if (!api) return;
      await api.media_hide().catch(() => null);
      appendLog('已收起贴图', '');
    });
  }
  ['mpX', 'mpY', 'mpW', 'mpH'].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener('change', saveMediaPlace);
  });
}

async function sendTestChat() {
  if (!api) return;
  const name = $('testName').value.trim() || '测试观众';
  const text = $('testText').value.trim();
  if (!text) {
    appendLog('先写一条弹幕内容', 'bad');
    $('testText').focus();
    return;
  }
  const btn = $('btnTestChat');
  btn.disabled = true;
  try {
    const r = await api.test_chat(name, text, 'danmaku');
    if (r && r.ok) {
      appendLog(`已投递测试弹幕：「${text}」`, 'ok');
      $('testText').value = '';
    } else {
      appendLog(`投递失败：${(r && r.message) || '未知原因'}`, 'bad');
    }
  } catch (err) {
    appendLog(`投递失败：${err}`, 'bad');
  } finally {
    btn.disabled = false;
  }
}

function switchTab(name) {
  document.querySelectorAll('.nav-item').forEach((b) => {
    b.classList.toggle('is-active', b.dataset.tab === name);
  });
  document.querySelectorAll('.panel').forEach((p) => {
    p.classList.toggle('is-active', p.id === `panel-${name}`);
  });
  if (name === 'console') startPolling();
  else stopPolling();
  if (name === 'games') loadGames();
  if (name === 'settings') loadSettings();
}

/* ---------- 动作 ---------- */

async function refresh() {
  if (!api) return;
  setBusy(true);
  setStatus('idle', '检查中');
  try {
    renderCheck(await api.check());
  } catch (err) {
    setStatus('bad', '检查失败');
    appendLog(String(err), 'bad');
    setBusy(false);
  }
}

async function onPrimary() {
  if (!api || state.primary === 'idle') return;
  setBusy(true);
  if (state.primary === 'install') {
    $('btnPrimary').textContent = '安装中…';
    setProgress(4, '准备中…');
    try {
      const r = await api.install();
      setProgress(r.ok ? 100 : 0, r.message || '');
      appendLog(r.message || '', r.ok ? 'ok' : 'bad');
      if (r.ok) hideProgress(1400);
    } catch (err) {
      appendLog(`安装失败：${err}`, 'bad');
      hideProgress(0);
    }
    setTimeout(refresh, r => r, 600);
  } else if (state.primary === 'start') {
    $('btnPrimary').textContent = '启动中…';
    try {
      const r = await api.start_host();
      appendLog(r.message || '', r.ok ? 'ok' : 'bad');
    } catch (err) {
      appendLog(`启动失败：${err}`, 'bad');
    }
    setTimeout(refresh, 2600);
  }
}

/* ---------- 设置页 ---------- */

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}


/* 语音试听：改完音色立刻听一句，不用等她说话 */
function ttsPreviewHtml() {
  return `<div class="field-row ep-wide">
      <input id="ttsText" type="text" placeholder="试听文本（留空就说一句默认问候）" autocomplete="off">
      <button type="button" class="ghost-btn" id="btnTtsPreview">试听</button>
    </div>
    <p class="ep-test ep-wide" id="ttsResult" hidden></p>`;
}

function bindTtsPreview() {
  const btn = $('btnTtsPreview');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    const out = $('ttsResult');
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '合成中…';
    out.hidden = false;
    delete out.dataset.tone;
    out.textContent = '正在合成…';
    try {
      const r = await api.tts_preview($('ttsText').value.trim());
      if (r && r.ok) {
        out.dataset.tone = 'ok';
        out.textContent = `合成完成${r.duration ? '，' + r.duration.toFixed(1) + ' 秒' : ''}`;
        // 音频由主播程序提供，直接用 <audio> 播不受跨域限制
        const audio = new Audio('http://127.0.0.1:8765' + r.audioUrl);
        audio.play().catch(() => { out.textContent += '（点击页面后可播放）'; });
      } else {
        out.dataset.tone = 'bad';
        out.textContent = (r && r.message) || '合成失败';
      }
    } catch (err) {
      out.dataset.tone = 'bad';
      out.textContent = String(err);
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  });
}

/* ---------- 人格卡（系统提示词） ---------- */

function applyPersona(data) {
  const area = $('personaText');
  if (!area || !data) return;
  area.value = data.text || '';
  const meta = $('personaPath');
  if (meta) meta.textContent = data.path || '';
  const msg = $('personaMsg');
  if (msg) {
    msg.textContent = data.exists ? '' : '文件还不存在，保存后会创建';
    delete msg.dataset.tone;
  }
}

async function loadPersona() {
  const area = $('personaText');
  if (!api || !area) return;
  const msg = $('personaMsg');
  const r = await api.get_persona().catch(() => null);
  if (!r || !r.ok) {
    area.placeholder = (r && r.message) || '读不到人格卡';
    if (msg) { msg.textContent = (r && r.message) || ''; msg.dataset.tone = 'bad'; }
    return;
  }
  personaCache = r;
  applyPersona(r);
}

async function savePersona() {
  const area = $('personaText');
  const msg = $('personaMsg');
  if (!api || !area) return null;
  const text = area.value;
  // 空内容绝不写入：读取失败时编辑框是空的，此时保存会把整张角色卡清空。
  if (!text.trim()) {
    if (msg && $('personaPath').textContent) {
      msg.textContent = '角色卡内容是空的，已跳过保存';
      msg.dataset.tone = 'bad';
    }
    return null;
  }
  const original = await api.get_persona().catch(() => null);
  // 只有确认读到了原文、且内容没变，才跳过；读不到就照常写（否则用户改的会丢）
  if (original && original.ok && original.text === text) return null;
  const r = await api.save_persona(text);
  if (msg) {
    msg.textContent = (r && r.message) || '';
    msg.dataset.tone = r && r.ok ? 'ok' : 'bad';
  }
  appendLog(r && r.ok ? '人格卡已保存，下一句生效' : `人格卡保存失败：${(r && r.message) || ''}`,
            r && r.ok ? 'ok' : 'bad');
  return r;
}

/* ---------- 多模型端点列表 ---------- */


function epRowHtml(ep, idx) {
  const keyPh = ep.apiKeySet ? `已设置 ${esc(ep.apiKeyTail || '')}，留空不改` : '粘贴 Key';
  return `<div class="ep-row" data-idx="${idx}">
    <div class="ep-head">
      <span class="ep-index">${idx + 1}</span>
      <input class="ep-name" data-ep="name" value="${esc(ep.name || '')}" placeholder="备注名（自定义）">
      <button type="button" class="ghost-btn" data-ep-del>删除</button>
    </div>
    <div class="ep-fields">
      <label>接口地址<input data-ep="baseUrl" value="${esc(ep.baseUrl || '')}" placeholder="https://api.deepseek.com/v1"></label>
      <label>API Key<input data-ep="apiKey" type="password" value="" placeholder="${keyPh}" autocomplete="new-password"></label>
      <label>模型<input data-ep="model" value="${esc(ep.model || '')}" placeholder="deepseek-chat"></label>
    </div>
    <div class="ep-actions">
      <button type="button" class="ghost-btn" data-ep-test>测试连通</button>
    </div>
    <p class="ep-test" data-ep-result hidden></p>
  </div>`;
}

function renderEndpointList(items) {
  const rows = (items || []).map((ep, i) => epRowHtml(ep, i)).join('');
  return `<div class="ep-list" id="epList">${rows}</div>
    <button type="button" class="ghost-btn ep-add" id="epAdd">+ 添加模型</button>
    <p class="ep-tip">按上面顺序依次尝试，某个限流或报错就自动换下一个。Key 留空表示不修改。</p>`;
}

/* 从 DOM 里读当前列表（保存和增删都以它为准） */
function readEndpoints() {
  return [...document.querySelectorAll('.ep-row')].map((row) => ({
    name: row.querySelector('[data-ep="name"]').value.trim(),
    baseUrl: row.querySelector('[data-ep="baseUrl"]').value.trim(),
    apiKey: row.querySelector('[data-ep="apiKey"]').value.trim(),
    model: row.querySelector('[data-ep="model"]').value.trim(),
  }));
}

function renumberEndpoints() {
  document.querySelectorAll('.ep-row').forEach((row, i) => {
    row.dataset.idx = i;
    const badge = row.querySelector('.ep-index');
    if (badge) badge.textContent = i + 1;
  });
}

function bindEndpoints() {
  const add = $('epAdd');
  if (add) {
    add.addEventListener('click', () => {
      const list = $('epList');
      if (!list) return;
      const current = readEndpoints();
      current.push({ name: '', baseUrl: '', apiKey: '', model: '' });
      list.innerHTML = current.map((ep, i) => epRowHtml(ep, i)).join('');
      bindEndpointActions();
      const rows = list.querySelectorAll('.ep-row');
      const last = rows[rows.length - 1];
      if (last) last.querySelector('[data-ep="baseUrl"]').focus();
    });
  }
  bindEndpointActions();
}

function bindEndpointActions() {
  document.querySelectorAll('[data-ep-del]').forEach((btn) => {
    btn.onclick = () => {
      const row = btn.closest('.ep-row');
      if (!row) return;
      const list = $('epList');
      if (list.querySelectorAll('.ep-row').length <= 1) {
        appendLog('至少保留一个模型端点', 'bad');
        return;
      }
      const saved = readEndpoints();
      const idx = Number(row.dataset.idx);
      saved.splice(idx, 1);
      list.innerHTML = saved.map((ep, i) => epRowHtml(ep, i)).join('');
      bindEndpointActions();
    };
  });

  document.querySelectorAll('[data-ep-test]').forEach((btn) => {
    btn.onclick = async () => {
      const row = btn.closest('.ep-row');
      const out = row.querySelector('[data-ep-result]');
      const base = row.querySelector('[data-ep="baseUrl"]').value.trim();
      const key = row.querySelector('[data-ep="apiKey"]').value.trim();
      const model = row.querySelector('[data-ep="model"]').value.trim();
      if (!base || !model) {
        out.hidden = false;
        out.dataset.tone = 'bad';
        out.textContent = '先填接口地址和模型';
        return;
      }
      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = '测试中…';
      out.hidden = false;
      out.dataset.tone = 'idle';
      out.textContent = '正在请求…';
      try {
        const r = await api.test_endpoint(base, key, model);
        if (r && r.ok) {
          out.dataset.tone = 'ok';
          out.textContent = `${r.message}${r.reply ? '　回复：' + r.reply : ''}`;
        } else {
          out.dataset.tone = 'bad';
          out.textContent = (r && r.message) || '测试失败';
        }
      } catch (err) {
        out.dataset.tone = 'bad';
        out.textContent = String(err);
      } finally {
        btn.disabled = false;
        btn.textContent = label;
      }
    };
  });
}

function fieldHtml(f, scope) {
  const id = `set-${scope}-${f.key}`;
  const label = `<span>${esc(f.name)}${f.secret && f.set ? '<em class="hint">已设置 ' + esc(f.value) + '</em>' : ''}</span>`;

  if (f.kind === 'select') {
    const opts = (f.choices || [])
      .map((c) => `<option value="${esc(c)}"${c === f.value ? ' selected' : ''}>${esc(c)}</option>`)
      .join('');
    return `<label class="set-field" for="${id}">${label}<select id="${id}" data-scope="${scope}" data-key="${esc(f.key)}">${opts}</select></label>`;
  }

  // 抖音直播间：允许整段分享文案粘贴，额外给个「验证」按钮即时看能否认出房间
  if (f.key === 'DOUYIN_ROOM_ID') {
    return `<label class="set-field is-wide" for="${id}">${label}
      <div class="field-row">
        <input id="${id}" data-scope="${scope}" data-key="${esc(f.key)}" type="text"
               value="${esc(f.value)}" placeholder="粘贴直播间分享链接，或直接填房间号"
               autocomplete="off" spellcheck="false">
        <button type="button" class="ghost-btn" data-douyin-check>验证</button>
      </div>
      <em class="field-help" data-help>分享文案整段粘进来也行，会自动摘出链接</em>
    </label>`;
  }

  // 密钥框永远留空：提交空值表示「不修改」，避免一次保存把 key 抹掉
  const type = f.secret ? 'password' : 'text';
  const val = f.secret ? '' : esc(f.value);
  const ph = f.secret ? (f.set ? '留空则不修改' : '未设置，粘贴到这里') : '';
  return `<label class="set-field" for="${id}">${label}<input id="${id}" data-scope="${scope}" data-key="${esc(f.key)}" type="${type}" value="${val}" placeholder="${esc(ph)}" autocomplete="off" spellcheck="false"></label>`;
}

let settingsCache = null;   // { env, mod } —— 上次成功读取的结果
let personaCache = null;    // { text, path, exists }

async function loadSettings(force = false) {
  const body = $('settingsBody');
  if (!api) return;

  // 已有缓存就直接同步渲染。切页签时不再走「先清空 → 等接口 → 再填满」，
  // 也就不会每次打开都闪一下，滚动位置和输入状态也能保住。
  if (!force && settingsCache) {
    renderSettingsBody(settingsCache.env, settingsCache.mod);
    if (personaCache) applyPersona(personaCache);
    else loadPersona();
    return;
  }

  // 只在完全没有内容时才放占位。已经渲染过就保留旧内容，
  // 等新数据到了再整体替换——否则会出现「配置区被清空、人格卡还留着上次内容」
  // 这种半渲染状态，用户看到的就是闪一下。
  if (!body.querySelector('.set-group')) {
    body.innerHTML = '<p class="empty-note">正在读取配置…</p>';
  }

  // 两个请求并行，把中间的空窗压到最短
  const [env, mod] = await Promise.all([
    api.get_env_config().catch(() => null),
    api.get_mod_config().catch(() => null),
  ]);
  if (!env || !env.ok) {
    // 配置是主播程序提供的，它没跑就什么都读不到。与其让用户对着
    //「读不到配置」发呆，不如直接把启动按钮放在这里。
    body.innerHTML = `<div class="empty">
        <p class="empty-title">主播程序还没启动</p>
        <p class="empty-note">${esc((env && env.message) || '设置项由主播程序读取，先把它启动起来。')}</p>
        <button class="btn btn-primary" type="button" id="btnStartHere">启动主播程序</button>
      </div>`;
    const startBtn = $('btnStartHere');
    if (startBtn) {
      startBtn.addEventListener('click', async () => {
        startBtn.disabled = true;
        startBtn.textContent = '启动中，最多等 20 秒…';
        try {
          const r = await api.start_host();
          appendLog((r && r.message) || '', r && r.ok ? 'ok' : 'bad');
          if (r && r.ok) loadSettings(true);
        } finally {
          startBtn.disabled = false;
          startBtn.textContent = '启动主播程序';
        }
      });
    }
    const msg = $('personaMsg');
    if (msg) { msg.textContent = '主播程序未启动，暂时读不到'; msg.dataset.tone = 'bad'; }
    // 保存按钮在这时候点了也只会失败，直接禁掉更省事
    const saveBtn = $('btnSaveSettings');
    if (saveBtn) { saveBtn.disabled = true; saveBtn.title = '主播程序未启动'; }
    settingsCache = null;
    return;
  }

  // 游戏 Mod 的配置在另一个文件里（%APPDATA%\STS2AIAgent\settings.json），已随上面并行取回
  settingsCache = { env, mod };

  renderSettingsBody(env, mod);
  personaCache = null;   // 强制刷新一次人格卡
  loadPersona();
}

function renderSettingsBody(env, mod) {
  const body = $('settingsBody');
  if (!body || !env) return;

  const saveBtn = $('btnSaveSettings');
  if (saveBtn) { saveBtn.disabled = false; saveBtn.title = ''; }

  let html = '';
  for (const g of env.groups || []) {
    // 「主播 AI」整组换成可增删的模型列表；「语音」组底部多一个试听；
    const inner = g.id === 'ai'
      ? renderEndpointList(env.endpoints)
      : g.id === 'tts'
        ? (g.fields || []).map((f) => fieldHtml(f, 'env')).join('') + ttsPreviewHtml()
        : (g.fields || []).map((f) => fieldHtml(f, 'env')).join('');
    html += `<div class="set-group">
      <div class="set-head"><h3>${esc(g.label)}</h3><p>${esc(g.hint || '')}</p></div>
      <div class="set-fields">${inner}</div>
    </div>`;
  }

  if (mod && mod.ok) {
    const mf = [
      { key: 'baseUrl', name: '接口地址', kind: 'text', value: mod.endpoint?.baseUrl || '' },
      { key: 'apiKey', name: 'API Key', kind: 'secret', secret: true, set: mod.endpoint?.apiKeySet, value: mod.endpoint?.apiKeyTail || '' },
      { key: 'model', name: '模型名', kind: 'text', value: mod.model?.model || '' },
    ].map((f) => fieldHtml(f, 'mod')).join('');
    html += `<div class="set-group">
      <div class="set-head"><h3>游戏 Mod</h3><p>大模型接口，决定她在游戏里怎么打牌</p></div>
      <div class="set-fields">${mf}</div>
    </div>`;
  }

  body.innerHTML = html;
  bindEndpoints();
  bindTtsPreview();
  bindDouyinCheck();
}

/* 抖音直播间的「验证」：粘贴完立刻试解析，不用等重启才发现连错房间 */
function bindDouyinCheck() {
  document.querySelectorAll('[data-douyin-check]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const input = btn.closest('.field-row')?.querySelector('input');
      const help = btn.closest('.set-field')?.querySelector('.field-help');
      if (!input || !api) return;

      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = '解析中…';
      if (help) { help.textContent = '正在请求抖音…'; delete help.dataset.tone; }

      try {
        const r = await api.check_douyin(input.value);
        if (r && r.ok) {
          btn.textContent = '识别成功';
          if (help) { help.textContent = `内部房间 ID：${r.roomId}`; help.dataset.tone = 'ok'; }
          appendLog(`直播间识别成功 → ${r.roomId}`, 'ok');
        } else {
          btn.textContent = '未识别';
          let msg = (r && r.message) || '识别失败';
          // 纯数字是外显房间号，得爬直播页才能换出内部 id，页面一改版就失效；
          // 分享链接走的是另一条路径，稳得多。
          if (/^\d+$/.test((input.value || '').trim())) {
            msg += '，建议改用分享链接';
          }
          if (help) { help.textContent = msg; help.dataset.tone = 'bad'; }
          appendLog(`直播间识别失败：${msg}`, 'bad');
        }
      } catch (err) {
        if (help) { help.textContent = String(err); help.dataset.tone = 'bad'; }
      } finally {
        btn.disabled = false;
        setTimeout(() => { btn.textContent = label; }, 2600);
      }
    });
  });
}

async function saveSettings() {
  const btn = $('btnSaveSettings');
  btn.disabled = true;
  const env = {};
  const mod = {};

  document.querySelectorAll('#settingsBody [data-key]').forEach((el) => {
    const v = el.value.trim();
    if (!v) return;  // 空值一律不提交
    if (el.dataset.scope === 'mod') mod[el.dataset.key] = v;
    else env[el.dataset.key] = v;
  });

  // 模型端点列表：只有接口地址和模型都填了才算有效，避免保存出连不上的空项
  if (document.querySelector('.ep-row')) {
    const items = readEndpoints().filter((e) => e.baseUrl && e.model);
    if (!items.length) {
      appendLog('至少要有一个填好接口地址和模型的端点', 'bad');
      btn.disabled = false;
      return;
    }
    if (!items.some((e) => e.apiKey)) {
      // 全新添加的端点 key 必须填；已有端点留空表示沿用原 key
      const known = document.querySelectorAll('.ep-row [data-ep="apiKey"]');
      const hasExisting = [...known].some((i) => (i.placeholder || '').includes('已设置'));
      if (!hasExisting) {
        appendLog('新端点必须填 API Key', 'bad');
        btn.disabled = false;
        return;
      }
    }
    env.endpoints = items;
  }

  const done = [];
  try {
    if (Object.keys(env).length) {
      const r = await api.save_env_config(env);
      done.push(r.ok ? '用户配置已保存' : `用户配置：${r.message}`);
      if (r.ok) appendLog('用户配置已保存，重启主播程序后生效', 'ok');
      else appendLog(`保存失败：${r.message}`, 'bad');
    }
    if (Object.keys(mod).length) {
      const r = await api.save_mod_config(mod);
      done.push(r.ok ? 'Mod 配置已保存' : `Mod 配置：${r.message}`);
      if (r.ok) appendLog('Mod 配置已保存，重开游戏后生效', 'ok');
      else appendLog(`Mod 配置保存失败：${r.message}`, 'bad');
    }
    if (!done.length) appendLog('没有改动', '');
    await savePersona();   // 人格卡单独保存，改了就立刻生效
    settingsCache = null;  // 让下一次进入设置页重新读取
  } finally {
    btn.disabled = false;
    loadSettings(true);
  }
}

/* ---------- 启动 ---------- */

function bind() {
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });
  $('btnPrimary').addEventListener('click', onPrimary);
  $('btnRefresh').addEventListener('click', refresh);
  $('btnBack').addEventListener('click', () => switchTab('env'));
  $('btnLive').addEventListener('click', toggleLive);
  $('btnTestChat').addEventListener('click', sendTestChat);
  bindGames();
  bindAvatarPicker();
  bindMediaGen();
  loadAvatarPacks();
  // 回车直接发，少点一次
  $('btnSaveSettings').addEventListener('click', saveSettings);

  // 启动就预取配置：等用户点开设置页时缓存已经就绪，连第一次都不会闪。
  // 放在 setTimeout 里避免和首屏渲染抢时间。
  setTimeout(() => { loadSettings().catch(() => {}); }, 400);
  bindPaths();
  loadPaths();
  refresh();
}

window.addEventListener('pywebviewready', () => {
  api = window.pywebview.api;
  appendLog('启动器已就绪');
  bind();
});

/* 下面三个由 Python 用 evaluate_js 调用 */
window.setProgress = setProgress;
window.appendLog = appendLog;
window.applyCheck = renderCheck;
window.switchTab = switchTab;   // 便于用 URL hash 直接定位到某个页签
