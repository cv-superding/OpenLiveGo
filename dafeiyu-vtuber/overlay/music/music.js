import { connect } from '/shared/socket.js';
import { resolveLayout, place, applyCanvas } from '/shared/layout.js';

const player = document.getElementById('player');
const card = document.getElementById('card');
const title = document.getElementById('title');
const artist = document.getElementById('artist');
const requester = document.getElementById('requester');
const queue = document.getElementById('queue');
const count = document.getElementById('count');
const hint = document.getElementById('hint');
const unlock = document.getElementById('unlock');

let layout = resolveLayout(null);
let currentId = '';
let currentUrl = '';
let state = null;
let pendingPlay = false;

applyCanvas(layout.canvas);
place(card, layout.music);

function renderQueue(items) {
  queue.replaceChildren();
  (items || []).slice(0, 2).forEach((item, index) => {
    const li = document.createElement('li');
    const order = document.createElement('i');
    order.textContent = String(index + 1);
    const name = document.createElement('span');
    name.textContent = item.title || item.name || '未知曲目';
    const user = document.createElement('em');
    user.textContent = item.user || '';
    li.append(order, name, user);
    queue.appendChild(li);
  });
  count.textContent = items && items.length ? `排队 ${items.length} 首` : '';
}

function playCurrent(data) {
  if (!data || !data.current) {
    player.pause();
    player.removeAttribute('src');
    player.load();
    currentId = '';
    currentUrl = '';
    pendingPlay = false;
    unlock.hidden = true;
    card.hidden = true;
    return;
  }
  const current = data.current;
  card.hidden = false;
  title.textContent = current.title || current.name || '未知曲目';
  artist.textContent = current.artist || '';
  requester.textContent = current.user ? `${current.user} 点的` : '';
  hint.textContent = data.queue && data.queue.length
    ? `排队 ${data.queue.length} 首 · 弹幕「点歌 歌名」`
    : '弹幕发送「点歌 歌名」';
  player.volume = Math.max(0, Math.min(1, Number(data.volume) || 0.7));
  if (current.id !== currentId || current.url !== currentUrl) {
    currentId = current.id;
    currentUrl = current.url;
    player.src = current.url;
    pendingPlay = false;
    if (data.paused) {
      unlock.hidden = true;
    } else {
      pendingPlay = true;
      player.play().then(() => {
        pendingPlay = false;
        unlock.hidden = true;
      }).catch(() => {
        // OBS 浏览器源通常允许自动播放；普通浏览器需要用户点一下。
        pendingPlay = false;
        unlock.hidden = false;
      });
    }
  }
  if (data.paused) {
    player.pause();
    unlock.hidden = true;
  } else if (player.paused && !pendingPlay) {
    player.play().then(() => { unlock.hidden = true; }).catch(() => { unlock.hidden = false; });
  }
}

function applyState(data) {
  state = data;
  if (!data) return;
  renderQueue(data.queue);
  playCurrent(data);
}

unlock.addEventListener('click', () => {
  unlock.hidden = true;
  pendingPlay = false;
  if (state) playCurrent(state);
});

player.addEventListener('loadedmetadata', () => {
  if (currentId && Number.isFinite(player.duration)) {
    send({ type: 'music_loaded', id: currentId, duration: player.duration });
  }
});
player.addEventListener('ended', () => {
  if (!currentId) return;
  send({ type: 'music_ended', id: currentId });
  currentId = '';
  currentUrl = '';
});
player.addEventListener('error', () => {
  // 解码失败/文件被移走：让主播程序切下一首，别把队列卡死。
  if (!currentId) return;
  hint.textContent = '这首歌播不了，自动切下一首…';
  send({ type: 'music_ended', id: currentId });
  currentId = '';
  currentUrl = '';
});

let socket = null;
function send(message) {
  if (socket) socket.send(message);
}

socket = connect((packet) => {
  if (packet.type === 'status') {
    layout = resolveLayout(packet.layout);
    applyCanvas(layout.canvas);
    place(card, layout.music);
  }
  if (packet.type === 'music_state') applyState(packet);
}, {
  role: 'music',
});
