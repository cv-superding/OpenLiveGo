'use strict';

const $ = id => document.getElementById(id);
const library = $('library');
const preview = $('preview');
const feed = $('events');
const text = $('text');
const volume = $('volume');
let statusData = null;
let music = null;
let changingStream = false;
let sending = false;
let changingMusic = false;
let adjustingVolume = false;

function label(element, value) {
  if (element.textContent !== value) element.textContent = value;
}

function element(tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  return node;
}

let noticeTimer;
function notify(message, error = false) {
  const target = library.open ? $('library-notice') : $('notice');
  target.textContent = message;
  target.classList.toggle('error', error);
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { target.textContent = ''; }, error ? 5500 : 2600);
}

async function api(path, body, signal = AbortSignal.timeout(8000)) {
  const options = {
    mode: 'same-origin', credentials: 'omit', cache: 'no-store',
    // The host checks Origin on JSON posts, even under its no-referrer policy.
    referrerPolicy: 'same-origin', signal,
  };
  if (body) {
    options.method = 'POST';
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('已取消等待，上游任务可能仍会计费');
    throw new Error(error.name === 'TimeoutError' ? '本地服务响应超时' : '无法连接到本地服务');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || data?.ok !== true) {
    throw new Error(data?.error || data?.message || `服务返回异常（${response.status}）`);
  }
  return data;
}

