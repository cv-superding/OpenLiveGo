import { connect } from '/shared/socket.js';
import { resolveLayout, place, applyCanvas } from '/shared/layout.js';

const box = document.getElementById('box');
const text = document.getElementById('text');
const mood = document.getElementById('mood');
const ticker = document.getElementById('ticker');
const tickerText = document.getElementById('tickerText');

const MOODS = {
  happy: '开心 ♪', excited: '兴奋！', surprised: '诶？！', sad: '呜…', angry: '哼！',
  shy: '害羞 ///', smug: '得意 ω', confused: '疑惑 ？', cry: '哭哭 QAQ', pout: '鼓脸 ε',
  starry: '星星眼 ✧', dizzy: '晕乎乎 @@', playful: '略略略 ☆',
};

let active = null;
let timer = null;
let revealTimer = null;

function showIdle() {
  clearTimeout(timer);
  clearInterval(revealTimer);
  active = null;
  text.replaceChildren();
  mood.hidden = true;
  box.classList.remove('speaking');
  box.classList.add('idle');
}

function speak(d) {
  clearTimeout(timer);
  clearInterval(revealTimer);
  active = d.id;
  const chars = [...String(d.text || '')];
  text.classList.toggle('long', chars.length > 66);
  text.replaceChildren(...chars.map((c) => {
    const s = document.createElement('span');
    s.textContent = c;
    return s;
  }));
  const label = MOODS[d.emotion];
  mood.hidden = !label;
  if (label) mood.textContent = label;
  box.classList.remove('idle');
  box.classList.add('speaking');

  // 按语音时长逐字点亮，读到 85% 左右时全部显示
  const spans = text.children;
  const total = Number.isFinite(d.duration_s) && d.duration_s > 0 ? d.duration_s * 0.85 : chars.length * 0.12;
  const step = Math.max(20, (total * 1000) / Math.max(1, spans.length));
  let i = 0;
  revealTimer = setInterval(() => {
    if (i >= spans.length) { clearInterval(revealTimer); return; }
    spans[i].classList.add('on');
    i += 1;
  }, step);
  const timeout = Number.isFinite(d.timeout_s) ? d.timeout_s : 30;
  timer = setTimeout(showIdle, (timeout + 2) * 1000);
}

{
  const initial = resolveLayout(null);
  applyCanvas(initial.canvas);
  place(box, initial.subtitle);
}

// 字幕等形象那边音频真的出声（host 收到 audio_started 后广播 subtitle_go）再显示。
// 字幕是纯文本、瞬时渲染；音频要先 fetch 再解码，靠固定延迟猜不准，只能等信号。
// 兜底：万一音频加载失败、等不到 subtitle_go，超时后照样显示，别让观众连字都看不到。
const SUBTITLE_FALLBACK_MS = 8000;
let pendingSpeech = null;
let speakTimer = 0;

function releaseSpeech(d) {
  clearTimeout(speakTimer);
  pendingSpeech = null;
  speak(d);
}

connect((d) => {
  if (d.type === 'status') {
    const layout = resolveLayout(d.layout);
    applyCanvas(layout.canvas);
    place(box, layout.subtitle);
  }
  if (d.type === 'speech') {
    clearTimeout(speakTimer);
    pendingSpeech = d;
    speakTimer = setTimeout(() => {
      if (pendingSpeech && pendingSpeech.id === d.id) releaseSpeech(pendingSpeech);
    }, SUBTITLE_FALLBACK_MS);
  }
  if (d.type === 'subtitle_go' && pendingSpeech && pendingSpeech.id === d.id) {
    releaseSpeech(pendingSpeech);
  }
  if (d.type === 'speech_cancel' || d.type === 'idle') {
    const id = d.type === 'idle' ? d.last_speech_id : d.id;
    // An older player may finish before sending audio_started. Cancel only
    // the matching fallback so a late idle cannot erase the next line.
    if (pendingSpeech && pendingSpeech.id === id) {
      clearTimeout(speakTimer);
      pendingSpeech = null;
    }
    if (active === id) showIdle();
  }
}, {
  onConnection(online) {
    // 空闲时不放提示语：观众眼里只有大肥鱼本人，只在断线时说一声。
    ticker.hidden = online;
    if (online) return;
    clearTimeout(speakTimer);
    pendingSpeech = null;
    showIdle();
    tickerText.textContent = '主播程序重连中…';
  },
});
