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
  const timers = new Map();
  let timerId = 0;
  const setInterval = fn => { timers.set(++timerId, fn); return timerId; };
  const clearInterval = id => timers.delete(id);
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
    querySelectorAll: () => [],
    getElementById: name => control(name),
  };
  function control(name) {
    if (!controls.has(name)) {
      const classes = new Set();
      const handlers = new Map();
      controls.set(name, {
        dataset: {}, textContent: '', innerHTML: '', disabled: false, hidden: false,
        setAttribute() {}, removeAttribute() {}, closest() {},
        addEventListener(type, fn) { handlers.set(type, fn); },
        dispatchEvent(event) { return handlers.get(event.type)?.(event); },
        classList: {add: value => classes.add(value), remove: value => classes.delete(value),
          toggle(value, on) { if (on ?? !classes.has(value)) classes.add(value); else classes.delete(value); },
          contains: value => classes.has(value)},
      });
    }
    return controls.get(name);
  }
  const context = vm.createContext({window, document, Event, setInterval, clearInterval});
  const run = source => vm.runInContext(source, context);
  if (go) run(bridge);
  run(launcher);
  return {window, calls, control, run, timers};
}

const gameStatus = (changes = {}) => ({ok: true, mode: 'dry-run', game_diagnostics: {
  supported: true, session_active: true, online: true, voice_online: false,
  provider_id: 'slay', provider_name: '杀戮尖塔', runtime_status: 'loaded',
  source_status: 'fresh', demo: false, observed_at_ms: Date.now() - 2000,
  expires_at_ms: Date.now() + 15000, character: '铁甲战士', location: '第一幕 · 保存点',
  context_available: true, can_narrate: true, block_reason: '',
  narration: {stage: 'idle', reason: '', at_ms: 0}, ...changes,
}});
const renderGame = (run, data) => run(`renderGameDiagnostics(${JSON.stringify(data)})`);
const settle = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };

test('games diagnostics separates the five links and does not invent combat or playback', () => {
  const {run, control} = desktop();
  run('api = window.pywebview.api');
  renderGame(run, gameStatus());
  assert.match(control('gameSessionState').textContent, /已开始/);
  assert.match(control('gameProviderState').textContent, /已加载/);
  assert.match(control('gameSourceState').textContent, /新鲜/);
  assert.match(control('gameGenerationState').textContent, /尚未/);
  assert.match(control('gameVoiceState').textContent, /尚未/);
  assert.equal(control('gameCharacter').textContent, '铁甲战士');
  assert.equal(control('gameLocation').textContent, '第一幕 · 保存点');
  assert.match(control('gameSourceCaveat').textContent, /保存点.*不是实时战斗/);
  assert.equal(control('btnGameNarrate').disabled, false);
  renderGame(run, gameStatus({session_active: false, can_narrate: false, block_reason: 'session_inactive'}));
  assert.match(control('gameLinkTitle').textContent, /彩排.*未开始/);
  assert.equal(control('btnGameNarrate').disabled, true);
});

test('games unknown, expired, disconnected, demo and failed states remove old success conservatively', () => {
  const {run, control} = desktop();
  run('api = window.pywebview.api');
  for (const changes of [
    {source_status: 'stale'}, {source_status: 'disconnected'},
    {observed_at_ms: 0, expires_at_ms: 0}, {expires_at_ms: Date.now() - 1000},
    {online: undefined}, {runtime_status: 'failed', can_narrate: false},
  ]) {
    renderGame(run, gameStatus(changes));
    assert.equal(control('btnGameNarrate').disabled, true, JSON.stringify(changes));
    assert.doesNotMatch(control('gameLinkTitle').textContent, /可以解说当前局势/);
  }
  renderGame(run, gameStatus({online: false, voice_online: true, demo: true}));
  assert.equal(control('btnGameNarrate').disabled, true);
  assert.match(control('gameModeNote').textContent, /固定演示.*不是.*AI/);
  assert.equal(control('btnGameOnline').hidden, false);
  renderGame(run, gameStatus({narration: {stage: 'failed', reason: 'tts_failed', at_ms: Date.now()}}));
  assert.match(control('gameNarrationStage').textContent, /失败/);
  assert.match(control('gameNarrationReason').textContent, /tts_failed/);
  renderGame(run, {ok: false});
  assert.equal(control('btnGameNarrate').disabled, true);
  assert.equal(control('gameCharacter').textContent, '未知');
  assert.doesNotMatch(control('gameVoiceState').textContent, /已播放/);
  renderGame(run, {ok: true, diagnostics: {}});
  assert.match(control('gameLinkNote').textContent, /兼容|旧版/);
  assert.equal(control('btnGameRehearse').disabled, true);
});

