import { connect } from '/shared/socket.js';

const $ = (id) => document.getElementById(id);
let since = null;

/* 状态位的中文名与色调。色调只在浅底上取 --ok/--warn/--bad/idle 四档，
   避免每个指标各配一套颜色导致仪表盘花掉。 */
const PLATFORM_NAME = { bilibili: 'B站', douyin: '抖音' };

function setMetric(id, text, tone) {
  const el = $(id);
  if (!el) return;
  el.textContent = text;
  if (tone) el.dataset.tone = tone;
  else delete el.dataset.tone;
}

/* 平台状态取值来自 bilibili.py / douyin.py：
   disabled | connecting | connected | reconnecting | offline。
   注意不是 'ok'——写成 ok 会让连着的时候显示成「断开」。 */
const PLATFORM_STATE = {
  connected: ['已连', 'ok'],
  connecting: ['连接中', 'warn'],
  reconnecting: ['重连中', 'warn'],
  offline: ['未开播', 'idle'],
  disabled: ['未接入', 'idle'],
};

function renderPlatform(d) {
  const state = d.bilibili || 'disabled';
  const name = PLATFORM_NAME[d.platform] || d.platform || '—';
  const [text, tone] = PLATFORM_STATE[state] || ['断开', 'bad'];
  setMetric('platform', state === 'disabled' ? text : `${name} ${text}`, tone);
}

function renderConn(online) {
  const box = $('conn');
  box.dataset.state = online ? 'ok' : 'bad';
  $('connText').textContent = online ? '已连接' : '没连上';
}

function render(stream, online, d) {
  const live = Boolean(online && stream && stream.live);
  const platformState = (d && d.bilibili) || 'disabled';

  $('hero').dataset.live = live ? 'true' : 'false';
  // 在播却平台没连：会话是恢复来的，实际没人看得到，主卡转警示色
  $('hero').dataset.alert = live && platformState !== 'connected' ? 'true' : 'false';
  renderConn(online);

  $('start').disabled = !online || live;
  $('end').disabled = !online || !live;

  if (!online) {
    $('state').textContent = '主播程序没连上';
    setMetric('platform', '—', 'idle');
    setMetric('viewers', '—', 'idle');
    setMetric('game', '—', 'idle');
    setMetric('avatar', '—', 'idle');
  } else if (live) {
    $('state').textContent = '直播中';
  } else {
    $('state').textContent = '未开播';
  }

  if (online && d) {
    renderPlatform(d);

    const viewers = Number(d.viewers);
    if (d.bilibili === 'connected' && Number.isFinite(viewers) && viewers > 0) {
      setMetric('viewers', String(viewers), null);
    } else {
      setMetric('viewers', '—', 'idle');
    }

    // game_online 是数据通不通，game_stream 是 SSE 长连接在不在。
    // 前者断了会直接影响她能不能解说，所以用 warn 而不是 idle。
    if (d.game_stream && d.game_online) setMetric('game', '游戏中', 'ok');
    else if (d.game_online) setMetric('game', '已连接', 'warn');
    else setMetric('game', '未连接', 'idle');

    if (d.avatar_ready) setMetric('avatar', d.speaking ? '说话中' : '就位', 'ok');
    else setMetric('avatar', '等待', 'idle');
  }

  since = live ? new Date(stream.since) : null;
  if (stream) {
    $('diary').textContent = stream.diary ? `memory\\${stream.diary.replace('/', '\\')}` : '—';
    $('dynamic').textContent = stream.dynamic || '—';
  }
  tick();
}

