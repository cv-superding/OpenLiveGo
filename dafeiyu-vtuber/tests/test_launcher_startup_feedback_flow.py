"""Real prepare/run results cross the Python -> Node app.js boundary, offline."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import test_launcher_data_plugins as backend
import test_launcher_frontend_regressions as frontend


BRIDGE_JS = r'''
(async () => {
  const results = [];
  for (const data of startupBridgeCases) {
    try {
      const h = fixture(); startupFeedbackFixture(h, data.plan);
      const calls = [];
      h.ctx.window.confirm = () => data.name !== 'cancelled';
      h.api.run_startup_plugin = async (...args) => { calls.push(args); return data.result; };
      await h.run('runPluginAction(item,"startup")');
      assert.deepEqual(calls, [[samplePlugin.id, data.plan.revision, data.name !== 'cancelled']]);
      let patterns, tone;
      switch (data.name) {
        case 'success':
          patterns = [/已完成：[^\n]*启动本地预览/, /已完成：[^\n]*OBS/, /已完成：[^\n]*打开本机画面预览/]; tone = 'ok'; break;
        case 'obs_failure':
        case 'exception':
          patterns = [/部分完成/, /已完成：[^\n]*启动本地预览/, /失败：[^\n]*OBS/,
            /未执行：[^\n]*打开本机画面预览/, /已启动的程序.*保留/]; tone = 'bad'; break;
        case 'host_failure':
          patterns = [/失败：[^\n]*启动本地预览/, /未执行：[^\n]*OBS/, /模型接口缺失/,
            /C:\/logs\/host.log/, /配置/]; tone = 'bad'; break;
        case 'cancelled':
          patterns = [/已取消/, /未执行：[^\n]*启动本地预览/]; tone = ''; break;
        case 'expired':
          patterns = [/重新预览并确认/, /未执行：[^\n]*启动本地预览/]; tone = 'warn'; break;
        case 'invalid':
          patterns = [/失败：[^\n]*启动本地预览/, /未执行：[^\n]*OBS/]; tone = 'bad'; break;
        default: throw Error('unhandled bridge scenario');
      }
      const text = assertStartupFeedback(h, patterns, tone);
      if (['host_failure','cancelled','expired','invalid'].includes(data.name))
        assert.doesNotMatch(text, /已完成：|已启动|程序.*保留/);
      if (data.name === 'success') assert.doesNotMatch(text, /失败：|未执行：|部分完成|需要配置|日志：/);
      if (data.name === 'obs_failure') assert.match(text, /OBS 场景生成失败/);
      if (data.name === 'exception') assert.match(text, /OSError/);
      if (data.name === 'host_failure') {
        assert.ok(text.includes('<img src=x>模型接口缺失'));
        assert.ok(h.$('log').textContent.includes('<img src=x>模型接口缺失'));
        assert.equal(h.$('pdStatus').querySelector('img'), null);
        assert.equal(h.$('log').querySelector('img'), null);
      }
      assert.equal(h.run('pluginRestartRequired'), false);
      assert.deepEqual(data.calls, data.expectedCalls, 'backend must stop at the failed step');
      results.push({name:data.name,ok:true});
    } catch (error) { results.push({name:data.name,ok:false,error:error.stack}); }
  }
  console.log(JSON.stringify(results));
})().catch(error => { console.error(error); process.exitCode = 1; });
'''


@unittest.skipUnless(frontend.NODE, 'installed Node required for offline app.js harness')
class LauncherStartupFeedbackFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cases = []
        for name in ('success', 'obs_failure', 'host_failure', 'exception',
                     'cancelled', 'expired', 'invalid'):
            case = backend.LauncherDataPluginTests()
            try:
                case.setUp()
                case.preset()
                host_result = {'ok': True, 'mode': 'preview', 'message': '主播已启动'}
                if name == 'host_failure':
                    host_result = {'ok': False, 'message': '主播启动失败',
                                   'detail': '<img src=x>模型接口缺失',
                                   'logPath': 'C:/logs/host.log', 'needsConfig': True,
                                   'secret': 'must not cross the API'}
                elif name == 'invalid':
                    host_result = {'ok': 'yes', 'mode': 'preview'}
                with patch.object(case.api, '_start_host', return_value=host_result) as host, \
                        patch.object(case.api, '_open_obs', return_value={
                            'ok': name != 'obs_failure', 'message': 'OBS 场景生成失败'
                            if name == 'obs_failure' else 'OBS 已打开'}) as obs, \
                        patch.object(case.api, 'open_preview', return_value={'ok': True}) as preview, \
                        patch.object(case.api, '_stop_host') as stop:
                    plan = case.api.prepare_startup_plugin('preset')
                    if plan.get('ok') is not True:
                        raise AssertionError(plan)
                    if name == 'exception':
                        obs.side_effect = OSError('offline fixture')
                    if name == 'expired':
                        now = backend.launcher.time.monotonic()
                        with patch.object(backend.launcher.time, 'monotonic', return_value=now + 301):
                            result = case.api.run_startup_plugin('preset', plan['revision'], True)
                    else:
                        result = case.api.run_startup_plugin('preset', plan['revision'], name != 'cancelled')
                    expected_calls = {'success': (1, 1, 1), 'obs_failure': (1, 1, 0),
                                      'host_failure': (1, 0, 0), 'exception': (1, 1, 0),
                                      'cancelled': (0, 0, 0), 'expired': (0, 0, 0),
                                      'invalid': (1, 0, 0)}[name]
                    actual = (host.call_count, obs.call_count, preview.call_count)
                    stop.assert_not_called()
                if case.state['busy']:
                    raise AssertionError(name + ' left backend locked')
                cases.append({'name': name, 'plan': plan, 'result': result,
                              'calls': actual, 'expectedCalls': expected_calls})
            finally:
                case.doCleanups()
        prefix = frontend.HARNESS.rsplit('\n(async () => {', 1)[0]
        code = (prefix + '\nconst startupBridgeCases = ' + json.dumps(cases) + ';\n' + BRIDGE_JS).replace(
            'const root = process.argv[1];', 'const root = process.argv[2];')
        result = subprocess.run([frontend.NODE, '-', str(frontend.ROOT)], input=code,
                                capture_output=True, text=True, encoding='utf-8', timeout=30,
                                cwd=Path(__file__).resolve().parents[1])
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.results = {row['name']: row for row in json.loads(result.stdout)}


def _flow(name):
    def test(self):
        result = self.results[name]
        self.assertTrue(result['ok'], result.get('error', name))
    return test


for _name in ('success', 'obs_failure', 'host_failure', 'exception', 'cancelled', 'expired', 'invalid'):
    setattr(LauncherStartupFeedbackFlowTests, 'test_real_api_to_app_' + _name, _flow(_name))


if __name__ == '__main__':
    unittest.main()