test('games status polling is read-only, shares console requests, keeps drafts and ignores page-leave replies', async () => {
  const {run, window, calls, control, timers} = desktop();
  run(`api = window.pywebview.api;
    gamesCache = {active:'slay', games:[{id:'slay',kind:'slay',baseUrl:'demo',enabled:true,notes:'草稿'}]};
    gamesOriginalSignature = 'saved';
    renderGames = () => { throw new Error('poll must not replace the form'); };
    loadGamePage = () => {}; stopVoicePreview = () => {};
    loadPlugins = () => {}; stopAvatarRefresh = () => {};
    applyStatusData = () => {}; syncEnvHostRunning = () => {}; setStatus = () => {};`);
  run('startPolling()');
  run("switchTab('games')");
  await settle();
  assert.deepEqual(calls.map(c => c.method), ['get_status']);
  window.dispatchEvent({type:'message', data:JSON.stringify({id:calls.at(-1).id, result:gameStatus()})});
  await settle();
  assert.equal(control('gameCharacter').textContent, '铁甲战士');
  assert.equal(run('gamesCache.games[0].notes'), '草稿');
  assert.equal(timers.size, 1);
  const pending = run('pollGameStatus()');
  await settle();
  const request = calls.at(-1);
  run("switchTab('plugins')");
  window.dispatchEvent({type:'message', data:JSON.stringify({id:request.id, result:gameStatus({character:'迟到数据'})})});
  await pending;
  assert.notEqual(control('gameCharacter').textContent, '迟到数据');
  assert.equal(timers.size, 0);
  assert.deepEqual(calls.map(c => c.method), ['get_status', 'get_status']);
});

test('games actions require per-action cost confirmation, send no context and accepted is not played', async () => {
  const {run, window, calls, control} = desktop();
  run('api = window.pywebview.api; gamesPageActive = true');
  renderGame(run, gameStatus());
  const confirmations = [];
  window.confirm = text => { confirmations.push(text); return false; };
  run(`readHostStatus = async () => (${JSON.stringify(gameStatus())})`);
  await run('narrateCurrentGame()');
  run(`readHostStatus = async () => (${JSON.stringify(gameStatus({session_active:false}))})`);
  await run('startGameRehearsal()');
  assert.equal(calls.length, 0);
  assert.equal(confirmations.length, 2);
  assert.match(confirmations[0], /摘要.*文本|文本.*摘要/);
  assert.match(confirmations[0], /费用/);
  window.confirm = () => true;
  run(`readHostStatus = async () => (${JSON.stringify(gameStatus())}); pollGameStatus = async () => {}`);
  const accepted = run('narrateCurrentGame()');
  await settle();
  assert.deepEqual(calls.at(-1), {id:1, method:'narrate_current_game', args:[{confirm_online:true}]});
  window.dispatchEvent({type:'message', data:JSON.stringify({id:1,result:{ok:true,accepted:true,reason:'queued'}})});
  await accepted;
  assert.match(control('gameActionFeedback').textContent, /排队/);
  assert.doesNotMatch(control('gameNarrationStage').textContent, /已播放/);
  assert.match(control('gameVoiceState').textContent, /尚未/);
  run(`readHostStatus = async () => (${JSON.stringify(gameStatus({session_active:false}))})`);
  const start = run('startGameRehearsal()');
  await settle();
  assert.deepEqual(calls.at(-1).args, ['start']);
  assert.equal(calls.at(-1).method, 'stream');
  window.dispatchEvent({type:'message', data:JSON.stringify({id:2,result:{ok:true}})});
  await start;
});

