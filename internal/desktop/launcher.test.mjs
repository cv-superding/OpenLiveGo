import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const script = name => readFileSync(new URL(name, import.meta.url), 'utf8');
const launcher = script('../../launcher_ui/app.js');
const bridge = script('bridge.js');

// Run the actual launcher scripts with a small WebView message channel. No
// browser, network requests, timers or user settings are needed for these tests.
function desktop() {
  const calls = [];
  const listeners = new Map();
  const controls = new Map();
  const window = {
    addEventListener(type, fn) { listeners.set(type, fn); },
    removeEventListener(type) { listeners.delete(type); },
    dispatchEvent(event) { listeners.get(event.type)?.(event); },
    chrome: { webview: {
      addEventListener(type, fn) { listeners.set(type, fn); },
      postMessage(data) { calls.push(JSON.parse(data)); },
    } },
  };
  const document = {
    addEventListener() {},
    querySelector: name => control(name),
    getElementById: name => control(name),
  };
  function control(name) {
    if (!controls.has(name)) controls.set(name, { dataset: {}, setAttribute() {}, closest() {} });
    return controls.get(name);
  }
  const context = vm.createContext({window, document, Event});
  const run = source => vm.runInContext(source, context);
  run(bridge);
  run(launcher);
  return {window, calls, control, run};
}

test('desktop readiness follows binding and WebView request echoes are not replies', async () => {
  const {window, calls, run} = desktop();
  run('appendLog = () => {}; bind = () => api.check()');
  window.dispatchEvent(new Event('DOMContentLoaded'));
  assert.deepEqual(calls.map(c => c.method), ['check', 'launcher_ready']);
  const reply = window.pywebview.api.get_status();
  const request = calls.at(-1);
  const send = data => window.dispatchEvent({type: 'message', data: JSON.stringify(data)});
  send(request);
  send({id: request.id, result: {ok: true, mode: 'offline'}});
  assert.equal((await reply).mode, 'offline');
});

test('a saved room without an API key starts a local host, not a browser or a broadcast', async () => {
  const {window, calls, run} = desktop();
  run(`api = window.pywebview.api; state.envReady = true; state.hasRoom = true;
    appendLog = setToolBusy = refresh = loadAvatarPacks = () => {};
    switchTab = name => { window.tab = name; };`);
  const started = run('startHostFromEnv()');
  assert.deepEqual(calls.map(c => [c.method, c.args]), [['start_host', ['preview']]]);
  window.dispatchEvent({type: 'message', data: JSON.stringify({id: calls[0].id, result: {ok: true, mode: 'preview'}})});
  await started;
  assert.equal(window.tab, 'console');
  assert.equal(calls.length, 1);
});

test('local rehearsal and game samples are not reported as a broadcast or a live game', async () => {
  const {run, control} = desktop();
  run(`api = { get_status: async () => ({ok: true, game_demo: true, game_online: false,
    stream: {live: true}, linkReady: false, blockers: ['obs', 'platform']}) };
    avatarLoaded = true; musicSyncAt = Date.now(); renderActivity = renderGuidance = () => {};`);
  await run('pollStatus()');
  assert.equal(control('liveState').textContent, '彩排中');
  assert.equal(control('btnLive').textContent, '结束彩排');
  assert.equal(control('mGame').textContent, '离线示例');
  assert.equal(control('mGame').dataset.tone, 'idle');
  assert.equal(control('mObs').textContent, '未检测');
  assert.equal(control('mAvatar').dataset.tone, 'idle');
});

test('offline readiness depends on the runtime, not the optional integrations', () => {
  const {run, control} = desktop();
  run(`renderGuide({items: {runtime: {ok: true}}})`);
  assert.equal(control('previewBanner').dataset.state, 'ready');
  assert.equal(control('modelSummary').textContent, '未配置');
  assert.equal(control('roomSummary').textContent, '未填写');
  assert.equal(control('sceneSummary').textContent, '未导出');
  assert.equal(control('btnPrimary').textContent, '本地预览');
  assert.equal(control('btnPrimary').disabled, false);
  run(`renderGuide({items: {runtime: {ok: true}, host: {ok: true},
    config: {hasDeepseek: true, hasRoom: true}, obsScene: {exported: true}}})`);
  assert.equal(control('previewBanner').dataset.state, 'running');
  assert.equal(control('btnPrimary').textContent, '打开控制台');
  assert.equal(control('roomSummary').textContent, '已填写');
  assert.equal(control('sceneSummary').textContent, '已导出');
});

test('a failed check never leaves a stale ready message or start button', () => {
  const {run, control} = desktop();
  run(`renderGuide({items: {runtime: {ok: true}, config: {hasRoom: true}}}); renderEnvChecking()`);
  assert.equal(control('previewBanner').dataset.state, 'checking');
  assert.equal(control('btnPrimary').disabled, true);
  run(`renderEnvCheckFailed('配置无法读取'); setBusy(false)`);
  assert.equal(control('previewBanner').dataset.state, 'blocked');
  assert.equal(control('previewNote').textContent, '配置无法读取');
  assert.equal(control('roomSummary').textContent, '未知');
  assert.equal(control('btnPrimary').disabled, true);
  run(`renderGuide({items: {runtime: {ok: false, message: '找不到形象叠层'}}}); setBusy(false)`);
  assert.equal(control('previewNote').textContent, '找不到形象叠层');
  assert.equal(control('btnPrimary').disabled, true);
  run('syncPluginControls = setObsReadBusy = () => {}; setToolBusy(true); setToolBusy(false)');
  assert.equal(control('btnPrimary').disabled, true);
});

test('an invalid room is reported at the field without saving or changing panels', async () => {
  const {run, control, calls} = desktop();
  const room = control('guideDouyinRoom');
  room.focus = () => { room.focused = true; };
  for (const value of ['abc', '1'.repeat(33)]) {
    room.value = value;
    await run(`api = window.pywebview.api; saveGuideValue('douyinRoom', 'guideDouyinRoom', 'btnGuideSaveRoom', 'obs')`);
    assert.equal(control('errDouyinRoom').hidden, false);
    assert.match(control('errDouyinRoom').textContent, /数字/);
    assert.equal(room.focused, true);
  }
  assert.deepEqual(calls, []);
});

test('voice check ignores a delayed response after leaving the page', async () => {
  const {window, run, control, calls} = desktop();
  const btn = control('btnVoiceCheck');
  const label = {textContent: '试听语音'};
  btn.querySelector = () => label;
  const play = run(`api = window.pywebview.api; previewVoice($('btnVoiceCheck'), $('previewFeedback'), '')`);
  assert.equal(btn.disabled, true);
  assert.deepEqual(calls.map(c => [c.method, c.args]), [['tts_preview', ['']]]);
  run('stopVoicePreview()');
  window.dispatchEvent({type: 'message', data: JSON.stringify({id: calls[0].id, result: {ok: true, audioUrl: 'data:audio/wav;base64,'}})});
  await play;
  assert.equal(label.textContent, '试听语音');
  assert.equal(btn.disabled, false);
  assert.equal(control('previewFeedback').hidden, true);
});

test('a failed host start stays visible on the desktop overview', async () => {
  const {run, control} = desktop();
  run(`api = {start_host: async () => ({ok: false, message: '端口已占用'})};
    state.envReady = true; appendLog = refresh = setToolBusy = () => {};`);
  await run('startHostFromEnv()');
  assert.equal(control('previewFeedback').hidden, false);
  assert.equal(control('previewFeedback').dataset.tone, 'bad');
  assert.equal(control('previewFeedback').textContent, '端口已占用');
});
