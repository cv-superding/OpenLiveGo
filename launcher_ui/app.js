/* 启动器外壳的交互。
   Python 侧通过 evaluate_js 调 window.setProgress / appendLog / applyCheck 推结果，
   反方向用 pywebview.api.* 发起动作——两边都不轮询。 */

const $ = (id) => document.getElementById(id);

let state = {
  hostAlive: false,
  primary: 'start',
  envReady: false,
  configOk: false,
  configMissing: [],
  hasDeepseek: false,
  hasRoom: false,
  obsOk: false,
  obsSceneOk: false,
};
let api = null;
let toolBusy = false;
let envEditorBusy = false;
let envEditorSeq = 0;
let envFormLoaded = false;
let guideActive = '';
let guideAuto = true;
const GUIDE_KEYS = ['env', 'key', 'room', 'obs', 'host'];

/* ---------- 渲染 ---------- */

function setStatus(tone, text) {
  $('status').dataset.tone = tone;
  $('statusText').textContent = text;
}

function appendLog(text, tone) {
  const box = $('log');
  const line = document.createElement('div');
  line.className = 'log-line';
  if (tone) line.dataset.tone = tone;
  const t = document.createElement('time');
  t.textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  const s = document.createElement('span');
  s.textContent = text;
  line.append(t, s);
  box.appendChild(line);
  while (box.children.length > 400) box.firstElementChild.remove();
  box.scrollTop = box.scrollHeight;
}

let progressHideTimer = 0;

const SETUP_STEPS = {
  venv: '虚拟环境', deps: 'Python 依赖', external: '外部程序', config: '密钥配置',
};

function setSetupStep(key, state, detail = '') {
  const label = detail || ({ pending: '待检查', running: '进行中', done: '已完成', warn: '需注意', skip: '可选', failed: '失败' }[state] || '待检查');
  const node = document.querySelector(`.setup-step[data-step="${key}"]`);
  if (node) {
    node.dataset.state = state || 'pending';
    const text = node.querySelector('em');
    if (text) text.textContent = label;
  }
  if (key === 'venv' || key === 'deps') {
    setGuideStatus('env', `${SETUP_STEPS[key]}：${label}`);
  }
}

function resetSetupSteps() {
  for (const key of Object.keys(SETUP_STEPS)) setSetupStep(key, 'pending', key === 'plugin' ? '可选' : '待检查');
}

function renderSetupStepsFromCheck(d) {
  const items = d.items || {};
  setSetupStep('venv', items.python?.ok ? 'done' : 'warn', items.python?.ok ? '已就绪' : '缺少 .venv');
  setSetupStep('deps', items.packages?.ok ? 'done' : 'warn', items.packages?.ok ? '已安装' : (items.packages?.text || '未安装'));
  if (items.plugin) {
    setSetupStep('plugin', items.plugin.ok ? 'done' : 'skip',
      items.plugin.ok ? '已启用' : '未安装（可选）');
  } else {
    setSetupStep('plugin', 'skip', '可选');
  }
  setSetupStep('external', items.obs?.ok ? 'done' : 'warn', items.obs?.ok ? '已找到 OBS' : '未找到 OBS');
  setSetupStep('config', items.config?.ok ? 'done' : 'warn', items.config?.ok ? '已配置' : (items.config?.text || '缺少 .env'));
}

function setGuideStatus(key, text) {
  const panel = document.querySelector(`.guide-panel[data-guide-panel="${key}"]`);
  const status = panel ? panel.querySelector('[data-guide-status]') : null;
  if (status) status.textContent = text || '';
}

function setGuideStepState(key, done, text) {
  const button = document.querySelector(`.stepper-item[data-guide-step="${key}"]`);
  if (button) {
    button.classList.toggle('is-done', Boolean(done));
    const row = button.closest('li');
    if (row) row.classList.toggle('is-done', Boolean(done));
  }
  setGuideStatus(key, text);
}

function activateGuideStep(key, manual = true) {
  if (!GUIDE_KEYS.includes(key)) return;
  guideActive = key;
  if (manual) guideAuto = false;
  document.querySelectorAll('.stepper-item[data-guide-step]').forEach((item) => {
    item.classList.toggle('is-active', item.dataset.guideStep === key);
  });
  document.querySelectorAll('.guide-panel[data-guide-panel]').forEach((panel) => {
    panel.classList.toggle('is-active', panel.dataset.guidePanel === key);
  });
  if (key === 'key' || key === 'room') loadEnvForm();
  if (manual) {
    const input = key === 'key' ? $('guideDeepseekKey')
      : key === 'room' ? $('guideDouyinRoom') : null;
    if (input) input.focus({ preventScroll: true });
  }
}

function renderGuide(d) {
  const items = d.items || {};
  const envReady = Boolean(items.python?.ok && items.packages?.ok);
  const hasDeepseek = Boolean(items.config?.hasDeepseek);
  const hasDouyinRoom = Boolean(items.config?.hasDouyinRoom);
  const hasBiliRoom = Boolean(items.config?.hasBiliRoom);
  const hasRoom = Boolean(items.config?.hasRoom);
  const obsOk = Boolean(items.obs?.ok);
  const sceneOk = Boolean(items.obsScene?.ok);
  const obsReady = obsOk && sceneOk;
  const hostAlive = Boolean(items.host?.ok);
  state.envReady = envReady;
  state.configOk = Boolean(items.config?.ok);
  state.configMissing = items.config?.missing || [];
  state.hasDeepseek = hasDeepseek;
  state.hasRoom = hasRoom;
  state.obsOk = obsOk;
  state.obsSceneOk = sceneOk;

  const venvPath = $('venvPath');
  if (venvPath) {
    const path = items.python?.path || '';
    venvPath.textContent = path || '未知';
    venvPath.title = path;
  }
  const resetVenv = $('btnResetVenv');
  if (resetVenv) resetVenv.disabled = !items.python?.isCustom;

  setGuideStepState('env', envReady,
    envReady
      ? '已完成：Python 就绪 · 依赖齐全'
      : `未完成：${items.python?.ok ? '依赖未装齐' : '缺少虚拟环境'}；点「一键配齐 / 修复」即可`);
  setGuideStepState('key', hasDeepseek,
    hasDeepseek
      ? '已填写：DeepSeek Key 已保存'
      : '未填写：点下面的链接获取 Key，再粘贴到输入框');
  let roomText = '未填写：填 live.douyin.com/ 后面的数字';
  if (hasDouyinRoom) roomText = '已填写：抖音直播间号已保存';
  else if (hasBiliRoom) roomText = '已填写：B站直播间号已保存（用 B站直播才需要）';
  setGuideStepState('room', hasRoom, roomText);
  let obsText;
  if (!obsOk) obsText = '未找到：先下载 OBS；装过但没识别到就点「选择目录」';
  else if (!sceneOk) obsText = `已找到 OBS：${items.obs.text}；还没生成场景，先关掉 OBS 再点「生成 OBS 场景」`;
  else obsText = '已完成：OBS 场景已生成，可以打开 OBS 检查画面';
  setGuideStepState('obs', obsReady, obsText);
  setGuideStepState('host', hostAlive,
    hostAlive ? '运行中：可以点「打开控制台」' : '未启动：前四步完成后点「启动直播」');

  const obsAction = $('btnGuideObsAction');
  const obsSecondary = $('btnGuideObsSecondary');
  if (obsAction) {
    obsAction.textContent = !obsOk ? '下载 OBS' : sceneOk ? '重新生成场景' : '生成 OBS 场景';
  }
  if (obsSecondary) obsSecondary.textContent = obsOk ? '打开 OBS' : '已安装？选择目录';

  if (guideAuto) {
    const next = !envReady ? 'env' : !hasDeepseek ? 'key'
      : !hasRoom ? 'room' : !obsReady ? 'obs' : 'host';
    activateGuideStep(next, false);
  } else if (guideActive && GUIDE_KEYS.includes(guideActive)) {
    activateGuideStep(guideActive, false);
  }
}

function setProgress(pct, text) {
  clearTimeout(progressHideTimer);
  const bars = [['progressWrap', 'progressFill', 'progressText'],
                ['obsProgressWrap', 'obsProgressFill', 'obsProgressText']];
  for (const [wrap, fill, label] of bars) {
    const box = $(wrap);
    if (!box) continue;
    box.hidden = false;
    $(fill).style.width = `${Math.max(0, Math.min(100, pct))}%`;
    $(label).textContent = text || '';
  }
}

function hideProgress(delay = 0) {
  clearTimeout(progressHideTimer);
  progressHideTimer = setTimeout(() => {
    for (const id of ['progressWrap', 'obsProgressWrap']) {
      const box = $(id);
      if (box) box.hidden = true;
    }
  }, delay);
}

function setBusy(busy) {
  $('btnRefresh').disabled = busy;
  $('btnPrimary').disabled = busy;
}