test('voice-only online still requires cost confirmation and unknown modes cannot trigger calls', async () => {
  const {run, window, calls} = desktop();
  run('api = window.pywebview.api; gamesPageActive = true');
  const confirmations = [];
  window.confirm = text => { confirmations.push(text); return false; };
  const voiceOnly = gameStatus({online:false, voice_online:true, session_active:false});
  renderGame(run, voiceOnly);
  run(`readHostStatus = async () => (${JSON.stringify(voiceOnly)})`);
  await run('startGameRehearsal()');
  assert.match(confirmations[0], /费用/);
  await run('narrateCurrentGame()');
  const unknown = gameStatus({online:undefined});
  renderGame(run, unknown);
  run(`readHostStatus = async () => (${JSON.stringify(unknown)})`);
  await run('startGameRehearsal()');
  assert.equal(calls.length, 0);
});

test('AI host mode uses only the confirmed explicit online bridge and never starts a session automatically', async () => {
  const {run, window, calls, control} = desktop();
  run('api = window.pywebview.api; gamesPageActive = true; hostProbe = true; pollGameStatus = async () => {}');
  renderGame(run, gameStatus({online:false, voice_online:false}));
  let confirmation = '';
  window.confirm = text => { confirmation = text; return false; };
  await run('startGameOnlineMode()');
  assert.equal(calls.length, 0);
  assert.match(confirmation, /重启.*彩排/);
  assert.match(confirmation, /费用/);
  window.confirm = () => true;
  const online = run('startGameOnlineMode()');
  await settle();
  assert.deepEqual(calls.at(-1), {id:1,method:'restart_host',args:['online',{confirm_online:true}]});
  window.dispatchEvent({type:'message',data:JSON.stringify({id:1,result:{ok:true,mode:'online'}})});
  await online;
  assert.equal(calls.some(call => call.method === 'stream'), false);
  assert.match(control('gameActionFeedback').textContent, /开始.*彩排/);
  run('hostProbe = false');
  renderGame(run, {ok:false});
  const start = run('startGameOnlineMode()');
  await settle();
  assert.equal(calls.at(-1).method, 'start_host');
  assert.deepEqual(calls.at(-1).args, ['online',{confirm_online:true}]);
  window.dispatchEvent({type:'message',data:JSON.stringify({id:2,result:{ok:true,mode:'online'}})});
  await start;
});

test('online demo is labeled as synthetic input, never confused with offline fixed output or real play', () => {
  const {run, control} = desktop();
  renderGame(run, gameStatus({demo:true}));
  assert.match(control('gameLinkTitle').textContent, /合成演示.*不是真实/);
  assert.match(control('gameModeNote').textContent, /模型在线/);
  assert.doesNotMatch(control('gameGenerationDetail').textContent, /不是 AI 生成/);
  assert.equal(control('btnGameNarrate').disabled, true);
});

test('an already active session is a no-op without a second charge confirmation or start', async () => {
  const {run, window, calls} = desktop();
  run(`api = window.pywebview.api; readHostStatus = async () => (${JSON.stringify(gameStatus())})`);
  window.confirm = () => { throw new Error('already started must not confirm again'); };
  const result = await run('startConfirmedSession()');
  assert.equal(result.ok, true);
  assert.equal(calls.length, 0);
});

test('console start shares the online confirmation while legacy Python keeps its explicit stream action', async () => {
  const go = desktop();
  go.run(`api = window.pywebview.api; appendLog = () => {}; readHostStatus = async () => (${JSON.stringify(gameStatus({session_active:false}))})`);
  go.window.confirm = () => false;
  await go.run('toggleLive()');
  assert.equal(go.calls.length, 0);
  go.run('liveNow = true');
  const end = go.run('toggleLive()');
  assert.equal(go.calls.at(-1).method, 'stream');
  assert.deepEqual(go.calls.at(-1).args, ['end']);
  go.window.dispatchEvent({type:'message',data:JSON.stringify({id:1,result:{ok:true}})});
  await end;
  const python = desktop(false);
  let started = '';
  python.window.api = {stream: async action => { started = action; return {ok:true}; }};
  python.run('api = window.api; appendLog = () => {}; state.linkReady = true');
  await python.run('toggleLive()');
  assert.equal(started, 'start');
});

