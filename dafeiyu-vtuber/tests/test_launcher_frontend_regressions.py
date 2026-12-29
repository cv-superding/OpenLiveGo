"""Offline launcher behavior regressions. Python stdlib + installed Node, no npm/browser.

The small DOM below implements only selectors/events used by the launcher. It executes
unmodified app.js against real index.html and observes values, messages, API payloads,
focus and rendered options. It deliberately does not claim CSS/layout/browser coverage.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which('node')

HARNESS = r'''
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = process.argv[1];
const html = fs.readFileSync(root + '/launcher_ui/index.html', 'utf8');
const source = fs.readFileSync(root + '/launcher_ui/app.js', 'utf8');
const decode = s => s.replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
class Element {
  constructor(tag, doc) {
    this.tagName = tag.toUpperCase(); this.doc = doc; this.parentElement = null;
    this.children = []; this.attrs = {}; this.dataset = {}; this.style = {};
    this.events = {}; this._text = ''; this._value = null; this.hidden = false;
    this.disabled = false; this.checked = false; this.clientWidth = 700;
    this.classList = {
      contains: x => this.className.split(/\s+/).includes(x),
      add: (...xs) => this.className = [...new Set([...this.className.split(/\s+/).filter(Boolean), ...xs])].join(' '),
      remove: (...xs) => this.className = this.className.split(/\s+/).filter(x => !xs.includes(x)).join(' '),
      toggle: (x, on) => { const yes = on === undefined ? !this.classList.contains(x) : on;
        if (yes) this.classList.add(x); else this.classList.remove(x); return yes; },
    };
  }
  setAttribute(k, v) {
    v = String(v); this.attrs[k] = v;
    if (k.startsWith('data-')) this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = v;
    if (['hidden', 'disabled', 'checked'].includes(k)) this[k] = true;
    if (k === 'value') this._value = v;
  }
  getAttribute(k) {
    if (k.startsWith('data-')) return this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] ?? null;
    if (['hidden', 'disabled', 'checked'].includes(k)) return this[k] ? '' : null;
    return this.attrs[k] ?? null;
  }
  removeAttribute(k) { delete this.attrs[k]; if (k === 'disabled') this.disabled = false; }
  get id() { return this.attrs.id || ''; } set id(v) { this.attrs.id = v; }
  get className() { return this.attrs.class || ''; } set className(v) { this.attrs.class = v; }
  get type() { return this.attrs.type || ''; } set type(v) { this.attrs.type = v; }
  get placeholder() { return this.attrs.placeholder || ''; } set placeholder(v) { this.attrs.placeholder = v; }
  get value() {
    if (this._value !== null) return this._value;
    if (this.tagName === 'SELECT') { const o = this.options.find(x => x.attrs.selected !== undefined) || this.options[0]; return o ? o.value : ''; }
    return this.tagName === 'OPTION' ? this._text.trim() : '';
  }
  set value(v) { this._value = String(v); }
  get options() { return this.children.filter(x => x.tagName === 'OPTION'); }
  get textContent() { return this._text + this.children.map(x => x.textContent).join(''); }
  set textContent(v) { this.replaceChildren(); this._text = String(v); }
  set innerHTML(v) { this.replaceChildren(); parse(v, this); }
  get innerHTML() { return this.textContent; }
  append(...xs) { for (const x of xs) { x.parentElement = this; this.children.push(x); } }
  appendChild(x) { this.append(x); return x; }
  replaceChildren(...xs) { for (const x of this.children) x.parentElement = null; this.children = []; this._text = ''; this.append(...xs); }
  remove() { if (this.parentElement) this.parentElement.children = this.parentElement.children.filter(x => x !== this); this.parentElement = null; }
  get firstElementChild() { return this.children[0]; }
  get isConnected() { return this.doc.contains(this); }
  contains(el) { return this === el || this.children.some(x => x.contains(el)); }
  matches(sel) {
    return sel.split(',').some(raw => {
      let s = raw.trim();
      if (s.includes(':not(')) { let rejects = []; s = s.replace(/:not\(([^)]+)\)/g, (_, q) => { rejects.push(q); return ''; }); if (rejects.some(q => this.matches(q))) return false; }
      if (s.includes(':checked')) { if (!this.checked) return false; s = s.replace(':checked', ''); }
      if (s.includes(':disabled')) { if (!this.disabled) return false; s = s.replace(':disabled', ''); }
      const attrs = [...s.matchAll(/\[([^\]=]+)(?:=["']?([^\]"']*)["']?)?\]/g)];
      s = s.replace(/\[[^\]]+\]/g, '');
      for (const [, k, v] of attrs) { const got = k === 'disabled' ? (this.disabled ? '' : null) : this.getAttribute(k); if (got === null || (v !== undefined && got !== v)) return false; }
      const id = /#([\w-]+)/.exec(s); if (id && this.id !== id[1]) return false;
      for (const [, c] of s.matchAll(/\.([\w-]+)/g)) if (!this.classList.contains(c)) return false;
      const tag = /^[\w-]+/.exec(s); return !tag || this.tagName === tag[0].toUpperCase();
    });
  }
  querySelectorAll(sel) {
    const found = []; const parts = sel.split(',').map(x => x.trim().split(/\s+(?![^\[]*\])/).filter(x => x !== '>'));
    const visit = n => { for (const el of n.children) { if (parts.some(ps => {
      if (!el.matches(ps[ps.length - 1])) return false;
      let parent = el.parentElement;
      for (let i = ps.length - 2; i >= 0; --i) { while (parent && !parent.matches(ps[i])) parent = parent.parentElement; if (!parent) return false; parent = parent.parentElement; }
      return true;
    })) found.push(el); visit(el); } }; visit(this); return found;
  }
  querySelector(s) { return this.querySelectorAll(s)[0] || null; }
  closest(s) { let n = this; while (n) { if (n.matches(s)) return n; n = n.parentElement; } return null; }
  addEventListener(t, f) { (this.events[t] ||= []).push(f); }
  removeEventListener() {}
  async emit(t, extra = {}) {
    const ev = { target: this, key: '', shiftKey: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...extra };
    let n = this; while (n) { ev.currentTarget = n; for (const f of n.events[t] || []) await f(ev); if (n['on' + t]) await n['on' + t](ev); if (ev.stopped) break; n = n.parentElement; } return ev;
  }
  focus(options) { if (!this.disabled) { this.doc.focusCalls.push({target:this, options}); this.doc.activeElement = this; void this.emit('focusin'); } }
  getClientRects() { return this.closest('[hidden]') ? [] : [{}]; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 700, height: 400 }; }
  setSelectionRange() {}
  scrollIntoView(options) { this.doc.scrollCalls.push({target:this, method:'scrollIntoView', options}); }
  scrollTo(options) { this.doc.scrollCalls.push({target:this, method:'scrollTo', options}); this.scrollTop = options.top; }
}
function parse(text, parent) {
  const stack = [parent];
  for (const tok of String(text).match(/<!--[\s\S]*?-->|<[^>]+>|[^<]+/g) || []) {
    if (/^<!--|^<!doctype/i.test(tok)) continue;
    if (tok.startsWith('</')) { const tag = tok.slice(2, -1).toUpperCase().trim(); while (stack.length > 1) { if (stack.pop().tagName === tag) break; } continue; }
    if (tok.startsWith('<')) { const m = /^<([\w-]+)/.exec(tok); if (!m) continue; const el = new Element(m[1], parent.doc);
      const attrs = tok.slice(m[0].length, -1); for (const a of attrs.matchAll(/([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) el.setAttribute(a[1], decode(a[2] ?? a[3] ?? a[4] ?? ''));
      stack[stack.length - 1].append(el); if (!/^(input|img|br|hr|meta|link|source)$/i.test(m[1])) stack.push(el);
    } else stack[stack.length - 1]._text += decode(tok);
  }
}
function fixture(goDesktop = false) {
  const doc = new Element('document', null); doc.doc = doc; doc.focusCalls = []; doc.scrollCalls = []; doc.getElementById = id => doc.querySelector('#' + id); doc.createElement = tag => new Element(tag, doc);
  parse(html, doc); doc.body = doc.querySelector('body'); doc.activeElement = doc.body;
  const logs = []; const confirmations = []; const win = { openliveDesktop: goDesktop, innerHeight: 640, innerWidth: 1095, addEventListener() {}, removeEventListener() {}, confirm(text) { confirmations.push(text); return true; },
    getComputedStyle: () => ({paddingLeft: '12px', paddingRight: '12px', paddingTop: '12px', paddingBottom: '12px', borderTopWidth: '1px', borderBottomWidth: '1px'}),
  };
  const sandbox = { document: doc, window: win, console, atob, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {}, requestAnimationFrame: f => f(), localStorage: { getItem: () => null, setItem() {} }, URL, Option: function(t, v) { const e = new Element('option', doc); e.value = v; e.textContent = t; return e; } };
  const ctx = vm.createContext(sandbox); vm.runInContext(source, ctx, { filename: 'app.js' });
  const run = s => vm.runInContext(s, ctx);
  ctx.logs = logs; run('appendLog = (text, tone) => logs.push({text, tone});');
  const $ = id => doc.getElementById(id);
  const api = { get_env_config: async () => settings(), get_persona: async () => ({ ok: true, text: '', exists: true }), save_env_config: async () => ({ ok: false, message: 'test keeps form visible' }), list_plugins: async () => ({ok: true, items: []}), get_games: async () => ({ok: true, games: [], kinds: {}}), get_game_environment: async () => ({ok: true, games: []}) };
  ctx.bridge = api; run('api = bridge;');
  const settings = (eps = [], value = 'saved') => ({ ok: true, endpoints: eps, groups: [{ id: 'ai', label: '主播 AI' }, { id: 'room', label: '直播间', fields: [{ key: 'ROOM', name: '直播间', value }] }] });
  function render(env = settings()) { ctx.env = env; run('settingsCache = {env, mod: null}; renderSettingsBody(env, null);'); }
  function bind() {
    run('loadAvatarPacks = loadEnvForm = loadPaths = loadNetwork = refresh = async () => {};');
    run('bind();');
  }
  return { ctx, run, doc, $, api, win, logs, confirmations, settings, render, bind };
}
const deferred = () => { let resolve, reject; const promise = new Promise((r, j) => { resolve = r; reject = j; }); return {promise, resolve, reject}; };
const tick = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); };
const endpoint = { id: 'stable-A', name: 'saved', baseUrl: 'https://model.invalid/v1', model: 'm', apiKeySet: true, apiKeyTail: '…abcd' };
const tests = {};
function resetGuideObservations(h) {
  h.$('panel-env').scrollTop = 320;
  h.doc.scrollCalls.length = 0;
  h.doc.focusCalls.length = 0;
}
function assertGuideStep(h, key) {
  assert.deepEqual(h.doc.querySelectorAll('.stepper-item.is-active').map(x => x.dataset.guideStep), [key]);
  assert.deepEqual(h.doc.querySelectorAll('.guide-panel.is-active').map(x => x.dataset.guidePanel), [key]);
  assert.equal(h.$('envSectionPaths').hidden, true, 'paths is a separate tab, not stacked under the wizard');
  assert.ok(h.$('envSectionPaths').querySelector('#pathList'), 'external program paths are never removed');
  assert.ok(h.$('envSectionNetwork').querySelector('#envNetwork'), 'network settings are never removed');
}
function assertGuideDoesNotScroll(h) {
  assert.equal(h.doc.scrollCalls.length, 0, 'ordinary guide transitions must not request scrolling');
  assert.equal(h.$('panel-env').scrollTop, 320, 'guide transitions must preserve the scroll position');
  for (const call of h.doc.focusCalls) {
    assert.equal(call.options?.preventScroll, true, 'guide focus must prevent implicit browser scrolling');
  }
}
for (const key of ['env', 'key', 'room', 'obs', 'host']) {
  tests[`guide_navigation_${key}_does_not_scroll`] = async h => {
    h.bind(); h.run(`activateGuideStep('${key === 'env' ? 'host' : 'env'}', false);`);
    for (let click = 0; click < 2; click++) {
      resetGuideObservations(h);
      await h.doc.querySelector(`[data-guide-step="${key}"]`).emit('click');
      assertGuideStep(h, key);
      assertGuideDoesNotScroll(h);
    }
  };
}
tests.guide_header_back_does_not_scroll = async h => {
  h.bind(); h.run("activateGuideStep('host', false);");
  for (const key of ['obs', 'room', 'key', 'env', 'env']) {
    resetGuideObservations(h); await h.$('btnGuideBack').emit('click');
    assertGuideStep(h, key); assertGuideDoesNotScroll(h);
  }
};
tests.guide_model_back_does_not_scroll = async h => {
  h.bind(); h.run("activateGuideStep('key', false);"); resetGuideObservations(h);
  await h.$('btnGuideBack').emit('click');
  assertGuideStep(h, 'env'); assertGuideDoesNotScroll(h);
};
tests.guide_back_and_skip_follow_the_current_step = async h => {
  h.bind();
  // 第 1 步没有「上一步」，第 5 步没有「跳过引导」：留着就是点了没反应的死按钮
  h.run("activateGuideStep('env', false);");
  assert.equal(h.$('btnGuideBack').hidden, true, 'no previous step on the first step');
  assert.equal(h.$('btnGuideSkip').hidden, false);
  h.run("activateGuideStep('key', false);");
  assert.equal(h.$('btnGuideBack').hidden, false);
  assert.equal(h.$('btnGuideSkip').hidden, false);
  h.run("activateGuideStep('host', false);");
  assert.equal(h.$('btnGuideSkip').hidden, true, 'nothing left to skip on the last step');
  // 绑定前（还没有检查结果）也按第 1 步处理
  const fresh = fixture();
  fresh.bind();
  assert.equal(fresh.$('btnGuideBack').hidden, true);
};
tests.guide_has_a_single_back_control = async h => {
  // 页脚一个「上一步」就够：面板里再放一个只会让人不知道点哪个
  assert.equal(h.$('btnGuideKeyBack'), null, 'the duplicate step-2 back button is gone');
  assert.equal(h.doc.querySelectorAll('.guide-panel-actions button').filter(b => b.textContent === '上一步').length, 0);
  assert.equal(h.$('btnGuideBack').textContent, '上一步');
};
tests.guide_inputs_keep_prevent_scroll_focus = async h => {
  h.bind();
  for (const [key, id] of [['key', 'guideDeepseekKey'], ['room', 'guideDouyinRoom']]) {
    resetGuideObservations(h);
    await h.doc.querySelector(`[data-guide-step="${key}"]`).emit('click');
    assert.equal(h.doc.activeElement, h.$(id));
    assert.deepEqual(h.doc.focusCalls.map(x => x.target.id), [id]);
    assert.equal(h.doc.focusCalls[0].options?.preventScroll, true);
  }
};
tests.guide_model_save_advances_without_scrolling = async h => {
  h.bind(); h.run("activateGuideStep('key', false);");
  h.$('guideLlmBaseUrl').value = 'https://model.invalid/v1'; h.$('guideLlmModel').value = 'test-model';
  let saved; h.api.save_env_form = async data => { saved = data; return {ok:true}; };
  resetGuideObservations(h); await h.$('btnGuideSaveKey').emit('click');
  assert.equal(saved.llmModel, 'test-model'); assertGuideStep(h, 'room');
  assert.equal(h.doc.activeElement, h.$('guideDouyinRoom')); assertGuideDoesNotScroll(h);
};
tests.guide_room_save_advances_without_scrolling = async h => {
  h.bind(); h.run("activateGuideStep('room', false);");
  h.$('guideDouyinRoom').value = 'https://live.douyin.com/12345';
  let saved; h.api.save_env_form = async data => { saved = data; return {ok:true}; };
  resetGuideObservations(h); await h.$('btnGuideSaveRoom').emit('click');
  assert.equal(saved.douyinRoom, '12345'); assert.equal(h.run('state.hasRoom'), true);
  assertGuideStep(h, 'obs'); assertGuideDoesNotScroll(h);
};
tests.guide_obs_success_advances_without_scrolling = async h => {
  const calls = obsFlow(h); h.run("state.obsOk = true; activateGuideStep('obs', false);");
  resetGuideObservations(h); await h.$('btnGuideObsAction').emit('click');
  assert.deepEqual(calls, ['save', 'generate']); assert.equal(h.run('state.obsSceneOk'), true);
  assertGuideStep(h, 'host'); assertGuideDoesNotScroll(h);
};
for (const [name, flags, backend, key] of [
  ['environment', {envReady:false}, false, 'env'],
  ['model', {envReady:true, hasDeepseek:false}, false, 'key'],
  ['backend_model', {envReady:true, hasDeepseek:true, hasRoom:true, configMissing:['模型 API Key']}, true, 'key'],
  ['backend_room', {envReady:true, hasDeepseek:true, hasRoom:true, configMissing:['直播间']}, true, 'room'],
]) {
  tests[`guide_missing_${name}_redirects_without_scrolling`] = async h => {
    h.bind(); h.ctx.guideFlags = flags;
    h.run("Object.assign(state, guideFlags); activateGuideStep('host', false);");
    const starts = []; h.api.start_host = async mode => { starts.push(mode); return {ok:false, needsConfig:true, message:'fixture missing configuration'}; };
    resetGuideObservations(h); await h.$('btnPrimary').emit('click');
    assert.deepEqual(starts, backend ? ['live'] : []);
    assert.ok(h.logs.some(x => x.tone === 'bad'), 'missing configuration still reports a failure');
    assertGuideStep(h, key);
    if (key === 'key' || key === 'room') {
      assert.equal(h.doc.activeElement.id, key === 'key' ? 'guideDeepseekKey' : 'guideDouyinRoom');
    }
    assertGuideDoesNotScroll(h);
  };
}
tests.guide_background_render_preserves_scroll_and_focus = async h => {
  h.bind(); h.$('btnRefresh').focus();
  for (const [items, key] of [
    [{}, 'env'],
    [{python:{ok:true}, packages:{ok:true}}, 'key'],
    [{python:{ok:true}, packages:{ok:true}, config:{hasDeepseek:true}}, 'obs'],
    [{python:{ok:true}, packages:{ok:true}, config:{hasDeepseek:true}, obs:{ok:true, text:'fixture OBS'}, obsScene:{ok:true}}, 'host'],
  ]) {
    h.ctx.guideCheck = {items}; resetGuideObservations(h); h.run('renderGuide(guideCheck);');
    assertGuideStep(h, key); assertGuideDoesNotScroll(h);
    assert.equal(h.doc.focusCalls.length, 0); assert.equal(h.doc.activeElement, h.$('btnRefresh'));
  }
  await h.doc.querySelector('[data-guide-step="room"]').emit('click');
  resetGuideObservations(h); h.run('renderGuide(guideCheck);');
  assertGuideStep(h, 'room'); assertGuideDoesNotScroll(h);
  assert.equal(h.doc.focusCalls.length, 0); assert.equal(h.doc.activeElement, h.$('guideDouyinRoom'));
};
tests.env_tabs_reveal_network_without_scrolling = async h => {
  h.bind(); h.run("activateGuideStep('host', false);"); resetGuideObservations(h);
  await h.doc.querySelector('.env-tab[data-env-section="network"]').emit('click');
  assert.equal(h.$('envSectionGuide').hidden, true);
  assert.equal(h.$('envSectionNetwork').hidden, false);
  assert.equal(h.$('envTabNetwork').getAttribute('aria-selected'), 'true');
  assert.equal(h.$('envNetwork').classList.contains('is-flash'), false, 'tab switch is not a scroll jump');
  assert.equal(h.doc.scrollCalls.length, 0, 'tabs swap panels instead of scrolling the page');
};

tests.env_tabs_keyboard_arrow_wrap_home_end = async h => {
  h.bind();
  const tabs = [...h.doc.querySelectorAll('.env-tab[data-env-section]')];
  const key = async (index, name) => {
    await tabs[index].emit('keydown', { key: name, preventDefault() {} });
    assert.equal(h.run('envSection'), tabs.find(x => x.getAttribute('aria-selected') === 'true').dataset.envSection);
    assert.equal(h.doc.activeElement, tabs.find(x => x.getAttribute('aria-selected') === 'true'));
  };
  await key(3, 'ArrowRight');
  await key(0, 'ArrowLeft');
  await key(1, 'Home');
  await key(0, 'End');
};
tests.endpoint_text_fields_match_shared_input_style = async h => {
  h.render(h.settings([endpoint]));
  for (const key of ['baseUrl', 'model']) {
    const input = h.doc.querySelector(`[data-ep="${key}"]`);
    assert.equal(input.type, 'text', `${key} must match the shared text-input style`);
  }
  assert.equal(h.doc.querySelector('[data-ep="apiKey"]').type, 'password');
};
tests.endpoint_keeps_key_after_add_delete = async h => {
  h.render(h.settings([endpoint])); await h.$('epAdd').emit('click');
  const rows = h.doc.querySelectorAll('.ep-row'); await rows[1].querySelector('[data-ep-del]').emit('click');
  let sent; h.api.save_env_config = async data => { sent = data; return {ok: false}; };
  await h.run('saveSettings()');
  assert.ok(sent, 'saving existing endpoint with blank key must reach backend');
  assert.equal(sent.endpoints[0].id, endpoint.id); assert.equal(sent.endpoints[0].apiKey, '');
  assert.ok(!h.logs.some(x => x.text.includes('还没填 API Key')));
};
tests.new_endpoint_requires_key_despite_placeholder = async h => {
  h.render(h.settings([{...endpoint, id: '', apiKeySet: false}]));
  h.doc.querySelector('[data-ep="apiKey"]').placeholder = '已设置'; let writes = 0;
  h.api.save_env_config = async () => { writes++; return {ok: false}; }; await h.run('saveSettings()');
  assert.equal(writes, 0); assert.ok(h.logs.some(x => x.text.includes('还没填 API Key')));
};
tests.new_endpoint_payload_has_blank_id = async h => {
  h.render(h.settings([{...endpoint, id: '', apiKeySet: false}])); h.doc.querySelector('[data-ep="apiKey"]').value = 'new-key';
  let sent; h.api.save_env_config = async data => { sent = data; return {ok: false}; }; await h.run('saveSettings()');
  assert.equal(sent.endpoints[0].id, ''); assert.equal(sent.endpoints[0].apiKey, 'new-key');
};
tests.env_read_failure_keeps_save_disabled = async h => {
  h.api.get_env_text = async () => ({ok: false, message: 'denied'}); let writes = 0; h.api.save_env_text = async () => { writes++; return {ok: false}; };
  await h.run('openEnvEditor()'); assert.equal(h.$('envEditorSave').disabled, true);
  await h.run('saveEnvEditor()'); assert.equal(writes, 0); assert.match(h.$('envEditorStatus').textContent, /读取失败/);
};
tests.env_read_success_allows_save = async h => {
  h.api.get_env_text = async () => ({ok: true, text: 'KEY=secret', missing: []}); await h.run('openEnvEditor()');
  assert.equal(h.$('envEditorSave').disabled, false); assert.equal(h.$('envEditorText').value, 'KEY=secret');
};
tests.persona_late_response_preserves_edit = async h => {
  const d = deferred(); h.api.get_persona = () => d.promise; const p = h.run('loadPersona()'); h.$('personaText').value = 'new draft';
  await h.$('personaText').emit('input'); d.resolve({ok: true, text: 'old server', exists: true}); await p;
  assert.equal(h.$('personaText').value, 'new draft');
};
tests.persona_newest_request_wins = async h => {
  const a = deferred(), b = deferred(); let n = 0; h.api.get_persona = () => ++n === 1 ? a.promise : b.promise;
  const pa = h.run('loadPersona()'), pb = h.run('loadPersona()'); b.resolve({ok: true, text: 'newer'}); await pb; a.resolve({ok: true, text: 'older'}); await pa;
  assert.equal(h.$('personaText').value, 'newer');
};
tests.settings_late_response_preserves_edit = async h => {
  h.render(); const d = deferred(); h.api.get_env_config = () => d.promise; const p = h.run('loadSettings(true)');
  h.$('set-env-ROOM').value = 'draft'; await h.$('set-env-ROOM').emit('input'); d.resolve(h.settings([], 'old')); await p;
  assert.equal(h.$('set-env-ROOM').value, 'draft');
};
tests.settings_dirty_reload_can_cancel = async h => {
  h.render(); h.$('set-env-ROOM').value = 'draft'; let reads = 0; h.api.get_env_config = async () => { reads++; return h.settings(); };
  h.ctx.window.confirm = text => { h.confirmations.push(text); return false; }; await h.run('loadSettings(true)');
  assert.equal(reads, 0); assert.equal(h.$('set-env-ROOM').value, 'draft'); assert.ok(h.confirmations.length);
};
tests.settings_actions_are_outside_persona = async h => {
  assert.ok(!h.$('btnSaveSettings').closest('#settingsEditor'), 'settings actions must not be constrained by the persona container');
  assert.equal(h.$('btnSaveSettings').closest('#panel-settings').id, 'panel-settings');
};
tests.obs_presets_fit_canvas = async h => {
  for (const name of ['standard', 'right', 'fullscreen', 'minimal', 'portrait']) {
    h.ctx.name = name; h.run('selectObsPreset(name)'); assert.equal(h.run('validateObsForm(readObsForm())'), '', name + ' must be saveable');
  }
};
tests.obs_inputs_have_independent_names = async h => {
  const fields = h.$('obsCustom').querySelectorAll('input[type="number"]'); const names = fields.map(e => e.getAttribute('aria-label'));
  assert.equal(names.length, 25); assert.ok(names.every(Boolean), 'every coordinate/delay needs its own accessible name'); assert.equal(new Set(names).size, names.length);
};
tests.obs_forced_response_preserves_edit = async h => {
  h.run("selectObsPreset('portrait')"); const d = deferred(); h.api.get_obs_config = () => d.promise; const p = h.run('loadObs(true)');
  h.$('ogL').value = '31'; h.run('markObsCustom()'); d.resolve({ok: true, obs: {canvas: {width: 1920, height: 1080}}}); await p;
  assert.equal(h.$('ogL').value, '31'); assert.equal(h.$('obsCanvas').value, '1080x1920');
};
tests.obs_dirty_refresh_can_cancel = async h => {
  h.run("selectObsPreset('portrait')"); let reads = 0; h.api.get_obs_config = async () => { reads++; return {ok: false}; };
  h.ctx.window.confirm = () => false; await h.run('loadObs(true)'); assert.equal(reads, 0);
};
tests.obs_save_only_explains_regenerate = async h => {
  h.run("selectObsPreset('portrait')"); h.api.save_obs_config = async () => ({ok: true, hostRunning: true});
  h.api.get_obs_config = async () => ({ok: true, obs: h.run('readObsForm()')}); await h.run('saveObs(false)');
  assert.match(h.$('obsHint').textContent, /应用并生成场景/); assert.match(h.$('obsHint').textContent, /OBS|场景/);
};
tests.plugins_newest_list_wins = async h => {
  const a = deferred(), b = deferred(); let n = 0; h.api.list_plugins = () => ++n === 1 ? a.promise : b.promise;
  const pa = h.run('loadPlugins()'), pb = h.run('loadPlugins()');
  b.resolve({ok: true, items: [{id: 'new', name: 'new plugin'}]}); await pb;
  a.resolve({ok: true, items: [{id: 'old', name: 'old plugin'}]}); await pa;
  assert.match(h.$('pluginGrid').textContent, /new plugin/); assert.doesNotMatch(h.$('pluginGrid').textContent, /old plugin/);
};
tests.plugins_source_draft_survives_blur = async h => {
  h.$('pluginSource').value = 'before'; const d = deferred(); h.api.list_plugins = () => d.promise; const p = h.run('loadPlugins()');
  h.$('pluginSource').value = 'draft source'; await h.$('pluginSource').emit('input'); h.$('btnPluginRefresh').focus(); d.resolve({ok: true, items: [], remoteSource: 'server source'}); await p;
  assert.equal(h.$('pluginSource').value, 'draft source');
};
tests.plugin_action_syncs_adapter_options_without_losing_game_draft = async h => {
  h.ctx.games = {ok: true, active: 'g1', games: [{id: 'g1', name: 'saved game', kind: 'old', baseUrl: 'local', note: ''}], kinds: {old: 'Old'}};
  h.run('gamesCache = games; renderGames(games)'); h.doc.querySelector('[data-g="name"]').value = 'draft game';
  h.api.get_games = async () => ({ok: true, games: [], kinds: {old: 'Old', added: 'New adapter'}, gameKinds: {added: {name: 'New adapter'}}});
  h.api.set_plugin_enabled = async () => ({ok: true}); await h.run("runPluginAction({id:'p', name:'plugin'}, 'enable')");
  assert.equal(h.doc.querySelector('[data-g="name"]').value, 'draft game');
  assert.ok(h.doc.querySelector('[data-g="kind"]').options.some(x => x.value === 'added'));
};
tests.env_modal_returns_focus_and_traps_tab = async h => {
  h.bind(); h.$('btnEditEnv').focus(); h.api.get_env_text = async () => ({ok: true, text: 'KEY=x'}); await h.run('openEnvEditor()');
  h.$('envEditorSave').focus(); const ev = await h.$('envEditorSave').emit('keydown', {key: 'Tab'});
  assert.equal(h.doc.activeElement.id, 'envEditorClose'); assert.equal(ev.defaultPrevented, true);
  await h.doc.activeElement.emit('keydown', {key: 'Tab', shiftKey: true}); assert.equal(h.doc.activeElement.id, 'envEditorSave');
  await h.doc.activeElement.emit('keydown', {key: 'Escape'}); assert.equal(h.$('envEditor').hidden, true); assert.equal(h.doc.activeElement.id, 'btnEditEnv');
};
tests.plugin_modal_refresh_keeps_original_focus_return = async h => {
  h.bind(); h.$('btnPluginRefresh').focus(); h.run("openPluginDetail({id:'p', name:'plugin', installed:true})");
  const last = h.$('pdActions').children.at(-1); last.focus(); await last.emit('keydown', {key: 'Tab'}); assert.equal(h.doc.activeElement.id, 'pdClose');
  h.run("openPluginDetail({id:'p', name:'plugin', installed:true}); closePluginDetail();"); assert.equal(h.doc.activeElement.id, 'btnPluginRefresh');
};
tests.stop_and_restart_refresh_after_unlock = async h => {
  h.run('renderCheck = d => { document.getElementById("statusText").textContent = d.status; }; loadAvatarPacks = loadNetwork = loadObs = async () => {};');
  h.api.check = async () => ({status: 'fresh'}); h.api.stop_host = h.api.restart_host = async () => ({ok: true});
  await h.run('stopHostAction()'); await tick(); assert.equal(h.$('statusText').textContent, 'fresh', 'stop refresh');
  h.$('statusText').textContent = 'stale'; await h.run('restartHostAction()'); await tick(); assert.equal(h.$('statusText').textContent, 'fresh', 'restart refresh');
};
tests.game_start_respects_global_busy = async h => {
  h.run('toolBusy = true; renderGameEnvironment({hostRunning:false, games:[], game:{kind:"other"}, plugin:{}})');
  let starts = 0; h.api.start_host = async () => { starts++; return {ok: true}; };
  const button = h.$('gameEnvGrid').querySelector('[data-env-card="host"] button'); await button.emit('click'); assert.equal(starts, 0);
};
tests.plugin_cleanup_remains_exclusive = async h => {
  const list = deferred(), adapters = deferred(); let actions = 0;
  h.api.list_plugins = () => list.promise; h.api.get_games = () => adapters.promise;
  h.api.set_plugin_enabled = async () => { actions++; return {ok: true}; };
  const pending = h.run("runPluginAction({id:'p', name:'plugin'}, 'enable')"); await tick();
  void h.run("runPluginAction({id:'p', name:'plugin'}, 'disable')"); await tick();
  assert.equal(actions, 1, 'second action must stay blocked during list reload');
  list.resolve({ok:true, items:[{id:'p', name:'plugin', installed:true}]}); await tick();
  void h.run("runPluginAction({id:'p', name:'plugin'}, 'disable')"); await tick();
  assert.equal(actions, 1, 'second action must stay blocked during adapter synchronization');
  adapters.resolve({ok:true, games:[], kinds:{}}); await pending;
  assert.ok(h.$('pluginGrid').querySelectorAll('button').every(b => !b.disabled));
};
tests.settings_loading_disables_save_until_result = async h => {
  h.render(); const d = deferred(); h.api.get_env_config = () => d.promise;
  const pending = h.run('loadSettings(true)'); assert.equal(h.$('btnSaveSettings').disabled, true);
  d.resolve({ok:false}); await pending; assert.equal(h.$('btnSaveSettings').disabled, true);
};
tests.empty_env_save_can_be_cancelled = async h => {
  h.api.get_env_text = async () => ({ok:true, text:'KEY=secret'}); await h.run('openEnvEditor()');
  h.$('envEditorText').value = ''; h.ctx.window.confirm = () => false; let writes = 0;
  h.api.save_env_text = async () => { writes++; return {ok:false}; }; await h.run('saveEnvEditor()');
  assert.equal(writes, 0); assert.equal(h.$('envEditor').hidden, false);
};
tests.persona_save_resets_dirty_baseline = async h => {
  h.$('personaText').value = 'new persona'; h.api.get_persona = async () => ({ok:true, text:'old'});
  h.api.save_persona = async () => ({ok:true}); await h.run('savePersona()');
  h.api.get_env_config = async () => h.settings(); await h.run('loadSettings(true)');
  assert.equal(h.confirmations.length, 0, 'a saved persona is not an unsaved draft');
};
function obsFlow(h, options = {}) {
  h.bind(); h.run("selectObsPreset('portrait'); obsDirty = false; obsReadReady = true; obsReadAttempted = true; setObsReadBusy(false);");
  const calls = [];
  h.api.get_obs_config = async () => ({ok:true, obs:h.run('readObsForm()'),
    sceneExists:true, profileExists:true, sceneReady:false, obsRunning:false, ...options});
  h.api.save_obs_config = async () => { calls.push('save'); return {ok:true, obsRunning:false}; };
  h.api.make_obs_scene = async () => { calls.push('generate'); options.sceneReady = true; return {ok:true}; };
  h.api.open_obs = async () => { calls.push('open'); return {ok:true, message:'正在打开 OBS'}; };
  return calls;
}
tests.obs_open_applies_before_launch = async h => {
  const calls = obsFlow(h); await h.$('btnObsOpen').emit('click');
  assert.deepEqual(calls, ['save', 'generate', 'open']);
};
tests.obs_open_stops_on_save_or_generation_failure = async h => {
  const calls = obsFlow(h);
  h.api.save_obs_config = async () => { calls.push('save'); return {ok:false, message:'save failed'}; };
  await h.$('btnObsOpen').emit('click'); assert.deepEqual(calls, ['save']);
  calls.length = 0;
  h.api.save_obs_config = async () => { calls.push('save'); return {ok:true}; };
  h.api.make_obs_scene = async () => { calls.push('generate'); return {ok:false, message:'generation failed'}; };
  await h.$('btnObsOpen').emit('click'); assert.deepEqual(calls, ['save', 'generate']);
  assert.equal(h.$('btnObsOpen').disabled, false);
};
tests.obs_open_validates_layout_and_read_errors = async h => {
  const calls = obsFlow(h); h.run('obsDirty = true;'); h.$('ogW').value = '3000';
  await h.$('btnObsOpen').emit('click'); assert.deepEqual(calls, []);
  h.run("selectObsPreset('portrait'); obsDirty = false;");
  h.api.get_obs_config = async () => ({ok:false, message:'read failed'});
  await h.$('btnObsOpen').emit('click'); assert.deepEqual(calls, []);
};
tests.obs_open_running_does_not_overwrite_or_relaunch = async h => {
  const calls = obsFlow(h, {obsRunning:true}); await h.$('btnObsOpen').emit('click');
  assert.deepEqual(calls, []); assert.match(h.$('obsHint').textContent, /退出 OBS/);
};
tests.obs_open_unchanged_scene_is_not_regenerated = async h => {
  const calls = obsFlow(h, {sceneReady:true}); await h.$('btnObsOpen').emit('click');
  assert.deepEqual(calls, ['open']);
};
tests.obs_open_dirty_scene_can_cancel_or_apply = async h => {
  const calls = obsFlow(h, {sceneReady:true}); h.run('markObsCustom();');
  h.ctx.window.confirm = () => false; await h.$('btnObsOpen').emit('click'); assert.deepEqual(calls, []);
  assert.equal(h.run('obsDirty'), true);
  h.ctx.window.confirm = () => true; await h.$('btnObsOpen').emit('click');
  assert.deepEqual(calls, ['save', 'generate', 'open']);
};
tests.obs_open_repeated_click_stays_exclusive_through_generation = async h => {
  const calls = obsFlow(h), pending = deferred();
  h.api.make_obs_scene = async () => { calls.push('generate'); await pending.promise; return {ok:true}; };
  const first = h.$('btnObsOpen').emit('click'); await tick();
  await h.$('btnObsOpen').emit('click'); assert.deepEqual(calls, ['save', 'generate']);
  pending.resolve(); await first; assert.deepEqual(calls, ['save', 'generate', 'open']);
  assert.equal(h.$('btnObsOpen').disabled, false); assert.equal(h.run('toolBusy || obsBusy'), false);
};
tests.obs_guide_uses_same_prepare_and_open_flow = async h => {
  const calls = obsFlow(h); await h.run('openObs()');
  assert.deepEqual(calls, ['save', 'generate', 'open']);
};
tests.obs_edit_clears_ready_summary = async h => {
  obsFlow(h, {sceneReady:true}); await h.run('loadObs()');
  h.run('markObsCustom();'); assert.match(h.$('obsSummaryDetail').textContent, /待应用|未应用/);
};
tests.obs_open_running_ready_does_not_request_restart = async h => {
  const calls = obsFlow(h, {sceneReady:true, obsRunning:true});
  const result = await h.run('openObsFromPage()');
  assert.deepEqual(calls, []); assert.equal(result.ok, true);
  assert.match(h.$('obsHint').textContent, /无需重复打开/);
  assert.doesNotMatch(h.$('obsHint').textContent, /退出|重启/);
};
tests.obs_invalid_save_does_not_discard_initial_load = async h => {
  h.bind(); const pending = deferred();
  const saved = h.run('OBS_PRESETS.portrait');
  h.api.get_obs_config = () => pending.promise;
  h.api.save_obs_config = async () => { throw new Error('invalid form must not save'); };
  const loading = h.run('loadObs()');
  assert.ok(h.run('validateObsForm(readObsForm())'));
  await h.$('btnObsSave').emit('click');
  pending.resolve({ok:true, obs:saved, sceneReady:true}); await loading;
  assert.equal(h.$('obsCanvas').value, '1080x1920');
};
tests.obs_readiness_does_not_trust_existing_files = async h => {
  obsFlow(h); await h.run('loadObs()');
  assert.match(h.$('obsSummaryDetail').textContent, /待应用/);
  assert.equal(h.$('obsSummaryDot').dataset.tone, 'warn');
};
tests.obs_open_is_exclusive_during_check_and_launch = async h => {
  const calls = obsFlow(h, {sceneReady:true}), check = deferred(), launch = deferred();
  const config = await h.api.get_obs_config();
  h.api.get_obs_config = () => check.promise;
  h.api.open_obs = async () => { calls.push('open'); await launch.promise; return {ok:true}; };
  const first = h.$('btnObsOpen').emit('click'); await tick();
  await h.run('openObs()'); assert.deepEqual(calls, []);
  check.resolve(config); await tick();
  await h.run('openObs()'); assert.deepEqual(calls, ['open']);
  assert.equal(h.$('btnGuideObsSecondary').disabled, true);
  launch.resolve(); await first; assert.equal(h.run('toolBusy || obsBusy'), false);
};
tests.obs_open_exceptions_release_all_controls = async () => {
  for (const phase of ['get_obs_config', 'save_obs_config', 'make_obs_scene', 'open_obs']) {
    const h = fixture(), calls = obsFlow(h);
    h.api[phase] = async () => { throw new Error('fixture ' + phase); };
    await h.$('btnObsOpen').emit('click');
    assert.equal(h.run('toolBusy || obsBusy'), false, phase);
    assert.equal(h.$('btnObsOpen').disabled, false, phase);
    assert.equal(h.$('btnGuideObsSecondary').disabled, false, phase);
    assert.match(h.$('obsHint').textContent, /fixture/);
    assert.ok(!calls.includes('open'), phase);
  }
};
tests.obs_guide_buttons_use_saved_layout_before_generation = async h => {
  const calls = obsFlow(h), saved = h.run('OBS_PRESETS.standard'); let payload;
  h.run('state.obsOk = true;');
  h.api.get_obs_config = async () => ({ok:true, obs:saved, obsRunning:false, sceneReady:false});
  h.api.save_obs_config = async data => { calls.push('save'); payload = data.obs; return {ok:true}; };
  await h.$('btnGuideObsSecondary').emit('click');
  assert.deepEqual(calls, ['save', 'generate', 'open']);
  assert.equal(JSON.stringify(payload.canvas), JSON.stringify(saved.canvas));
  calls.length = 0; await h.$('btnGuideObsAction').emit('click');
  assert.deepEqual(calls, ['save', 'generate']);
};
tests.obs_guide_remains_pending_with_local_draft = async h => {
  obsFlow(h); h.run('markObsCustom(); renderGuide({items:{obs:{ok:true},obsScene:{ok:true}}});');
  assert.equal(h.run('state.obsSceneOk'), false);
};
const samplePlugin = {id:'game-test', name:'Test adapter', type:'game', game:{kind:'ets2'}, installed:true, enabled:false, version:'2', installedVersion:'1', updateAvailable:true, builtin:true};
// Real PNG fixtures, including valid images exactly at the API's byte/dimension limits.
function pngChunk(type, data) {
  const chunk = Buffer.alloc(data.length + 12);
  chunk.writeUInt32BE(data.length); chunk.write(type, 4, 4, 'ascii'); data.copy(chunk, 8);
  let crc = 0xffffffff;
  for (const byte of chunk.subarray(4, -4)) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  }
  chunk.writeUInt32BE((crc ^ 0xffffffff) >>> 0, chunk.length - 4);
  return chunk;
}
function pngIconData(width = 1, height = 1, byteLength = 0) {
  const header = Buffer.alloc(13); header.writeUInt32BE(width); header.writeUInt32BE(height, 4);
  header[8] = 8; header[9] = 6;
  const chunks = [Buffer.from([137,80,78,71,13,10,26,10]), pngChunk('IHDR', header),
    pngChunk('IDAT', require('node:zlib').deflateSync(Buffer.alloc(height * (1 + width * 4))))];
  const end = pngChunk('IEND', Buffer.alloc(0));
  if (byteLength) {
    const text = Buffer.alloc(byteLength - Buffer.concat([...chunks, end]).length - 12, 65);
    text.write('note\0'); chunks.push(pngChunk('tEXt', text));
  }
  return 'data:image/png;base64,' + Buffer.concat([...chunks, end]).toString('base64');
}
function renderPluginIcons(h, item) {
  h.ctx.item = item; h.run('pluginItems=[item]; pluginListLoaded=true; renderPlugins(); openPluginDetail(item);');
  return [h.$('pluginGrid').querySelector('.plugin-icon'), h.$('pdIcon')];
}
tests.plugin_png_icons_render_in_cards_and_details = async h => {
  const iconData = pngIconData();
  h.api.list_plugins = async () => ({ok:true, items:[{...samplePlugin, icon:'icon.png', icon_data:iconData}]});
  await h.run('loadPlugins();'); h.run('openPluginDetail(pluginItems[0]);');
  for (const box of [h.$('pluginGrid').querySelector('.plugin-icon'), h.$('pdIcon')]) {
    const images = box.querySelectorAll('img'); assert.equal(images.length, 1, 'render a real img in each icon box');
    const image = images[0]; assert.equal(image.getAttribute('src'), iconData);
    assert.equal(image.getAttribute('alt'), '', 'icon is decorative beside the plugin name');
    assert.equal(box.getAttribute('aria-hidden'), 'true');
    assert.ok(!image.getAttribute('tabindex'), 'image must not become a keyboard stop');
    assert.equal(box.querySelectorAll('[onerror], script, svg, a').length, 0);
  }
  assert.equal(h.$('pdName').textContent, samplePlugin.name);
};
tests.plugin_icons_reject_unsafe_or_malformed_sources = async h => {
  const png = pngIconData(), svg = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>').toString('base64');
  for (const value of [undefined, null, false, 42, {}, [], '', 'icon.png', '../icon.png',
    'https://example.invalid/icon.png', '//example.invalid/icon.png', 'file:///C:/icon.png',
    'javascript:alert(1)', 'blob:https://example.invalid/icon', 'data:image/svg+xml;base64,' + svg,
    'data:text/html;base64,' + svg, 'data:image/png;base64,' + svg,
    'data:image/png;base64,!!!!', 'data:image/png;base64,', 'data:image/png;base64,iVBORw0KGgo=',
    png + '" onerror="alert(1)', png + '\n', ' ' + png, png.replace(';base64,', ';name=icon.png;base64,')]) {
    for (const box of renderPluginIcons(h, {...samplePlugin, icon:png, icon_data:value})) {
      assert.equal(box.querySelector('img'), null, 'unsafe icon_data must never create an image: ' + String(value).slice(0, 70));
      assert.equal(box.textContent, 'T'); assert.equal(box.children.length, 0);
    }
  }
};
tests.plugin_icons_enforce_png_byte_and_dimension_limits = async h => {
  for (const data of [pngIconData(512, 512), pngIconData(1, 1, 128 * 1024)]) {
    for (const box of renderPluginIcons(h, {...samplePlugin, icon_data:data})) {
      assert.equal(box.querySelector('img')?.getAttribute('src'), data, 'inclusive limits must render');
    }
  }
  const badSignature = Buffer.from(pngIconData().split(',')[1], 'base64'); badSignature[0] = 0;
  const badHeader = Buffer.from(pngIconData().split(',')[1], 'base64'); badHeader.write('IDAT', 12);
  for (const data of [pngIconData(513, 1), pngIconData(1, 513), pngIconData(0, 1), pngIconData(1, 0),
    pngIconData(1, 1, 128 * 1024 + 1), ...[badSignature, badHeader].map(b => 'data:image/png;base64,' + b.toString('base64'))]) {
    for (const box of renderPluginIcons(h, {...samplePlugin, icon_data:data})) {
      assert.equal(box.querySelector('img'), null, 'out-of-contract PNG must keep the fallback');
      assert.equal(box.textContent, 'T');
    }
  }
};
tests.plugin_icon_load_error_restores_letter_id_and_dot = async h => {
  for (const [fields, fallback] of [[{name:' 测试插件 ', id:'test'}, '测'], [{name:'', id:'legacy'}, 'l'], [{name:'', id:''}, '·']]) {
    for (const box of renderPluginIcons(h, {...samplePlugin, ...fields, icon_data:pngIconData()})) {
      const image = box.querySelector('img'); assert.ok(image, 'valid icon starts as an image');
      const focused = h.doc.activeElement; await image.emit('error');
      assert.equal(box.querySelector('img'), null); assert.equal(box.textContent, fallback);
      assert.equal(h.doc.activeElement, focused, 'load errors must not move focus');
      assert.equal(box.getAttribute('aria-hidden'), 'true');
    }
  }
};
tests.plugin_icon_refresh_ignores_stale_image_errors = async h => {
  renderPluginIcons(h, {...samplePlugin, icon_data:pngIconData()});
  const oldImage = h.$('pdIcon').querySelector('img'); assert.ok(oldImage);
  const nextData = pngIconData(2, 1);
  h.ctx.item = {...samplePlugin, id:'next', name:'Next plugin', icon_data:nextData}; h.run('openPluginDetail(item)');
  const nextImage = h.$('pdIcon').querySelector('img'); assert.ok(nextImage);
  await oldImage.emit('error'); assert.equal(h.$('pdIcon').querySelector('img'), nextImage);
  assert.equal(nextImage.getAttribute('src'), nextData);
  h.ctx.item = {...samplePlugin, name:'Legacy'}; h.run('openPluginDetail(item)');
  await nextImage.emit('error'); assert.equal(h.$('pdIcon').textContent, 'L');
};
tests.plugin_legacy_icons_keep_literal_fallback = async h => {
  for (const [fields, fallback] of [[{name:'旧插件'}, '旧'], [{name:'', id:'legacy'}, 'l'],
    [{name:'', id:''}, '·'], [{name:'<img src=x onerror=alert(1)>'}, '<']]) {
    for (const box of renderPluginIcons(h, {...samplePlugin, ...fields, icon:'icon.png'})) {
      assert.equal(box.textContent, fallback); assert.equal(box.children.length, 0);
    }
    assert.equal(h.$('pluginGrid').querySelector('img, script'), null);
    assert.equal(h.$('pdName').querySelector('img, script'), null);
  }
};
tests.plugin_icon_preserves_card_keyboard_click_and_focus = async h => {
  h.bind(); h.api.list_plugins = async () => ({ok:true, items:[{...samplePlugin, icon_data:pngIconData()}]});
  await h.run('loadPlugins()'); const card = h.$('pluginGrid').querySelector('.plugin-card');
  const image = card.querySelector('img'); assert.ok(image);
  for (const key of ['Enter', ' ']) {
    card.focus(); const event = await card.emit('keydown', {key});
    assert.equal(event.defaultPrevented, true); assert.equal(h.$('pluginDetail').hidden, false);
    await h.$('pdClose').emit('click'); assert.equal(h.doc.activeElement, card);
  }
  card.focus(); await image.emit('click'); assert.equal(h.$('pluginDetail').hidden, false);
  await h.$('pdClose').emit('click'); assert.equal(h.doc.activeElement, card);
  assert.equal(card.getAttribute('aria-label'), 'Test adapter，查看插件详情');
};
tests.plugins_failed_refresh_survives_search = async h => {
  h.api.list_plugins = async () => ({ok:true, items:[samplePlugin]}); await h.run('loadPlugins()');
  h.api.list_plugins = async () => ({ok:false, message:'catalog offline'}); await h.run('loadPlugins()');
  h.$('pluginSearch').value = 'missing'; h.run('renderPlugins()');
  assert.match(h.$('pluginListStatus').textContent, /catalog offline/);
  h.$('pluginSearch').value = ''; h.run('renderPlugins()'); assert.match(h.$('pluginGrid').textContent, /Test adapter/);
};
tests.plugins_initial_failure_is_not_empty_catalog = async h => {
  h.api.list_plugins = async () => null; await h.run('loadPlugins()'); h.run('renderPlugins()');
  assert.match(h.$('pluginListStatus').textContent, /失败|读不到/);
  assert.doesNotMatch(h.$('pluginGrid').textContent, /当前插件源里还没有插件/);
};
tests.plugins_search_id_kind_updates_and_reset = async h => {
  h.bind(); h.api.list_plugins = async () => ({ok:true, items:[samplePlugin]}); await h.run('loadPlugins()');
  for (const query of ['game-test', 'ets2']) { h.$('pluginSearch').value = query; h.run('renderPlugins()'); assert.match(h.$('pluginGrid').textContent, /Test adapter/); }
  assert.match(h.$('pluginGrid').textContent, /可更新/); assert.match(h.$('pluginGrid').textContent, /已停用/);
  h.$('pluginUpdatesOnly').checked = true; h.$('pluginSearch').value = 'missing'; h.run('renderPlugins()');
  await h.$('pluginGrid').querySelector('[data-plugin-reset]').emit('click');
  assert.equal(h.$('pluginSearch').value, ''); assert.equal(h.$('pluginUpdatesOnly').checked, false);
  assert.match(h.$('pluginCount').textContent, /1/);
};
tests.plugin_failure_without_message_never_reports_complete = async h => {
  h.api.set_plugin_enabled = async () => ({ok:false}); await h.run("runPluginAction({id:'p',name:'P'}, 'enable')");
  assert.match(h.$('pluginHint').textContent, /失败/); assert.equal(h.$('pluginHint').dataset.tone, 'bad');
  assert.ok(!h.logs.some(x => /完成/.test(x.text)));
};
tests.plugin_action_locks_detail_and_host_until_cleanup = async h => {
  h.ctx.item = samplePlugin; h.run('pluginItems=[item]; renderPlugins(); openPluginDetail(item);');
  const d = deferred(); h.api.set_plugin_enabled = () => d.promise; let restarts = 0; h.api.restart_host = async () => { restarts++; return {ok:true}; };
  const p = h.run("runPluginAction(item, 'enable')"); await tick();
  assert.ok(h.$('pdActions').querySelectorAll('[data-plugin-action]').every(x => x.disabled));
  assert.equal(h.$('pluginDetail').getAttribute('aria-busy'), 'true'); assert.match(h.$('pdStatus').textContent, /启用/);
  await h.run('restartHostAction()'); assert.equal(restarts, 0); assert.equal(h.run('toolBusy'), true);
  d.resolve({ok:false}); await p; assert.equal(h.run('toolBusy || pluginBusy'), false);
};
tests.plugin_respects_existing_tool_lock = async h => {
  let calls = 0; h.api.set_plugin_enabled = async () => { calls++; return {ok:true}; };
  h.run('toolBusy=true; setToolBusy(true);'); await h.run("runPluginAction({id:'p'}, 'enable')");
  assert.equal(calls, 0); assert.equal(h.$('btnChoosePluginSource').disabled, true);
};
tests.plugin_real_card_focus_restores_by_id_after_redraw = async h => {
  h.bind(); h.api.list_plugins = async () => ({ok:true, items:[samplePlugin]}); await h.run('loadPlugins()');
  const old = h.$('pluginGrid').querySelector('.plugin-card'); old.focus(); await old.emit('keydown', {key:'Enter'});
  h.api.set_plugin_enabled = async () => ({ok:true}); await h.run("runPluginAction(pluginItems[0], 'enable')");
  h.run('closePluginDetail()'); assert.notEqual(h.doc.activeElement, old);
  assert.equal(h.doc.activeElement.dataset.pluginId, samplePlugin.id); assert.equal(h.doc.activeElement.isConnected, true);
};
tests.plugin_runtime_and_candidate_compatibility_are_distinct = async h => {
  h.ctx.item = {...samplePlugin, enabled:true, runtimeStatus:'failed', runtimeError:'loader exploded', compatible:false, compatibilityReason:'apiVersion 99', installedCompatible:true};
  h.run('pluginItems=[item]; renderPlugins(); openPluginDetail(item)');
  assert.match(h.$('pluginGrid').textContent, /加载失败/); assert.match(h.$('pdFacts').textContent, /loader exploded|apiVersion 99/);
  assert.equal(h.$('pdActions').querySelector('[data-plugin-action="update"]').disabled, true);
  assert.equal(h.$('pdActions').querySelector('[data-plugin-action="disable"]').disabled, false);
  h.ctx.item = {...samplePlugin, enabled:true, runtimeStatus:'unknown'}; h.run('pluginItems=[item]; renderPlugins()');
  assert.doesNotMatch(h.$('pluginGrid').textContent, /已加载/);
};
tests.plugin_restart_notice_only_clears_after_success = async h => {
  h.api.list_plugins = async () => ({ok:true, items:[], restartRequired:true, hostRunning:true}); await h.run('loadPlugins()');
  assert.equal(h.$('pluginRestartNotice').hidden, false);
  h.$('pluginSearch').value = 'nothing'; h.run('renderPlugins()'); assert.equal(h.$('pluginRestartNotice').hidden, false);
  h.ctx.window.confirm = () => false; await h.run('restartHostAction()'); assert.equal(h.$('pluginRestartNotice').hidden, false);
  h.ctx.window.confirm = () => true; h.api.restart_host = async () => ({ok:false}); await h.run('restartHostAction()'); assert.equal(h.$('pluginRestartNotice').hidden, false);
  h.api.list_plugins = async () => ({ok:true, items:[], restartRequired:false}); h.api.restart_host = async () => ({ok:true});
  h.run('loadAvatarPacks=loadNetwork=loadObs=refresh=async()=>{}'); await h.run('restartHostAction()');
  assert.equal(h.$('pluginRestartNotice').hidden, true);
};
tests.plugin_local_source_picker_contract_and_cancel = async h => {
  h.bind(); let args, reads = 0; h.api.choose_plugin_source = async (...a) => { args=a; return {ok:false,cancelled:true}; };
  const before = h.$('pluginHint').textContent; await h.$('btnChoosePluginSource').emit('click'); assert.equal(args.length, 0);
  assert.equal(h.$('pluginHint').textContent, before);
  h.api.choose_plugin_source = async () => ({ok:true}); h.api.list_plugins = async () => ({ok:true,items:[],sourceKind:'local',localSource:'C:/market',remoteSource:''});
  await h.$('btnChoosePluginSource').emit('click'); assert.match(h.$('pluginSourceHint').textContent, /C:\/market/);
  h.api.refresh_local_plugin_source = async () => { reads++; return {ok:false}; }; await h.$('btnRefreshLocalPluginSource').emit('click');
  assert.equal(reads, 1); assert.match(h.$('pluginHint').textContent, /失败/);
};
tests.plugin_details_only_game_has_settings_route = async h => {
  h.ctx.item=samplePlugin; h.run('openPluginDetail(item)'); const link=h.$('pdSettings').querySelector('button'); assert.ok(link);
  await link.emit('click'); assert.equal(h.$('pluginDetail').hidden,true); assert.equal(h.$('panel-games').classList.contains('is-active'),true);
  h.run("openPluginDetail({id:'x',type:'python',installed:true})"); assert.equal(h.$('pdSettings').querySelector('button'),null);
};
tests.plugin_list_busy_and_malformed_response_stay_trustworthy = async h => {
  const d = deferred(); h.api.list_plugins=()=>d.promise; const p=h.run('loadPlugins()');
  assert.equal(h.$('pluginGrid').getAttribute('aria-busy'),'true'); d.resolve({ok:true,items:'bad'}); await p;
  assert.match(h.$('pluginListStatus').textContent,/失败|无效/); assert.equal(h.$('pluginGrid').getAttribute('aria-busy'),'false');
};
tests.obs_header_starts_disabled = async h => {
  assert.equal(h.$('btnObsOpen').disabled, true);
  assert.equal(h.$('btnObsRefresh').disabled, true);
};
tests.obs_header_blocks_actions_until_read_completes = async h => {
  const calls = obsFlow(h), pending = deferred(); let reads = 0;
  const config = await h.api.get_obs_config();
  h.api.get_obs_config = () => { reads++; return pending.promise; };
  const loading = h.run('loadObs()');
  assert.equal(h.$('btnObsOpen').disabled, true);
  assert.equal(h.$('btnObsRefresh').disabled, true);
  await h.$('btnObsRefresh').emit('click');
  await h.run('openObsFromPage()');
  assert.equal(reads, 1); assert.deepEqual(calls, []);
  pending.resolve(config); await loading;
  assert.equal(h.$('btnObsOpen').disabled, false);
  assert.equal(h.$('btnObsRefresh').disabled, false);
};
tests.obs_header_recovers_after_failed_read = async () => {
  for (const rejects of [false, true]) {
    const h = fixture(); obsFlow(h); const pending = deferred();
    h.api.get_obs_config = () => pending.promise;
    const loading = h.run('loadObs()');
    assert.equal(h.$('btnObsRefresh').disabled, true);
    if (rejects) pending.reject(new Error('fixture read failure'));
    else pending.resolve({ok:false, message:'fixture read failure'});
    await loading;
    assert.equal(h.$('btnObsRefresh').disabled, false);
    assert.equal(h.run('obsLoading'), false);
    assert.match(h.$('obsSummaryState').textContent, /失败/);
  }
};
tests.obs_header_duplicate_reads_keep_lock_until_completion = async h => {
  obsFlow(h); const pending = deferred();
  const config = await h.api.get_obs_config(); let reads = 0;
  h.api.get_obs_config = () => { reads++; return pending.promise; };
  const loading = h.run('loadObs()'); await h.run('loadObs(true)');
  h.run('setObsBusy(false); setToolBusy(false);');
  assert.equal(reads, 1, 'duplicate reads must remain single-flight');
  assert.equal(h.$('btnObsOpen').disabled, true);
  assert.equal(h.$('btnObsRefresh').disabled, true);
  pending.resolve(config); await loading;
  assert.equal(h.$('btnObsOpen').disabled, false);
  assert.equal(h.$('btnObsRefresh').disabled, false);
};
tests.obs_header_read_completion_keeps_action_lock = async h => {
  obsFlow(h); const pending = deferred(); const config = await h.api.get_obs_config();
  h.api.get_obs_config = () => pending.promise; const loading = h.run('loadObs()');
  h.run('obsBusy = true; setObsBusy(true);'); pending.resolve(config); await loading;
  assert.equal(h.$('btnObsOpen').disabled, true);
  assert.equal(h.$('btnObsRefresh').disabled, true);
  h.run('obsBusy = false; setObsBusy(false);');
  assert.equal(h.$('btnObsRefresh').disabled, false);
};
tests.obs_operations_wait_for_stale_read_then_refresh = async h => {
  for (const operation of ['save', 'generate']) {
    for (const rejectOld of [false, true]) {
      const x = fixture(); obsFlow(x); const config = await x.api.get_obs_config();
      const oldRead = deferred(), freshRead = deferred(); let reads = 0;
      x.api.get_obs_config = () => {
        reads++;
        if (reads === 1) return oldRead.promise;
        if (operation === 'generate' && reads === 2) return Promise.resolve(config);
        return freshRead.promise;
      };
      x.api.save_obs_config = async () => ({ok:true, obsRunning:false});
      x.api.make_obs_scene = async () => ({ok:true});
      const stale = x.run('loadObs()');
      const action = x.run(operation === 'save' ? 'saveObs(false, false)' : 'saveObs(true, false)');
      await tick();
      assert.equal(x.$('btnObsOpen').disabled, true, `${operation}: action keeps controls locked`);
      assert.equal(x.$('btnObsRefresh').disabled, true, `${operation}: refresh stays locked`);
      oldRead[rejectOld ? 'reject' : 'resolve'](rejectOld ? new Error('stale read failure') : config);
      await tick(); await stale;
      assert.equal(reads, operation === 'save' ? 2 : 3, `${operation}: a fresh post-action read starts`);
      assert.equal(x.run('obsBusy && toolBusy && obsLoading'), true, `${operation}: locks remain held during refresh`);
      assert.equal(x.$('btnObsOpen').disabled, true, `${operation}: opening stays disabled during refresh`);
      assert.equal(x.$('btnObsRefresh').disabled, true, `${operation}: detection stays disabled during refresh`);
      freshRead.resolve({...config, sceneReady:true});
      await action;
      assert.equal(x.run('state.obsSceneOk'), true, `${operation}: refreshed scene state is current`);
      assert.equal(x.$('btnObsOpen').disabled, false, `${operation}: controls unlock after refresh`);
      assert.equal(x.$('btnObsRefresh').disabled, false, `${operation}: refresh unlocks after refresh`);
    }
  }
};
function renderSettingsSections(h) {
  h.ctx.sectionEnv = {ok:true, endpoints:[], groups:[
    {id:'ai',label:'主播 AI'}, {id:'tts',label:'语音'},
    {id:'live',label:'直播间'}, {id:'media',label:'生成模型'}]};
  h.run('setSettingsEditorVisible(true);');
  h.run('renderSettingsBody(sectionEnv);');
}
tests.settings_navigation_targets_sections_without_reloading_drafts = async h => {
  renderSettingsSections(h);
  const buttons = h.$('settingsNav').querySelectorAll('button');
  // 4 个 env 组 + 人格
  assert.equal(buttons.length, 5); assert.equal(h.$('settingsNav').hidden, false);
  h.$('personaText').value = 'unsaved persona'; let reads = 0;
  h.api.get_env_config = async () => { reads++; return {ok:false}; };
  for (const button of buttons) {
    const target = h.$(button.getAttribute('aria-controls')); assert.ok(target);
    let scrolls = 0; target.scrollIntoView = () => { scrolls++; };
    await button.emit('click');
    assert.equal(scrolls, 1); assert.equal(h.doc.activeElement, target);
    assert.equal(button.getAttribute('aria-current'), 'location');
    assert.equal(buttons.filter(x => x.getAttribute('aria-current') === 'location').length, 1);
  }
  assert.equal(reads, 0); assert.equal(h.$('personaText').value, 'unsaved persona');
};
tests.settings_navigation_only_lists_available_groups = async h => {
  renderSettingsSections(h);
  assert.equal(h.$('settingsNav').querySelectorAll('button').length, 5);
  h.run('settingsCache = null; settingsOriginalSignature = null; personaOriginal = document.getElementById("personaText").value;');
  h.api.get_env_config = async () => ({ok:false}); await h.run('loadSettings(true)');
  assert.equal(h.$('settingsNav').hidden, true);
  assert.equal(h.$('settingsNav').querySelectorAll('button').length, 0);
};
tests.tts_preview_uses_rounded_control_style = async h => {
  renderSettingsSections(h);
  assert.ok(h.$('ttsText').closest('.tts-preview-row'));
  assert.equal(h.$('ttsText').getAttribute('aria-label'), '试听文本');
  const css = fs.readFileSync(root + '/launcher_ui/app.css', 'utf8');
  assert.match(css, /\.tts-preview-row\s+input\[type="text"\]\s*\{[^}]*border-radius:\s*var\(--r-m\)/);
};
tests.broken_plugin_keeps_recovery_actions_but_blocks_execution = async h => {
  h.ctx.item={...samplePlugin,installedBroken:true,installedCompatible:false,runtimeStatus:'failed',runtimeError:'插件文件缺失'};
  h.run('pluginItems=[item]; pluginListLoaded=true; renderPlugins(); openPluginDetail(item);');
  assert.match(h.$('pdFacts').textContent,/插件文件缺失/);
  assert.equal(h.$('pdActions').querySelector('[data-plugin-action="enable"]').disabled,true);
  assert.equal(h.$('pdActions').querySelector('[data-plugin-action="uninstall"]').disabled,false);
};
tests.theme_uses_readable_button_foreground_for_light_and_dark_accents = async h => {
  const colors={}; h.doc.documentElement=h.doc.querySelector('html');
  h.doc.documentElement.style.setProperty=(key,value)=>{colors[key]=value;};
  h.doc.documentElement.style.removeProperty=key=>{delete colors[key];};
  h.run('applyLauncherTheme({tokens:{accent:"#ffffff",ok:"#000000"}})');
  assert.equal(colors['--on-accent'],'#000000'); assert.equal(colors['--on-ok'],'#ffffff');
  h.run('applyLauncherTheme({tokens:{accent:"#000000",ok:"#ffffff"}})');
  assert.equal(colors['--on-accent'],'#ffffff'); assert.equal(colors['--on-ok'],'#000000');
};
tests.game_form_preserves_disabled_state_and_uses_adapter_address = async h => {
  h.ctx.env={active:'mc',games:[{id:'mc',name:'MC',kind:'minecraft',baseUrl:'',enabled:false}],kinds:{minecraft:'Minecraft'},gameKinds:{minecraft:{defaultBaseUrl:'minecraft://127.0.0.1:25565'}}};
  h.run('gamesCache=env; renderGames(env)');
  const card=h.doc.querySelector('.game-card');
  assert.equal(card.querySelector('[data-g="enabled"]').checked,false);
  assert.equal(card.querySelector('[data-g="baseUrl"]').placeholder,'minecraft://127.0.0.1:25565');
  assert.equal(h.run('readGamesFromDom().games[0].enabled'),false);
};
tests.game_diagnostics_distinguish_demo_stale_and_task_running = async h => {
  h.ctx.env={game:{id:'mc',name:'MC',kind:'minecraft'},games:[],plugin:{name:'Minecraft',enabled:true},hostRunning:true,diagnostics:{kind:'minecraft',reader_status:'running',status:'stale',demo:false,online:false},runtimeKnown:true};
  h.run('renderGameEnvironment(env)');
  assert.match(h.$('gameRuntimeCard').textContent,/过期/);
  assert.doesNotMatch(h.$('gameRuntimeCard').textContent,/已连接/);
  h.run('updateGameDiagnostics({kind:"minecraft",demo:true,reader_status:"running"})');
  assert.match(h.$('gameRuntimeCard').textContent,/演示/);
  assert.match(h.$('gameEnvGrid').textContent,/服务端/);
};
tests.game_environment_newest_response_wins = async h => {
  const first=deferred(), second=deferred(); let reads=0;
  h.api.get_game_environment=()=>++reads===1?first.promise:second.promise;
  const a=h.run('loadGameEnvironment()'), b=h.run('loadGameEnvironment()');
  second.resolve({ok:true,game:{name:'new'},games:[],plugin:{}}); await b;
  first.resolve({ok:true,game:{name:'old'},games:[],plugin:{}}); await a;
  assert.equal(h.$('gameHeroTitle').textContent,'new');
};
tests.theme_application_only_sets_validated_colors_and_keeps_settings_drafts = async h => {
  h.render(h.settings([], 'draft-room')); h.$('personaText').value = 'unsaved persona';
  const fields = h.$('settingsBody').querySelectorAll('input'); if (fields[0]) fields[0].value = 'unsaved-model';
  const sameBody = h.$('settingsBody').children[0]; const colors = {};
  h.doc.documentElement = h.doc.querySelector('html');
  h.doc.documentElement.style.setProperty = (key, value) => { colors[key] = value; };
  h.doc.documentElement.style.removeProperty = key => { delete colors[key]; };
  assert.equal(h.run('applyLauncherTheme({tokens:{accent:"#123456",surface:"#fafafa"}})'), true);
  assert.equal(colors['--accent'], '#123456');
  assert.equal(h.$('personaText').value, 'unsaved persona');
  assert.equal(h.$('settingsBody').children[0], sameBody);
  const before = JSON.stringify(colors);
  assert.equal(h.run('applyLauncherTheme({tokens:{accent:"red",font:"url(x)"}})'), false);
  assert.equal(JSON.stringify(colors), before);
};
tests.data_types_have_actions_without_python_dependencies = async h => {
  const theme = {...samplePlugin, type:'theme', installedType:'theme', runtimeStatus:'launcher', requirements:['candidate-only']};
  h.ctx.item = theme; h.run('pluginItems=[item]; pluginListLoaded=true; renderPlugins(); openPluginDetail(item);');
  assert.ok(h.$('pdActions').querySelector('[data-plugin-action="apply"]'));
  assert.equal(h.$('pdActions').querySelector('[data-plugin-action="deps"]'), null);
  assert.match(h.$('pluginGrid').textContent, /启动器可用/);
  assert.ok(h.$('pluginType').options.some(x => x.value === 'theme'));
  assert.ok(h.$('pluginType').options.some(x => x.value === 'startup'));
};
tests.startup_cancel_never_runs_and_busy_blocks_duplicate_clicks = async h => {
  h.ctx.item = {...samplePlugin, type:'startup', installedType:'startup', enabled:true};
  let runs=0, prepares=0;
  const d=deferred(); h.api.prepare_startup_plugin=()=>{prepares++; return d.promise;};
  h.api.run_startup_plugin=async(id,revision,confirmed)=>{if(confirmed) runs++; return {ok:true};};
  h.ctx.window.confirm=()=>false;
  const pending=h.run('runPluginAction(item,"startup")');
  await h.run('runPluginAction(item,"startup")'); assert.equal(prepares,1);
  d.resolve({ok:true,revision:'r1',steps:[{id:'host',label:'本地预览'}]}); await pending;
  assert.equal(runs,0); assert.equal(h.run('pluginBusy || toolBusy'),false);
};
const startupPlan = {ok:true,revision:'r-exact',steps:[
  {id:'host',label:'启动本地主播'}, {id:'obs',label:'打开 OBS'}, {id:'preview',label:'打开画面预览'}]};
function startupFeedbackFixture(h, plan = startupPlan) {
  h.ctx.item = {...samplePlugin, type:'startup', installedType:'startup', enabled:true};
  h.run('pluginItems=[item]; pluginListLoaded=true; renderPlugins(); openPluginDetail(item);');
  h.api.list_plugins = async () => ({ok:true,items:[h.ctx.item]});
  h.api.prepare_startup_plugin = async () => plan;
  h.run('appendLog = (text, tone) => { logs.push({text, tone}); window.appendLog(text, tone); };');
  for (const name of ['stop_host','restart_host','open_obs','open_preview','rollback_plugin']) {
    h.api[name] = async () => { throw Error('unexpected automatic action: ' + name); };
  }
}
function assertStartupFeedback(h, patterns, tone) {
  const text = h.$('pluginHint').textContent;
  for (const pattern of patterns) {
    assert.match(text, pattern);
    assert.ok(h.logs.some(line => pattern.test(line.text)), 'feedback must also reach the log: ' + pattern);
  }
  assert.equal(h.$('pdStatus').textContent, text, 'detail survives list refresh');
  assert.ok(h.$('pluginGrid').textContent.includes(text), 'card survives list refresh');
  assert.equal(h.$('pdStatus').dataset.tone, tone);
  assert.equal(h.$('pluginHint').dataset.tone, tone);
  assert.equal(h.$('pluginDetail').hidden, false);
  assert.equal(h.run('pluginBusy || toolBusy'), false);
  assert.equal(h.$('btnPluginRefresh').disabled, false);
  assert.equal(h.$('pluginDetail').getAttribute('aria-busy'), 'false');
  assert.equal(h.$('pdActions').querySelector('[data-plugin-action="startup"]').disabled, false);
  return text;
}
tests.startup_confirm_passes_exact_preview_revision_and_partial_failure = async h => {
  startupFeedbackFixture(h);
  let args; h.api.run_startup_plugin=async(...values)=>{args=values; return {
    ok:false,partial:true,completed:[{id:'host'}],failedStep:'obs',message:'OBS 场景生成失败'};};
  await h.run('runPluginAction(item,"startup")');
  assert.deepEqual(args,[samplePlugin.id,'r-exact',true]);
  assertStartupFeedback(h, [/OBS 场景生成失败/, /部分完成/, /已完成：[^\n]*启动本地主播/,
    /失败：[^\n]*打开 OBS/, /未执行：[^\n]*打开画面预览/, /已启动的程序.*保留/], 'bad');
  assert.match(h.confirmations[0],/启动本地主播/);
};
tests.startup_success_reports_only_this_plans_completed_steps = async h => {
  startupFeedbackFixture(h);
  h.api.run_startup_plugin = async () => ({ok:true,completed:[{id:'host'},{id:'obs'},{id:'preview'}],message:'启动预设已执行完成'});
  await h.run('runPluginAction(item,"startup")');
  const text = assertStartupFeedback(h, [/已完成：[^\n]*启动本地主播/, /已完成：[^\n]*打开 OBS/,
    /已完成：[^\n]*打开画面预览/], 'ok');
  assert.doesNotMatch(text, /失败：|未执行：|部分完成|日志：|需要配置/);
};
tests.startup_first_host_failure_keeps_diagnostics_as_text_without_started_claim = async h => {
  startupFeedbackFixture(h);
  const detail = '<img src=x onerror=alert(1)>模型接口缺失';
  h.api.run_startup_plugin = async () => ({ok:false,completed:[],partial:false,failedStep:'host',
    message:'主播启动失败',detail,logPath:'C:/logs/host.log',needsConfig:true});
  await h.run('runPluginAction(item,"startup")');
  const text = assertStartupFeedback(h, [/失败：[^\n]*启动本地主播/, /未执行：[^\n]*打开 OBS/,
    /未执行：[^\n]*打开画面预览/, /模型接口缺失/, /C:\/logs\/host.log/, /配置/], 'bad');
  assert.doesNotMatch(text, /已完成：|部分完成|已启动|程序.*保留/);
  assert.ok(text.includes(detail)); assert.ok(h.$('log').textContent.includes(detail));
  for (const id of ['pluginHint','pdStatus','pluginGrid','log']) assert.equal(h.$(id).querySelector('img[src="x"]'), null);
};
tests.startup_expired_confirmation_is_not_success_or_step_failure = async h => {
  startupFeedbackFixture(h);
  h.api.run_startup_plugin = async () => ({ok:false,needsConfirmation:true,message:'预设或设置已变化，请重新预览并确认'});
  await h.run('runPluginAction(item,"startup")');
  const text = assertStartupFeedback(h, [/重新预览并确认/, /未执行：[^\n]*启动本地主播/], 'warn');
  assert.doesNotMatch(text, /已完成：|失败：|已启动|程序.*保留/);
};
tests.startup_cancelled_dialog_revokes_only_and_ignores_success_reply = async h => {
  startupFeedbackFixture(h); h.ctx.window.confirm = () => false;
  const calls = []; h.api.run_startup_plugin = async (...args) => { calls.push(args); return {ok:true,message:'should not show success'}; };
  await h.run('runPluginAction(item,"startup")');
  assert.deepEqual(calls, [[samplePlugin.id,'r-exact',false]]);
  const text = assertStartupFeedback(h, [/已取消/, /未执行：[^\n]*启动本地主播/], '');
  assert.doesNotMatch(text, /should not show success|已完成：|失败：|已启动/);
};
tests.startup_invalid_step_response_does_not_become_success = async () => {
  for (const result of [null,[],{}, {ok:'true'}, {ok:true}, {ok:true,completed:[{id:'not-in-plan'}]}]) {
    const h = fixture(); startupFeedbackFixture(h); h.api.run_startup_plugin = async () => result;
    await h.run('runPluginAction(item,"startup")');
    const text = assertStartupFeedback(h, [/返回.*无效|响应.*无效/, /未执行：[^\n]*启动本地主播/], 'bad');
    assert.doesNotMatch(text, /已完成：|已启动|程序.*保留/);
  }
};
tests.startup_success_with_a_failed_step_is_rejected = async h => {
  startupFeedbackFixture(h);
  h.api.run_startup_plugin = async () => ({ok:true,completed:[{id:'host'},{id:'obs'},{id:'preview'}],
    failedStep:'foreign-step',message:'启动预设已执行完成'});
  await h.run('runPluginAction(item,"startup")');
  assertStartupFeedback(h, [/返回.*无效|响应.*无效/], 'bad');
};
tests.startup_unknown_completed_ids_cannot_claim_started_programs = async h => {
  startupFeedbackFixture(h);
  h.api.run_startup_plugin = async () => ({ok:false,partial:true,completed:[{id:'foreign',message:'spoofed completion'}],failedStep:'host',message:'主播启动失败'});
  await h.run('runPluginAction(item,"startup")');
  const text = assertStartupFeedback(h, [/失败：[^\n]*启动本地主播/, /未执行：[^\n]*打开 OBS/], 'bad');
  assert.doesNotMatch(text, /已完成：|已启动|程序.*保留|spoofed completion/);
};
tests.startup_transport_failures_and_refresh_failure_unlock_without_retry = async () => {
  for (const phase of ['prepare','run','cancel','refresh']) {
    const h = fixture(); startupFeedbackFixture(h); let prepares = 0; const runs = [];
    h.api.prepare_startup_plugin = async () => { prepares++; if (phase === 'prepare') throw Error('prepare unavailable'); return startupPlan; };
    h.ctx.window.confirm = () => phase !== 'cancel';
    h.api.run_startup_plugin = async (...args) => {
      runs.push(args); if (phase === 'run' || phase === 'cancel') throw Error(phase + ' unavailable');
      return {ok:false,partial:true,completed:[{id:'host'}],failedStep:'obs',message:'OBS 场景生成失败'};
    };
    if (phase === 'refresh') h.api.list_plugins = async () => { throw Error('refresh unavailable'); };
    await h.run('runPluginAction(item,"startup")');
    assert.equal(prepares, 1); assert.equal(runs.length, phase === 'prepare' ? 0 : 1);
    if (phase === 'cancel') assert.equal(runs[0][2], false);
    assert.equal(h.run('pluginBusy || toolBusy'), false); assert.equal(h.$('btnPluginRefresh').disabled, false);
    assert.notEqual(h.$('pdStatus').dataset.tone, 'ok');
    if (phase === 'refresh') assertStartupFeedback(h, [/已完成：[^\n]*启动本地主播/, /失败：[^\n]*打开 OBS/], 'bad');
  }
};
// Behavior tests use the agreed workspace hooks from the real index.html;
// the lightweight DOM deliberately makes no browser/layout assertions.
const gameData = () => ({ok:true, active:'one', games:[
  {id:'one',name:'First',kind:'ets2',baseUrl:'http://old-default',note:'one note',enabled:true},
  {id:'two',name:'Second',kind:'ets2',baseUrl:'http://custom',note:'two note',enabled:false},
  {id:'three',name:'Third',kind:'minecraft',baseUrl:'',note:'',enabled:true}],
  kinds:{ets2:'ETS2',minecraft:'Minecraft'}, gameKinds:{
    ets2:{name:'ETS2',pluginId:'p-ets2',enabled:true,defaultBaseUrl:'http://old-default'},
    minecraft:{name:'Minecraft',pluginId:'p-mc',enabled:true,defaultBaseUrl:'minecraft://localhost:25565'}}});
async function gameFlow(h, data = gameData()) {
  assert.equal(h.$('gameTabs')?.getAttribute('role'),'tablist','real index must expose gameTabs');
  assert.equal(h.$('gamePage')?.getAttribute('role'),'tabpanel','real index must expose gamePage');
  h.bind(); h.ctx.gameFixture=data;
  h.api.get_games=async()=>JSON.parse(JSON.stringify(data));
  h.api.get_game_environment=async()=>({ok:true, game:data.games.find(g=>g.id===data.active),games:data.games,
    plugin:data.gameKinds[data.games.find(g=>g.id===data.active)?.kind] || {},gameKinds:data.gameKinds,hostRunning:true,
    diagnostics:{kind:'ets2',online:true}});
  await h.run('loadGamePage()');
}
const gameField=(h,key)=>h.$('gamesBody').querySelector(`[data-g="${key}"]`);
const gameTab=(h,id)=>h.$('gameTabs').querySelector(`[data-game-tab="${id}"]`);
async function editGame(h,key,value) { const field=gameField(h,key); field.value=value; await field.emit('input'); }
tests.game_workspace_navigation_is_single_page_and_never_writes = async h => {
  await gameFlow(h); let writes=0;
  h.api.set_active_game=h.api.save_games=async()=>{writes++; return {ok:true};};
  assert.equal(h.$('gamesBody').querySelectorAll('.game-card').length,1);
  assert.equal(h.$('gameTabs').querySelectorAll('[data-game-tab]').length,3);
  assert.ok(gameTab(h,'two')); await gameTab(h,'two').emit('click');
  assert.equal(gameField(h,'name').value,'Second'); assert.equal(h.run('readGamesFromDom().active'),'one');
  assert.equal(writes,0); assert.equal(gameTab(h,'two').getAttribute('aria-selected'),'true');
  assert.equal(gameTab(h,'two').getAttribute('aria-controls'),'gamePage');
};
tests.game_cross_page_drafts_and_active_save_together = async h => {
  await gameFlow(h); await editGame(h,'name','First draft');
  await gameTab(h,'two').emit('click'); await editGame(h,'note','Second draft');
  await h.$('gamesBody').querySelector('[data-g-active]').emit('click');
  await gameTab(h,'one').emit('click'); assert.equal(gameField(h,'name').value,'First draft');
  let sent; h.api.save_games=async data=>{sent=JSON.parse(JSON.stringify(data)); return {ok:false};};
  await h.run('saveGames()'); assert.equal(sent.games.length,3); assert.equal(sent.active,'two');
  assert.equal(sent.games[0].name,'First draft'); assert.equal(sent.games[1].note,'Second draft');
  assert.equal(sent.games[1].enabled,false); assert.equal(h.run('readGamesFromDom().active'),'two');
};
tests.game_same_kind_ids_keep_independent_drafts_through_metadata_add_delete = async h => {
  await gameFlow(h); await editGame(h,'note','hidden draft'); await gameTab(h,'two').emit('click');
  await editGame(h,'note','visible draft'); h.api.get_games=async()=>({...gameData(),kinds:{...gameData().kinds,extra:'Extra'}});
  await h.run('syncGameAdapters()'); assert.equal(gameField(h,'note').value,'visible draft');
  assert.ok(gameField(h,'kind').options.some(o=>o.value==='extra'));
  await h.run('addGame()'); assert.equal(h.$('gameTabs').querySelectorAll('[data-game-tab]').length,4);
  await h.$('gamesBody').querySelector('[data-g-del]').emit('click');
  await gameTab(h,'one').emit('click'); assert.equal(gameField(h,'note').value,'hidden draft');
  await gameTab(h,'two').emit('click'); assert.equal(gameField(h,'note').value,'visible draft');
};
tests.game_reload_cancel_has_zero_requests_and_keeps_draft = async h => {
  await gameFlow(h); await editGame(h,'note','draft'); let reads=0;
  h.api.get_games=h.api.get_game_environment=async()=>{reads++; return {ok:false};}; h.ctx.window.confirm=()=>false;
  await h.$('btnReloadGames').emit('click'); assert.equal(reads,0); assert.equal(gameField(h,'note').value,'draft');
};
tests.game_reload_failure_keeps_old_data_and_retry_refreshes_environment = async h => {
  await gameFlow(h); await editGame(h,'note','draft'); let envReads=0;
  h.api.get_games=async()=>({ok:false,message:'disk denied'});
  await h.$('btnReloadGames').emit('click'); assert.equal(gameField(h,'note').value,'draft');
  assert.match(h.$('gamesHint').textContent,/失败|denied/);
  h.api.get_games=async()=>({...gameData(),games:gameData().games.map(g=>({...g,note:'server'}))});
  h.api.get_game_environment=async()=>{envReads++; return {ok:false};};
  await h.$('btnReloadGames').emit('click'); assert.equal(gameField(h,'note').value,'server'); assert.equal(envReads,1);
};
tests.game_late_reload_cannot_overwrite_edits = async h => {
  await gameFlow(h); const d=deferred(); h.api.get_games=()=>d.promise;
  const reading=h.run('loadGames(true)'); await editGame(h,'name','new during read');
  d.resolve({...gameData(),games:gameData().games.map(g=>({...g,name:'stale'}))}); await reading;
  assert.equal(gameField(h,'name').value,'new during read');
};
tests.game_save_reconciles_cleaned_response_and_refreshes_environment = async h => {
  await gameFlow(h); await editGame(h,'name','raw'); let envReads=0;
  h.api.save_games=async()=>({...gameData(),message:'saved',games:gameData().games.map(g=>({...g,name:g.id==='one'?'Cleaned':g.name}))});
  h.api.get_game_environment=async()=>{envReads++; return {ok:false};}; await h.run('saveGames()');
  assert.equal(gameField(h,'name').value,'Cleaned'); assert.equal(envReads,1);
  h.ctx.window.confirm=()=>false; let reads=0; h.api.get_games=async()=>{reads++; return gameData();};
  await h.run('loadGames(true)'); assert.equal(reads,1,'successful save resets dirty baseline');
};
tests.game_save_response_preserves_newer_cross_page_edits_and_additions = async h => {
  await gameFlow(h); const d=deferred(); h.api.save_games=()=>d.promise;
  const saving=h.run('saveGames()'); await editGame(h,'name','new while saving');
  await gameTab(h,'two').emit('click'); await editGame(h,'note','new hidden revision'); await h.run('addGame()');
  d.resolve({...gameData(),message:'saved'}); await saving;
  assert.equal(h.run('readGamesFromDom().games.length'),4);
  await gameTab(h,'one').emit('click'); assert.equal(gameField(h,'name').value,'new while saving');
  await gameTab(h,'two').emit('click'); assert.equal(gameField(h,'note').value,'new hidden revision');
  let reads=0; h.ctx.window.confirm=()=>false; h.api.get_games=async()=>{reads++; return gameData();};
  await h.run('loadGames(true)'); assert.equal(reads,0,'edits after sent revision remain dirty');
};
tests.game_kind_migrates_old_default_but_keeps_custom_url = async h => {
  await gameFlow(h); gameField(h,'kind').value='minecraft'; await gameField(h,'kind').emit('change');
  assert.equal(gameField(h,'baseUrl').value,'minecraft://localhost:25565');
  assert.equal(gameField(h,'baseUrl').placeholder,'minecraft://localhost:25565');
  await gameTab(h,'two').emit('click'); gameField(h,'kind').value='minecraft'; await gameField(h,'kind').emit('change');
  assert.equal(gameField(h,'baseUrl').value,'http://custom');
  assert.equal(gameField(h,'baseUrl').placeholder,'minecraft://localhost:25565');
};
tests.game_tabs_support_arrow_home_end_keyboard_navigation = async h => {
  await gameFlow(h); gameTab(h,'one').focus();
  for (const [key,id] of [['ArrowRight','two'],['End','three'],['ArrowRight','one'],['ArrowLeft','three'],['Home','one']]) {
    const event=await h.doc.activeElement.emit('keydown',{key}); assert.equal(event.defaultPrevented,true);
    assert.equal(h.doc.activeElement.dataset.gameTab,id); assert.equal(gameTab(h,id).getAttribute('aria-selected'),'true');
    assert.equal(h.$('gameTabs').querySelectorAll('[tabindex="0"]').length,1);
  }
};
tests.game_input_types_leave_title_and_checkbox_semantics_intact = async h => {
  await gameFlow(h); for (const key of ['baseUrl','note']) assert.equal(gameField(h,key).type,'text');
  assert.equal(gameField(h,'enabled').type,'checkbox'); assert.ok(gameField(h,'name').classList.contains('game-name'));
  assert.notEqual(gameField(h,'name').getAttribute('type'),'text','do not apply shared input title styling');
};
tests.game_missing_plugins_keep_repair_route_and_clear_market_filters = async h => {
  const data=gameData(); data.kinds={}; data.gameKinds={}; await gameFlow(h,data);
  h.run('pluginItems=[]; syncGameNav()'); assert.equal(h.$('navGames').hidden,false);
  h.$('pluginSearch').value='unrelated'; h.$('pluginType').value='theme';
  h.$('pluginInstalledOnly').checked=h.$('pluginUpdatesOnly').checked=true;
  await h.$('gamesBody').querySelector('[data-g-market]').emit('click');
  assert.equal(h.$('pluginType').value,'game'); assert.equal(h.$('pluginSearch').value,'');
  assert.equal(h.$('pluginInstalledOnly').checked,false); assert.equal(h.$('pluginUpdatesOnly').checked,false);
  assert.equal(h.$('panel-plugins').classList.contains('is-active'),true);
};
tests.game_environment_uses_selected_id_not_active_runtime = async h => {
  await gameFlow(h); await gameTab(h,'two').emit('click');
  assert.equal(h.$('gameHeroTitle').textContent,'Second'); assert.match(h.$('gameRuntimeCard').textContent,/未作为当前配置/);
  assert.doesNotMatch(h.$('gameRuntimeCard').textContent,/已连接/);
  let starts=0; h.api.start_host=h.api.restart_host=async()=>{starts++; return {ok:true};};
  await h.$('gameEnvGrid').querySelector('[data-env-card="host"] button').emit('click'); assert.equal(starts,0);
  await h.$('gamesBody').querySelector('[data-g-active]').emit('click');
  await h.$('gameEnvGrid').querySelector('[data-env-card="host"] button').emit('click'); assert.equal(starts,0,'draft active is not disk active');
  await gameTab(h,'three').emit('click'); assert.match(h.$('gameEnvGrid').textContent,/Java 服务端/);
  assert.doesNotMatch(h.$('gameEnvGrid').textContent,/http:\/\/old-default/);
};
tests.game_dirty_host_action_requires_explicit_save_and_never_implicitly_starts = async h => {
  await gameFlow(h); await editGame(h,'note','unsaved'); let calls=0;
  h.api.save_games=h.api.start_host=h.api.restart_host=async()=>{calls++; return {ok:true};};
  const host=h.$('gameEnvGrid').querySelector('[data-env-card="host"] button');
  assert.match(host.textContent,/主播/); await host.emit('click'); assert.equal(calls,0);
  assert.match(h.$('gamesHint').textContent,/保存/);
};
tests.game_selected_plugin_setup_detail_and_return_target_are_not_active = async h => {
  await gameFlow(h); await gameTab(h,'three').emit('click');
  h.ctx.items=[{id:'p-ets2',name:'ETS2',type:'game',game:{kind:'ets2'},installed:true},
    {id:'p-mc',name:'MC',type:'game',game:{kind:'minecraft'},installed:true}];
  h.run('pluginItems=items; pluginListLoaded=true;'); let setup;
  h.api.setup_plugin_environment=async id=>{setup=id; return {ok:true};};
  await h.$('btnGameEnv').emit('click'); assert.equal(setup,'p-mc');
  await h.$('btnGamePluginDetail').emit('click'); assert.equal(h.$('pdName').textContent,'MC');
  await h.$('pdSettings').querySelector('button').emit('click'); assert.equal(gameField(h,'name').value,'Third');
  await gameTab(h,'two').emit('click'); await h.$('btnGamePluginDetail').emit('click');
  await h.$('pdSettings').querySelector('button').emit('click'); assert.equal(gameField(h,'name').value,'Second');
};
tests.game_tab_focus_survives_click_and_blur_change = async h => {
  await gameFlow(h); const tab=gameTab(h,'two');
  await editGame(h,'note','unsaved before click');
  assert.ok(gameTab(h,'two')===tab,'typing must not detach the pending click target');
  tab.focus(); await gameField(h,'note').emit('change');
  assert.ok(gameTab(h,'two')===tab,'blur/change must not remove a tab before its click');
  await tab.emit('click'); assert.equal(gameField(h,'name').value,'Second');
  assert.equal(h.doc.activeElement.isConnected,true); assert.equal(h.doc.activeElement.dataset.gameTab,'two');
};
tests.game_empty_reload_does_not_display_previous_active_environment = async h => {
  await gameFlow(h); h.api.get_games=async()=>({ok:true,active:'',games:[],kinds:{},gameKinds:{}});
  h.api.get_game_environment=async()=>({ok:false}); await h.$('btnReloadGames').emit('click');
  assert.equal(h.$('gameHeroTitle').textContent,'未选择游戏');
  assert.doesNotMatch(h.$('gameEnvGrid').textContent,/已连接|old-default/);
  assert.ok(h.$('gamesBody').querySelector('[data-g-market]'));
};
tests.game_failed_save_retains_every_page_and_allows_retry = async h => {
  await gameFlow(h); await editGame(h,'note','first edit'); await gameTab(h,'two').emit('click');
  await editGame(h,'note','second edit'); let writes=0;
  h.api.save_games=async()=>{writes++; throw new Error('write denied');};
  await h.run('saveGames()'); assert.match(h.$('gamesHint').textContent,/write denied/);
  assert.equal(h.$('btnSaveGames').disabled,false); assert.equal(h.$('btnReloadGames').disabled,false);
  await gameTab(h,'one').emit('click'); assert.equal(gameField(h,'note').value,'first edit');
  h.api.save_games=async data=>{writes++; return {...data,ok:true};}; await h.run('saveGames()');
  assert.equal(writes,2); await gameTab(h,'two').emit('click'); assert.equal(gameField(h,'note').value,'second edit');
};
tests.game_save_preserves_deletion_and_active_change_after_sent_revision = async h => {
  await gameFlow(h); const d=deferred(); let writes=0;
  h.api.save_games=()=>{writes++; return d.promise;}; const saving=h.run('saveGames()');
  await h.run('saveGames()'); assert.equal(writes,1);
  await gameTab(h,'two').emit('click'); await h.$('gamesBody').querySelector('[data-g-active]').emit('click');
  await gameTab(h,'three').emit('click'); await h.$('gamesBody').querySelector('[data-g-del]').emit('click');
  d.resolve(gameData()); await saving;
  const data=h.run('readGamesFromDom()'); assert.equal(data.active,'two'); assert.equal(data.games.length,2);
  assert.equal(gameTab(h,'three'),null); assert.equal(gameTab(h,'two').getAttribute('aria-selected'),'true');
};
tests.game_late_environment_response_stays_on_selected_page = async h => {
  await gameFlow(h); const d=deferred(); h.api.get_game_environment=()=>d.promise;
  const loading=h.run('loadGameEnvironment()'); await gameTab(h,'three').emit('click');
  d.resolve({ok:true,game:gameData().games[0],plugin:gameData().gameKinds.ets2,hostRunning:true,diagnostics:{kind:'ets2',online:true}});
  await loading; assert.equal(h.$('gameHeroTitle').textContent,'Third');
  assert.match(h.$('gameRuntimeCard').textContent,/未作为当前配置/); assert.doesNotMatch(h.$('gameRuntimeCard').textContent,/已连接/);
};
tests.game_cold_load_and_failure_block_add_and_save_until_success = async h => {
  h.bind(); const d=deferred(); let writes=0;
  h.api.get_games=()=>d.promise; h.api.save_games=async data=>{writes++; return {...data,ok:true};};
  const loading=h.run('loadGames()'); await h.run('addGame(); saveGames()');
  assert.equal(writes,0,'cold loading must never overwrite unknown persisted configs');
  assert.equal(h.$('btnAddGame').disabled,true); assert.equal(h.$('btnSaveGames').disabled,true);
  d.resolve({ok:false,message:'cold read failed'}); await loading;
  await h.run('addGame(); saveGames()'); assert.equal(writes,0,'failed read still has no trustworthy baseline');
  h.api.get_games=async()=>gameData(); await h.run('loadGames(true)');
  assert.equal(h.run('readGamesFromDom().games.length'),3);
  await h.run('addGame(); saveGames()'); assert.equal(writes,1);
  assert.equal(h.run('readGamesFromDom().games.length'),4);
};
tests.game_kind_only_diagnostics_do_not_claim_exact_configuration_connection = async h => {
  await gameFlow(h);
  assert.match(h.$('gameRuntimeCard').textContent,/运行配置未核验/);
  assert.doesNotMatch(h.$('gameRuntimeCard').textContent,/已连接/);
};
tests.game_saved_same_kind_active_change_requires_successful_restart = async h => {
  const data=gameData(); data.games[1].enabled=true; data.games[1].baseUrl=data.games[0].baseUrl;
  await gameFlow(h,data); let disk=JSON.parse(JSON.stringify(data));
  h.api.save_games=async value=>{disk=JSON.parse(JSON.stringify(value)); return {...disk,ok:true};};
  h.api.get_game_environment=async()=>({ok:true,active:disk.active,games:disk.games,
    game:disk.games.find(g=>g.id===disk.active),plugin:disk.gameKinds.ets2,gameKinds:disk.gameKinds,
    hostRunning:true,diagnostics:{kind:'ets2',online:true}});
  await gameTab(h,'two').emit('click'); await h.$('gamesBody').querySelector('[data-g-active]').emit('click');
  await h.run('saveGames()'); assert.match(h.$('gameRuntimeCard').textContent,/待重启|重启.*生效/);
  assert.doesNotMatch(h.$('gameRuntimeCard').textContent,/已连接/);
  h.api.restart_host=async()=>({ok:false}); await h.run('restartHostAction();'); await h.run('loadGameEnvironment()');
  assert.match(h.$('gameRuntimeCard').textContent,/待重启|重启.*生效/);
  h.api.restart_host=async()=>({ok:true}); await h.run('restartHostAction();'); await h.run('loadGameEnvironment()');
  assert.doesNotMatch(h.$('gameRuntimeCard').textContent,/待重启/);
  assert.match(h.$('gameRuntimeCard').textContent,/运行配置未核验/);
};
tests.game_restart_completion_does_not_clear_newer_saved_configuration = async h => {
  const data=gameData(); data.games.forEach(game=>{game.enabled=true;}); await gameFlow(h,data);
  let disk=JSON.parse(JSON.stringify(data));
  h.api.save_games=async value=>{disk=JSON.parse(JSON.stringify(value)); return {...disk,ok:true};};
  h.api.get_game_environment=async()=>({ok:true,game:disk.games.find(g=>g.id===disk.active),gameKinds:disk.gameKinds,
    hostRunning:true,diagnostics:{kind:disk.games.find(g=>g.id===disk.active).kind,online:true}});
  await gameTab(h,'two').emit('click'); await h.$('gamesBody').querySelector('[data-g-active]').emit('click');
  await h.run('saveGames()'); const restarted=deferred(); h.api.restart_host=()=>restarted.promise;
  const restarting=h.run('restartHostAction()');
  await gameTab(h,'three').emit('click'); await h.$('gamesBody').querySelector('[data-g-active]').emit('click');
  await h.run('saveGames()'); restarted.resolve({ok:true}); await restarting; await h.run('loadGameEnvironment()');
  assert.match(h.$('gameRuntimeCard').textContent,/待重启/,'restart of an older config cannot confirm a newer saved config');
};
tests.game_successful_start_clears_pending_saved_configuration = async h => {
  const data=gameData(); data.games[1].enabled=true; await gameFlow(h,data);
  let disk=JSON.parse(JSON.stringify(data)), running=true;
  h.api.save_games=async value=>{disk=JSON.parse(JSON.stringify(value)); return {...disk,ok:true};};
  h.api.get_game_environment=async()=>({ok:true,game:disk.games.find(g=>g.id===disk.active),gameKinds:disk.gameKinds,
    hostRunning:running,diagnostics:{kind:'ets2',online:true}});
  await gameTab(h,'two').emit('click'); await h.$('gamesBody').querySelector('[data-g-active]').emit('click');
  await h.run('saveGames()'); running=false; await h.run('loadGameEnvironment()');
  h.api.start_host=async()=>{running=true; return {ok:true};};
  await h.$('gameEnvGrid').querySelector('[data-env-card="host"] button').emit('click');
  assert.doesNotMatch(h.$('gameRuntimeCard').textContent,/待重启/);
  assert.match(h.$('gameRuntimeCard').textContent,/运行配置未核验/);
};
tests.game_metadata_refresh_does_not_leave_configuration_load_busy = async h => {
  await gameFlow(h); const load=deferred(), meta=deferred(); let calls=0;
  h.api.get_games=()=>++calls===1?load.promise:meta.promise;
  const reading=h.run('loadGames(true)'), syncing=h.run('syncGameAdapters()');
  meta.resolve(gameData()); await syncing; load.resolve(gameData()); await reading;
  assert.equal(h.run('gamesLoading'),false,'metadata reads cannot strand the full-load busy flag');
};
/* ---------- 工作台改排：页签 / 输入保留 / 状态诚实 ---------- */

const workTab = (h, key) => h.doc.querySelector(`.work-tab[data-work="${key}"]`);
const workPanel = (h, key) => h.$({creation: 'workCreation', activity: 'workActivity', test: 'workTest', music: 'workMusic'}[key]);
const WORK_KEYS = ['creation', 'activity', 'test', 'music'];

tests.console_tabs_switch_one_panel_and_keep_aria = async h => {
  h.bind();
  for (const key of WORK_KEYS) {
    await workTab(h, key).emit('click');
    assert.equal(h.run('consoleWork'), key);
    for (const other of WORK_KEYS) {
      assert.equal(workPanel(h, other).hidden, other !== key, `${other} panel visibility after ${key}`);
      assert.equal(workTab(h, other).getAttribute('aria-selected'), other === key ? 'true' : 'false');
      assert.equal(workTab(h, other).tabIndex, other === key ? 0 : -1);
    }
  }
};

tests.console_tabs_keyboard_arrow_wrap_home_end = async h => {
  h.bind();
  await workTab(h, 'creation').emit('keydown', {key: 'ArrowRight'});
  assert.equal(h.run('consoleWork'), 'activity');
  assert.equal(h.doc.activeElement, workTab(h, 'activity'), 'arrow keys move focus with the selection');
  await workTab(h, 'activity').emit('keydown', {key: 'End'});
  assert.equal(h.run('consoleWork'), 'music');
  await workTab(h, 'music').emit('keydown', {key: 'ArrowRight'});
  assert.equal(h.run('consoleWork'), 'creation', 'ArrowRight wraps to the first tab');
  await workTab(h, 'creation').emit('keydown', {key: 'ArrowLeft'});
  assert.equal(h.run('consoleWork'), 'music', 'ArrowLeft wraps to the last tab');
  await workTab(h, 'music').emit('keydown', {key: 'Home'});
  assert.equal(h.run('consoleWork'), 'creation');
  assert.equal(h.doc.activeElement, workTab(h, 'creation'));
};

tests.console_tab_switch_preserves_unsubmitted_inputs = async h => {
  h.bind();
  h.$('testText').value = '还没发出去的弹幕';
  h.$('mediaPrompt').value = '深海鲸鱼';
  h.$('musicQuery').value = '晴天';
  for (const key of ['activity', 'music', 'test', 'creation', 'test']) await workTab(h, key).emit('click');
  assert.equal(h.$('testText').value, '还没发出去的弹幕');
  assert.equal(h.$('mediaPrompt').value, '深海鲸鱼');
  assert.equal(h.$('musicQuery').value, '晴天');
};

tests.console_late_media_result_lands_in_hidden_tab = async h => {
  h.bind();
  const pending = deferred();
  h.api.media_list = () => pending.promise;
  const loading = h.run('loadMediaHistory()');
  await workTab(h, 'activity').emit('click');
  pending.resolve({ok: true, items: [{kind: 'image', url: 'mock://a.png', mtime: 1700000000}]});
  await loading;
  assert.equal(h.$('mediaHistory').querySelectorAll('.media-thumb-card').length, 1,
    'a late result must still render into its (hidden) panel');
  assert.equal(h.$('mediaCount').textContent, '1 个');
};

tests.console_status_failure_hides_actions_instead_of_enabling_them = async h => {
  h.bind();
  h.api.get_status = async () => ({ok: false, message: 'host down'});
  await h.run('pollStatus()');
  assert.equal(h.$('consoleLive').hidden, true);
  assert.equal(h.$('consoleEmpty').hidden, false);
  assert.equal(h.$('btnStopHost').closest('#consoleLive').hidden, true,
    'stop is unreachable while the program state is unknown');
};

tests.console_status_success_marks_program_running = async h => {
  h.bind();
  h.api.get_avatar_packs = async () => ({ok: false});
  h.api.music_state = async () => ({ok: false});
  h.api.media_list = async () => ({ok: false});
  h.api.get_status = async () => ({ok: true, stream: {}, link: {}, blockers: ['obs']});
  await h.run('pollStatus()');
  assert.equal(h.$('consoleLive').hidden, false);
  assert.equal(h.$('runtimeProgram').dataset.tone, 'ok');
  assert.match(h.$('runtimeProgram').textContent, /运行中/);
  assert.equal(h.$('btnLive').disabled, true);
  assert.equal(h.$('btnLive').textContent, '链路未就绪');
};

tests.env_health_starts_unknown_and_follows_real_check = async h => {
  assert.equal(h.$('healthEnv').textContent, '未检查');
  assert.equal(h.$('healthEnv').dataset.tone, 'idle');
  h.bind();
  h.run("renderCheck({items:{python:{ok:true},packages:{ok:true}}})");
  assert.equal(h.$('healthEnv').textContent, '已就绪');
  assert.equal(h.$('healthEnv').dataset.tone, 'ok');
  assert.equal(h.$('healthKey').dataset.tone, 'warn', 'an untouched key is not success');
  assert.match(h.$('envNextText').textContent, /第 2 步/);
  assert.equal(h.$('envNextKicker').textContent, '下一步');
  assert.equal(h.$('btnNextStep').dataset.guideTarget, 'key');
  assert.equal(h.$('btnNextStep').hidden, false);
  h.run("renderCheck({items:{python:{ok:true},packages:{ok:true},config:{hasDeepseek:true,hasRoom:true},obs:{ok:true,text:'fixture'},obsScene:{ok:true},host:{ok:true}}})");
  assert.equal(h.$('healthHost').dataset.tone, 'ok');
  assert.equal(h.$('healthObs').textContent, '场景就绪');
  assert.equal(h.$('btnNextStep').hidden, true, 'no next-step jump while the program already runs');
};

tests.env_next_step_jump_activates_reported_step = async h => {
  h.bind();
  h.run("renderCheck({items:{python:{ok:true},packages:{ok:true}}})");
  assert.equal(h.run('guideActive'), 'key');
  h.run("activateGuideStep('host', true)");
  await h.$('btnNextStep').emit('click');
  assert.equal(h.run('guideActive'), 'key');
  assert.deepEqual(h.doc.querySelectorAll('.stepper-item.is-active').map(x => x.dataset.guideStep), ['key']);
};

tests.env_check_failure_is_visible_and_never_success = async h => {
  h.bind();
  h.run("renderCheck({error:'bridge down'})");
  assert.equal(h.$('envNext').dataset.tone, 'bad');
  assert.match(h.$('envNextText').textContent, /bridge down/);
  assert.match(h.$('healthFoot').textContent, /bridge down/);
  assert.equal(h.$('healthEnv').textContent, '未知');
  assert.equal(h.$('healthEnv').dataset.tone, 'idle');
  assert.equal(h.$('btnNextStep').hidden, true);
  assert.ok(h.logs.some(x => x.tone === 'bad'));
};

tests.env_check_transport_failure_does_not_stay_checking = async h => {
  h.api.check = async () => { throw new Error('bridge down'); };
  await h.run('refresh(true)');
  assert.equal(h.$('envNextKicker').textContent, '检查失败');
  assert.equal(h.$('healthEnv').textContent, '未知');
  assert.match(h.$('healthFoot').textContent, /bridge down/);
  assert.equal(h.$('btnRefresh').disabled, false, 'a transport failure must release the refresh button');
  assert.equal(h.$('btnPrimary').disabled, false, 'a transport failure must release the primary action');
  assert.ok(h.logs.some(x => x.tone === 'bad' && /bridge down/.test(x.text)));
};

tests.env_check_failure_clears_stale_guide_badge = async h => {
  h.$('envGuideBadge').textContent = '5/5';
  h.run('renderEnvChecking()');
  assert.equal(h.$('envGuideBadge').textContent, '—/5', 'checking must not keep the old completion badge');
  assert.equal(h.$('healthFoot').textContent, '正在检查环境…', 'checking must replace an old failure footnote');
  h.$('envGuideBadge').textContent = '5/5';
  const step = h.doc.querySelector('.stepper-item[data-guide-step="env"]');
  const row = step.closest('li');
  step.classList.add('is-done'); row.classList.add('is-done');
  h.run("renderEnvCheckFailed('boom')");
  assert.equal(h.$('envGuideBadge').textContent, '—/5', 'a failed check must not claim five completed steps');
  assert.match(h.$('healthFoot').textContent, /boom/);
  assert.equal(step.classList.contains('is-done'), false, 'a failed check must clear stale step checkmarks');
  assert.equal(row.classList.contains('is-done'), false, 'the separator row must lose the stale done state too');
  assert.equal(h.doc.querySelector('[data-guide-status="env"]').textContent, '检查未完成，状态未知');
};

tests.env_network_tab_keeps_form_mounted = async h => {
  h.bind();
  h.run("activateGuideStep('host', false)");
  await h.doc.querySelector('.env-tab[data-env-section="network"]').emit('click');
  assert.equal(h.$('envSectionNetwork').hidden, false, 'network tab shows the real form section');
  assert.ok(h.$('envSectionNetwork').querySelector('#envNetwork'));
  assert.equal(h.$('netMode').value, 'system');
};

tests.console_poll_syncs_sidebar_program_status = async h => {
  h.bind();
  h.api.get_avatar_packs = async () => ({ok: false});
  h.api.music_state = async () => ({ok: false});
  h.api.media_list = async () => ({ok: false});
  h.api.get_status = async () => ({ok: true, stream: {}, link: {}, blockers: ['obs']});
  await h.run('pollStatus()');
  assert.equal(h.$('statusText').textContent, '主播程序运行中');
  assert.equal(h.$('status').dataset.tone, 'ok', 'sidebar and console chip must agree when the host answers');

  // 裸 ok:false 没有原因：既不能写成「未启动」，也不能留下成功态
  h.api.get_status = async () => ({ok: false});
  await h.run('pollStatus()');
  assert.equal(h.$('statusText').textContent, '程序状态未知');
  assert.equal(h.$('status').dataset.tone, 'idle');
  assert.equal(h.$('consoleLive').hidden, true);
  assert.equal(h.$('consoleEmpty').hidden, false);
  assert.equal(h.$('consoleEmptyTitle').textContent, '程序状态未知');
  assert.doesNotMatch(h.$('consoleEmptyTitle').textContent + h.$('consoleEmptyNote').textContent, /未启动/);

  h.api.get_status = async () => { throw new Error('bridge down'); };
  await h.run('pollStatus()');
  assert.equal(h.$('statusText').textContent, '程序状态未知');
  assert.notEqual(h.$('status').dataset.tone, 'ok', 'a failed bridge read never stays a success');
};

tests.check_running_then_poll_failure_keeps_one_verdict = async h => {
  h.bind();
  h.api.get_status = async () => ({ok: false});
  const ready = {python: {ok: true}, packages: {ok: true},
    config: {hasDeepseek: true, hasRoom: true}, obs: {ok: true, text: 'fixture'},
    obsScene: {ok: true}, host: {ok: true}};
  h.run(`renderCheck({items: ${JSON.stringify(ready)}})`);
  assert.equal(h.$('healthHost').dataset.tone, 'ok');
  await h.run('pollStatus()');
  // 顺序 A：检查已确认在跑，随后的裸 ok:false 不能把它改写成未启动
  assert.match(h.$('statusText').textContent, /运行中/);
  assert.match(h.$('statusText').textContent, /暂不可取/);
  assert.notEqual(h.$('status').dataset.tone, 'ok');
  assert.doesNotMatch(h.$('statusText').textContent, /未启动/);
  assert.equal(h.$('healthHost').textContent, '运行中');
  assert.equal(h.$('healthHost').dataset.tone, 'ok');
  assert.equal(h.$('consoleEmptyTitle').textContent, '程序状态暂不可取');
  assert.equal(h.$('consoleLive').hidden, true);
  assert.doesNotMatch(h.$('statusText').textContent, /直播中|开播成功/);
  assert.doesNotMatch(h.$('envNextText').textContent, /未启动|已推流|开播成功/);
};

tests.poll_failure_then_check_agrees_on_running = async h => {
  h.bind();
  h.api.get_status = async () => ({ok: false});
  await h.run('pollStatus()');
  // 顺序 B：先读到失败，只表达未知
  assert.equal(h.$('statusText').textContent, '程序状态未知');
  assert.equal(h.$('consoleEmptyTitle').textContent, '程序状态未知');
  const ready = {python: {ok: true}, packages: {ok: true},
    config: {hasDeepseek: true, hasRoom: true}, obs: {ok: true, text: 'fixture'},
    obsScene: {ok: true}, host: {ok: true}};
  h.run(`renderCheck({items: ${JSON.stringify(ready)}})`);
  assert.equal(h.$('statusText').textContent, '主播程序运行中');
  assert.equal(h.$('status').dataset.tone, 'ok');
  assert.equal(h.$('healthHost').textContent, '运行中');
  assert.equal(h.$('healthHost').dataset.tone, 'ok');
  assert.match(h.$('envNextText').textContent, /已运行/);
  assert.doesNotMatch(h.$('envNextText').textContent, /未启动/);
};

tests.poll_failure_after_stopped_check_never_claims_more = async h => {
  h.bind();
  h.api.get_status = async () => ({ok: false});
  const stopped = {python: {ok: true}, packages: {ok: true},
    config: {hasDeepseek: true, hasRoom: true}, obs: {ok: true, text: 'fixture'},
    obsScene: {ok: true}, host: {ok: false}};
  h.run(`renderCheck({items: ${JSON.stringify(stopped)}})`);
  assert.equal(h.$('statusText').textContent, '未启动');
  await h.run('pollStatus()');
  // 检查已确认没在跑：轮询失败既不改成未知/运行中，也不留下成功态
  assert.equal(h.$('statusText').textContent, '未启动');
  assert.equal(h.$('status').dataset.tone, 'idle');
  assert.equal(h.$('healthHost').textContent, '未启动');
  assert.equal(h.$('consoleEmptyTitle').textContent, '主播程序未启动');
  assert.equal(h.$('consoleLive').hidden, true);
};

tests.poll_success_overrides_stale_check_miss = async h => {
  h.bind();
  h.api.get_status = async () => ({ok: true, stream: {}, link: {}, blockers: ['obs']});
  h.api.get_avatar_packs = async () => ({ok: false});
  h.api.music_state = async () => ({ok: false});
  h.api.media_list = async () => ({ok: false});
  const ready = {python: {ok: true}, packages: {ok: true},
    config: {hasDeepseek: true, hasRoom: true}, obs: {ok: true, text: 'fixture'},
    obsScene: {ok: true}, host: {ok: false}};
  h.run(`renderCheck({items: ${JSON.stringify(ready)}})`);
  assert.equal(h.$('healthHost').textContent, '未启动');
  await h.run('pollStatus()');
  // 环境检查的 0.8s 探测可能漏掉刚就绪的进程；状态接口有应答就是更强的证据
  assert.equal(h.$('statusText').textContent, '主播程序运行中');
  assert.equal(h.$('healthHost').textContent, '运行中');
  assert.equal(h.$('healthHost').dataset.tone, 'ok');
  assert.match(h.$('envNextText').textContent, /已运行/);
  assert.doesNotMatch(h.$('envNextText').textContent, /未启动/);
  assert.equal(h.$('btnPrimary').textContent, '打开控制台');
  assert.equal(h.run('state.primary'), 'running');
  assert.equal(h.$('consoleLive').hidden, false);
};

tests.env_preview_with_room_points_to_stop_then_start = async h => {
  h.bind();
  h.run("state.hostMode = 'preview';");
  const ready = {python: {ok: true}, packages: {ok: true},
    config: {hasDeepseek: true, hasRoom: true}, obs: {ok: true, text: 'fixture'},
    obsScene: {ok: true}, host: {ok: true}};
  h.run(`renderCheck({items: ${JSON.stringify(ready)}})`);
  const text = h.$('envNextText').textContent;
  assert.match(text, /本地预览运行中/);
  assert.match(text, /停止主播程序/);
  assert.match(text, /启动直播/);
  assert.doesNotMatch(text, /重启/, 'restart_host keeps the current preview mode, so it cannot switch to live');
  assert.doesNotMatch(text, /已连接|已推流|开播成功/);
  const step = h.doc.querySelector('[data-guide-status="host"]');
  assert.match(step.textContent, /停止主播程序/);
  assert.doesNotMatch(step.textContent, /重启/);
  assert.ok(h.$('btnStopHost'), 'the guidance names a control that exists in the console');
};

tests.start_host_null_mode_stays_unknown = async h => {
  h.bind();
  let requested = '';
  h.api.start_host = async (mode) => {
    requested = mode;
    return {ok: true, mode: null, message: '主播程序已经在运行了'};
  };
  h.run("state.envReady = true; state.hasDeepseek = true; state.hasRoom = true; state.hostMode = 'preview';");
  await h.run('startHostFromEnv()');
  assert.equal(requested, 'live', 'a filled room still asks for live mode');
  assert.equal(h.run('state.hostMode'), null, 'a missing mode must stay unknown, not be guessed from the room');
  const ready = {python: {ok: true}, packages: {ok: true},
    config: {hasDeepseek: true, hasRoom: true}, obs: {ok: true, text: 'fixture'},
    obsScene: {ok: true}, host: {ok: true}};
  h.run(`renderCheck({items: ${JSON.stringify(ready)}})`);
  assert.match(h.$('envNextText').textContent, /模式未知/);
  assert.doesNotMatch(h.$('envNextText').textContent, /正式模式启动|本地预览运行中/);
};

tests.env_next_preview_mode_matches_real_start_mode = async h => {
  h.bind();
  const ready = {python: {ok: true}, packages: {ok: true},
    config: {hasDeepseek: true, hasRoom: false}, obs: {ok: true, text: 'fixture'}, obsScene: {ok: true}, host: {ok: true}};
  h.run("state.hostMode = 'preview';");
  h.run(`renderCheck({items: ${JSON.stringify(ready)}})`);
  assert.match(h.$('envNextText').textContent, /本地预览运行中/);
  assert.match(h.$('envNextText').textContent, /未连接直播间/);
  assert.doesNotMatch(h.$('envNextText').textContent, /已推流|开播成功/);
  assert.equal(h.$('envNextKicker').textContent, '当前状态');

  h.run("state.hostMode = 'live';");
  h.run(`renderCheck({items: ${JSON.stringify({...ready, config: {hasDeepseek: true, hasRoom: true}})}})`);
  assert.match(h.$('envNextText').textContent, /正式模式/);
  assert.doesNotMatch(h.$('envNextText').textContent, /已推流|开播成功/);

  h.run("state.hostMode = null;");
  h.run(`renderCheck({items: ${JSON.stringify({...ready, config: {hasDeepseek: true, hasRoom: true}})}})`);
  assert.match(h.$('envNextText').textContent, /模式未知/);
};

tests.env_recheck_hides_stale_next_jump_until_result = async h => {
  h.bind();
  h.run('renderEnvNext({envReady:true, hasDeepseek:false, hasRoom:false, obsOk:false, obsReady:false, hostAlive:false})');
  assert.equal(h.$('btnNextStep').hidden, false);
  assert.equal(h.$('btnNextStep').dataset.guideTarget, 'key');
  h.run('renderEnvChecking()');
  assert.equal(h.$('btnNextStep').hidden, true, 'a stale target must not stay clickable while rechecking');
  assert.equal(h.$('btnNextStep').disabled, true);
  h.run("renderCheck({items:{python:{ok:true},packages:{ok:true}}})");
  assert.equal(h.$('btnNextStep').disabled, false);
  assert.equal(h.$('btnNextStep').hidden, false);
  assert.equal(h.$('btnNextStep').dataset.guideTarget, 'key');
  h.run('renderEnvChecking()');
  h.run("renderCheck({error:'denied'})");
  assert.equal(h.$('btnNextStep').hidden, true, 'a failed recheck leaves the jump hidden');
  assert.equal(h.$('btnNextStep').disabled, true);
};

tests.env_step_one_banner_offers_direct_setup = async h => {
  h.bind();
  h.run("renderCheck({items:{python:{ok:false},packages:{ok:false}}})");
  assert.equal(h.$('envNextKicker').textContent, '下一步');
  assert.equal(h.$('btnNextStep').dataset.guideTarget, 'env');
  // 第 1 步已经在当前页，再点「前往这一步」没有意义：直接给一键配置
  assert.equal(h.$('btnNextStep').dataset.guideAction, 'setup');
  assert.equal(h.$('btnNextStep').textContent, '一键配置环境');
  assert.equal(h.$('btnNextStep').hidden, false);
  assert.match(h.$('envNextText').textContent, /一键配置环境/);
  let started = 0;
  h.api.setup_environment = async () => { started += 1; return {ok:true, message:'环境已配齐'}; };
  await h.$('btnNextStep').emit('click');
  assert.equal(started, 1, 'the banner button runs the one-click setup instead of only jumping');
  assert.equal(h.run('guideActive'), 'env');
};

tests.env_next_step_jump_stays_a_jump_for_later_steps = async h => {
  h.bind();
  h.run("renderCheck({items:{python:{ok:true},packages:{ok:true}}})");
  assert.equal(h.$('btnNextStep').dataset.guideAction, 'jump');
  assert.equal(h.$('btnNextStep').textContent, '前往这一步');
  let started = 0;
  h.api.setup_environment = async () => { started += 1; return {ok:true}; };
  await h.$('btnNextStep').emit('click');
  assert.equal(started, 0, 'jumping to a later step must not start the environment setup');
};

tests.setup_progress_shows_stage_percent_and_live_detail = async h => {
  h.bind();
  h.api.setup_environment = async () => ({ok:true, message:'环境已配齐'});
  h.run("activateGuideStep('env')");
  await h.run('setupAll()');
  assert.equal(h.$('progressWrap').hidden, false, 'the progress card shows while configuring');
  assert.equal(h.$('setupStages').hidden, false, 'install stages show while configuring');
  assert.equal(h.$('progressPct').textContent, '100%');
  assert.equal(h.$('progressText').textContent, '环境已配齐');
  assert.equal(h.$('progressWrap').dataset.state, 'done');

  h.run("setProgress(42, '安装核心依赖…')");
  assert.equal(h.$('progressPct').textContent, '42%');
  assert.equal(h.$('progressText').textContent, '安装核心依赖…');
  assert.equal(h.$('progressWrap').dataset.state, 'running');
  assert.equal(h.$('progressFill').style.width, '42%');

  h.run("setProgressDetail('  Downloading aiohttp-3.9.1-cp313-win_amd64.whl (1.2 MB)  ')");
  assert.equal(h.$('progressDetail').hidden, false, 'what is being downloaded stays visible on the wizard page');
  assert.equal(h.$('progressDetail').textContent, 'Downloading aiohttp-3.9.1-cp313-win_amd64.whl (1.2 MB)');
  h.run("setProgressDetail('   ')");
  assert.equal(h.$('progressDetail').textContent, 'Downloading aiohttp-3.9.1-cp313-win_amd64.whl (1.2 MB)',
    'blank lines must not wipe the last real message');
  h.run("setProgressDetail('━'.repeat(40) + ' 45%')");
  assert.match(h.$('progressDetail').textContent, /45%/, 'pip progress-bar noise is stripped, the real tail survives');

  // 阶段节点现在真的存在，setSetupStep 才能把后端推的状态落到界面上
  h.run("setSetupStep('deps', 'running', '安装中')");
  const deps = h.doc.querySelector('.setup-step[data-step="deps"]');
  assert.equal(deps.dataset.state, 'running');
  assert.equal(deps.querySelector('em').textContent, '安装中');

  h.run("renderCheck({items:{python:{ok:true},packages:{ok:true}}})");
  assert.equal(h.$('setupStages').hidden, true, 'a fresh check retires the transient install stages');
};

tests.setup_progress_detail_never_leaks_outside_the_progress_card = async h => {
  h.bind();
  h.run("setProgressDetail('Collecting aiohttp')");
  assert.equal(h.$('progressDetail').hidden, true, 'no detail line while the progress card is hidden');
  h.run("setProgress(10, '安装依赖…'); setProgressDetail('Collecting aiohttp');");
  assert.equal(h.$('progressDetail').hidden, false);
  assert.equal(h.$('progressDetail').textContent, 'Collecting aiohttp');
};

tests.plugin_action_feedback_stays_inside_the_fixed_action_row = async h => {
  h.bind(); h.api.list_plugins = async () => ({ok:true, items:[samplePlugin]}); await h.run('loadPlugins()');
  const card = () => h.$('pluginGrid').querySelector(`[data-plugin-id="${samplePlugin.id}"]`);
  const slot = () => card().querySelector('.plugin-actions .plugin-feedback');
  const shape = () => card().children.map(x => x.className).join('|');
  const before = shape();
  assert.equal(card().children.filter(x => x.classList.contains('plugin-feedback')).length, 0, '反馈不能是卡片的直接子节点');
  assert.equal(slot().textContent, '');
  h.run(`setPluginFeedback('森林绿：正在安装…', 'idle', '${samplePlugin.id}')`);
  h.run('renderPlugins()');
  assert.equal(slot().textContent, '森林绿：正在安装…');
  assert.equal(slot().dataset.tone, 'idle');
  assert.equal(slot().getAttribute('role'), 'status');
  assert.equal(shape(), before, '点安装前后卡片结构不变，高度才不会变');
  assert.equal(h.$('pluginHint').textContent, '森林绿：正在安装…');
  assert.equal(h.$('pluginHint').title, '森林绿：正在安装…');
};
tests.game_nav_is_visible_before_plugins_finish_loading = async h => {
  assert.equal(h.$('navGames').hidden, false, '启动就显示，不能等插件列表回来才出现');
  assert.equal(h.$('navGames').getAttribute('hidden'), null);
  h.bind();
  assert.equal(h.$('navGames').hidden, false);
};
tests.titlebar_drives_window_buttons_and_breadcrumb = async h => {
  const calls = [];
  h.api.window_command = async (action) => { calls.push(action); return {ok:true}; };
  h.api.window_set_metrics = async (...args) => { calls.push(['metrics', ...args]); return {ok:true}; };
  h.api.window_state = async () => ({ok:true, maximized:false});
  h.bind();
  const metrics = calls.filter(x => Array.isArray(x));
  assert.equal(metrics.length, 1, '标题栏几何要报给 Python，否则不知道哪里算标题栏');
  assert.equal(metrics[0].length, 5, '缩放、标题栏高、按钮区宽、视口宽');
  assert.equal(metrics[0][4], h.win.innerWidth, '视口宽度用来把 CSS 像素换算成窗口坐标');
  assert.equal(h.$('titlebarPage').textContent, '环境');
  h.run("switchTab('games')");
  assert.equal(h.$('titlebarPage').textContent, '游戏');
  h.run("setWindowState('maximized')");
  assert.equal(h.$('titlebar').classList.contains('is-maximized'), true);
  assert.equal(h.$('btnWinMax').title, '向下还原');
  h.run("setWindowState('normal')");
  assert.equal(h.$('titlebar').classList.contains('is-maximized'), false);
  assert.equal(h.$('btnWinMax').title, '最大化');
  await h.$('btnWinMin').emit('click'); await h.$('btnWinMax').emit('click'); await h.$('btnWinClose').emit('click');
  assert.deepEqual(calls.filter(x => typeof x === 'string'), ['minimize', 'toggle-maximize', 'close']);
};

// Delayed promises model user-visible races without a browser or real service.
const networkSnapshot = port => ({ok:true, revision:'network-r1', server:{port},
  network:{mode:'direct', host:'127.0.0.1', port:7897, pip_source:'tsinghua', pip_url:''}});
for (const edition of ['python', 'go']) {
  tests[`bounded_network_read_preserves_new_input_${edition}`] = async () => {
    const h = fixture(edition === 'go'); h.ctx.savedNetwork = networkSnapshot(8765); h.run('fillNetwork(savedNetwork)');
    const pending = deferred(); h.api.get_runtime_config = () => pending.promise;
    const loading = h.run('loadNetwork()'); h.$('serverPort').value = '9876';
    pending.resolve(networkSnapshot(8765)); await loading;
    assert.equal(h.$('serverPort').value, '9876', 'late reads must not replace a draft port');
    assert.match(h.$('netHint').textContent, /保留|未保存/);
  };
  tests[`bounded_network_newest_read_wins_${edition}`] = async () => {
    const h = fixture(edition === 'go'); h.ctx.savedNetwork = networkSnapshot(8765); h.run('fillNetwork(savedNetwork)');
    const old = deferred(), latest = deferred(); let reads = 0;
    h.api.get_runtime_config = () => (++reads === 1 ? old.promise : latest.promise);
    const first = h.run('loadNetwork()'), second = h.run('loadNetwork()');
    latest.resolve(networkSnapshot(9876)); await second;
    old.resolve(networkSnapshot(8765)); await first;
    assert.equal(h.$('serverPort').value, '9876');
  };
  tests[`bounded_network_save_preserves_pending_draft_${edition}`] = async () => {
    const h = fixture(edition === 'go'); h.ctx.savedNetwork = networkSnapshot(8765); h.run('fillNetwork(savedNetwork)');
    const pending = deferred(); let sentPort; h.$('serverPort').value = '9876';
    h.api.save_runtime_config = data => { sentPort = data.server.port; return pending.promise; };
    const saving = h.run('saveNetwork()'); h.$('serverPort').value = '9999';
    pending.resolve(networkSnapshot(9876)); await saving;
    assert.equal(h.$('serverPort').value, '9999', 'a save response must not replace a later draft');
    assert.equal(sentPort, 9876, 'a save may submit only the port captured on click');
    assert.match(h.$('netHint').textContent, /未保存/);
    assert.equal(h.$('btnSaveNetwork').disabled, false);
  };
  tests[`bounded_guide_read_preserves_new_input_${edition}`] = async () => {
    const h = fixture(edition === 'go'), pending = deferred(); h.api.get_env_form = () => pending.promise;
    const loading = h.run('loadEnvForm()');
    h.$('guideLlmBaseUrl').value = 'https://draft.invalid/v1';
    h.$('guideLlmModel').value = 'draft-model'; h.$('guideDouyinRoom').value = '9999';
    pending.resolve({ok:true, llmBaseUrl:'https://saved.invalid/v1', llmModel:'saved-model', douyinRoom:'1234'});
    await loading;
    assert.equal(h.$('guideLlmBaseUrl').value, 'https://draft.invalid/v1');
    assert.equal(h.$('guideLlmModel').value, 'draft-model'); assert.equal(h.$('guideDouyinRoom').value, '9999');
  };
  tests[`bounded_guide_newest_read_wins_${edition}`] = async () => {
    const h = fixture(edition === 'go'), old = deferred(), latest = deferred(); let reads = 0;
    h.api.get_env_form = () => (++reads === 1 ? old.promise : latest.promise);
    const first = h.run('loadEnvForm()'), second = h.run('loadEnvForm(true)');
    latest.resolve({ok:true, llmModel:'new-model'}); await second;
    old.resolve({ok:true, llmModel:'old-model'}); await first;
    assert.equal(h.$('guideLlmModel').value, 'new-model');
  };
  tests[`bounded_guide_read_before_save_cannot_restore_old_key_${edition}`] = async () => {
    const h = fixture(edition === 'go'), old = deferred();
    h.api.get_env_form = () => old.promise; const loading = h.run('loadEnvForm()');
    h.run('refresh = async () => {};');
    h.$('guideLlmBaseUrl').value = 'https://new.invalid/v1'; h.$('guideLlmModel').value = 'new-model';
    h.$('guideDeepseekKey').value = 'new-key';
    h.api.save_env_form = async () => ({ok:true, hasDeepseek:true}); await h.run('saveGuideLlm()');
    const keyAfterSave = h.$('guideDeepseekKey').value;
    old.resolve({ok:true, llmBaseUrl:'https://old.invalid/v1', llmModel:'old-model', deepseekKey:'old-key'}); await loading;
    assert.equal(h.$('guideLlmModel').value, 'new-model');
    assert.equal(h.$('guideDeepseekKey').value, keyAfterSave, 'an earlier read cannot restore an outdated API key');
  };
  tests[`bounded_guide_enter_cannot_repeat_save_${edition}`] = async () => {
    const h = fixture(edition === 'go'), pending = deferred(); let writes = 0;
    h.run('refresh = async () => {};'); h.api.save_env_form = () => { writes++; return pending.promise; };
    h.$('guideLlmBaseUrl').value = 'https://saved.invalid/v1'; h.$('guideLlmModel').value = 'saved-model';
    h.$('guideDeepseekKey').value = 'submitted-key';
    const first = h.run('saveGuideLlm()'), repeated = h.run('saveGuideLlm()');
    const observed = writes; pending.resolve({ok:false, message:'offline fixture rejection'});
    await Promise.all([first, repeated]);
    assert.equal(observed, 1, 'Enter while a save is pending must not issue a second write');
    assert.equal(h.$('btnGuideSaveKey').disabled, false);
  };
  tests[`bounded_guide_save_preserves_new_key_${edition}`] = async () => {
    const h = fixture(edition === 'go'), pending = deferred();
    h.run("refresh = async () => {}; envFormLoaded = true; activateGuideStep('key');");
    h.api.save_env_form = () => pending.promise;
    h.$('guideLlmBaseUrl').value = 'https://saved.invalid/v1'; h.$('guideLlmModel').value = 'saved-model';
    h.$('guideDeepseekKey').value = 'submitted-key';
    const saving = h.run('saveGuideLlm()'); h.$('guideDeepseekKey').value = 'new-unsaved-key';
    pending.resolve({ok:true, hasDeepseek:true}); await saving;
    assert.equal(h.$('guideDeepseekKey').value, 'new-unsaved-key');
    assertGuideStep(h, 'key');
    assert.match(h.doc.querySelector('[data-guide-panel="key"] [data-guide-status]').textContent, /未保存/);
  };
  tests[`bounded_guide_room_save_preserves_new_input_${edition}`] = async () => {
    const h = fixture(edition === 'go'), pending = deferred(); let writes = 0;
    h.run("refresh = async () => {}; envFormLoaded = true; activateGuideStep('room');");
    h.api.save_env_form = () => { writes++; return pending.promise; }; h.$('guideDouyinRoom').value = '1234';
    const first = h.run("saveGuideValue('douyinRoom', 'guideDouyinRoom', 'btnGuideSaveRoom', 'obs')");
    const repeated = h.run("saveGuideValue('douyinRoom', 'guideDouyinRoom', 'btnGuideSaveRoom', 'obs')");
    const observed = writes; h.$('guideDouyinRoom').value = '9999';
    pending.resolve({ok:true, douyinRoom:'1234'}); await Promise.all([first, repeated]);
    assert.equal(observed, 1); assert.equal(h.$('guideDouyinRoom').value, '9999');
    assertGuideStep(h, 'room');
    assert.match(h.doc.querySelector('[data-guide-panel="room"] [data-guide-status]').textContent, /未保存/);
  };
}
tests.bounded_env_save_does_not_close_newer_draft = async h => {
  h.run('refresh = loadEnvForm = async () => {};');
  h.api.get_env_text = async () => ({ok:true, text:'SAVED=old'}); await h.run('openEnvEditor()');
  const pending = deferred(); h.api.save_env_text = () => pending.promise;
  h.$('envEditorText').value = 'SAVED=first'; const saving = h.run('saveEnvEditor()');
  h.$('envEditorText').value = 'SAVED=new-draft';
  pending.resolve({ok:true}); await saving;
  assert.equal(h.$('envEditor').hidden, false, 'a newer draft must not disappear on completion');
  assert.equal(h.$('envEditorText').value, 'SAVED=new-draft');
  assert.match(h.$('envEditorStatus').textContent, /未保存/);
  assert.equal(h.$('envEditorSave').disabled, false);
};
for (const result of ['success', 'failure']) {
  tests[`bounded_env_old_save_cannot_touch_reopened_editor_${result}`] = async h => {
    h.run('refresh = loadEnvForm = async () => {};');
    h.api.get_env_text = async () => ({ok:true, text:'SAVED=old'}); await h.run('openEnvEditor()');
    const pending = deferred(); h.api.save_env_text = () => pending.promise;
    const saving = h.run('saveEnvEditor()'); h.run('closeEnvEditor()');
    h.api.get_env_text = async () => ({ok:true, text:'SAVED=new-session'}); await h.run('openEnvEditor()');
    h.$('envEditorText').value = 'SAVED=new-draft'; h.$('envEditorText').focus();
    const before = h.$('envEditorStatus').textContent;
    if (result === 'success') pending.resolve({ok:true}); else pending.reject(new Error('old save failed'));
    await saving;
    assert.equal(h.$('envEditor').hidden, false);
    assert.equal(h.$('envEditorText').value, 'SAVED=new-draft');
    assert.equal(h.$('envEditorStatus').textContent, before, 'an earlier session cannot replace the new status');
    assert.equal(h.doc.activeElement, h.$('envEditorText'));
    assert.equal(h.$('envEditorSave').disabled, false);
  };
}

(async () => {
  const results = [];
  for (const [name, test] of Object.entries(tests)) { try { await test(fixture()); results.push({name, ok: true}); } catch (e) { results.push({name, ok: false, error: e.stack}); } }
  console.log(JSON.stringify(results));
})().catch(e => { console.error(e); process.exitCode = 1; });
'''


@unittest.skipUnless(NODE, 'installed Node is required; no npm packages are needed')
class LauncherFrontendBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run([NODE, '-', str(ROOT)], input=HARNESS.replace(
            'const root = process.argv[1];', 'const root = process.argv[2];'), capture_output=True,
            text=True, encoding='utf-8', timeout=120, cwd=ROOT)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.results = {x['name']: x for x in json.loads(result.stdout)}


def _behavior(name):
    def test(self):
        result = self.results[name]
        self.assertTrue(result['ok'], result.get('error', name))
    return test


for _name in (
    'guide_navigation_env_does_not_scroll', 'guide_navigation_key_does_not_scroll',
    'guide_navigation_room_does_not_scroll', 'guide_navigation_obs_does_not_scroll',
    'guide_navigation_host_does_not_scroll', 'guide_header_back_does_not_scroll',
    'guide_model_back_does_not_scroll', 'guide_back_and_skip_follow_the_current_step',
    'guide_has_a_single_back_control', 'guide_inputs_keep_prevent_scroll_focus',
    'guide_model_save_advances_without_scrolling', 'guide_room_save_advances_without_scrolling',
    'guide_obs_success_advances_without_scrolling',
    'guide_missing_environment_redirects_without_scrolling', 'guide_missing_model_redirects_without_scrolling',
    'guide_missing_backend_model_redirects_without_scrolling', 'guide_missing_backend_room_redirects_without_scrolling',
    'guide_background_render_preserves_scroll_and_focus', 'env_tabs_reveal_network_without_scrolling',
    'env_tabs_keyboard_arrow_wrap_home_end',
    'endpoint_text_fields_match_shared_input_style',
    'endpoint_keeps_key_after_add_delete', 'new_endpoint_requires_key_despite_placeholder',
    'new_endpoint_payload_has_blank_id', 'env_read_failure_keeps_save_disabled',
    'env_read_success_allows_save', 'persona_late_response_preserves_edit',
    'persona_newest_request_wins', 'settings_late_response_preserves_edit',
    'settings_dirty_reload_can_cancel', 'settings_actions_are_outside_persona',
    'obs_presets_fit_canvas', 'obs_inputs_have_independent_names',
    'obs_forced_response_preserves_edit', 'obs_dirty_refresh_can_cancel',
    'obs_save_only_explains_regenerate', 'plugins_newest_list_wins',
    'plugins_source_draft_survives_blur',
    'plugin_action_syncs_adapter_options_without_losing_game_draft',
    'env_modal_returns_focus_and_traps_tab',
    'plugin_modal_refresh_keeps_original_focus_return',
    'stop_and_restart_refresh_after_unlock', 'game_start_respects_global_busy',
    'plugin_cleanup_remains_exclusive', 'settings_loading_disables_save_until_result',
    'empty_env_save_can_be_cancelled', 'persona_save_resets_dirty_baseline',
    'obs_open_applies_before_launch', 'obs_open_stops_on_save_or_generation_failure',
    'obs_open_validates_layout_and_read_errors', 'obs_open_running_does_not_overwrite_or_relaunch',
    'obs_open_unchanged_scene_is_not_regenerated', 'obs_open_dirty_scene_can_cancel_or_apply',
    'obs_open_repeated_click_stays_exclusive_through_generation',
    'obs_guide_uses_same_prepare_and_open_flow', 'obs_edit_clears_ready_summary',
    'obs_open_running_ready_does_not_request_restart', 'obs_invalid_save_does_not_discard_initial_load',
    'obs_readiness_does_not_trust_existing_files', 'obs_open_is_exclusive_during_check_and_launch',
    'obs_open_exceptions_release_all_controls', 'obs_guide_buttons_use_saved_layout_before_generation',
    'obs_guide_remains_pending_with_local_draft',
    'plugin_png_icons_render_in_cards_and_details',
    'plugin_icons_reject_unsafe_or_malformed_sources', 'plugin_icons_enforce_png_byte_and_dimension_limits',
    'plugin_icon_load_error_restores_letter_id_and_dot', 'plugin_icon_refresh_ignores_stale_image_errors',
    'plugin_legacy_icons_keep_literal_fallback', 'plugin_icon_preserves_card_keyboard_click_and_focus',
    'plugins_failed_refresh_survives_search', 'plugins_initial_failure_is_not_empty_catalog',
    'plugins_search_id_kind_updates_and_reset', 'plugin_failure_without_message_never_reports_complete',
    'plugin_action_locks_detail_and_host_until_cleanup', 'plugin_respects_existing_tool_lock',
    'plugin_real_card_focus_restores_by_id_after_redraw',
    'plugin_runtime_and_candidate_compatibility_are_distinct',
    'plugin_restart_notice_only_clears_after_success', 'plugin_local_source_picker_contract_and_cancel',
    'plugin_details_only_game_has_settings_route', 'plugin_list_busy_and_malformed_response_stay_trustworthy',
    'obs_header_starts_disabled', 'obs_header_blocks_actions_until_read_completes',
    'obs_header_recovers_after_failed_read', 'obs_header_duplicate_reads_keep_lock_until_completion',
    'obs_header_read_completion_keeps_action_lock', 'obs_operations_wait_for_stale_read_then_refresh',
    'settings_navigation_targets_sections_without_reloading_drafts',
    'settings_navigation_only_lists_available_groups', 'tts_preview_uses_rounded_control_style',
    'broken_plugin_keeps_recovery_actions_but_blocks_execution',
    'theme_uses_readable_button_foreground_for_light_and_dark_accents',
    'game_form_preserves_disabled_state_and_uses_adapter_address',
    'game_diagnostics_distinguish_demo_stale_and_task_running',
    'game_environment_newest_response_wins',
    'theme_application_only_sets_validated_colors_and_keeps_settings_drafts',
    'data_types_have_actions_without_python_dependencies',
    'startup_cancel_never_runs_and_busy_blocks_duplicate_clicks',
    'startup_confirm_passes_exact_preview_revision_and_partial_failure',
    'startup_success_reports_only_this_plans_completed_steps',
    'startup_first_host_failure_keeps_diagnostics_as_text_without_started_claim',
    'startup_expired_confirmation_is_not_success_or_step_failure',
    'startup_cancelled_dialog_revokes_only_and_ignores_success_reply',
    'startup_invalid_step_response_does_not_become_success',
    'startup_success_with_a_failed_step_is_rejected',
    'startup_unknown_completed_ids_cannot_claim_started_programs',
    'startup_transport_failures_and_refresh_failure_unlock_without_retry',
    'game_workspace_navigation_is_single_page_and_never_writes',
    'game_cross_page_drafts_and_active_save_together',
    'game_same_kind_ids_keep_independent_drafts_through_metadata_add_delete',
    'game_reload_cancel_has_zero_requests_and_keeps_draft',
    'game_reload_failure_keeps_old_data_and_retry_refreshes_environment',
    'game_late_reload_cannot_overwrite_edits',
    'game_save_reconciles_cleaned_response_and_refreshes_environment',
    'game_save_response_preserves_newer_cross_page_edits_and_additions',
    'game_kind_migrates_old_default_but_keeps_custom_url',
    'game_tabs_support_arrow_home_end_keyboard_navigation',
    'game_input_types_leave_title_and_checkbox_semantics_intact',
    'game_missing_plugins_keep_repair_route_and_clear_market_filters',
    'game_environment_uses_selected_id_not_active_runtime',
    'game_dirty_host_action_requires_explicit_save_and_never_implicitly_starts',
    'game_selected_plugin_setup_detail_and_return_target_are_not_active',
    'game_tab_focus_survives_click_and_blur_change',
    'game_empty_reload_does_not_display_previous_active_environment',
    'game_failed_save_retains_every_page_and_allows_retry',
    'game_save_preserves_deletion_and_active_change_after_sent_revision',
    'game_late_environment_response_stays_on_selected_page',
    'game_metadata_refresh_does_not_leave_configuration_load_busy',
    'game_cold_load_and_failure_block_add_and_save_until_success',
    'game_kind_only_diagnostics_do_not_claim_exact_configuration_connection',
    'game_saved_same_kind_active_change_requires_successful_restart',
    'game_restart_completion_does_not_clear_newer_saved_configuration',
    'game_successful_start_clears_pending_saved_configuration',
    'console_tabs_switch_one_panel_and_keep_aria',
    'console_tabs_keyboard_arrow_wrap_home_end',
    'console_tab_switch_preserves_unsubmitted_inputs',
    'console_late_media_result_lands_in_hidden_tab',
    'console_status_failure_hides_actions_instead_of_enabling_them',
    'console_status_success_marks_program_running',
    'env_health_starts_unknown_and_follows_real_check',
    'env_next_step_jump_activates_reported_step',
    'env_check_failure_is_visible_and_never_success',
    'env_check_transport_failure_does_not_stay_checking',
    'env_check_failure_clears_stale_guide_badge',
    'env_network_tab_keeps_form_mounted',
    'console_poll_syncs_sidebar_program_status',
    'check_running_then_poll_failure_keeps_one_verdict',
    'poll_failure_then_check_agrees_on_running',
    'poll_failure_after_stopped_check_never_claims_more',
    'poll_success_overrides_stale_check_miss',
    'env_preview_with_room_points_to_stop_then_start',
    'start_host_null_mode_stays_unknown',
    'env_next_preview_mode_matches_real_start_mode',
    'env_recheck_hides_stale_next_jump_until_result',
    'env_step_one_banner_offers_direct_setup',
    'env_next_step_jump_stays_a_jump_for_later_steps',
    'setup_progress_shows_stage_percent_and_live_detail',
    'setup_progress_detail_never_leaks_outside_the_progress_card',
    'plugin_action_feedback_stays_inside_the_fixed_action_row',
    'game_nav_is_visible_before_plugins_finish_loading',
    'titlebar_drives_window_buttons_and_breadcrumb',
):
    setattr(LauncherFrontendBehaviorTests, 'test_' + _name, _behavior(_name))


for _edition in ('python', 'go'):
    for _case in ('network_read_preserves_new_input', 'network_newest_read_wins',
                  'network_save_preserves_pending_draft', 'guide_read_preserves_new_input',
                  'guide_newest_read_wins', 'guide_read_before_save_cannot_restore_old_key',
                  'guide_enter_cannot_repeat_save', 'guide_save_preserves_new_key',
                  'guide_room_save_preserves_new_input'):
        _name = f'bounded_{_case}_{_edition}'
        setattr(LauncherFrontendBehaviorTests, 'test_' + _name, _behavior(_name))
for _case in ('env_save_does_not_close_newer_draft',
              'env_old_save_cannot_touch_reopened_editor_success',
              'env_old_save_cannot_touch_reopened_editor_failure'):
    _name = 'bounded_' + _case
    setattr(LauncherFrontendBehaviorTests, 'test_' + _name, _behavior(_name))


class LauncherStructureTests(unittest.TestCase):
    """Static guarantees the reflow must keep: unique ids, visible errors, themed surfaces."""

    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / 'launcher_ui' / 'index.html').read_text(encoding='utf-8')
        cls.css = (ROOT / 'launcher_ui' / 'app.css').read_text(encoding='utf-8')
        cls.js = (ROOT / 'launcher_ui' / 'app.js').read_text(encoding='utf-8')

    def test_ids_are_unique_across_the_whole_page(self):
        ids = re.findall(r'\bid="([^"]+)"', self.html)
        self.assertEqual(len(ids), len(set(ids)), 'a duplicate id would make $_1 pick the wrong node')

    def test_field_errors_are_not_buried_in_collapsible_details(self):
        for error_id in ('errLlmBaseUrl', 'errDeepseekKey', 'errLlmModel', 'errDouyinRoom'):
            before = self.html[:self.html.index(f'id="{error_id}"')]
            depth = before.count('<details') - before.count('</details>')
            self.assertEqual(depth, 0, f'{error_id} must stay visible outside <details>')

    def test_settings_action_bar_no_longer_hardcodes_a_light_gradient(self):
        self.assertNotIn('rgba(244, 245, 247', self.css)
        block = self.css[self.css.index('#panel-settings > .settings-actions'):]
        self.assertIn('var(--bg)', block[:400])

    def test_python_bridge_entry_points_are_still_exported(self):
        for hook in ('window.setProgress', 'window.setSetupStep', 'window.appendLog',
                     'window.appendLogs', 'window.applyCheck'):
            self.assertIn(hook, self.js)

    def test_env_guide_badge_starts_with_zero_done(self):
        self.assertIn('id="envGuideBadge">0/5<', self.html,
                      'the pre-check badge must not claim a completed step')

    def test_hover_never_lifts_elements(self):
        """悬停只给颜色/描边反馈，不做位移：整页上浮在桌面 UI 里显得廉价且晃眼。"""
        for block in re.findall(r'[^{}]*:hover[^{]*\{[^}]*\}', self.css):
            self.assertNotIn('translateY(-', block,
                             f'hover must not lift elements: {block.strip()[:90]}')

    def test_plugin_cards_stay_flat_on_hover(self):
        rule = self.css[self.css.index('.plugin-card.is-clickable:hover'):]
        self.assertNotIn('transform', rule.split('}')[0],
                         'plugin cards must not float on hover')

    def test_console_task_panels_hold_single_control_copies(self):
        for control in ('testText', 'mediaPrompt', 'musicQuery', 'chatLog', 'mediaHistory'):
            self.assertEqual(self.html.count(f'id="{control}"'), 1, f'{control} must exist exactly once')

    def test_obs_actions_are_not_buried_at_the_bottom(self):
        bar = self.html.index('id="obsActionBar"')
        self.assertLess(bar, self.html.index('id="obsPresets"'),
                        'the OBS actions must sit above the presets, not under the layout editor')
        self.assertLess(bar, self.html.index('id="obsCustom"'))
        for button in ('btnObsApply', 'btnObsSave', 'btnObsPreview', 'btnObsRestart'):
            self.assertGreater(self.html.index(f'id="{button}"'), bar,
                               f'{button} must live in the top action bar')

    def test_obs_actionbar_sticks_while_scrolling(self):
        block = self.css[self.css.index('.obs-actionbar {'):].split('}')[0]
        self.assertIn('position: sticky', block)
        self.assertIn('var(--panel-pad-top', block,
                      'the sticky offset must cover the panel top padding, or content peeks above it')

    def test_env_progress_does_not_leak_into_the_obs_bar(self):
        self.assertIn("setProgress(1, '检查运行环境…', 'env')", self.js)
        self.assertIn("setProgress(2, '准备安装依赖…', 'env')", self.js)
        self.assertIn("setProgress(3, '生成 OBS 场景…', 'obs')", self.js)

    def test_titlebar_replaces_the_native_caption(self):
        self.assertLess(self.html.index('id="titlebar"'), self.html.index('class="app"'),
                        'the custom title bar must sit above the app shell')
        for control in ('btnWinMin', 'btnWinMax', 'btnWinClose'):
            self.assertEqual(self.html.count(f'id="{control}"'), 1)
        block = self.css[self.css.index('.titlebar {'):].split('}')[0]
        self.assertIn('height: 48px', block)
        self.assertNotIn('border-bottom', block, 'the title bar is one piece with the app, no divider under it')
        side = self.css[self.css.index('.titlebar-side {'):].split('}')[0]
        self.assertIn('var(--sidebar)', side)
        self.assertIn('border-right', side)

    def test_page_hands_titlebar_and_edge_presses_to_the_window(self):
        """页面盖满整个窗口，系统收不到标题栏和边框的鼠标消息，必须由页面转过去。"""
        self.assertIn('class="resize-layer"', self.html)
        for edge in ('top', 'bottom', 'left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right'):
            self.assertEqual(self.html.count(f'data-edge="{edge}"'), 1)
            self.assertIn(f'i[data-edge="{edge}"]', self.css)
        for call in ("fire('window_drag')", "fire('window_dblclick')", "fire('window_resize'"):
            self.assertIn(call, self.js)
        self.assertIn("onControls(event)", self.js, 'the window buttons must never start a drag')
        self.assertIn('body.is-maximized .resize-layer', self.css)

    def test_plugin_status_lines_never_change_height(self):
        block = self.css[self.css.index('#pluginListStatus,'):].split('}')[0]
        self.assertIn('height: 1.6em', block)
        self.assertIn('text-overflow: ellipsis', block)
        self.assertIn('.plugin-actions .plugin-feedback', self.css)


if __name__ == '__main__':
    unittest.main()
