"""Offline OBS header readiness regressions; no real bridge or OBS process."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which('node')

HARNESS = r'''
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = process.argv[2];
const html = fs.readFileSync(root + '/launcher_ui/index.html', 'utf8');
const source = fs.readFileSync(root + '/launcher_ui/app.js', 'utf8');
const pending = () => {
  let resolve, reject;
  const promise = new Promise((a, b) => { resolve = a; reject = b; });
  return {promise, resolve, reject};
};
function fixture() {
  const nodes = new Map();
  const node = id => {
    if (!nodes.has(id)) {
      const tag = html.match(new RegExp('<[^>]+id="' + id + '"[^>]*>'))?.[0] || '';
      const attrs = {};
      nodes.set(id, {disabled: /\sdisabled(?:\s|>|=)/.test(tag), textContent: '', value: '',
        dataset: {}, style: {}, classList: {toggle() {}, add() {}, remove() {}},
        setAttribute(k, v) { attrs[k] = v; }, getAttribute(k) { return attrs[k]; },
        querySelectorAll() { return []; }, addEventListener() {}});
    }
    return nodes.get(id);
  };
  let opens = 0;
  const api = {get_obs_config: async () => ({ok:true, obs:{}, sceneReady:true}),
    open_obs: async () => { opens++; return {ok:true}; }};
  const ctx = vm.createContext({document: {getElementById: node, querySelectorAll: () => [],
    querySelector: s => s === '.obs-summary' ? node('summary') : null},
    window: {addEventListener() {}, confirm: () => true}, console,
    setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
    requestAnimationFrame: f => f(), URL, bridge: api, opened: () => { opens++; }});
  vm.runInContext(source, ctx);
  const run = code => vm.runInContext(code, ctx);
  run(`api = bridge; readObsForm = () => ({}); fillObsForm = () => {};
    renderObsPreview = appendLog = () => {};
    saveObs = async () => { opened(); return {ok:true}; };`);
  return {run, node, api, opens: () => opens};
}
const tests = {};
tests.initial_header_disabled = async h => {
  assert.equal(h.node('btnObsOpen').disabled, true);
  assert.equal(h.node('btnObsRefresh').disabled, true);
};
tests.unrelated_unlock_before_first_detection = async h => {
  h.run('setToolBusy(false); setObsBusy(false);');
  assert.equal(h.node('btnObsOpen').disabled, true);
  assert.equal(h.node('btnObsRefresh').disabled, true);
};
tests.direct_open_before_detection_is_blocked = async h => {
  await h.run('openObsFromPage()');
  assert.equal(h.opens(), 0);
};
tests.header_locked_through_pending_detection = async h => {
  const d = pending(); h.api.get_obs_config = () => d.promise;
  const read = h.run('loadObs()');
  assert.equal(h.node('btnObsOpen').disabled, true);
  assert.equal(h.node('btnObsRefresh').disabled, true);
  await h.run('openObsFromPage()'); assert.equal(h.opens(), 0);
  h.run('setToolBusy(false); setObsBusy(false);');
  assert.equal(h.node('btnObsOpen').disabled, true);
  assert.equal(h.node('btnObsRefresh').disabled, true);
  d.resolve({ok:true, obs:{}, sceneReady:true}); await read;
  assert.equal(h.node('btnObsOpen').disabled, false);
  assert.equal(h.node('btnObsRefresh').disabled, false);
  await h.run('openObsFromPage()'); assert.equal(h.opens(), 1);
};
tests.initial_failure_only_allows_retry = async h => {
  h.api.get_obs_config = async () => ({ok:false, message:'read failed'});
  await h.run('loadObs()');
  assert.equal(h.node('btnObsOpen').disabled, true);
  assert.equal(h.node('btnObsRefresh').disabled, false);
  await h.run('openObsFromPage()'); assert.equal(h.opens(), 0);
  h.api.get_obs_config = async () => ({ok:true, obs:{}});
  await h.run('loadObs(true)');
  assert.equal(h.node('btnObsOpen').disabled, false);
};
tests.initial_exception_only_allows_retry = async h => {
  h.api.get_obs_config = async () => { throw new Error('bridge failed'); };
  await h.run('loadObs()');
  assert.equal(h.node('btnObsOpen').disabled, true);
  assert.equal(h.node('btnObsRefresh').disabled, false);
  assert.match(h.node('obsSummaryState').textContent, /失败/);
};
tests.read_completion_preserves_tool_lock = async h => {
  const d = pending(); h.api.get_obs_config = () => d.promise;
  const read = h.run('loadObs()');
  h.run('toolBusy = true; setToolBusy(true);');
  d.resolve({ok:true, obs:{}}); await read;
  assert.equal(h.node('btnObsOpen').disabled, true);
  assert.equal(h.node('btnObsRefresh').disabled, true);
  h.run('toolBusy = false; setToolBusy(false);');
  assert.equal(h.node('btnObsOpen').disabled, false);
  assert.equal(h.node('btnObsRefresh').disabled, false);
};
tests.stale_first_response_does_not_allow_open = async h => {
  const d = pending(); h.api.get_obs_config = () => d.promise;
  const read = h.run('loadObs()'); h.run('obsLoadSeq++;');
  d.resolve({ok:true, obs:{}}); await read;
  assert.equal(h.node('btnObsOpen').disabled, true);
  assert.equal(h.node('btnObsRefresh').disabled, false);
  await h.run('openObsFromPage()'); assert.equal(h.opens(), 0);
};
(async () => {
  const results = [];
  for (const [name, test] of Object.entries(tests)) {
    try { await test(fixture()); results.push({name, ok:true}); }
    catch (e) { results.push({name, ok:false, error:e.stack}); }
  }
  console.log(JSON.stringify(results));
})().catch(e => { console.error(e); process.exitCode = 1; });
'''


@unittest.skipUnless(NODE, 'Node is required for offline frontend tests')
class ObsHeaderReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run([NODE, '-', str(ROOT)], input=HARNESS,
                                capture_output=True, text=True, encoding='utf-8',
                                cwd=ROOT, timeout=30)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.results = {item['name']: item for item in json.loads(result.stdout)}


def _behavior(name):
    def test(self):
        result = self.results[name]
        self.assertTrue(result['ok'], result.get('error', name))
    return test


for _name in (
    'initial_header_disabled', 'unrelated_unlock_before_first_detection',
    'direct_open_before_detection_is_blocked', 'header_locked_through_pending_detection',
    'initial_failure_only_allows_retry', 'initial_exception_only_allows_retry',
    'read_completion_preserves_tool_lock', 'stale_first_response_does_not_allow_open',
):
    setattr(ObsHeaderReadinessTests, 'test_' + _name, _behavior(_name))


if __name__ == '__main__':
    unittest.main()