test('global online restart cannot use a silent unparameterized bridge call', async () => {
  const {run, window, calls} = desktop();
  run(`api = window.pywebview.api; readHostStatus = async () => (${JSON.stringify(gameStatus())});
    setToolBusy = () => {}; setObsBusy = () => {}; setProgress = () => {};
    appendLog = () => {}; setPluginFeedback = () => {}; hideProgress = () => {}; refresh = () => {};`);
  window.confirm = () => false;
  await run('restartHostAction()');
  assert.equal(calls.length, 0);
  window.confirm = () => true;
  const restart = run('restartHostAction()');
  await settle();
  assert.deepEqual(calls.at(-1), {id:1,method:'restart_host',args:['online',{confirm_online:true}]});
  window.dispatchEvent({type:'message',data:JSON.stringify({id:1,result:{ok:false}})});
  await restart;
});

test('game projection and narration are rendered as text, with safe fallback for unknown reasons', () => {
  const {run, control} = desktop();
  const injection = '<img src=x onerror="globalThis.injected=true">';
  renderGame(run, gameStatus({character:injection,location:injection,provider_name:injection,
    narration:{stage:'failed',reason:injection,at_ms:Date.now(),text:injection}}));
  assert.equal(control('gameCharacter').textContent, injection);
  assert.equal(control('gameNarrationText').textContent, injection);
  assert.equal(control('gameCharacter').innerHTML, '');
  assert.equal(control('gameNarrationText').innerHTML, '');
  assert.doesNotMatch(control('gameNarrationReason').textContent, /<img/);
  assert.equal(run('globalThis.injected'), undefined);
});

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

function previewMotion(reduced = false, image = {}) {
  const fixture = desktop();
  const {run, window, control} = fixture;
  const banner = control('previewBanner');
  const portrait = Object.assign(control('previewPortrait'), {complete: false}, image);
  const toggle = control('btnPreviewMotion');
  toggle.hidden = true;
  toggle.setAttribute = (name, value) => { toggle[name] = value; };
  const preference = new EventTarget();
  preference.matches = reduced;
  window.matchMedia = query => {
    assert.equal(query, '(prefers-reduced-motion: reduce)');
    return preference;
  };
  let intersection;
  window.IntersectionObserver = class {
    constructor(callback) { intersection = callback; }
    observe(node) { assert.equal(node, banner); }
  };
  window.page = new EventTarget();
  run(`api = window.pywebview.api; document.addEventListener = window.page.addEventListener.bind(window.page);
    showPreviewState('ready'); bindPreviewMotion()`);
  return {...fixture, banner, toggle, portrait,
    visible: value => intersection([{isIntersecting:value}]),
    hidden(value) {
      run(`document.hidden = ${value}`);
      window.page.dispatchEvent(new Event('visibilitychange'));
    },
    reduce(value) {
      preference.matches = value;
      preference.dispatchEvent(new Event('change'));
    },
  };
}

test('overview motion stops out of view or in the background and never changes the host or calls the bridge', () => {
  const {banner, control, visible, hidden, calls, timers} = previewMotion();
  visible(true);
  assert.equal(banner.dataset.motion, 'running');
  visible(false);
  assert.equal(banner.dataset.motion, 'paused');
  hidden(true);
  visible(true);
  assert.equal(banner.dataset.motion, 'paused');
  hidden(false);
  assert.equal(banner.dataset.motion, 'running');
  assert.equal(banner.dataset.state, 'ready');
  assert.equal(control('btnPrimary').disabled, false);
  assert.equal(control('previewTitle').textContent, '开始本地试播');
  assert.equal(calls.length, 0);
  assert.equal(timers.size, 0);
});

test('a manual pause survives leaving the overview and refreshing the real host state', () => {
  const {banner, toggle, visible, hidden, run, calls} = previewMotion();
  visible(true);
  assert.equal(toggle.hidden, false);
  assert.match(toggle['aria-label'], /暂停/);
  toggle.dispatchEvent({type:'click'});
  assert.match(toggle['aria-label'], /恢复/);
  visible(false);
  hidden(true);
  run(`showPreviewState('blocked')`);
  visible(true);
  hidden(false);
  assert.equal(banner.dataset.motion, 'paused');
  toggle.dispatchEvent({type:'click'});
  assert.equal(banner.dataset.motion, 'running');
  assert.equal(banner.dataset.state, 'blocked');
  assert.equal(calls.length, 0);
});

