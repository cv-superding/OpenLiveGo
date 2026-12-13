// Run the real overlay and its socket client against a deterministic playback clock.
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import test from 'node:test';

const overlay = new URL('../../../dafeiyu-vtuber/overlay/', import.meta.url);
registerHooks({
  resolve(name, context, next) {
    if (name.startsWith('/shared/')) return { url: new URL(name.slice(1), overlay).href, shortCircuit: true };
    return next(name, context);
  },
});
const node = () => ({
  classList: { add() {}, remove() {}, toggle() {} }, style: {}, children: [],
  replaceChildren(...children) { this.children = children; },
});
const text = node();
let socket;
globalThis.document = { getElementById: id => id === 'text' ? text : node(), createElement: node };
globalThis.window = { addEventListener() {} };
globalThis.location = new URL('http://127.0.0.1/');
globalThis.WebSocket = class { constructor() { socket = this; } };
const send = data => socket.onmessage({ data: JSON.stringify(data) });

test.beforeEach(async t => {
  text.replaceChildren();
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  // Fresh module state prevents timer IDs from one fake clock affecting another.
  const url = new URL('subtitle/subtitle.js', overlay);
  url.searchParams.set('test', t.name);
  await import(url);
});

for (const reason of ['idle', 'disconnect']) {
  test(`pending subtitles do not reappear after ${reason}`, t => {
    send({ type: 'speech', id: 'first', text: '失效台词' });
    if (reason === 'idle') send({ type: 'idle', last_speech_id: 'first' });
    else socket.onclose();
    t.mock.timers.tick(9000);
    assert.equal(text.children.length, 0);
  });
}

test('late idle for the previous line cannot cancel a new subtitle', () => {
  send({ type: 'speech', id: 'old', text: '旧' });
  send({ type: 'subtitle_go', id: 'old' });
  send({ type: 'speech', id: 'current', text: '新' });
  send({ type: 'idle', last_speech_id: 'old' });
  send({ type: 'subtitle_go', id: 'current' });
  assert.equal(text.children[0].textContent, '新');
  send({ type: 'idle', last_speech_id: 'current' });
  assert.equal(text.children.length, 0);
});
