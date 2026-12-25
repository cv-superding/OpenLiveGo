import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const script = name => readFileSync(new URL(name, import.meta.url), 'utf8');
const launcher = script('../../launcher_ui/app.js');
const bridge = script('bridge.js');

// Run the actual launcher scripts with a small WebView message channel. No
// browser, network requests, timers or user settings are needed for these tests.
function desktop(go = true) {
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
  if (go) run(bridge);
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

test('desktop exposes local ZIP import and keeps advanced remote sources hidden', () => {
  const {run, control} = desktop();
  run('bindDesktopPluginSources()');
  assert.equal(control('.plugin-local-source').hidden, false);
  assert.equal(control('.plugin-advanced').hidden, true);
});

test('desktop ZIP import confirms the host-inspected package before one-shot install', async () => {
  const {window, run} = desktop();
  const calls = [];
  window.testCalls = calls;
  window.confirm = message => { calls.push(['confirm', message]); return true; };
  run(`api = {
    choose_plugin_package: async () => ({ok:true, uploadToken:'one-shot', ref:{id:'test-plugin',version:'1.0.0',sha256:'digest'}, manifest:{name:'Test plugin',goRuntime:{capabilities:['game']}}}),
    import_plugin_package: async (token, ref) => { window.testCalls.push(['import', token, ref]); return {ok:true}; },
    cancel_plugin_package: async token => { window.testCalls.push(['cancel', token]); return {ok:true}; },
  }`);
  const result = await run('importGoPluginPackage()');
  assert.equal(result.ok, true);
  assert.equal(calls[0][0], 'confirm');
  assert.match(calls[0][1], /SHA256：digest/);
  assert.equal(calls[1][0], 'import');
  assert.equal(calls[1][1], 'one-shot');
  assert.equal(calls[1][2].id, 'test-plugin');
});

test('canceling desktop ZIP confirmation clears the staged host package', async () => {
  const {window, run} = desktop();
  const calls = [];
  window.testCalls = calls;
  window.confirm = () => false;
  run(`api = {
    choose_plugin_package: async () => ({ok:true, uploadToken:'one-shot', ref:{id:'test-plugin',version:'1.0.0',sha256:'digest'}, manifest:{name:'Test plugin'}}),
    import_plugin_package: async () => { window.testCalls.push(['import']); return {ok:true}; },
    cancel_plugin_package: async token => { window.testCalls.push(['cancel', token]); return {ok:true}; },
  }`);
  const result = await run('importGoPluginPackage()');
  assert.equal(result.cancelled, true);
  assert.equal(JSON.stringify(calls), JSON.stringify([['cancel', 'one-shot']]));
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

function voiceSettings(provider, draft = provider, go = true) {
  const page = desktop(go);
  const {run, window, control} = page;
  const btn = control('btnTtsPreview');
  btn.querySelector = () => null;
  btn.addEventListener = (_, fn) => { btn.click = fn; };
  control('ttsText').value = ' 合成测试文本 ';
  control('set-env-TTS_PROVIDER').value = draft;
  window.saved = provider;
  window.sent = [];
  run(`envOriginal = {TTS_PROVIDER: window.saved};
    api = {tts_preview: async (...args) => { window.sent.push([...args]); return {ok:false}; }};
    bindTtsPreview()`);
  return {...page, btn};
}

test('settings asks before every Edge preview and sends nothing on cancellation', async () => {
  const {btn, window} = voiceSettings('edge');
  const prompts = [];
  window.confirm = message => { prompts.push(message); return prompts.length === 2; };
  await btn.click();
  assert.deepEqual(window.sent, []);
  assert.match(prompts[0], /微软/);
  assert.match(prompts[0], /发送.*文本|文本.*发送/);
  await btn.click();
  await btn.click();
  assert.equal(prompts.length, 3);
  assert.deepEqual(window.sent.map(args => Array.from(args)), [['合成测试文本', 'edge']]);
});

test('settings never sends a voice draft or paid preview', async () => {
  for (const [saved, draft] of [['edge', 'windows'], ['windows', 'edge'], ['elevenlabs', 'elevenlabs']]) {
    const {btn, window, control} = voiceSettings(saved, draft);
    await btn.click();
    assert.deepEqual(window.sent, []);
    assert.match(control('ttsResult').textContent, saved === draft ? /ElevenLabs/ : /保存/);
  }
});

test('a rejected desktop engine is not displayed as a valid online selection', () => {
  const field = `fieldHtml({key:'TTS_PROVIDER', kind:'select', value:'', set:true,
    choices:['edge', 'elevenlabs', 'windows', 'tone']}, 'env')`;
  assert.match(desktop().run(field), /<option value=""[^>]*selected/);
  assert.match(desktop(false).run(field), /<option value="elevenlabs" selected/);
});

test('Edge voice and rate drafts cannot trigger an online preview', async () => {
  for (const key of ['EDGE_TTS_VOICE', 'EDGE_TTS_RATE']) {
    const {btn, window, control} = voiceSettings('edge');
    window.confirm = () => true;
    control(`set-env-${key}`).value = key === 'EDGE_TTS_RATE' ? '+7%' : 'zh-CN-XiaoyiNeural';
    await btn.click();
    assert.deepEqual(window.sent, []);
    assert.match(control('ttsResult').textContent, /保存/);
  }
});

test('offline settings bind the saved engine; Python still receives only text', async () => {
  for (const engine of ['windows', 'tone']) {
    const {btn, window} = voiceSettings(engine);
    await btn.click();
    assert.deepEqual(window.sent.map(args => Array.from(args)), [['合成测试文本', engine]]);
  }
  const {btn, window, run} = voiceSettings('edge', 'windows', false);
  await btn.click();
  assert.deepEqual(window.sent.map(args => Array.from(args)), [['合成测试文本']]);
  assert.match(run('ttsPreviewHtml()'), /重启主播程序/);
});

test('home checks only the offline voice and ignores a delayed reply after leaving', async () => {
  const {window, run, control, calls} = desktop();
  const btn = control('btnVoiceCheck');
  const label = {textContent: '试听语音'};
  btn.querySelector = () => label;
  btn.addEventListener = (_, fn) => { btn.click = fn; };
  run(`api = window.pywebview.api; envOriginal = {TTS_PROVIDER: 'edge'};
    document.querySelectorAll = () => []; document.createElement = () => ({});
    $('previewActions').prepend = () => {};
    for (const id of ['guideLlmBaseUrl', 'guideDeepseekKey', 'guideLlmModel', 'guideDouyinRoom']) $(id).before = () => {};
    bindDesktopPrep()`);
  const play = btn.click();
  assert.equal(btn.disabled, true);
  assert.deepEqual(calls.map(c => [c.method, c.args]), [['tts_check', []]]);
  run('stopVoicePreview()');
  window.dispatchEvent({type: 'message', data: JSON.stringify({id: calls[0].id, result: {ok: true, audioUrl: 'data:audio/wav;base64,'}})});
  await play;
  assert.match(label.textContent, /离线|本机/);
  assert.equal(btn.disabled, false);
  assert.equal(control('previewFeedback').hidden, true);
});

test('relay actions distinguish registration, download, readiness and local input', async () => {
  const {run, control, calls, window} = desktop();
  const respond = async (promise, state) => {
    window.dispatchEvent({type: 'message', data: JSON.stringify({id: calls.at(-1).id, result: {ok: true, supported: true, ...state}})});
    await promise;
  };
  run('api = window.pywebview.api; window.setTimeout = () => 1; window.clearTimeout = () => {};');
  await respond(run('showRelay(true)'), {installed: false});
  assert.equal(control('btnRelayAction').textContent, '去插件市场');
  assert.deepEqual(calls.map(c => c.method), ['get_relay_status']);
  const enabled = {installed: true, enabled: true};
  await respond(run('updateRelay()'), enabled);
  assert.equal(control('btnRelayAction').textContent, '下载组件');
  await respond(run('relayAction()'), {...enabled, downloading: true});
  assert.equal(calls.at(-1).method, 'download_relay');
  assert.equal(control('btnRelayAction').textContent, '取消下载');
  await respond(run('updateRelay()'), {...enabled, prepared: true});
  assert.equal(control('btnRelayAction').textContent, '启动中转');
  const listening = {...enabled, prepared: true, running: true, server: 'rtmp://127.0.0.1:1935/live'};
  await respond(run('relayAction()'), listening);
  assert.equal(calls.at(-1).method, 'start_relay');
  assert.equal(control('relayStatus').textContent, '等待推流');
  assert.equal(control('relayServer').value, listening.server);
  assert.equal(control('relayKey').value, '');
  await respond(run('updateRelay()'), {...listening, receiving: true});
  assert.equal(control('relayStatus').textContent, '正在接收');
  assert.equal(calls.some(c => c.method === 'get_relay_key'), false);
  await respond(run('relayAction()'), {...enabled, prepared: true});
  assert.equal(calls.at(-1).method, 'stop_relay');
  assert.equal(control('relayDetails').hidden, true);
  assert.equal(control('relayServer').value, '');
});

test('relay hides codes on navigation and drops late replies', async () => {
  const {run, control, window, calls} = desktop();
  run(`api = window.pywebview.api; window.setTimeout = () => 1; window.clearTimeout = () => {};
    relayVisible = true; renderRelay({ok:true, enabled:true, prepared:true, running:true})`);
  const reply = () => window.dispatchEvent({type:'message', data:JSON.stringify({id:calls.at(-1).id, result:{ok:true, key:'test-only'}})});
  const first = run('toggleRelayKey()');
  assert.equal(calls.at(-1).method, 'get_relay_key');
  reply(); await first;
  assert.equal(control('relayKey').value, 'test-only');
  run('showRelay(false)');
  assert.equal(control('relayKey').value, '');
  run('relayVisible = true; renderRelay({ok:true, enabled:true, prepared:true, running:true})');
  const pending = run('toggleRelayKey()');
  run('showRelay(false)');
  reply(); await pending;
  assert.equal(control('relayKey').value, '');
});

test('relay failures stay actionable and never imply a broadcast', () => {
  const {run, control} = desktop();
  run(`renderRelay({ok:true, installed:true, enabled:true, prepared:true, running:true, message:'无法读取收流状态'})`);
  assert.equal(control('relayStatus').textContent, '状态未知');
  assert.equal(control('btnRelayAction').textContent, '停止中转');
  run(`renderRelay({ok:true, installed:true, enabled:true, prepared:true, message:'LiveGo 意外退出'})`);
  assert.match(control('relayHint').textContent, /意外退出/);
  assert.equal(control('btnRelayAction').textContent, '启动中转');
  assert.equal(control('relayDetails').hidden, true);
  assert.equal(run(`pluginTypeName('relay')`), '本机中转');
});

function obsPreview(width) {
  const app = desktop();
  const stage = app.control('obsPreview');
  const canvas = app.control('obsPreviewCanvas');
  Object.assign(stage, {clientWidth: width, offsetParent: {}, style: {}, closest() { return null; }});
  canvas.style = {};
  app.window.innerHeight = 1000;
  app.window.getComputedStyle = () => ({paddingLeft: '12px', paddingRight: '12px',
    paddingTop: '12px', paddingBottom: '12px', borderTopWidth: '1px', borderBottomWidth: '1px'});
  app.run('document.querySelectorAll = () => []; obsPreviewReady = true;');
  app.run('readObsForm = () => ({canvas: {width: 1920, height: 1080}}); renderObsPreview();');
  return {...app, stage, canvas};
}

test('OBS preview reserves its real padding, including on narrow windows', () => {
  for (const width of [200, 300, 900]) {
    const {stage, canvas} = obsPreview(width);
    assert.ok(parseFloat(canvas.style.width) + 24 <= width, 'canvas must fit inside preview padding');
    assert.ok(parseFloat(stage.style.height) >= parseFloat(canvas.style.height) + 26,
      'preview height must include both padding and borders');
  }
});

test('a resize while the OBS panel is hidden preserves its last preview size', () => {
  const {stage, canvas, run} = obsPreview(900);
  const before = {...canvas.style};
  stage.offsetParent = null;
  stage.clientWidth = 0;
  run('renderObsPreview();');
  assert.deepEqual(canvas.style, before);
});

test('dynamic plugin permission cancellation never enables a guest', async () => {
  const {run} = desktop();
  run(`api = {plugin_control: async () => { throw new Error('unexpected call'); }, set_plugin_enabled: async () => { throw new Error('unexpected enable'); }};
    window.confirm = () => false;`);
  assert.equal(await run(`authorizeGoPlugin({id:'new', name:'New', sha256:'abc', permissions:['speak']})`), false);
});

test('WASM loading and host-adapter states are visible separately from enablement', () => {
  const {run} = desktop();
  assert.equal(run(`pluginTypeName('wasm')`), 'WASM 沙箱');
  assert.equal(run(`pluginRuntime({installed:true,runtimeStatus:'loading'})[0]`), '正在加载');
  assert.equal(run(`pluginRuntime({installed:true,runtimeStatus:'host'})[0]`), '宿主适配器可用');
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