test('welcome motion autoplays under reduce and the pause button still wins over changes in OS preference', () => {
  const {banner, toggle, visible, reduce, calls} = previewMotion(true);
  visible(true);
  assert.equal(banner.dataset.motion, 'running');
  assert.equal(toggle.hidden, false);
  assert.match(toggle['aria-label'], /暂停/);
  toggle.dispatchEvent({type:'click'});
  reduce(false);
  reduce(true);
  assert.equal(banner.dataset.motion, 'paused');
  assert.match(toggle['aria-label'], /恢复/);
  toggle.dispatchEvent({type:'click'});
  assert.equal(banner.dataset.motion, 'running');
  assert.equal(calls.length, 0);
});

test('blinking requires the loaded original portrait, never a missing image or the source-only fish', () => {
  const original = {naturalWidth: 734, naturalHeight: 748};
  const {portrait, visible, banner, toggle, calls} = previewMotion(true);
  visible(true);
  assert.notEqual(banner.dataset.blink, 'true');
  Object.assign(portrait, original, {complete: true});
  portrait.dispatchEvent({type:'load'});
  assert.equal(banner.dataset.blink, 'true');
  toggle.dispatchEvent({type:'click'});
  assert.notEqual(banner.dataset.blink, 'true');
  toggle.dispatchEvent({type:'click'});
  assert.equal(banner.dataset.blink, 'true');
  visible(false);
  assert.notEqual(banner.dataset.blink, 'true');
  visible(true);
  portrait.dispatchEvent({type:'error'});
  assert.notEqual(banner.dataset.blink, 'true');
  assert.equal(calls.length, 0);
  for (const [naturalWidth, naturalHeight] of [[512, 512], [734, 512], [0, 0], [734, 748]]) {
    const cached = previewMotion(false, {complete: true, naturalWidth, naturalHeight});
    cached.visible(true);
    assert.equal(cached.banner.dataset.blink === 'true', naturalWidth === 734 && naturalHeight === 748);
  }
});

test('without visibility support the overview keeps the static artwork and no motion control', () => {
  const {control, run} = desktop();
  control('btnPreviewMotion').hidden = true;
  run('bindPreviewMotion()');
  assert.equal(control('previewBanner').dataset.motion, undefined);
  assert.equal(control('btnPreviewMotion').hidden, true);
});

function homeVoice() {
  const {window, run, control, calls} = desktop();
  const btn = control('btnVoiceCheck');
  const html = script('../../launcher_ui/index.html');
  const label = {textContent: html.match(/id="btnVoiceCheck"[^>]*>[^]*?<span>([^<]+)<\/span>/)[1]};
  const host = control('previewFeedback');
  host.hidden = true;
  btn.querySelector = () => label;
  const players = [];
  window.Audio = class extends EventTarget {
    constructor() { super(); players.push(this); }
    play() { return Promise.resolve(); }
    pause() { this.paused = true; }
  };
  run(`api = window.pywebview.api; envOriginal = {TTS_PROVIDER: 'edge'}; Audio = window.Audio;
    document.createElement = () => ({}); $('previewActions').prepend = () => {};
    for (const id of ['guideLlmBaseUrl', 'guideDeepseekKey', 'guideLlmModel', 'guideDouyinRoom']) $(id).before = () => {};
    bindDesktopPrep()`);
  const click = () => btn.dispatchEvent({type: 'click'});
  const reply = async (result = {ok: true, audioUrl: 'data:audio/wav;base64,'}, index = calls.length - 1) => {
    window.dispatchEvent({type: 'message', data: JSON.stringify({id: calls[index].id, result})});
    await settle();
  };
  return {btn, label, host, error: control('voiceCheckStatus'), calls, run, click, reply, players, window};
}