function tick() {
  const el = $('since');
  if (!since || Number.isNaN(since.getTime())) { el.textContent = ''; return; }
  const minutes = Math.max(0, Math.floor((Date.now() - since.getTime()) / 60000));
  if (minutes < 1) { el.textContent = '刚刚开播'; return; }
  el.textContent = `已经播了 ${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}
setInterval(tick, 30000);

async function send(action) {
  if (action === 'end' && !window.confirm('确定下播？她会先道别，然后整理记忆、写日记、发动态。')) return;
  $('start').disabled = $('end').disabled = true;
  try {
    await fetch('/api/stream', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action }) });
  } catch { /* 状态以服务器推送为准 */ }
}
$('start').addEventListener('click', () => send('start'));
$('end').addEventListener('click', () => send('end'));

async function fake(kind) {
  const name = $('name').value.trim() || '测试观众';
  const text = $('text').value.trim();
  if (kind === 'danmaku' && !text) return;
  const r = await fetch('/api/test-chat', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind, name, text: kind === 'gift' ? '' : text }) }).catch(() => null);
  const li = document.createElement('li');
  li.textContent = r && r.ok ? `${name}：${kind === 'enter' ? '（进场）' : kind === 'gift' ? '（送礼）' : text}` : '发送失败，主播程序要用 --manual-chat 启动';
  $('log').prepend(li);
  if (kind === 'danmaku') $('text').value = '';
}
$('say').addEventListener('click', () => fake('danmaku'));
$('enter').addEventListener('click', () => fake('enter'));
$('gift').addEventListener('click', () => fake('gift'));
$('text').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) fake('danmaku'); });

/* status 包把整份 hub.status 平铺在顶层，stream 是其中一个字段。
   原来是 render(d.stream, online)，平台/在线/游戏/形象都拿不到，这里一并传下去。 */
let lastStream = null;
let online = false;
let lastPayload = null;

connect((d) => {
  if (d.type !== 'status') return;
  $('test').hidden = !d.manual_chat;
  if (d.stream) lastStream = d.stream;
  lastPayload = d;
  render(lastStream, online, d);
}, {
  onConnection: (ok) => {
    online = ok;
    if (!ok) lastPayload = null;
    render(lastStream, ok, lastPayload);
  },
});

/* ---------- 环境自检 ---------- */

const GROUP_NAME = { runtime: '运行环境', stream: '直播链路', mod: '游戏 Mod', config: '配置项' };
// 分组按固定顺序排，不跟着 items 的返回顺序走：.NET SDK 属于 mod 组却夹在 runtime 前面，
// 靠 Map 插入顺序会得到「运行环境 / 游戏 Mod / 直播链路」这种跳来跳去的排列。
const GROUP_ORDER = ['runtime', 'stream', 'mod', 'config'];
const STATUS_ORDER = { bad: 0, warn: 1, ok: 2 };

async function loadPreflight() {
  const badge = $('envBadge');
  const body = $('envBody');

  let data = null;
  try {
    const r = await fetch('/api/preflight');
    if (r.ok) data = await r.json();
  } catch { /* 下面统一兜底 */ }

  if (!data) {
    badge.textContent = '读取失败';
    badge.dataset.tone = 'warn';
    const p = document.createElement('p');
    p.className = 'note';
    p.textContent = '自检接口没响应，主播程序可能没起来。';
    body.replaceChildren(p);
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
  if (bad) $('env').open = true;   // 有硬伤就主动摊开，别让人去点

  const groups = new Map();
  for (const it of items) {
    const key = it.group || 'other';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(it);
  }

  const frag = document.createDocumentFragment();
  const ordered = [...GROUP_ORDER.filter((g) => groups.has(g)), ...[...groups.keys()].filter((g) => !GROUP_ORDER.includes(g))];
  for (const key of ordered) {
    const list = groups.get(key);
    const head = document.createElement('p');
    head.className = 'env-group';
    head.textContent = GROUP_NAME[key] || key;
    frag.appendChild(head);

    list.sort((a, b) => (STATUS_ORDER[a.status] ?? 9) - (STATUS_ORDER[b.status] ?? 9));
    for (const it of list) {
      const row = document.createElement('div');
      row.className = 'env-item';
      row.dataset.status = it.status;

      const dot = document.createElement('span');
      dot.className = 'env-dot';
      const label = document.createElement('span');
      label.className = 'env-label';
      label.textContent = it.label;
      const value = document.createElement('span');
      value.className = 'env-value';
      value.textContent = it.detail || '';

      row.append(dot, label, value);
      if (it.fix) {
        const fix = document.createElement('span');
        fix.className = 'env-fix';
        fix.textContent = it.fix;
        row.appendChild(fix);
      }
      frag.appendChild(row);
    }
  }
  body.replaceChildren(frag);
}

loadPreflight();
// 每次展开都重新查一次：环境是外面变的（装没装软件、游戏开没开），旧结果会误导人
$('env').addEventListener('toggle', () => { if ($('env').open) loadPreflight(); });

/* ---------- 游戏 Mod ---------- */

function modMessage(text, tone) {
  const el = $('modMsg');
  if (!text) { el.hidden = true; return; }
  el.hidden = false;
  el.textContent = text;
  el.dataset.tone = tone || '';
  if (!tone) delete el.dataset.tone;
}

function setModLocked(locked) {
  for (const id of ['modBase', 'modKey', 'modModel', 'modSave', 'modInstall']) {
    const el = $(id);
    if (el) el.disabled = locked;
  }
  $('modHint').textContent = locked
    ? '游戏正在运行，改动会被覆盖且 DLL 被占用。先完全退出游戏。'
    : '游戏运行中不能改，先完全退出游戏。';
}

async function loadMod() {
  const badge = $('modBadge');
  let st = null;
  let cfg = null;
  try {
    const [rs, rc] = await Promise.all([fetch('/api/mod-status'), fetch('/api/mod-config')]);
    if (rs.ok) st = await rs.json();
    if (rc.ok) cfg = await rc.json();
  } catch { /* 下面统一兜底 */ }

  if (!st || !cfg) {
    badge.textContent = '读取失败';
    badge.dataset.tone = 'warn';
    return;
  }

  const running = Boolean(st.running || cfg.gameRunning);
  setModLocked(running);

  if (!st.game_dir) {
    badge.textContent = '没找到游戏';
    badge.dataset.tone = 'bad';
    $('modDir').textContent = '游戏目录：没找到';
  } else {
    badge.textContent = !st.installed ? '未安装' : (st.up_to_date ? '已就绪' : '有更新');
    badge.dataset.tone = !st.installed ? 'bad' : (st.up_to_date ? 'ok' : 'warn');
    $('modDir').textContent = `游戏目录：${st.game_dir}`;
  }

  if (!st.installed) {
    $('modVer').textContent = st.build_ready ? 'Mod 状态：还没装进 mods/' : 'Mod 状态：没有编译产物，先构建';
  } else if (st.up_to_date) {
    $('modVer').textContent = 'Mod 状态：已是最新版本';
  } else {
    $('modVer').textContent = 'Mod 状态：mods 里的版本落后于编译产物';
  }
  if (st.missing_static && st.missing_static.length) {
    $('modVer').textContent += `（缺少 ${st.missing_static.join('、')}）`;
  }

  $('modBase').value = cfg.endpoint?.baseUrl || '';
  $('modModel').value = cfg.model?.model || '';
  $('modKey').value = '';
  $('modKey').placeholder = cfg.endpoint?.apiKeySet
    ? `已设置 ${cfg.endpoint.apiKeyTail || ''}，留空则不修改`
    : '还没设置，粘贴 API Key';
}

$('modInstall').addEventListener('click', async () => {
  const btn = $('modInstall');
  btn.disabled = true;
  modMessage('正在安装…');
  try {
    const r = await fetch('/api/install-mod', { method: 'POST' });
    const d = await r.json().catch(() => null);
    if (d) modMessage(d.message || '', d.ok ? 'ok' : 'bad');
    else modMessage('安装请求失败', 'bad');
  } catch {
    modMessage('安装请求失败，主播程序可能没响应', 'bad');
  } finally {
    btn.disabled = false;
    loadMod();
  }
});

$('modForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const payload = { baseUrl: $('modBase').value.trim(), model: $('modModel').value.trim() };
  const key = $('modKey').value.trim();
  if (key) payload.apiKey = key;   // 空表示不改，避免把已有密钥抹掉

  modMessage('正在保存…');
  try {
    const r = await fetch('/api/mod-config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const d = await r.json().catch(() => null);
    if (d && d.ok) {
      modMessage(d.message || '已保存', 'ok');
      $('modKey').value = '';
    } else {
      modMessage(d?.message || '保存失败', 'bad');
    }
  } catch {
    modMessage('保存请求失败', 'bad');
  } finally {
    loadMod();
  }
});

loadMod();
$('mod').addEventListener('toggle', () => { if ($('mod').open) loadMod(); });