// A refresh after a command supersedes any snapshot already in flight.
function poll(path, delay, render) {
  let version = 0;
  let timer;
  async function refresh() {
    clearTimeout(timer);
    const request = ++version;
    let data = null;
    let error;
    try { data = await api(path); } catch (e) { error = e.message; }
    if (request !== version) return;
    timer = setTimeout(refresh, document.hidden ? 10000 : delay);
    render(data, error);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  return refresh;
}

// The existing preview stacks a transparent, full-canvas music frame above the
// avatar. Only let it intercept a real user gesture when its player needs one.
function syncAudio() {
  const doc = preview.contentDocument;
  const avatar = doc?.querySelector('iframe[src^="/overlay/avatar/"]');
  const player = doc?.querySelector('iframe[src^="/overlay/music/"]');
  const voiceButton = avatar?.contentDocument?.getElementById('unlock');
  const musicButton = player?.contentDocument?.getElementById('unlock');
  const needVoice = voiceButton?.hidden === false && statusData?.avatar_ready === false;
  const needMusic = musicButton?.hidden === false && !needVoice;
  if (player) player.style.pointerEvents = needMusic ? 'auto' : 'none';
  // The original music overlay interprets a numeric zero as its default 70%.
  const audio = player?.contentDocument?.getElementById('player');
  if (audio && music?.enabled) audio.muted = music.volume === 0;
  const hint = $('unlock-hint');
  hint.hidden = !statusData || !(needVoice || needMusic);
  if (!hint.hidden) {
    label(hint, needVoice ? `请在画面右下角点「${voiceButton.textContent}」，启用主播语音。`
      : '请在画面底部点「点击播放」，启用音乐。');
  }
}
preview.addEventListener('load', syncAudio);

function setCanvas(canvas) {
  const w = Number(canvas?.width);
  const h = Number(canvas?.height);
  const portrait = h > w && w > 0;
  document.body.classList.toggle('portrait', portrait);
  preview.style.setProperty('--canvas', portrait ? '9 / 16' : '16 / 9');
  label($('canvas'), w > 0 && h > 0 ? `${w} × ${h}` : '16:9');
}

const eventNames = new Map(Object.entries({
  stream: '彩排', speech: '语音', danmaku: '弹幕', avatar: '形象', music: '点歌', error: '错误',
  enter: '进场', gift: '礼物', follow: '关注', sc: '留言', like: '点赞', game: '游戏', media: '素材',
}));
const clock = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
const atBottom = () => feed.scrollHeight - feed.scrollTop - feed.clientHeight < 12;
let lastFeed;
function renderActivity(items) {
  const signature = JSON.stringify(items);
  if (lastFeed === signature) return;
  lastFeed = signature;
  const follow = atBottom();
  const top = feed.scrollTop;
  $('empty').hidden = items.length !== 0;
  feed.hidden = !items.length;
  label($('activity-count'), items.length ? `最近 ${items.length} 条` : '');
  feed.replaceChildren(...items.map(({ kind, text, ts }) => {
    const row = document.createElement('li');
    const badge = element('span', eventNames.get(kind) || '动态');
    badge.className = 'kind';
    badge.dataset.kind = kind;
    const time = new Date(Number(ts) * 1000);
    row.append(badge, element('span', text), element('time', isNaN(time) ? '' : clock.format(time)));
    return row;
  }));
  feed.scrollTop = follow ? feed.scrollHeight : top;
  $('latest').hidden = atBottom();
}
feed.addEventListener('scroll', () => { $('latest').hidden = atBottom(); });
$('latest').addEventListener('click', () => { feed.scrollTop = feed.scrollHeight; });

function signal(id, message, tone = '') {
  const node = $(id);
  node.className = `signal ${tone}`;
  label(node, message);
}

function updateControls() {
  const local = ['offline', 'rehearsal', 'dry-run'].includes(statusData?.mode);
  const live = statusData?.stream?.live;
  const button = $('rehearse');
  button.disabled = changingStream || !local || typeof live !== 'boolean';
  button.classList.toggle('ending', !!live);
  button.querySelector('use').setAttribute('href', live ? '#stop' : '#play');
  label(button.querySelector('span'), changingStream ? '处理中…' : live ? '结束彩排' : '开始彩排');
  $('send').disabled = sending || !statusData;
}

function renderStatus(data, error) {
  statusData = data;
  window.dispatchEvent(new Event('openlive-status'));
  updateControls();
  syncAudio();
  $('connection').title = error || '已连接本地服务';
  if (data) {
    const mode = data.mode === 'offline' ? '离线模式' : '彩排模式';
    const bridge = {connecting:'连接中',connected:'已连接',reconnecting:'重连中'}[data.bridge];
    const source = data.platform === 'bilibili' ? 'B站' : '抖音';
    signal('connection', bridge ? `${mode} · ${source}本地桥接${bridge}` : mode, bridge && data.bridge !== 'connected' ? '' : 'good');
    signal('live', data.stream?.live ? '彩排中' : '未彩排', data.stream?.live ? 'good' : '');
    signal('avatar', data.avatar_ready ? '形象就绪' : '等待形象', data.avatar_ready ? 'good' : '');
    setCanvas(data.layout?.canvas);
    renderActivity(data.activity || []);
  } else {
    signal('connection', '正在重连', 'bad');
    signal('live', '连接中断', 'bad');
    signal('avatar', '形象未知');
  }
  $('voice').classList.toggle('speaking', !!data?.speaking);
  label($('voice').querySelector('span'), !data ? '语音 —' : data.speaking ? '说话中' : '语音空闲');
  label($('tts'), `TTS ${data?.tts === 'tone' ? '测试音' : data?.tts || '—'}`);
  label($('queue'), `待处理 ${data?.queue_size ?? '—'}`);
}

const refreshStatus = poll('/api/status', 1200, renderStatus);
$('rehearse').addEventListener('click', async () => {
  if ($('rehearse').disabled) return;
  const action = statusData.stream.live ? 'end' : 'start';
  changingStream = true;
  updateControls();
  try {
    await api('/api/stream', { action });
    await refreshStatus();
  } catch (error) {
    notify(error.message, true);
  } finally {
    changingStream = false;
    updateControls();
  }
});

// Events without free text should neither submit nor erase a draft message.
const drafts = new Map();
let kind = $('kind').value;
$('kind').addEventListener('change', () => {
  drafts.set(kind, text.value);
  kind = $('kind').value;
  const hints = { danmaku: '输入测试弹幕', sc: '输入醒目留言', gift: '礼物名，默认小花花',
    enter: '来到直播间', follow: '关注了主播', like: '点赞了直播间' };
  text.required = kind === 'danmaku' || kind === 'sc';
  text.readOnly = !text.required && kind !== 'gift';
  text.value = drafts.get(kind) || '';
  text.placeholder = hints[kind];
});
$('chat').addEventListener('submit', async event => {
  event.preventDefault();
  if ($('send').disabled) return;
  const payload = { name: $('name').value.trim() || '测试观众', text: text.value.trim(), kind };
  if (text.required && !payload.text) {
    text.focus();
    notify(text.placeholder, true);
    return;
  }
  sending = true;
  updateControls();
  try {
    await api('/api/test-chat', payload);
    if (payload.kind === kind && text.value.trim() === payload.text) text.value = '';
    notify(`${eventNames.get(payload.kind)}已发送`);
    refreshStatus();
  } catch (error) {
    notify(error.message, true);
  } finally {
    sending = false;
    updateControls();
  }
});

// Music state is authoritative: the Go action response only acknowledges the command.
function songTitle(song) {
  return [song.title || song.name || '未知曲目', song.artist].filter(Boolean).join(' · ');
}

function songRow(song, queued) {
  const row = document.createElement('li');
  const name = element('span', songTitle(song));
  name.title = name.textContent;
  const button = element('button', queued ? '移除' : '立即播放');
  button.className = 'link';
  button.setAttribute('aria-label', `${button.textContent} ${name.textContent}`);
  button.addEventListener('click', () => musicAction({ action: queued ? 'remove' : 'play', id: song.id }));
  row.append(name, button);
  return row;
}

let lastList;
function renderLibrary() {
  if (!library.open || !music) return;
  const { queue = [], tracks = [] } = music;
  const query = $('query').value.trim().toLowerCase();
  const signature = JSON.stringify([query, queue, tracks]);
  if (lastList === signature) return;
  lastList = signature;
  $('pending').hidden = !queue.length;
  label($('pending-title'), `待播队列 · ${queue.length}`);
  $('songs').replaceChildren(...queue.map(song => songRow(song, true)));
  const matches = tracks.filter(song => songTitle(song).toLowerCase().includes(query));
  label($('tracks-title'), `本地曲库 · ${matches.length} 首`);
  const list = matches.map(song => songRow(song, false));
  if (!list.length) list.push(element('li', tracks.length ? '未找到匹配曲目' : `请将音乐放入 ${music.folder || '本地曲库'} 后重新扫描。`));
  $('tracks').replaceChildren(...list);
}

function musicControls() {
  const off = changingMusic || !music?.enabled;
  $('toggle').disabled = $('next').disabled = off || !music.current;
  $('catalog').disabled = off;
  volume.disabled = off;
  for (const button of library.querySelectorAll('button:not(#dismiss)')) button.disabled = off;
}

function renderMusic(data, error) {
  music = data;
  syncAudio();
  if (library.open && error) notify(error, true);
  const current = data?.current;
  const title = current ? songTitle(current) : '点歌台';
  const state = !data ? '曲库连接中断，正在重试' : !data.enabled ? '点歌台未启用'
    : current ? `${data.paused ? '已暂停' : '播放中'} · 待播 ${data.queue.length} 首`
    : `暂无播放 · 曲库 ${data.library} 首`;
  label($('track'), title);
  $('track').title = title;
  label($('music-status'), state);
  $('music-status').title = error || state;
  const pause = current && !data.paused;
  $('toggle').title = pause ? '暂停' : '继续播放';
  $('toggle').setAttribute('aria-label', $('toggle').title);
  $('toggle').querySelector('use').setAttribute('href', pause ? '#pause' : '#play');
  if (!adjustingVolume) {
    volume.value = Math.round((data?.volume ?? 0) * 100);
    label($('percent'), data?.enabled ? `${volume.value}%` : '—');
  }
  renderLibrary();
  musicControls();
}

const refreshMusic = poll('/api/music/state', 4000, renderMusic);
async function musicAction(body) {
  if (changingMusic || !music?.enabled) return;
  changingMusic = true;
  musicControls();
  try {
    const result = await api('/api/music/action', body);
    if (body.action === 'add' && $('query').value.trim() === body.query) $('query').value = '';
    const messages = { rescan: '曲库已刷新', add: '点歌已提交', play: '已切换曲目', clear: '队列已清空', remove: '已移除' };
    if (messages[body.action]) notify(result.message || messages[body.action]);
  } catch (error) {
    notify(error.message, true);
  } finally {
    await refreshMusic();
    changingMusic = false;
    musicControls();
  }
}

$('toggle').addEventListener('click', () => musicAction({ action: music.paused ? 'resume' : 'pause' }));
$('next').addEventListener('click', () => musicAction({ action: 'next' }));
volume.addEventListener('input', () => {
  adjustingVolume = true;
  label($('percent'), `${volume.value}%`);
});
volume.addEventListener('change', () => {
  adjustingVolume = false;
  musicAction({ action: 'volume', volume: Number(volume.value) / 100 });
});
$('catalog').addEventListener('click', () => {
  $('notice').textContent = '';
  $('library-notice').textContent = '';
  library.showModal();
  renderLibrary();
});
$('dismiss').addEventListener('click', () => library.close());
$('query').addEventListener('input', renderLibrary);
$('request').addEventListener('submit', event => {
  event.preventDefault();
  const query = $('query').value.trim();
  if (query) musicAction({ action: 'add', query });
  else $('query').focus();
});
$('rescan').addEventListener('click', () => musicAction({ action: 'rescan' }));
$('clear').addEventListener('click', () => {
  if (confirm('清空待播队列？当前歌曲会继续播放。')) musicAction({ action: 'clear' });
});

refreshStatus();
refreshMusic();
syncAudio();