test('home voice reads the saved engine on every click and only sends the greeting after explicit Edge consent', async () => {
  const {btn, label, error, calls, click, reply, players, window, run} = homeVoice();
  run(`envOriginal = {TTS_PROVIDER: 'windows'}; $('ttsText').value = '设置页草稿'`);
  const prompts = [];
  window.confirm = message => { prompts.push(message); return prompts.length === 2; };
  for (let attempt = 1; attempt <= 3; attempt++) {
    const before = calls.length;
    click();
    click(); // disabled while loading
    assert.deepEqual(calls.slice(before).map(c => [c.method, c.args]), [['get_tts_provider', []]]);
    assert.equal(prompts.length, attempt - 1);
    await reply({ok: true, provider: 'edge'});
    assert.equal(prompts.length, attempt);
    assert.match(prompts.at(-1), /Edge.*默认问候.*发送.*微软/);
    if (attempt === 2) {
      assert.deepEqual(calls.slice(before + 1).map(c => [c.method, c.args]), [['tts_preview', ['', 'edge']]]);
      await reply({ok: true, audioUrl: 'data:audio/mpeg;base64,'});
      players[0].dispatchEvent(new Event('ended'));
    } else {
      assert.equal(calls.length, before + 1);
    }
    assert.equal(btn.disabled, false);
    assert.equal(label.textContent, '试听音色');
    assert.equal(error.textContent, '');
  }
  assert.equal(players.length, 1);
});

test('an engine change rejects the same Edge greeting as settings, without fallback or stuck progress', async () => {
  const settings = voiceSettings('edge');
  settings.control('ttsText').value = '';
  settings.window.confirm = () => true;
  await settings.btn.click();
  const {btn, label, error, calls, click, reply, players, window} = homeVoice();
  window.confirm = () => true;
  click();
  await reply({ok: true, provider: 'edge'});
  await reply({ok: false, message: '语音引擎与已保存的设置不一致'});
  assert.deepEqual(calls.map(c => c.method), ['get_tts_provider', 'tts_preview']);
  assert.deepEqual(calls[1].args, Array.from(settings.window.sent[0]));
  assert.match(error.textContent, /不一致/);
  assert.equal(players.length, 0);
  assert.equal(btn.disabled, false);
  assert.equal(label.textContent, '试听音色');
});

test('home voice follows saved offline engines without prompts and keeps progress in the button', async () => {
  const {btn, label, host, error, calls, click, reply, players, window} = homeVoice();
  let prompts = 0;
  window.confirm = () => { prompts++; return true; };
  for (const provider of ['windows', 'tone']) {
    const before = calls.length;
    click();
    assert.equal(btn.disabled, true);
    assert.equal(host.hidden, true);
    assert.equal(error.textContent, '');
    await reply({ok: true, provider});
    assert.deepEqual(calls.slice(before).map(c => [c.method, c.args]), [
      ['get_tts_provider', []], ['tts_preview', ['', provider]],
    ]);
    assert.match(label.textContent, /合成/);
    await reply();
    assert.match(label.textContent, /播放/);
    assert.equal(btn.disabled, true);
    assert.equal(host.hidden, true);
    players.at(-1).dispatchEvent(new Event('ended'));
    assert.equal(label.textContent, '试听音色');
    assert.equal(btn.disabled, false);
    assert.equal(error.textContent, '');
    assert.equal(host.hidden, true);
  }
  assert.equal(prompts, 0);
});

test('home voice never synthesizes paid, unknown or unreadable settings and allows retry', async () => {
  const {btn, label, error, calls, click, reply, players, window} = homeVoice();
  let prompts = 0;
  window.confirm = () => { prompts++; return true; };
  for (const result of [{ok: true, provider: 'elevenlabs'}, {ok: true, provider: 'other'},
    {ok: true}, {ok: false, provider: 'edge'}]) {
    click();
    await reply(result);
    assert.equal(btn.disabled, false);
    assert.equal(label.textContent, '试听音色');
    assert.match(error.textContent, result.provider === 'elevenlabs' ? /ElevenLabs/ : /引擎|读取/);
  }
  assert.deepEqual(calls.map(c => c.method), Array(4).fill('get_tts_provider'));
  assert.equal(prompts, 0);
  assert.equal(players.length, 0);
  window.chrome.webview.postMessage = () => { throw new Error('bridge unavailable'); };
  await click();
  assert.equal(btn.disabled, false);
  assert.equal(label.textContent, '试听音色');
  assert.match(error.textContent, /失败|读取/);
});