function renderCheck(d) {
  if (!d || d.error) {
    setStatus('bad', '检查失败');
    appendLog(d?.error || '检查没有返回结果', 'bad');
    setBusy(false);
    return;
  }
  state.hostAlive = Boolean(d.items.host?.ok);
  renderSetupStepsFromCheck(d);
  renderGuide(d);
  const depsButton = $('btnInstallDeps');
  if (depsButton) {
    const packages = d.items.packages;
    depsButton.textContent = packages && packages.ok ? '重装依赖' : '安装 / 修复依赖';
  }

  state.primary = state.hostAlive ? 'running' : 'start';
  $('btnPrimary').textContent = state.hostAlive ? '打开控制台' : '启动直播';
  $('btnPrimary').disabled = false;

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
  document.querySelectorAll('#pathList .ghost-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      // 找不到时按钮变成「去下载」，点它开官网而不是弹选择框
      if (btn.dataset.action === 'download') {
        if (btn.dataset.url) {
          const r = await api.open_url(btn.dataset.url).catch(() => null);
          if (r && !r.ok) appendLog(r.message || '打不开下载页', 'bad');
        }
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
  connected: ['已连接', 'ok'],
  connecting: ['连接中', 'warn'],
  reconnecting: ['重连中', 'warn'],
  offline: ['未开播', 'idle'],
  disabled: ['未接入', 'idle'],
};

let statusTimer = 0;
let statusSeq = 0;
let liveNow = false;
let avatarLoaded = false;
let avatarLoading = false;
let avatarRetryAt = 0;
let lastActivitySig = null;
let previewAudio = null;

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

const BLOCKER_NAME = { obs: 'OBS 未运行', platform: '平台未连接', avatar: '形象页未连接' };

async function pollStatus() {
  const card = document.querySelector('.live-card');
  const empty = $('consoleEmpty');
  const body = $('consoleLive');
  if (!api) return;

  const seq = ++statusSeq;
  let d = null;
  try { d = await api.get_status(); } catch { /* 服务可能刚好断，下一轮再试 */ }
  if (seq !== statusSeq) return;   // 慢请求不能覆盖新状态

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
  } else if (sessionLive) {
    $('liveTime').textContent = '直播链路中断，检查 OBS、平台和形象页';
  } else if (!d.linkReady) {
    $('liveTime').textContent = 'OBS、平台、形象都就绪后才能开播';
  } else {
    $('liveTime').textContent = '准备就绪，点「开播」';
  }

  const st = d.bilibili || 'disabled';
  const [ptext, ptone] = PLATFORM_STATE[st] || ['断开', 'bad'];
  const pname = { bilibili: 'B站', douyin: '抖音' }[d.platform] || d.platform || '';

  mini('mObs', link.obs ? '运行中' : '未运行', link.obs ? 'ok' : 'bad');
  mini('mPlatform', st === 'disabled' ? ptext : `${pname} ${ptext}`.trim(),
    link.platform ? 'ok' : (st === 'disabled' ? 'idle' : 'bad'));
  mini('mAvatar', d.avatar_ready ? (d.speaking ? '说话中' : '就位') : '未连接', link.avatar ? 'ok' : 'bad');
  mini('mGame', d.game_stream && d.game_online ? '游戏中' : (d.game_online ? '已连接' : '未接入'),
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

  // 主播程序起来之后形象列表才读得到；进控制台时补拉一次，失败就隔 10 秒再试。
  if (!avatarLoaded && Date.now() - avatarRetryAt > 10000) {
    avatarRetryAt = Date.now();
    loadAvatarPacks();
  }

  renderActivity(d.activity || []);
  renderGuidance(d.guidance || {});
}

const ACTIVITY_LABEL = { stream: '直播', speech: '她说', danmaku: '弹幕', media: '素材', avatar: '形象' };

function renderActivity(items) {
  const box = $('activityFeed');
  if (!box) return;
  const sig = items.map((item) => `${item.ts || 0}:${item.kind || ''}:${item.text || ''}`).join('|');
  if (sig === lastActivitySig) return;   // 轮询没新内容就不重绘
  lastActivitySig = sig;
  const scroll = box.scrollTop;

  box.replaceChildren();
  const recent = items.slice(-10).reverse();
  if (!recent.length) {
    const empty = document.createElement('li');
    empty.className = 'feed-empty';
    empty.textContent = '开播后这里会显示弹幕、她说过的话和素材生成。';
    box.appendChild(empty);
    return;
  }
  for (const item of recent) {
    const row = document.createElement('li');
    row.className = 'feed-row';
    row.dataset.kind = item.kind || '';
    const badge = document.createElement('span');
    badge.className = 'feed-badge';
    badge.textContent = ACTIVITY_LABEL[item.kind] || item.kind || '动态';
    const text = document.createElement('span');
    text.className = 'feed-text';
    text.textContent = item.text || '';
    const time = document.createElement('time');
    time.className = 'feed-time';
    time.textContent = item.ts ? new Date(item.ts * 1000).toLocaleTimeString('zh-CN', { hour12: false }) : '';
    row.append(badge, text, time);
    box.appendChild(row);
  }
  box.scrollTop = scroll;
}

function renderGuidance(g) {
  const box = $('guidanceList');
  if (!box) return;
  const items = (g && g.items) || [];
  box.replaceChildren();
  if (!items.length) {
    const row = document.createElement('div');
    row.className = 'path';
    const dot = document.createElement('span');
    dot.className = 'card-dot';
    const body = document.createElement('div');
    body.className = 'path-body';
    const text = document.createElement('span');
    text.className = 'path-value';
    text.textContent = '暂时还没有观众建议';
    body.appendChild(text);
    row.append(dot, body);
    box.appendChild(row);
    return;
  }
  for (const item of items) {
    const row = document.createElement('div');
    row.className = 'path';
    const dot = document.createElement('span');
    dot.className = 'card-dot';
    const body = document.createElement('div');
    body.className = 'path-body';
    const name = document.createElement('span');
    name.className = 'path-name';
    name.textContent = `${item.name || '观众'} · ${item.age != null ? item.age + ' 秒前' : ''}`;
    const text = document.createElement('span');
    text.className = 'path-value';
    text.textContent = item.text || '';
    body.append(name, text);
    row.append(dot, body);
    box.appendChild(row);
  }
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
  if (!api || avatarLoading) return;
  const sel = $('avatarPack');
  if (!sel) return;
  avatarLoading = true;
  try {
    const r = await api.get_avatar_packs().catch(() => null);
    if (!r || !r.ok) {
      avatarLoaded = false;
      sel.innerHTML = '<option>读不到形象列表</option>';
      sel.disabled = true;
      const box = $('avatarActions');
      if (box) box.innerHTML = '';
      return;
    }
    avatarLoaded = true;
    avatarItems = r.items || [];
    sel.disabled = false;
    sel.innerHTML = avatarItems.map((it) => {
      // 非商用包必须标明，避免用户拿去做商业直播
      const warn = it.commercial ? '' : '（仅限非商用）';
      return `<option value="${esc(it.pack)}"${it.current ? ' selected' : ''}>${esc(it.name)}${warn}</option>`;
    }).join('');
    renderAvatarActions();
  } finally {
    avatarLoading = false;
  }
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
let gamesKindMeta = {};
let gamesLoading = false;
let gamesLoadSeq = 0;

let gameEnv = null;

function hasInstalledGamePlugin() {
  return pluginItems.some((item) => item.type === 'game' && item.installed);
}

function syncGameNav() {
  const nav = $('navGames');
  if (!nav) return;
  const available = hasInstalledGamePlugin();
  nav.hidden = !available;
  if (!available && document.getElementById('panel-games')?.classList.contains('is-active')) {
    switchTab('env');
  }
  if (available && gameEnv === null) loadGameEnvironment();
  if (!available) gameEnv = null;
}

function gameEnvCard(label, value, tone = '') {
  const card = document.createElement('div');
  card.className = 'game-env-card';
  const key = document.createElement('span');
  key.className = 'k';
  key.textContent = label;
  const text = document.createElement('span');
  text.className = 'v';
  text.textContent = value;
  if (tone) text.dataset.tone = tone;
  card.append(key, text);
  return card;
}

function renderGameEnvironment(env) {
  gameEnv = env;
  const hero = $('gameHero');
  if (!hero) return;
  const active = (env && env.game) || {};
  const plugin = (env && env.plugin) || {};
  const kinds = (env && env.gameKinds) || {};
  $('gameHeroTitle').textContent = active.name || '未选择游戏';
  const status = plugin.name
    ? `${plugin.name} · v${plugin.version || '—'} · ${plugin.enabled ? '已启用' : '未启用'}`
    : '当前游戏的插件未安装';
  $('gameHeroMeta').textContent = plugin.description || active.note || status;
  const select = $('gameActiveSelect');
  select.replaceChildren();
  const games = (env && env.games) || [];
  if (!games.length) {
    const option = new Option('还没有游戏配置', '');
    option.disabled = true;
    select.appendChild(option);
  } else {
    for (const game of games) {
      const meta = kinds[game.kind] || {};
      const suffix = meta.name ? (meta.enabled ? '' : '（插件未启用）') : '（插件未安装）';
      select.appendChild(new Option(`${game.name || game.kind}${suffix}`, game.id));
    }
    select.value = active.id || '';
  }
  select.disabled = !games.length;

  const grid = $('gameEnvGrid');
  grid.replaceChildren();
  const pluginCard = gameEnvCard('游戏插件', plugin.name || '未安装',
    plugin.name ? (plugin.enabled ? 'ok' : 'warn') : 'bad');
  const pluginActions = document.createElement('div');
  pluginActions.className = 'mini-actions';
  const detail = document.createElement('button');
  detail.type = 'button';
  detail.className = 'ghost-btn';
  detail.textContent = '详情';
  detail.addEventListener('click', openActiveGamePluginDetail);
  pluginActions.appendChild(detail);
  pluginCard.appendChild(pluginActions);
  grid.appendChild(pluginCard);

  if (active.kind === 'sts2') {
    const pathCard = gameEnvCard('游戏目录', env.gamePath || '没找到', env.gamePath ? 'ok' : 'warn');
    const pick = document.createElement('button');
    pick.type = 'button';
    pick.className = 'ghost-btn';
    pick.textContent = '选择目录';
    pick.addEventListener('click', chooseGameDir);
    pathCard.appendChild(pick);
    grid.appendChild(pathCard);
    const mod = env.mod || {};
    const modCard = gameEnvCard('游戏 Mod', mod.text || '未安装', mod.ok ? 'ok' : 'warn');
    if (!mod.ok) {
      const install = document.createElement('button');
      install.type = 'button';
      install.className = 'ghost-btn';
      install.textContent = '安装 / 更新';
      install.addEventListener('click', installGameMod);
      modCard.appendChild(install);
    }
    grid.appendChild(modCard);
  } else {
    grid.appendChild(gameEnvCard('数据地址', active.baseUrl || '未填写', active.baseUrl ? 'ok' : 'warn'));
    grid.appendChild(gameEnvCard('游戏能力', (plugin.capabilities || []).join('、') || '基础状态', ''));
  }

  const hostCard = gameEnvCard('主播程序', env.hostRunning ? '运行中' : '未启动',
    env.hostRunning ? 'ok' : 'warn');
  const hostAction = document.createElement('button');
  hostAction.type = 'button';
  hostAction.className = 'ghost-btn';
  hostAction.textContent = env.hostRunning ? '重启' : '启动';
  hostAction.addEventListener('click', async () => {
    hostAction.disabled = true;
    try {
      const result = env.hostRunning ? await api.restart_host() : await api.start_host();
      appendLog(result.message || '', result.ok ? 'ok' : 'bad');
      await loadGameEnvironment();
    } finally { hostAction.disabled = false; }
  });
  hostCard.appendChild(hostAction);
  grid.appendChild(hostCard);
}

async function loadGameEnvironment() {
  if (!api) return;
  try {
    const env = await api.get_game_environment();
    if (env && env.ok) renderGameEnvironment(env);
    else $('gameHeroMeta').textContent = '主播程序未启动，启动后可查看游戏运行环境';
  } catch (err) {
    $('gameHeroMeta').textContent = '主播程序未启动，启动后可查看游戏运行环境';
  }
}

async function loadGamePage() {
  await loadGames();
  await loadGameEnvironment();
}

async function setupGameEnvironment() {
  if (!api || toolBusy) return;
  const env = gameEnv || await api.get_game_environment().catch(() => null);
  const pluginId = (env && env.plugin && (env.plugin.plugin || env.plugin.pluginId)) || '';
  if (!pluginId) {
    appendLog('当前没有已安装的游戏插件；先去插件市场安装，再回来增量配环境', 'warn');
    switchTab('plugins');
    return;
  }
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnGameEnv');
  if (button) button.classList.add('is-loading');
  appendLog(`增量配置游戏插件 ${pluginId} 的运行环境：基础 + 该插件声明的额外依赖…`, '');
  try {
    const result = await api.setup_plugin_environment(pluginId);
    appendLog((result && result.message) || '插件环境配置完成', result && result.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`配插件环境失败：${err}`, 'bad');
  } finally {
    if (button) button.classList.remove('is-loading');
    toolBusy = false;
    setToolBusy(false);
    await loadGameEnvironment();
  }
}

async function chooseGameDir() {
  if (!api) return;
  const result = await api.choose_folder('game').catch(() => null);
  appendLog((result && result.message) || '已更新游戏目录', result && result.ok ? 'ok' : 'bad');
  await loadGameEnvironment();
}

async function installGameMod() {
  if (!api) return;
  const result = await api.install().catch(() => null);
  appendLog((result && result.message) || '安装 Mod 失败', result && result.ok ? 'ok' : 'bad');
  await loadGameEnvironment();
}

async function openActiveGamePluginDetail() {
  const env = gameEnv || {};
  if (!pluginItems.length) await loadPlugins();
  const id = (env.plugin && env.plugin.pluginId) || '';
  const item = pluginItems.find((entry) => entry.id === id);
  if (item) openPluginDetail(item);
  else {
    appendLog('还没有安装这个游戏插件，先去插件市场安装', 'bad');
    switchTab('plugins');
  }
}

function gameCardHtml(g, kinds, isActive) {
  const entries = Object.entries(kinds || {});
  const installed = new Set(entries.map(([k]) => k));
  let opts = entries
    .map(([k, label]) => `<option value="${esc(k)}"${k === g.kind ? ' selected' : ''}>${esc(label)}</option>`)
    .join('');
  if (g.kind && !installed.has(g.kind)) {
    opts += `<option value="${esc(g.kind)}" selected>未安装游戏插件：${esc(g.kind)}（去插件市场安装）</option>`;
  }
  if (!entries.length && !g.kind) {
    opts = '<option value="">未安装游戏插件（去插件市场安装）</option>';
  }
  const disabled = entries.length ? '' : ' disabled';
  return `<div class="game-card${isActive ? ' is-active' : ''}" data-id="${esc(g.id)}">
    <div class="game-top">
      <span class="game-badge" data-kind="${esc(g.kind)}">${isActive ? '当前' : '备用'}</span>
      <input class="game-name" data-g="name" value="${esc(g.name)}" placeholder="游戏名">
      <button type="button" class="ghost-btn" data-g-active ${isActive ? 'disabled' : ''}>${isActive ? '使用中' : '设为当前'}</button>
      <button type="button" class="ghost-btn" data-g-del>删除</button>
    </div>
    <div class="game-fields">
      <label>适配器<select data-g="kind"${disabled}>${opts}</select></label>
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
  gamesKindMeta = (data && data.gameKinds) || {};
  const empty = !Object.keys(kinds).length
    ? '<p class="empty-note">还没有安装游戏插件。先在「插件市场」安装游戏插件并重启主播程序。</p>' : '';
  body.innerHTML = empty + games.map((g) => gameCardHtml(g, kinds, g.id === data.active)).join('');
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
  // kinds 是适配器的显示名表；重渲染时必须带上，否则下拉框会只剩空白，
  // 保存时可能把 kind 写回空字符串。
  const result = { active: activeCard ? activeCard.dataset.id : (games[0] && games[0].id), games };
  if (gamesCache && gamesCache.kinds) result.kinds = gamesCache.kinds;
  if (gamesCache && gamesCache.gameKinds) result.gameKinds = gamesCache.gameKinds;
  return result;
}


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
      const fallback = (gamesKindMeta[sel.value] && gamesKindMeta[sel.value].defaultBaseUrl) || '';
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
  // 页面已经渲染过就保留用户正在编辑的卡片；需要刷新点「重新读取」。
  if (!force && body.querySelector('.game-card')) return;
  if (!force && gamesLoading) return;
  if (!force && gamesCache) {
    renderGames(gamesCache);
    return;
  }
  const loadId = ++gamesLoadSeq;
  gamesLoading = true;
  try {
    if (!gamesCache) body.innerHTML = '<p class="empty-note">正在读取游戏列表…</p>';
    const r = await api.get_games().catch(() => null);
    if (loadId !== gamesLoadSeq) return;
    if (!r || !r.ok) {
      body.innerHTML = '<p class="empty-note">主播程序未启动，启动后这里会显示游戏配置。</p>';
      return;
    }
    gamesCache = r;
    renderGames(r);
  } finally {
    if (loadId === gamesLoadSeq) gamesLoading = false;
  }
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
    if (r && r.ok) gamesCache = { ...(gamesCache || {}), ...r };  // 保留 kinds
  } finally {
    btn.disabled = false;
  }
}

function addGame() {
  const data = readGamesFromDom();
  const firstKind = Object.keys((gamesCache && gamesCache.kinds) || {})[0] || '';
  data.games.push({
    id: `game${Date.now().toString(36)}`,
    name: '新游戏',
    kind: firstKind,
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
  const reload = $('btnReloadGames');
  if (save) save.addEventListener('click', saveGames);
  if (add) add.addEventListener('click', addGame);
  if (reload) {
    reload.addEventListener('click', () => {
      gamesCache = null;
      loadGames(true);
    });
  }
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
      const r = await api.media_hide().catch(() => null);
      if (r && r.ok) appendLog('已收起贴图', '');
      else appendLog(`收起失败：${(r && r.message) || '主播程序没响应'}`, 'bad');
    });
  }
  ['mpX', 'mpY', 'mpW', 'mpH'].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener('change', saveMediaPlace);
  });
}

async function sendTestChat() {
  if (!api || $('btnTestChat').disabled) return;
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
  if (name !== 'settings' && previewAudio) {
    previewAudio.pause();
    previewAudio = null;
  }
  document.querySelectorAll('.nav-item').forEach((b) => {
    b.classList.toggle('is-active', b.dataset.tab === name);
  });
  document.querySelectorAll('.panel').forEach((p) => {
    p.classList.toggle('is-active', p.id === `panel-${name}`);
  });
  const panel = document.querySelector('.panel.is-active');
  if (panel) panel.scrollTop = 0;
  if (name === 'console') startPolling();
  else stopPolling();
  if (name === 'games') loadGamePage();
  if (name === 'obs') {
    loadObs();
    requestAnimationFrame(() => renderObsPreview());
  }
  if (name === 'plugins') loadPlugins();
  if (name === 'settings') loadSettings();
}

/* ---------- 动作 ---------- */

async function refresh() {
  if (!api || toolBusy) return;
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
  if (!api) return;
  if (state.primary === 'running') {
    switchTab('console');
    return;
  }
  await startHostFromEnv();
}

function appendHostDetail(detail) {
  const lines = String(detail || '').split(/\r?\n/).map((line) => line.trim())
    .filter(Boolean).slice(-8);
  for (const line of lines) {
    appendLog(line.length > 240 ? `${line.slice(0, 240)}…` : line, 'bad');
  }
}

function scrollGuideIntoView() {
  const guide = $('envGuide');
  if (guide) guide.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

async function startHostFromEnv() {
  if (!api || toolBusy) return;
  if (!state.envReady) {
    activateGuideStep('env');
    scrollGuideIntoView();
    appendLog('先完成第 1 步：准备运行环境', 'bad');
    return;
  }
  if (!state.hasDeepseek) {
    activateGuideStep('key');
    scrollGuideIntoView();
    appendLog('先完成第 2 步：填写 DeepSeek Key', 'bad');
    return;
  }
  if (!state.hasRoom) {
    activateGuideStep('room');
    scrollGuideIntoView();
    appendLog('先完成第 3 步：填写直播间号', 'bad');
    return;
  }
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnPrimary');
  const label = button.textContent;
  button.textContent = '启动中…';
  let result = null;
  try {
    result = await api.start_host();
    appendLog((result && result.message) || '', result && result.ok ? 'ok' : 'bad');
    if (result && result.ok) {
      avatarLoaded = false;
      loadAvatarPacks();
    } else if (result) {
      if (result.detail) appendHostDetail(result.detail);
      if (result.needsConfig) {
        if (state.configMissing.some((item) => item.includes('DeepSeek'))) {
          activateGuideStep('key');
          scrollGuideIntoView();
        } else if (state.configMissing.some((item) => item.includes('直播间'))) {
          activateGuideStep('room');
          scrollGuideIntoView();
        } else {
          openEnvEditor(result.message || '启动前先补全 .env');
        }
      }
    }
  } catch (err) {
    appendLog(`启动失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  setTimeout(refresh, result && result.ok ? 2600 : 500);
}

function scrollToEnvNetwork() {
  const panel = $('panel-env');
  const target = $('envNetwork');
  if (!panel || !target) return;
  const top = panel.scrollTop
    + target.getBoundingClientRect().top
    - panel.getBoundingClientRect().top
    - 18;
  panel.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
  target.classList.remove('is-flash');
  void target.offsetWidth;
  target.classList.add('is-flash');
  setTimeout(() => target.classList.remove('is-flash'), 1400);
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
    <p class="ep-test ep-wide" id="ttsResult" hidden></p>
    <p class="ep-tip ep-wide">试听使用当前已生效的语音配置；改了 .env 后需要重启主播程序。</p>`;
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
        // Python 侧已补成绝对地址；端口变化时也不会播错地方
        if (previewAudio) previewAudio.pause();
        previewAudio = new Audio(r.audioUrl);
        const audio = previewAudio;
        audio.addEventListener('ended', () => { if (previewAudio === audio) previewAudio = null; });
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
    personaCache = null;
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
  if (r && r.ok) {
    // 同步缓存：否则切回设置页时 applyPersona 会用旧文本覆盖编辑框。
    personaCache = { ...(personaCache || original || {}), ok: true, text, exists: true };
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
      <label>API Key<input data-ep="apiKey" type="password" value="${esc(ep.apiKey || '')}" placeholder="${keyPh}" autocomplete="new-password"></label>
      <label>模型<input data-ep="model" value="${esc(ep.model || '')}" placeholder="deepseek-chat"></label>
    </div>
    <div class="ep-actions">
      <button type="button" class="ghost-btn" data-ep-test>测试连通</button>
    </div>
    <p class="ep-test" data-ep-result hidden></p>
  </div>`;
}

function renderEndpointList(items) {
  // 一个都没有时也放一行空表单：新用户打开设置就能直接填，
  // 不用先猜「+ 添加模型」才是入口。
  const list = items && items.length
    ? items
    : [{ name: '', baseUrl: '', model: '', apiKeySet: false, apiKeyTail: '' }];
  const rows = list.map((ep, i) => epRowHtml(ep, i)).join('');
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
    // 运行时缺省是 elevenlabs；界面别默认显示 edge，否则用户以为用的是免费引擎。
    const selected = f.value || (f.key === 'TTS_PROVIDER' ? 'elevenlabs' : '');
    const opts = (f.choices || [])
      .map((c) => `<option value="${esc(c)}"${c === selected ? ' selected' : ''}>${esc(c)}</option>`)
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
let envOriginal = {};       // 渲染时的字段值：保存时只提交真正改过的项
let modOriginal = {};
let settingsLoading = false;
let settingsLoadSeq = 0;

function setSettingsEditorVisible(visible) {
  const editor = $('settingsEditor');
  if (editor) editor.hidden = !visible;
}

async function loadSettings(force = false) {
  const body = $('settingsBody');
  if (!api) return;

  // 页面已经渲染过就直接返回。不能每次切页签都重建 DOM，
  // 否则用户没保存的修改会被服务端旧值覆盖。要刷新请点「重新读取」。
  if (!force && body.querySelector('.set-group')) return;
  if (!force && settingsLoading) return;   // 预取还没回来时不要再发一个请求
  if (!force && settingsCache) {
    setSettingsEditorVisible(true);
    renderSettingsBody(settingsCache.env, settingsCache.mod);
    if (personaCache) applyPersona(personaCache);
    else loadPersona();
    return;
  }

  const loadId = ++settingsLoadSeq;
  settingsLoading = true;
  try {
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
    // 用户点了「重新读取」或又触发一次加载时，旧结果不能再覆盖新结果。
    if (loadId !== settingsLoadSeq) return;
    if (!env || !env.ok) {
      // 配置由主播程序提供；未启动时只保留一个明确出口，不再渲染空的编辑区。
      setSettingsEditorVisible(false);
      body.innerHTML = `<div class="empty">
          <p class="empty-title">主播程序未启动</p>
          <p class="empty-note">设置由主播程序提供。先在环境页完成配置并启动，启动后这里会自动读取模型、语音和人格卡。</p>
          <button class="btn btn-primary" type="button" id="btnStartHere">去环境页启动</button>
          <button class="ghost-btn" type="button" id="btnSettingsRetry">重新读取设置</button>
        </div>`;
      $('btnStartHere').addEventListener('click', () => switchTab('env'));
      $('btnSettingsRetry').addEventListener('click', () => loadSettings(true));
      const saveBtn = $('btnSaveSettings');
      if (saveBtn) { saveBtn.disabled = true; saveBtn.title = '主播程序未启动'; }
      settingsCache = null;
      return;
    }

    // 游戏 Mod 的配置在另一个文件里（%APPDATA%\STS2AIAgent\settings.json），已随上面并行取回
    settingsCache = { env, mod };
    setSettingsEditorVisible(true);

    renderSettingsBody(env, mod);
    personaCache = null;   // 强制刷新一次人格卡
    loadPersona();
  } finally {
    if (loadId === settingsLoadSeq) settingsLoading = false;
  }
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

  // 只提交用户改过的非密钥字段：打开设置页再点保存，
  // 不该把没填过的 TTS_PROVIDER 顺手写成一个隐式默认值。
  envOriginal = {};
  body.querySelectorAll('[data-scope="env"][data-key]').forEach((node) => {
    envOriginal[node.dataset.key] = node.type === 'password' ? null : node.value;
  });
  modOriginal = {};
  body.querySelectorAll('[data-scope="mod"][data-key]').forEach((node) => {
    modOriginal[node.dataset.key] = node.type === 'password' ? null : node.value;
  });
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

function settingsFormSignature() {
  const fields = [...document.querySelectorAll('#settingsBody [data-scope][data-key]')]
    .map((node) => [node.dataset.scope, node.dataset.key, node.value]);
  const endpoints = [...document.querySelectorAll('.ep-row')].map((row) => {
    const get = (key) => {
      const node = row.querySelector(`[data-ep="${key}"]`);
      return node ? node.value : '';
    };
    return { name: get('name'), baseUrl: get('baseUrl'), model: get('model'), apiKey: get('apiKey') };
  });
  return JSON.stringify({
    fields,
    endpoints,
    persona: $('personaText') ? $('personaText').value : '',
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
    if (el.dataset.scope === 'mod') {
      if (el.type === 'password') {
        if (v) mod[el.dataset.key] = v;   // 空 = 不修改
        return;
      }
      if (Object.prototype.hasOwnProperty.call(modOriginal, el.dataset.key) && modOriginal[el.dataset.key] === v) return;
      mod[el.dataset.key] = v;
      return;
    }
    if (el.type === 'password') {
      env[el.dataset.key] = v;   // 密钥框留空 = 不修改，填了就是新值
      return;
    }
    if (Object.prototype.hasOwnProperty.call(envOriginal, el.dataset.key) && envOriginal[el.dataset.key] === v) return;
    env[el.dataset.key] = v;
  });

  // 模型端点列表：每一行单独校验。不能只看「整张表里有没有一个 key」——
  // 老端点有 key、新加的那行没填时，服务端会静默丢掉新端点。
  const epRows = [...document.querySelectorAll('.ep-row')];
  if (epRows.length) {
    const all = readEndpoints();
    const existingEndpoints = (settingsCache && settingsCache.env && settingsCache.env.endpoints) || [];
    const touched = all.some((item) => item.baseUrl || item.model || item.apiKey);
    // 还没有任何模型端点、用户也没碰这一段时，不要因为它是空的就
    // 挡住「只改直播间/语音/Mod」的保存。
    if (touched || existingEndpoints.length) {
      const items = [];
      for (let i = 0; i < all.length; i += 1) {
        const item = all[i];
        if (!item.baseUrl || !item.model) continue;
        const keyInput = epRows[i] ? epRows[i].querySelector('[data-ep="apiKey"]') : null;
        const existing = Boolean(keyInput && (keyInput.placeholder || '').includes('已设置'));
        if (!item.apiKey && !existing) {
          appendLog(`第 ${i + 1} 个模型端点还没填 API Key`, 'bad');
          btn.disabled = false;
          return;
        }
        items.push(item);
      }
      if (!items.length) {
        appendLog('至少要有一个填好接口地址和模型的端点', 'bad');
        btn.disabled = false;
        return;
      }
      env.endpoints = items;
    }
  }

  const beforeSignature = settingsFormSignature();
  const done = [];
  let failed = false;
  let reloadAfterSave = false;
  try {
    if (Object.keys(env).length) {
      const r = await api.save_env_config(env);
      if (!r.ok) failed = true;
      done.push(r.ok ? '用户配置已保存' : `用户配置：${r.message}`);
      if (r.ok) appendLog('用户配置已保存，重启主播程序后生效', 'ok');
      else appendLog(`保存失败：${r.message}`, 'bad');
    }
    if (Object.keys(mod).length) {
      const r = await api.save_mod_config(mod);
      if (!r.ok) failed = true;
      done.push(r.ok ? 'Mod 配置已保存' : `Mod 配置：${r.message}`);
      if (r.ok) appendLog('Mod 配置已保存，重开游戏后生效', 'ok');
      else appendLog(`Mod 配置保存失败：${r.message}`, 'bad');
    }
    const persona = await savePersona();   // 人格卡单独保存，改了就立刻生效
    if (persona && !persona.ok) failed = true;
    if (!done.length && !persona) appendLog('没有改动', '');
    if (failed) {
      appendLog('保存未全部成功，当前输入已保留', 'bad');
    } else {
      reloadAfterSave = settingsFormSignature() === beforeSignature;
      if (reloadAfterSave) {
        settingsCache = null;  // 全部成功且表单没再变，才让下次进入设置页重新读取
      } else {
        appendLog('保存期间表单有新改动，未自动刷新', 'warn');
      }
    }
  } catch (err) {
    failed = true;
    appendLog(`保存失败：${err}`, 'bad');
  } finally {
    btn.disabled = false;
    // 失败或保存期间又改了表单时不重读，避免清空当前输入。
    if (reloadAfterSave) loadSettings(true);
  }
}

/* ---------- 网络与服务 ---------- */

function setNetworkModeState() {
  const proxy = $('netMode').value === 'proxy';
  for (const id of ['netHost', 'netPort']) {
    const node = $(id);
    if (node) node.disabled = !proxy;
  }
}

function fillNetwork(data) {
  if (!data || !data.network) return;
  $('netMode').value = data.network.mode || 'system';
  $('netHost').value = data.network.host || '127.0.0.1';
  $('netPort').value = data.network.port || 7897;
  $('serverPort').value = (data.server && data.server.port) || data.currentPort || 8765;
  setNetworkModeState();
  const hint = $('netHint');
  if (hint) {
    if (data.restartRequired) hint.textContent = `已保存服务端口 ${data.server.port}，重启主播程序后生效`;
    else if (data.hostRunning) hint.textContent = `当前服务端口 ${data.currentPort || ''}`;
    else hint.textContent = '保存后下次启动生效';
  }
}

async function loadNetwork() {
  if (!api) return;
  const hint = $('netHint');
  try {
    const data = await api.get_runtime_config();
    if (data && data.ok) fillNetwork(data);
    else if (hint) hint.textContent = (data && data.message) || '读不到网络设置';
  } catch (err) {
    if (hint) hint.textContent = `读不到网络设置：${err}`;
  }
}

function readNetworkForm() {
  return {
    server: { port: Number($('serverPort').value) },
    network: {
      mode: $('netMode').value,
      host: ($('netHost').value || '').trim(),
      port: Number($('netPort').value),
    },
  };
}

function validateNetworkForm(payload) {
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

function setToolBusy(busy) {
  for (const id of ['btnGuideSetup', 'btnGuideSaveKey', 'btnChooseVenv', 'btnResetVenv',
                    'btnGuideSaveRoom', 'btnPrimary', 'btnRefresh', 'btnInstallDeps',
                    'btnGuideObsAction', 'btnGuideObsSecondary', 'btnLoginBili', 'btnEditEnv',
                    'btnSaveNetwork', 'btnTestNetwork', 'btnReloadNetwork', 'btnRestartHost',
                    'btnStopHost']) {
    const button = $(id);
    if (button) button.disabled = busy;
  }
}

async function saveNetwork() {
  if (!api || toolBusy) return;
  const payload = readNetworkForm();
  const error = validateNetworkForm(payload);
  if (error) {
    appendLog(error, 'bad');
    return;
  }
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnSaveNetwork');
  const label = button.textContent;
  button.textContent = '保存中…';
  try {
    const result = await api.save_runtime_config(payload);
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) {
      fillNetwork(result);
      const hint = $('netHint');
      if (hint) hint.textContent = result.hostRunning
        ? '网络设置已保存，重启主播程序后生效'
        : '网络设置已保存，下次启动生效';
    }
  } catch (err) {
    appendLog(`保存网络设置失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
}

async function testNetwork() {
  if (!api || toolBusy) return;
  const payload = readNetworkForm();
  const error = validateNetworkForm(payload);
  if (error) {
    appendLog(error, 'bad');
    return;
  }
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnTestNetwork');
  const label = button.textContent;
  button.textContent = '测试中…';
  appendLog('正在测试 DeepSeek / ElevenLabs 连通性…', '');
  try {
    const result = await api.test_network({ network: payload.network });
    if (result && result.ok) {
      for (const item of result.results || []) {
        appendLog(`${item.name === 'deepseek' ? 'DeepSeek' : 'ElevenLabs'}：${item.message}`,
                  item.ok ? 'ok' : 'bad');
      }
      const hint = $('netHint');
      if (hint) hint.textContent = (result.results || []).every((item) => item.ok)
        ? '公网连通正常'
        : '有目标连不上，看日志';
    } else {
      appendLog((result && result.message) || '测试失败', 'bad');
    }
  } catch (err) {
    appendLog(`测试失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
}

async function setupAll() {
  if (!api || toolBusy) return;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnGuideSetup');
  const label = button ? button.querySelector('.btn-label') : null;
  if (button) button.classList.add('is-loading');
  resetSetupSteps();
  setProgress(1, '检查运行环境…');
  appendLog('开始一键配齐环境：虚拟环境 → Python 依赖 → 外部程序', '');
  try {
    const result = await api.setup_environment();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    for (const warning of result.warnings || []) appendLog(`提示：${warning}`, 'warn');
    if (result.ok) {
      setProgress(100, '环境已配齐');
      hideProgress(1800);
    } else {
      hideProgress(0);
    }
  } catch (err) {
    appendLog(`配环境失败：${err}`, 'bad');
    hideProgress(0);
  } finally {
    if (button) button.classList.remove('is-loading');
    if (label) label.textContent = '一键配齐 / 修复';
    toolBusy = false;
    setToolBusy(false);
    guideAuto = true;
    refresh();
  }
}

function envMissingText(missing) {
  return missing && missing.length ? '还缺：' + missing.join(' / ') : '配置看起来已经齐全';
}

function setEnvEditorStatus(text, tone) {
  const node = $('envEditorStatus');
  if (!node) return;
  node.textContent = text || '';
  if (tone) node.dataset.tone = tone;
  else delete node.dataset.tone;
}

function closeEnvEditor() {
  envEditorSeq += 1;
  const modal = $('envEditor');
  if (modal) modal.hidden = true;
}

async function openEnvEditor(notice = '') {
  if (!api) return;
  const modal = $('envEditor');
  const textarea = $('envEditorText');
  if (!modal || !textarea) return;
  const seq = ++envEditorSeq;
  modal.hidden = false;
  $('envEditorHint').textContent = notice
    || '填写 DeepSeek Key 和直播间号后保存；修改会先备份为 .env.bak。';
  textarea.value = '';
  textarea.disabled = true;
  $('envEditorSave').disabled = true;
  setEnvEditorStatus('正在读取 .env…', '');
  try {
    const data = await api.get_env_text();
    if (seq !== envEditorSeq) return;
    if (!data || !data.ok) throw new Error((data && data.message) || '读取失败');
    textarea.value = data.text || '';
    textarea.scrollTop = 0;
    textarea.setSelectionRange(0, 0);
    if (data.path) $('envEditorPath').textContent = data.path;
    setEnvEditorStatus(envMissingText(data.missing),
      data.missing && data.missing.length ? 'warn' : 'ok');
  } catch (err) {
    if (seq === envEditorSeq) setEnvEditorStatus(`读取失败：${err}`, 'bad');
  } finally {
    if (seq === envEditorSeq) {
      textarea.disabled = false;
      $('envEditorSave').disabled = false;
      textarea.focus();
    }
  }
}

async function saveEnvEditor() {
  if (!api || envEditorBusy) return;
  envEditorBusy = true;
  const button = $('envEditorSave');
  const label = button.textContent;
  button.disabled = true;
  button.textContent = '保存中…';
  try {
    const result = await api.save_env_text($('envEditorText').value);
    if (!result || !result.ok) {
      const message = (result && result.message) || '保存失败';
      setEnvEditorStatus(message, 'bad');
      appendLog(message, 'bad');
      return;
    }
    appendLog(result.message || '已保存 .env', 'ok');
    setEnvEditorStatus(result.message || '已保存 .env',
      result.missing && result.missing.length ? 'warn' : 'ok');
    envFormLoaded = false;
    loadEnvForm(true);
    if (!(result.missing && result.missing.length)) closeEnvEditor();
    refresh();
  } catch (err) {
    setEnvEditorStatus(`保存失败：${err}`, 'bad');
    appendLog(`保存 .env 失败：${err}`, 'bad');
  } finally {
    envEditorBusy = false;
    button.disabled = false;
    button.textContent = label;
  }
}

function toggleGuideKey() {
  const input = $('guideDeepseekKey');
  const button = $('guideToggleKey');
  if (!input || !button) return;
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  button.textContent = show ? '隐藏' : '显示';
}

async function loadEnvForm(force = false) {
  if (!api || (envFormLoaded && !force)) return;
  try {
    const data = await api.get_env_form();
    if (!data || !data.ok) return;
    const key = $('guideDeepseekKey');
    const room = $('guideDouyinRoom');
    if (key) key.value = data.deepseekKey || '';
    if (room) room.value = data.douyinRoom || '';
    envFormLoaded = true;
  } catch {
    // 读不到就保留用户已经输入的内容
  }
}

async function saveGuideValue(field, inputId, buttonId, nextStep) {
  if (!api || toolBusy) return;
  const input = $(inputId);
  let value = input ? input.value.trim() : '';
  if (field === 'douyinRoom') {
    const match = value.match(/live\.douyin\.com\/([^/?#\s]+)/i);
    if (match) {
      value = match[1];
      if (input) input.value = value;
    }
  }
  toolBusy = true;
  setToolBusy(true);
  const button = $(buttonId);
  const label = button.textContent;
  button.textContent = '保存中…';
  let result = null;
  try {
    const payload = {};
    payload[field] = value;
    result = await api.save_env_form(payload);
    appendLog((result && result.message) || '', result && result.ok ? 'ok' : 'bad');
    if (result && result.ok) {
      envFormLoaded = true;
      if (field === 'deepseekKey') state.hasDeepseek = Boolean(value);
      if (field === 'douyinRoom') state.hasRoom = Boolean(value);
      if (value) {
        activateGuideStep(nextStep);
        scrollGuideIntoView();
      } else {
        setGuideStatus(field === 'deepseekKey' ? 'key' : 'room', '已清空，请重新填写');
      }
    } else {
      setGuideStatus(field === 'deepseekKey' ? 'key' : 'room',
        (result && result.message) || '保存失败');
    }
  } catch (err) {
    appendLog(`保存配置失败：${err}`, 'bad');
    setGuideStatus(field === 'deepseekKey' ? 'key' : 'room', `保存失败：${err}`);
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  if (result && result.ok) refresh();
}

async function guideObsAction() {
  if (!api || toolBusy) return;
  if (state.obsOk) {
    const result = await makeObsScene();
    if (result && result.ok) {
      activateGuideStep('host');
      scrollGuideIntoView();
      refresh();
    }
    return;
  }
  const result = await api.open_url('https://obsproject.com/download').catch(() => null);
  if (result && !result.ok) {
    appendLog(result.message || '打不开 OBS 下载页', 'bad');
  } else {
    appendLog('已打开 OBS 下载页；装好后回来点「重新检查」', '');
  }
}

async function guideObsSecondary() {
  if (!api || toolBusy) return;
  if (state.obsOk) {
    await openObs();
    return;
  }
  const button = $('btnGuideObsSecondary');
  button.disabled = true;
  try {
    const result = await api.choose_folder('obs');
    if (result.ok) {
      appendLog(`已记住 OBS 路径：${result.path}`, 'ok');
      await loadPaths();
      refresh();
    } else if (!result.cancelled) {
      appendLog(result.message || '选择失败', 'bad');
    }
  } catch (err) {
    appendLog(`选择 OBS 目录失败：${err}`, 'bad');
  } finally {
    button.disabled = false;
  }
}

async function chooseVenvFolder() {
  if (!api || toolBusy) return;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnChooseVenv');
  const label = button.textContent;
  button.textContent = '选择中…';
  let result = null;
  try {
    result = await api.choose_venv_folder();
    if (result && !result.cancelled) {
      appendLog(result.message || '', result && result.ok ? 'ok' : 'bad');
      if (result.ok) {
        $('venvPath').textContent = result.path || '';
        guideAuto = true;
      }
    }
  } catch (err) {
    appendLog(`更换环境目录失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  if (result && result.ok) refresh();
}

async function resetVenvFolder() {
  if (!api || toolBusy) return;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnResetVenv');
  const label = button.textContent;
  button.textContent = '恢复中…';
  let result = null;
  try {
    result = await api.reset_venv_folder();
    appendLog((result && result.message) || '', result && result.ok ? 'ok' : 'bad');
    if (result && result.ok) {
      $('venvPath').textContent = result.path || '';
      guideAuto = true;
    }
  } catch (err) {
    appendLog(`恢复默认环境目录失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  if (result && result.ok) refresh();
}

async function installDependencies() {
  if (!api || toolBusy) return;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnInstallDeps');
  const label = button.textContent;
  button.textContent = '安装中…';
  setProgress(2, '准备安装依赖…');
  appendLog('开始安装 / 修复 Python 依赖…', '');
  try {
    const result = await api.install_dependencies();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) {
      setProgress(100, '依赖安装完成');
      hideProgress(1500);
    } else {
      hideProgress(0);
    }
  } catch (err) {
    appendLog(`安装依赖失败：${err}`, 'bad');
    hideProgress(0);
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
    guideAuto = true;
    refresh();
  }
}

async function makeObsScene() {
  if (!api || toolBusy) return null;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnGuideObsAction');
  const label = button ? button.textContent : '';
  if (button) button.textContent = '生成中…';
  setProgress(2, '准备生成 OBS 场景…');
  let result = null;
  try {
    result = await api.make_obs_scene();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) {
      setProgress(100, 'OBS 场景已生成');
      hideProgress(1500);
    } else {
      hideProgress(0);
    }
  } catch (err) {
    appendLog(`生成 OBS 场景失败：${err}`, 'bad');
    hideProgress(0);
  } finally {
    if (button) button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  return result;
}

async function openObs() {
  if (!api || toolBusy) return;
  try {
    const result = await api.open_obs();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`打开 OBS 失败：${err}`, 'bad');
  }
}

async function loginBilibili() {
  if (!api || toolBusy) return;
  try {
    const result = await api.login_bilibili();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`打开登录窗口失败：${err}`, 'bad');
  }
}

async function stopHostAction() {
  if (!api || toolBusy) return;
  if (!window.confirm('停止主播程序？正在播放的语音会中断。')) return;
  toolBusy = true;
  setToolBusy(true);
  setObsBusy(true);
  try {
    const result = await api.stop_host();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    stopPolling();
    refresh();
  } catch (err) {
    appendLog(`停止失败：${err}`, 'bad');
  } finally {
    toolBusy = false;
    setToolBusy(false);
    setObsBusy(false);
  }
}

async function restartHostAction() {
  if (!api || toolBusy) return;
  if (!window.confirm('重启主播程序？正在播放的语音会中断。')) return;
  toolBusy = true;
  setToolBusy(true);
  setObsBusy(true);
  setProgress(5, '重启主播程序…');
  try {
    const result = await api.restart_host();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) {
      avatarLoaded = false;
      loadAvatarPacks();
      loadNetwork();
      loadObs();
      hideProgress(1200);
      refresh();
    } else {
      hideProgress(0);
    }
  } catch (err) {
    appendLog(`重启失败：${err}`, 'bad');
    hideProgress(0);
  } finally {
    toolBusy = false;
    setToolBusy(false);
    setObsBusy(false);
  }
}

/* ---------- OBS 预设 ---------- */

const OBS_PRESETS = {
  standard: {
    name: '标准横屏',
    canvas: { width: 1920, height: 1080 },
    game: { left: 456, top: 24, width: 1440, height: 810 },
    danmaku: { left: 24, top: 300, width: 408, height: 756 },
    components: {
      status: { left: 24, top: 24, width: 408, height: 258 },
      subtitle: { left: 456, top: 856, width: 1040, height: 200 },
      avatar: { left: 1390, top: 370, width: 600, height: 720 },
      music: { left: 660, top: 24, width: 600, height: 220 },
    },
    delay: 0,
    sources: { stage: true, status: true, danmaku: true, subtitle: true, avatar: true, music: true },
  },
  right: {
    name: '弹幕在右',
    canvas: { width: 1920, height: 1080 },
    game: { left: 24, top: 24, width: 1440, height: 810 },
    danmaku: { left: 1488, top: 24, width: 408, height: 330 },
    components: {
      status: { left: 1488, top: 24, width: 408, height: 258 },
      subtitle: { left: 24, top: 856, width: 1040, height: 200 },
      avatar: { left: 1390, top: 370, width: 600, height: 720 },
      music: { left: 24, top: 24, width: 600, height: 220 },
    },
    delay: 0,
    sources: { stage: true, status: false, danmaku: true, subtitle: true, avatar: true, music: true },
  },
  fullscreen: {
    name: '游戏全屏 + 浮层',
    canvas: { width: 1920, height: 1080 },
    game: { left: 0, top: 0, width: 1920, height: 1080 },
    danmaku: { left: 24, top: 330, width: 408, height: 510 },
    components: {
      status: { left: 24, top: 24, width: 408, height: 288 },
      subtitle: { left: 0, top: 890, width: 1520, height: 166 },
      avatar: { left: 1390, top: 370, width: 600, height: 720 },
      music: { left: 660, top: 24, width: 600, height: 220 },
    },
    delay: 0,
    sources: { stage: false, status: true, danmaku: true, subtitle: true, avatar: true, music: true },
  },
  minimal: {
    name: '极简',
    canvas: { width: 1920, height: 1080 },
    game: { left: 456, top: 24, width: 1440, height: 810 },
    danmaku: { left: 24, top: 300, width: 408, height: 756 },
    components: {
      status: { left: 24, top: 24, width: 408, height: 258 },
      subtitle: { left: 456, top: 856, width: 1040, height: 200 },
      avatar: { left: 1390, top: 370, width: 600, height: 720 },
      music: { left: 660, top: 24, width: 600, height: 220 },
    },
    delay: 0,
    sources: { stage: true, status: false, danmaku: false, subtitle: true, avatar: true, music: false },
  },
  portrait: {
    name: '竖屏直播 9:16',
    canvas: { width: 1080, height: 1920 },
    game: { left: 24, top: 270, width: 1032, height: 581 },
    danmaku: { left: 590, top: 870, width: 466, height: 750 },
    components: {
      status: { left: 24, top: 24, width: 520, height: 220 },
      subtitle: { left: 24, top: 1750, width: 1032, height: 140 },
      avatar: { left: 0, top: 860, width: 540, height: 870 },
      music: { left: 568, top: 24, width: 488, height: 220 },
    },
    delay: 0,
    sources: { stage: true, status: true, danmaku: true, subtitle: true, avatar: true, music: true },
  },
};

const OBS_COMPONENTS = ['status', 'subtitle', 'avatar', 'music'];
const OBS_SOURCES = ['stage', 'status', 'danmaku', 'subtitle', 'avatar', 'music'];
const OBS_PART_LABELS = {
  game: '游戏画面', danmaku: '弹幕', status: '状态卡',
  subtitle: '字幕', avatar: '形象', music: '点歌台',
};
let obsBusy = false;
let obsDirty = false;
let obsLoadSeq = 0;
let obsApplying = false;
let obsCanvasState = { width: 1920, height: 1080 };

function obsInt(node, fallback) {
  const value = Number(node && node.value);
  return Number.isFinite(value) ? Math.round(value) : fallback;
}

function obsCanvasDims() {
  const [width, height] = String($('obsCanvas').value || '1920x1080').split('x').map(Number);
  return { width: width || 1920, height: height || 1080 };
}

function ensureObsCanvasOption(canvas) {
  const select = $('obsCanvas');
  if (!select) return;
  const value = `${canvas.width}x${canvas.height}`;
  if (![...select.options].some((option) => option.value === value)) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = `${canvas.width} × ${canvas.height}（自定义）`;
    select.appendChild(option);
  }
  select.value = value;
}

function componentInputs(name) {
  const row = document.querySelector(`#obsComponents [data-component="${name}"]`);
  if (!row) return null;
  const out = {};
  row.querySelectorAll('[data-prop]').forEach((input) => { out[input.dataset.prop] = input; });
  return out;
}

function setObsFields(obs) {
  // WebView2 里给 select.value 赋值也可能触发 change；期间不能让“画布变化”逻辑
  // 把刚填好的预设当成用户手动修改。
  obsApplying = true;
  try {
    const canvas = obs.canvas || {};
    ensureObsCanvasOption({
      width: Number(canvas.width) || 1920,
      height: Number(canvas.height) || 1080,
    });
    const game = obs.game || {};
    const danmaku = obs.danmaku || {};
    $('ogL').value = game.left ?? 456;
    $('ogT').value = game.top ?? 24;
    $('ogW').value = game.width ?? 1440;
    $('ogH').value = game.height ?? 810;
    $('odL').value = danmaku.left ?? 24;
    $('odT').value = danmaku.top ?? 282;
    $('odW').value = danmaku.width ?? 408;
    $('odH').value = danmaku.height ?? 774;
    $('obsDelay').value = obs.delay ?? 0;
    const components = obs.components || {};
    for (const name of OBS_COMPONENTS) {
      const inputs = componentInputs(name);
      const rect = components[name] || {};
      if (!inputs) continue;
      for (const prop of ['left', 'top', 'width', 'height']) {
        inputs[prop].value = rect[prop] ?? 0;
      }
    }
    const sources = obs.sources || {};
    document.querySelectorAll('#obsSources [data-source]').forEach((input) => {
      input.checked = sources[input.dataset.source] !== false;
    });
    obsCanvasState = { ...obsCanvasDims() };
    renderObsPreview();
  } finally {
    obsApplying = false;
  }
}

function detectObsPreset(obs) {
  const sameRect = (a, b) => a && b
    && Number(a.left) === Number(b.left) && Number(a.top) === Number(b.top)
    && Number(a.width) === Number(b.width) && Number(a.height) === Number(b.height);
  const sameSize = (a, b) => a && b
    && Number(a.width) === Number(b.width) && Number(a.height) === Number(b.height);
  const sameSources = (a, b) => Object.entries(b).every(([key, value]) => Boolean(a && a[key]) === value);
  for (const [key, preset] of Object.entries(OBS_PRESETS)) {
    const sameComponents = OBS_COMPONENTS.every((name) => sameRect(
      obs.components && obs.components[name], preset.components[name]));
    if (sameSize(obs.canvas, preset.canvas) && sameRect(obs.game, preset.game)
        && sameRect(obs.danmaku, preset.danmaku) && sameComponents
        && Number(obs.delay || 0) === Number(preset.delay) && sameSources(obs.sources, preset.sources)) {
      return key;
    }
  }
  return '';
}

function fillObsForm(obs) {
  const preset = OBS_PRESETS[obs.preset] ? obs.preset : detectObsPreset(obs);
  document.querySelectorAll('input[name="obsPreset"]').forEach((radio) => {
    radio.checked = radio.value === preset;
  });
  setObsFields(obs);
  const hint = $('obsPresetHint');
  if (hint) hint.textContent = preset ? `当前预设：${OBS_PRESETS[preset].name}` : '当前是自定义布局；修改后点「应用并生成场景」。';
}

function markObsCustom() {
  obsDirty = true;
  document.querySelectorAll('input[name="obsPreset"]').forEach((radio) => { radio.checked = false; });
  const hint = $('obsPresetHint');
  if (hint) hint.textContent = '当前是自定义布局；修改后点「应用并生成场景」。';
}

function selectObsPreset(name) {
  const preset = OBS_PRESETS[name];
  if (!preset) return;
  obsDirty = true;
  setObsFields({ ...preset, preset });
  const hint = $('obsPresetHint');
  if (hint) hint.textContent = `已选择「${preset.name}」，点「应用并生成场景」写入 OBS。`;
}

function readObsForm() {
  const checked = document.querySelector('input[name="obsPreset"]:checked');
  const sources = {};
  document.querySelectorAll('#obsSources [data-source]').forEach((input) => {
    sources[input.dataset.source] = input.checked;
  });
  const components = {};
  for (const name of OBS_COMPONENTS) {
    const inputs = componentInputs(name);
    components[name] = inputs ? {
      left: obsInt(inputs.left), top: obsInt(inputs.top),
      width: obsInt(inputs.width), height: obsInt(inputs.height),
    } : { left: 0, top: 0, width: 1, height: 1 };
  }
  return {
    preset: checked ? checked.value : 'custom',
    canvas: obsCanvasDims(),
    game: { left: obsInt($('ogL')), top: obsInt($('ogT')), width: obsInt($('ogW')), height: obsInt($('ogH')) },
    danmaku: { left: obsInt($('odL')), top: obsInt($('odT')), width: obsInt($('odW')), height: obsInt($('odH')) },
    components,
    delay: Number($('obsDelay').value),
    sources,
  };
}

function obsRectOf(obs, part) {
  if (part === 'game' || part === 'danmaku') return obs[part];
  return obs.components[part];
}

function writeObsRect(part, rect) {
  const clamp = (value, min, max) => Math.max(min, Math.min(max, Math.round(value)));
  const values = {
    left: clamp(rect.left, 0, 3840),
    top: clamp(rect.top, 0, 3840),
    width: clamp(rect.width, 1, 3840),
    height: clamp(rect.height, 1, 3840),
  };
  if (part === 'game') {
    $('ogL').value = values.left; $('ogT').value = values.top;
    $('ogW').value = values.width; $('ogH').value = values.height;
  } else if (part === 'danmaku') {
    $('odL').value = values.left; $('odT').value = values.top;
    $('odW').value = values.width; $('odH').value = values.height;
  } else {
    const inputs = componentInputs(part);
    if (inputs) {
      inputs.left.value = values.left; inputs.top.value = values.top;
      inputs.width.value = values.width; inputs.height.value = values.height;
    }
  }
}

function renderObsPreview() {
  const stage = $('obsPreview');
  const canvasEl = $('obsPreviewCanvas');
  if (!stage || !canvasEl) return;
  const obs = readObsForm();
  const { width, height } = obs.canvas;
  const padding = 20;   // .obs-preview 左右/上下各 10px，别让画布被裁掉
  const maxWidth = Math.max(240, stage.clientWidth - padding);
  const maxHeight = Math.max(240, Math.min(500, window.innerHeight * 0.52) - padding);
  const scale = Math.min(maxWidth / width, maxHeight / height);
  canvasEl.style.width = `${Math.round(width * scale)}px`;
  canvasEl.style.height = `${Math.round(height * scale)}px`;
  canvasEl.style.aspectRatio = `${width} / ${height}`;
  stage.style.height = `${Math.round(height * scale) + padding}px`;
  $('obsPreviewDims').textContent = `${width}×${height}`;
  document.querySelectorAll('#obsPreviewCanvas [data-part]').forEach((node) => {
    const part = node.dataset.part;
    const rect = obsRectOf(obs, part);
    if (!rect) return;
    node.style.left = `${rect.left / width * 100}%`;
    node.style.top = `${rect.top / height * 100}%`;
    node.style.width = `${rect.width / width * 100}%`;
    node.style.height = `${rect.height / height * 100}%`;
    const off = part !== 'game' && obs.sources[part] === false;
    node.classList.toggle('is-off', off);
    const label = node.querySelector('span');
    if (label) {
      label.textContent = `${OBS_PART_LABELS[part]}${off ? '（未启用）' : ''}`;
    }
  });
}

function scaleObsRects(next) {
  const prev = obsCanvasState;
  if (prev.width === next.width && prev.height === next.height) return;
  const sx = next.width / prev.width;
  const sy = next.height / prev.height;
  const forms = readObsForm();
  const scaleRect = (rect) => {
    let left = Math.round(rect.left * sx);
    let top = Math.round(rect.top * sy);
    let width = Math.max(1, Math.round(rect.width * sx));
    let height = Math.max(1, Math.round(rect.height * sy));
    left = Math.min(left, next.width - 1);
    top = Math.min(top, next.height - 1);
    width = Math.min(width, next.width - left);
    height = Math.min(height, next.height - top);
    return { left, top, width, height };
  };
  for (const part of ['game', 'danmaku', ...OBS_COMPONENTS]) {
    writeObsRect(part, scaleRect(obsRectOf(forms, part)));
  }
  obsCanvasState = { ...next };
}

function validateObsForm(obs) {
  const { width, height } = obs.canvas;
  const checkRect = (rect, label) => {
    const values = [rect.left, rect.top, rect.width, rect.height];
    if (!values.every((value) => Number.isInteger(value) && value >= 0)) return `${label}的四个坐标都要是非负整数`;
    if (rect.width < 1 || rect.height < 1) return `${label}宽高要大于 0`;
    if (rect.left + rect.width > width || rect.top + rect.height > height) {
      return `${label}超出 ${width}×${height} 画布`;
    }
    return '';
  };
  return checkRect(obs.game, '游戏区域')
    || checkRect(obs.danmaku, '弹幕区域')
    || OBS_COMPONENTS.map((name) => checkRect(obs.components[name], `${OBS_PART_LABELS[name]}组件`)).find(Boolean)
    || (!Number.isFinite(obs.delay) || obs.delay < 0 || obs.delay > 30 ? '游戏延迟要在 0~30 秒之间' : '');
}

function bindObsPreview() {
  const stage = $('obsPreview');
  const canvasEl = $('obsPreviewCanvas');
  if (!stage || !canvasEl) return;
  let drag = null;
  canvasEl.addEventListener('pointerdown', (event) => {
    if (obsBusy) return;
    const partNode = event.target.closest('[data-part]');
    if (!partNode) return;
    const handle = Boolean(event.target.closest('.obs-preview-handle'));
    const part = partNode.dataset.part;
    const obs = readObsForm();
    const rect = obsRectOf(obs, part);
    if (!rect) return;
    const rectPx = canvasEl.getBoundingClientRect();
    const scale = rectPx.width / obs.canvas.width;
    drag = {
      part, handle, scale,
      startX: event.clientX, startY: event.clientY,
      rect: { ...rect },
      canvas: { ...obs.canvas },
    };
    event.preventDefault();
    event.stopPropagation();
    const move = (moveEvent) => {
      if (!drag) return;
      const dx = (moveEvent.clientX - drag.startX) / drag.scale;
      const dy = (moveEvent.clientY - drag.startY) / drag.scale;
      const { width, height } = drag.canvas;
      const next = { ...drag.rect };
      if (drag.handle) {
        next.width = Math.max(40, Math.min(width - next.left, drag.rect.width + dx));
        next.height = Math.max(30, Math.min(height - next.top, drag.rect.height + dy));
      } else {
        next.left = Math.max(0, Math.min(width - next.width, drag.rect.left + dx));
        next.top = Math.max(0, Math.min(height - next.height, drag.rect.top + dy));
      }
      writeObsRect(drag.part, next);
      markObsCustom();
      renderObsPreview();
    };
    const up = () => {
      drag = null;
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
  });
  window.addEventListener('resize', () => {
    if (!obsBusy) renderObsPreview();
  });
}

function setObsBusy(busy) {
  for (const id of ['btnObsApply', 'btnObsSave', 'btnObsOpen', 'btnObsPreview', 'btnObsRestart', 'btnObsRefresh']) {
    const button = $(id);
    if (button) button.disabled = busy;
  }
  document.querySelectorAll('input[name="obsPreset"]').forEach((radio) => { radio.disabled = busy; });
  document.querySelectorAll('#obsCustom input, #obsCustom select').forEach((input) => { input.disabled = busy; });
  const preview = $('obsPreview');
  if (preview) preview.classList.toggle('is-busy', busy);
}

async function loadObs(force = false) {
  if (!api) return;
  if (!force && obsDirty) return;   // 保留还没保存的布局修改
  const seq = ++obsLoadSeq;
  try {
    const data = await api.get_obs_config();
    // OBS 探测可能要几秒；等待期间用户已经选预设/拖布局时，不能拿旧值盖掉。
    if (seq !== obsLoadSeq || (!force && obsDirty)) return;
    if (!data || !data.ok) {
      const hint = $('obsHint');
      if (hint) hint.textContent = (data && data.message) || '读不到 OBS 配置';
      $('obsSummaryState').textContent = '读取 OBS 配置失败';
      $('obsSummaryDetail').textContent = '确认 OBS 已安装，再点「重新检测」';
      $('obsSummaryDot').dataset.tone = 'warn';
      return;
    }
    const running = Boolean(data.obsRunning);
    $('obsState').textContent = running ? '运行中（生成前请先退出）' : '未运行';
    $('obsStateRow').dataset.status = running ? 'ok' : 'bad';
    $('obsScenePath').textContent = data.scenePath
      ? `${data.scenePath}${data.sceneExists ? ' · 已生成' : ' · 还没生成'}`
      : '—';
    $('obsProfilePath').textContent = data.profilePath || '—';
    $('obsExePath').textContent = data.obsPath || '没找到 OBS';
    $('obsSummaryState').textContent = running ? 'OBS 正在运行' : 'OBS 未运行';
    let summary = data.sceneExists ? '场景已生成' : '场景还没生成，先选预设并应用';
    if (data.sceneExists && running) summary += '；生成前请先退出 OBS';
    $('obsSummaryDetail').textContent = summary;
    $('obsSummaryDot').dataset.tone = running ? 'ok' : 'warn';
    fillObsForm(data.obs || {});
    obsDirty = false;
    const hint = $('obsHint');
    if (hint) {
      hint.textContent = data.hostRunning
        ? '布局改动要重启主播程序才会应用；生成场景前先退出 OBS。'
        : '主播程序未启动；布局和场景保存后，下次启动生效。生成场景前先退出 OBS。';
    }
  } catch (err) {
    if (seq !== obsLoadSeq) return;
    const hint = $('obsHint');
    if (hint) hint.textContent = `读取 OBS 配置失败：${err}`;
    $('obsSummaryState').textContent = '读取 OBS 配置失败';
    $('obsSummaryDetail').textContent = '确认 OBS 已安装，再点「重新检测」';
    $('obsSummaryDot').dataset.tone = 'warn';
  }
}

async function saveObs(generate = false) {
  if (!api || obsBusy || toolBusy) return;
  const obs = readObsForm();
  const error = validateObsForm(obs);
  if (error) {
    $('obsHint').textContent = error;
    appendLog(error, 'bad');
    return;
  }
  obsBusy = true;
  toolBusy = true;
  setObsBusy(true);
  setToolBusy(true);
  const button = generate ? $('btnObsApply') : $('btnObsSave');
  const label = button.textContent;
  button.textContent = generate ? '应用并生成中…' : '保存中…';
  try {
    const saved = await api.save_obs_config({ obs });
    appendLog(saved.message || '', saved.ok ? 'ok' : 'bad');
    if (!saved.ok) {
      $('obsHint').textContent = saved.message || '保存 OBS 布局失败';
      return;
    }
    if (!generate) {
      obsDirty = false;
      await loadObs();
      $('obsHint').textContent = saved.hostRunning
        ? '布局已保存；点「重启主播程序」后生效。'
        : '布局已保存；下次启动主播程序生效。';
      return;
    }
    if (saved.obsRunning) {
      $('obsHint').textContent = '布局已保存，但 OBS 正在运行；先完全退出 OBS 再点「应用并生成场景」。';
      return;
    }
    setProgress(3, '生成 OBS 场景…');
    const result = await api.make_obs_scene();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) {
      setProgress(100, 'OBS 场景已生成');
      hideProgress(1400);
      obsDirty = false;
      await loadObs();
      $('obsHint').textContent = saved.hostRunning
        ? '场景已生成；点「重启主播程序」后布局生效。'
        : '场景已生成；启动主播程序后布局生效。';
    } else {
      hideProgress(0);
      $('obsHint').textContent = result.message || '生成 OBS 场景失败';
    }
  } catch (err) {
    appendLog(`OBS 操作失败：${err}`, 'bad');
    $('obsHint').textContent = `OBS 操作失败：${err}`;
    hideProgress(0);
  } finally {
    button.textContent = label;
    obsBusy = false;
    toolBusy = false;
    setObsBusy(false);
    setToolBusy(false);
  }
}

async function openObsFromPage() {
  if (!api || obsBusy || toolBusy) return;
  obsBusy = true;
  setObsBusy(true);
  try {
    const result = await api.open_obs();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    $('obsHint').textContent = result.message || '';
  } catch (err) {
    $('obsHint').textContent = `打开 OBS 失败：${err}`;
  } finally {
    obsBusy = false;
    setObsBusy(false);
  }
}

async function previewObs() {
  if (!api || obsBusy || toolBusy) return;
  obsBusy = true;
  setObsBusy(true);
  try {
    const result = await api.open_preview();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    $('obsHint').textContent = result.message || '';
  } catch (err) {
    $('obsHint').textContent = `打开预览失败：${err}`;
  } finally {
    obsBusy = false;
    setObsBusy(false);
  }
}

/* ---------- 插件市场 ---------- */

let pluginItems = [];
let pluginRemote = '';
let pluginBusy = false;
let pluginDetailId = '';

function pluginTypeName(type) {
  return type === 'python' ? '运行时' : type === 'persona' ? '人设' : type === 'game' ? '游戏' : type;
}

function pluginSourceName(item) {
  if (item.builtin) return '内置';
  if (item.source === 'remote') return '社区源';
  return '已安装';
}

function mdInline(text) {
  return esc(text)
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
      (_, label, url) => `<a href="${url.replace(/"/g, '&quot;')}" data-ext="1">${label}</a>`);
}

function markdown(text) {
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
  const out = [];
  let inCode = false;
  let code = [];
  let list = '';
  const closeList = () => { if (list) { out.push(`</${list}>`); list = ''; } };
  for (const raw of lines) {
    const line = raw.replace(/\s+$/, '');
    if (/^```/.test(line)) {
      closeList();
      if (inCode) { out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`); code = []; inCode = false; }
      else inCode = true;
      continue;
    }
    if (inCode) { code.push(raw); continue; }
    if (!line.trim()) { closeList(); continue; }
    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    if (heading) { closeList(); const n = heading[1].length; out.push(`<h${n}>${mdInline(heading[2])}</h${n}>`); continue; }
    const bullet = /^\s*[-*+]\s+(.+)$/.exec(line);
    if (bullet) { if (list !== 'ul') { closeList(); out.push('<ul>'); list = 'ul'; } out.push(`<li>${mdInline(bullet[1])}</li>`); continue; }
    const ordered = /^\s*\d+[.)]\s+(.+)$/.exec(line);
    if (ordered) { if (list !== 'ol') { closeList(); out.push('<ol>'); list = 'ol'; } out.push(`<li>${mdInline(ordered[1])}</li>`); continue; }
    const quote = /^>\s?(.*)$/.exec(line);
    if (quote) { closeList(); out.push(`<blockquote>${mdInline(quote[1])}</blockquote>`); continue; }
    closeList();
    out.push(`<p>${mdInline(line)}</p>`);
  }
  closeList();
  if (inCode) out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
  return out.join('');
}

function pluginIcon(item) {
  if (item.type === 'game') return '◆';
  if (item.type === 'persona') return '✎';
  return '✦';
}

function pluginFact(box, label, value) {
  if (!value) return;
  const fact = document.createElement('div');
  fact.className = 'pd-fact';
  const key = document.createElement('span');
  key.className = 'k';
  key.textContent = label;
  const text = document.createElement('span');
  text.className = 'v';
  text.textContent = value;
  fact.append(key, text);
  box.appendChild(fact);
}

function pluginPermissionLabel(perm) {
  return { speak: '发言', memory: '记忆', status: '读取状态' }[perm] || perm;
}

function openPluginDetail(item) {
  if (!item) return;
  pluginDetailId = item.id;
  const modal = $('pluginDetail');
  if (!modal) return;
  $('pdIcon').textContent = pluginIcon(item);
  $('pdName').textContent = item.name || item.id;
  $('pdMeta').textContent = [item.author || '未知作者', pluginTypeName(item.type),
    pluginSourceName(item), `v${item.version || '0.0.0'}`].join(' · ');
  $('pdDesc').textContent = item.description || '这个插件没有填写说明。';
  const facts = $('pdFacts');
  facts.replaceChildren();
  pluginFact(facts, '版本', `v${item.version || '0.0.0'}`);
  pluginFact(facts, '安装版本', item.installed ? (item.installedVersion ? `v${item.installedVersion}` : '已安装') : '未安装');
  pluginFact(facts, '类型', pluginTypeName(item.type));
  pluginFact(facts, '来源', pluginSourceName(item));
  pluginFact(facts, '作者', item.author || '未知作者');
  if (item.license) pluginFact(facts, '许可证', item.license);
  if (item.game && item.game.kind) pluginFact(facts, '游戏适配器', item.game.kind);
  if (item.game && (item.game.capabilities || []).length) pluginFact(facts, '能力', item.game.capabilities.join('、'));
  if ((item.permissions || []).length) pluginFact(facts, '权限', item.permissions.map(pluginPermissionLabel).join('、'));
  else if (item.type === 'python') pluginFact(facts, '权限', '未声明（按本机可信代码完整访问）');
  if ((item.requirements || []).length) pluginFact(facts, '额外依赖', item.requirements.join('、'));
  if ((item.tags || []).length) pluginFact(facts, '标签', item.tags.join('、'));

  const links = $('pdLinks');
  links.replaceChildren();
  const addLink = (label, url) => {
    if (!url || !/^https?:\/\//i.test(url)) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'pd-link';
    button.textContent = label;
    button.addEventListener('click', async () => {
      const result = await api.open_url(url).catch(() => null);
      if (result && !result.ok) appendLog(result.message || '打不开链接', 'bad');
    });
    links.appendChild(button);
  };
  addLink('GitHub', item.repository);
  if (item.homepage && item.homepage !== item.repository) addLink('主页', item.homepage);
  if (item.game && item.game.kind) addLink('插件市场', 'https://github.com/cv-superding/DaFeiYu-Live-Plugin-market');

  const readme = $('pdReadme');
  readme.innerHTML = item.readme
    ? markdown(item.readme)
    : '<p class="note">这个插件没有 README；如果有 GitHub 链接，可以打开仓库查看。</p>';
  for (const anchor of readme.querySelectorAll('a[data-ext]')) {
    anchor.addEventListener('click', (event) => {
      event.preventDefault();
      api.open_url(anchor.href).catch(() => {});
    });
  }

  const actions = $('pdActions');
  actions.replaceChildren();
  const addAction = (label, action, primary = false) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = primary ? 'btn btn-primary' : 'ghost-btn';
    button.textContent = label;
    button.disabled = pluginBusy;
    button.addEventListener('click', () => {
      if (action === 'detail') openPluginDetail(item);
      else runPluginAction(item, action);
    });
    actions.appendChild(button);
  };
  if (!item.installed) addAction('安装', 'install', true);
  else {
    addAction(item.enabled ? '停用' : '启用', item.enabled ? 'disable' : 'enable');
    if (item.updateAvailable) addAction('更新', 'update', true);
    if (item.rollbackAvailable) addAction('回滚', 'rollback');
    if ((item.requirements || []).length) addAction('补装依赖', 'deps');
    addAction('卸载', 'uninstall');
  }
  modal.hidden = false;
  document.body.classList.add('modal-open');
}

function closePluginDetail() {
  pluginDetailId = '';
  const modal = $('pluginDetail');
  if (modal) modal.hidden = true;
  document.body.classList.remove('modal-open');
}

function renderPlugins() {
  const grid = $('pluginGrid');
  if (!grid) return;
  grid.replaceChildren();
  const search = ($('pluginSearch').value || '').trim().toLowerCase();
  const type = $('pluginType').value;
  const installedOnly = Boolean($('pluginInstalledOnly') && $('pluginInstalledOnly').checked);
  const items = pluginItems.filter((item) => {
    if (installedOnly && !item.installed) return false;
    if (type && item.type !== type) return false;
    if (!search) return true;
    const haystack = [item.name, item.description, item.author, ...(item.tags || [])].join(' ').toLowerCase();
    return haystack.includes(search);
  });
  if (!items.length) {
    grid.appendChild(Object.assign(document.createElement('p'), {
      className: 'empty-note',
      textContent: pluginItems.length ? '没有匹配的插件' : '当前插件源里还没有插件',
    }));
    return;
  }
  for (const item of items) {
    const card = document.createElement('article');
    card.className = `plugin-card is-clickable${item.installed ? ' is-installed' : ''}${item.enabled ? ' is-enabled' : ''}`;
    card.tabIndex = 0;
    card.addEventListener('click', (event) => { if (!event.target.closest('button, a')) openPluginDetail(item); });
    card.addEventListener('keydown', (event) => {
      if (event.target.closest('button, a')) return;
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openPluginDetail(item); }
    });

    const top = document.createElement('div');
    top.className = 'plugin-top';
    const name = document.createElement('span');
    name.className = 'plugin-name';
    name.textContent = item.name;
    const version = document.createElement('span');
    version.className = 'plugin-version';
    version.textContent = `v${item.version}`;
    top.append(name, version);
    card.appendChild(top);

    const meta = document.createElement('div');
    meta.className = 'plugin-meta';
    meta.textContent = `${item.author || '未知作者'} · ${pluginTypeName(item.type)} · ${pluginSourceName(item)}`;
    card.appendChild(meta);

    const desc = document.createElement('p');
    desc.className = 'plugin-desc';
    desc.textContent = item.description || '没有说明';
    card.appendChild(desc);

    if ((item.tags || []).length) {
      const tags = document.createElement('div');
      tags.className = 'plugin-tags';
      for (const tag of item.tags) {
        const chip = document.createElement('span');
        chip.className = 'tag';
        chip.textContent = tag;
        tags.appendChild(chip);
      }
      card.appendChild(tags);
    }

    if ((item.permissions || []).length) {
      const perms = document.createElement('div');
      perms.className = 'plugin-perms';
      perms.textContent = `权限：${item.permissions.map(pluginPermissionLabel).join('、')}`;
      card.appendChild(perms);
    }

    const status = document.createElement('div');
    status.className = 'plugin-status';
    if (!item.installed) {
      status.textContent = '未安装';
    } else if (item.enabled) {
      status.textContent = item.updateAvailable ? `已启用 · 可更新到 v${item.version}` : '已启用';
      status.dataset.tone = item.updateAvailable ? 'warn' : 'ok';
    } else {
      status.textContent = '已安装 · 已停用';
    }
    card.appendChild(status);

    const actions = document.createElement('div');
    actions.className = 'plugin-actions';
    const addAction = (label, action, kind = 'ghost') => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = kind === 'primary' ? 'btn btn-primary' : 'ghost-btn';
      button.textContent = label;
      button.disabled = pluginBusy;
      button.addEventListener('click', (event) => {
        event.stopPropagation();
        if (action === 'detail') openPluginDetail(item);
        else runPluginAction(item, action);
      });
      actions.appendChild(button);
    };
    addAction('查看详情', 'detail');
    if (item.repository) {
      const github = document.createElement('button');
      github.type = 'button';
      github.className = 'ghost-btn';
      github.textContent = 'GitHub ↗';
      github.disabled = pluginBusy;
      github.addEventListener('click', (event) => {
        event.stopPropagation();
        api.open_url(item.repository).catch(() => {});
      });
      actions.appendChild(github);
    }
    if (!item.installed) {
      addAction('安装', 'install', 'primary');
    } else {
      addAction(item.enabled ? '停用' : '启用', item.enabled ? 'disable' : 'enable');
      if (item.updateAvailable) addAction('更新', 'update', 'primary');
      if (item.rollbackAvailable) addAction('回滚', 'rollback');
      addAction('卸载', 'uninstall');
    }
    card.appendChild(actions);
    grid.appendChild(card);
  }
}

async function loadPlugins() {
  if (!api) return;
  const grid = $('pluginGrid');
  try {
    const data = await api.list_plugins();
    if (!data || !data.ok) {
      if (grid) grid.innerHTML = '<p class="empty-note">读不到插件列表</p>';
      return;
    }
    pluginItems = data.items || [];
    pluginRemote = data.remoteSource || '';
    const sourceInput = $('pluginSource');
    if (sourceInput && document.activeElement !== sourceInput) sourceInput.value = pluginRemote;
    const hint = $('pluginSourceHint');
    if (hint) hint.textContent = pluginRemote
      ? `当前：远程插件源 ${pluginRemote}`
      : '当前：内置插件源。远程源只加载清单，安装前会再次确认。';
    renderPlugins();
    syncGameNav();
  } catch (err) {
    if (grid) grid.innerHTML = '<p class="empty-note">读取插件列表失败</p>';
    appendLog(`读取插件列表失败：${err}`, 'bad');
  }
}

async function runPluginAction(item, action) {
  if (!api || pluginBusy) return;
  if (action === 'install' || action === 'update') {
    if (!item.builtin) {
      const source = item.download || '远程地址';
      if (!window.confirm(`「${item.name}」来自：${source}\n插件会以本机权限运行，确定安装？`)) return;
    }
  }
  if (action === 'uninstall' && !window.confirm(`卸载「${item.name}」？`)) return;
  if (action === 'rollback' && !window.confirm(`把「${item.name}」回滚到上一个备份版本？`)) return;

  pluginBusy = true;
  renderPlugins();
  const labels = { install: '安装', update: '更新', uninstall: '卸载', enable: '启用', disable: '停用', rollback: '回滚', deps: '补装依赖' };
  try {
    let result;
    if (action === 'install') result = await api.install_plugin(item.id);
    else if (action === 'update') result = await api.update_plugin(item.id);
    else if (action === 'rollback') result = await api.rollback_plugin(item.id);
    else if (action === 'deps') result = await api.setup_plugin_environment(item.id);
    else if (action === 'uninstall') result = await api.uninstall_plugin(item.id);
    else result = await api.set_plugin_enabled(item.id, action === 'enable');
    const hint = $('pluginHint');
    if (hint) hint.textContent = (result && result.message) || `${labels[action]}完成`;
    appendLog((result && result.message) || `${item.name}：${labels[action]}完成`, result && result.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`插件操作失败：${err}`, 'bad');
  } finally {
    pluginBusy = false;
    await loadPlugins();
    if (pluginDetailId) {
      const fresh = pluginItems.find((entry) => entry.id === pluginDetailId);
      if (fresh) openPluginDetail(fresh);
      else closePluginDetail();
    }
  }
}

async function loadPluginSource() {
  if (!api || pluginBusy) return;
  const url = ($('pluginSource').value || '').trim();
  if (!url) {
    $('pluginHint').textContent = '先填插件源地址';
    return;
  }
  pluginBusy = true;
  renderPlugins();
  try {
    const result = await api.refresh_plugin_catalog(url);
    $('pluginHint').textContent = (result && result.message) || '插件源已加载';
    appendLog((result && result.message) || '插件源已加载', result && result.ok ? 'ok' : 'bad');
  } catch (err) {
    $('pluginHint').textContent = `加载插件源失败：${err}`;
  } finally {
    pluginBusy = false;
    await loadPlugins();
  }
}

async function clearPluginSource() {
  if (!api || pluginBusy) return;
  try {
    const result = await api.clear_plugin_source();
    appendLog((result && result.message) || '已清除远程插件源', result && result.ok ? 'ok' : 'bad');
  } finally {
    await loadPlugins();
  }
}

async function openPluginDir() {
  if (!api) return;
  const result = await api.open_plugin_dir().catch(() => null);
  if (result && !result.ok) appendLog(result.message || '打不开插件目录', 'bad');
}

/* ---------- 启动 ---------- */

function bind() {
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });
  $('btnPrimary').addEventListener('click', onPrimary);
  $('btnRefresh').addEventListener('click', refresh);
  $('btnNetworkJump').addEventListener('click', scrollToEnvNetwork);
  $('btnBack').addEventListener('click', () => switchTab('env'));
  $('btnLive').addEventListener('click', toggleLive);
  $('btnOpenControl').addEventListener('click', async () => {
    if (!api) return;
    const r = await api.open_control().catch(() => null);
    if (r && !r.ok) appendLog(r.message || '打不开控制台', 'bad');
  });
  $('btnSaveNetwork').addEventListener('click', saveNetwork);
  $('btnTestNetwork').addEventListener('click', testNetwork);
  $('btnObsApply').addEventListener('click', () => saveObs(true));
  $('btnObsSave').addEventListener('click', () => saveObs(false));
  $('btnObsOpen').addEventListener('click', openObsFromPage);
  $('btnObsPreview').addEventListener('click', previewObs);
  $('btnObsRestart').addEventListener('click', restartHostAction);
  $('btnObsRefresh').addEventListener('click', () => loadObs(true));
  $('btnGameEnv').addEventListener('click', setupGameEnvironment);
  $('btnGameMarket').addEventListener('click', () => switchTab('plugins'));
  $('btnGamePluginDetail').addEventListener('click', openActiveGamePluginDetail);
  $('gameActiveSelect').addEventListener('change', async () => {
    const gameId = $('gameActiveSelect').value;
    if (!gameId) return;
    const result = await api.set_active_game(gameId).catch(() => null);
    if (result && result.ok) {
      gamesCache = null;
      await loadGamePage();
      appendLog(result.message || '已切换当前游戏', 'ok');
    } else {
      appendLog((result && result.message) || '切换游戏失败', 'bad');
    }
  });
  $('btnLoadPluginSource').addEventListener('click', loadPluginSource);
  $('btnClearPluginSource').addEventListener('click', clearPluginSource);
  $('btnPluginRefresh').addEventListener('click', loadPlugins);
  $('btnPluginOpenDir').addEventListener('click', openPluginDir);
  $('btnPluginRestart').addEventListener('click', restartHostAction);
  $('pluginSearch').addEventListener('input', renderPlugins);
  $('pluginType').addEventListener('change', renderPlugins);
  $('pluginInstalledOnly').addEventListener('change', renderPlugins);
  $('pdClose').addEventListener('click', closePluginDetail);
  $('pluginDetail').addEventListener('click', (event) => {
    if (event.target === $('pluginDetail')) closePluginDetail();
  });
  $('envEditorClose').addEventListener('click', closeEnvEditor);
  $('envEditorCancel').addEventListener('click', closeEnvEditor);
  $('envEditorSave').addEventListener('click', saveEnvEditor);
  $('envEditor').addEventListener('click', (event) => {
    if (event.target === $('envEditor')) closeEnvEditor();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      if (pluginDetailId) closePluginDetail();
      if (!$('envEditor').hidden) closeEnvEditor();
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's'
        && !$('envEditor').hidden) {
      event.preventDefault();
      saveEnvEditor();
    }
  });
  document.querySelectorAll('input[name="obsPreset"]').forEach((radio) => {
    radio.addEventListener('change', () => {
      if (!obsApplying && radio.checked) selectObsPreset(radio.value);
    });
  });
  document.querySelectorAll('#obsCustom input, #obsCustom select').forEach((input) => {
    const event = input.tagName === 'SELECT' ? 'change' : 'input';
    input.addEventListener(event, () => {
      if (obsBusy || obsApplying) return;
      if (input.id === 'obsCanvas') {
        const next = obsCanvasDims();
        scaleObsRects(next);
      }
      markObsCustom();
      renderObsPreview();
    });
  });
  bindObsPreview();
  $('btnReloadNetwork').addEventListener('click', loadNetwork);
  $('netMode').addEventListener('change', setNetworkModeState);
  $('btnGuideSetup').addEventListener('click', setupAll);
  $('btnChooseVenv').addEventListener('click', chooseVenvFolder);
  $('btnResetVenv').addEventListener('click', resetVenvFolder);
  $('btnGuideSaveKey').addEventListener('click', () =>
    saveGuideValue('deepseekKey', 'guideDeepseekKey', 'btnGuideSaveKey', 'room'));
  $('btnGuideSaveRoom').addEventListener('click', () =>
    saveGuideValue('douyinRoom', 'guideDouyinRoom', 'btnGuideSaveRoom', 'obs'));
  $('guideToggleKey').addEventListener('click', toggleGuideKey);
  $('guideDeepseekLink').addEventListener('click', async () => {
    const result = await api.open_url('https://platform.deepseek.com/api_keys').catch(() => null);
    if (result && !result.ok) appendLog(result.message || '打不开 DeepSeek 开放平台', 'bad');
  });
  $('btnInstallDeps').addEventListener('click', installDependencies);
  $('btnGuideObsAction').addEventListener('click', guideObsAction);
  $('btnGuideObsSecondary').addEventListener('click', guideObsSecondary);
  document.querySelectorAll('.stepper-item[data-guide-step]').forEach((item) => {
    item.addEventListener('click', () => activateGuideStep(item.dataset.guideStep));
  });
  $('guideDeepseekKey').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) {
      saveGuideValue('deepseekKey', 'guideDeepseekKey', 'btnGuideSaveKey', 'room');
    }
  });
  $('guideDouyinRoom').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) {
      saveGuideValue('douyinRoom', 'guideDouyinRoom', 'btnGuideSaveRoom', 'obs');
    }
  });
  $('btnLoginBili').addEventListener('click', loginBilibili);
  $('btnEditEnv').addEventListener('click', () => openEnvEditor());
  $('btnRestartHost').addEventListener('click', restartHostAction);
  $('btnStopHost').addEventListener('click', stopHostAction);
  $('btnReloadAvatars').addEventListener('click', () => {
    avatarLoaded = false;
    avatarRetryAt = 0;
    loadAvatarPacks();
  });
  $('btnTestChat').addEventListener('click', sendTestChat);
  $('testText').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing) sendTestChat();
  });
  bindGames();
  bindAvatarPicker();
  bindMediaGen();
  loadAvatarPacks();
  loadEnvForm();
  // 回车直接发，少点一次
  $('btnSaveSettings').addEventListener('click', saveSettings);
  $('btnReloadSettings').addEventListener('click', () => {
    settingsCache = null;
    personaCache = null;
    loadSettings(true);
  });

  // 启动就预取配置：等用户点开设置页时缓存已经就绪，连第一次都不会闪。
  // 放在 setTimeout 里避免和首屏渲染抢时间。
  setTimeout(() => { loadSettings().catch(() => {}); }, 400);
  bindPaths();
  loadPaths();
  loadNetwork();
  loadPlugins();
  refresh();
}

window.addEventListener('pywebviewready', () => {
  api = window.pywebview.api;
  appendLog('启动器已就绪');
  bind();
});

/* 下面三个由 Python 用 evaluate_js 调用 */
window.setProgress = setProgress;
window.setSetupStep = setSetupStep;
window.appendLog = appendLog;
window.applyCheck = renderCheck;
window.switchTab = switchTab;   // 便于用 URL hash 直接定位到某个页签