test('voice failures keep the original host error intact and allow a retry', async () => {
  const {btn, host, error, click, reply, players, window} = homeVoice();
  host.hidden = false;
  host.textContent = '端口已占用';
  const message = '无法试听：<本机语音> ' + '长错误详情'.repeat(80);
  click();
  await reply({ok: true, provider: 'windows'});
  await reply({ok: false, message});
  assert.equal(host.textContent, '端口已占用');
  assert.equal(error.textContent, message);
  assert.equal(btn.disabled, false);
  click();
  assert.equal(error.textContent, '');
  await reply({ok: true, provider: 'windows'});
  await reply();
  players[0].dispatchEvent(new Event('error'));
  assert.match(error.textContent, /失败/);
  assert.equal(btn.disabled, false);
  window.Audio.prototype.play = () => Promise.reject(new Error('no output'));
  click();
  await reply({ok: true, provider: 'windows'});
  await reply();
  assert.match(error.textContent, /失败/);
  assert.equal(btn.disabled, false);
  assert.equal(host.hidden, false);
  assert.equal(host.textContent, '端口已占用');
});

test('leaving the overview during lookup or confirmation cannot send a greeting', async () => {
  const {btn, label, error, click, reply, run, calls, window} = homeVoice();
  let prompts = 0;
  window.confirm = () => { prompts++; run(`loadSettings = () => {}; switchTab('settings')`); return true; };
  click();
  run(`switchEnvSection('log')`);
  assert.equal(btn.disabled, false);
  assert.equal(label.textContent, '试听音色');
  run(`switchEnvSection('guide')`);
  click();
  await reply({ok: true, provider: 'edge'}, 0);
  assert.equal(prompts, 0);
  assert.equal(btn.disabled, true);
  await reply({ok: true, provider: 'edge'});
  assert.equal(prompts, 1);
  assert.deepEqual(calls.map(c => c.method), ['get_tts_provider', 'get_tts_provider']);
  assert.equal(btn.disabled, false);
  assert.equal(error.textContent, '');
});

test('leaving the overview resets pending voice immediately and stale replies and audio cannot change a retry', async () => {
  const {btn, label, error, click, reply, players, run} = homeVoice();
  click();
  await reply({ok: true, provider: 'tone'});
  run(`switchEnvSection('log')`);
  assert.equal(btn.disabled, false);
  assert.equal(label.textContent, '试听音色');
  run(`switchEnvSection('guide')`);
  click();
  await reply({ok: true, provider: 'windows'});
  await reply(undefined, 1);
  assert.equal(players.length, 0);
  assert.equal(btn.disabled, true);
  assert.match(label.textContent, /合成/);
  await reply();
  run(`loadSettings = () => {}; switchTab('settings')`);
  assert.equal(players[0].paused, true);
  assert.equal(btn.disabled, false);
  run(`switchTab('env')`);
  click();
  await reply({ok: true, provider: 'windows'});
  await reply();
  players[0].dispatchEvent(new Event('ended'));
  players[0].dispatchEvent(new Event('error'));
  assert.equal(btn.disabled, true);
  assert.match(label.textContent, /播放/);
  assert.equal(error.textContent, '');
  run(`loadPaths = () => {}; switchEnvSection('paths')`);
  assert.equal(players[1].paused, true);
  assert.equal(btn.disabled, false);
  assert.equal(label.textContent, '试听音色');
});

test('environment section changes do not cancel the settings player', async () => {
  const {run, players} = homeVoice();
  await run(`$('btnTtsPreview').querySelector = () => null;
    previewVoice($('btnTtsPreview'), $('ttsResult'), async () => ({ok: true, audioUrl: 'data:audio/wav;base64,'}))`);
  run(`loadPaths = () => {}; switchEnvSection('paths')`);
  assert.notEqual(players[0].paused, true);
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
