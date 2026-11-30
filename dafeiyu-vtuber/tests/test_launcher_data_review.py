"""Independent launcher data-plugin review; temporary assets and mocked OS edges only.

Run from the worktree backend with its existing environment:
  <venv-python> -B -m unittest discover -s tests -p test_launcher_data_review.py -v
The Node cases reuse the existing offline DOM harness, not a browser or host process.
"""
import json
from pathlib import Path
import subprocess
import threading
import unittest
from unittest.mock import patch

import test_launcher_data_plugins as support
import test_launcher_frontend_regressions as frontend

launcher = support.launcher


class LauncherDataReviewTests(unittest.TestCase):
    # Reuse only isolated fixture construction, not the existing test methods.
    setUp = support.LauncherDataPluginTests.setUp
    call = support.LauncherDataPluginTests.call
    install = support.LauncherDataPluginTests.install
    preset = support.LauncherDataPluginTests.preset

    def test_prepare_issues_new_confirmation_not_a_reusable_content_hash(self):
        self.preset(openObs=False, openPreview=False)
        first = self.api.prepare_startup_plugin('preset')
        second = self.api.prepare_startup_plugin('preset')
        self.assertTrue(first['ok'] and second['ok'])
        self.assertNotEqual(first['revision'], second['revision'],
                            'each preview needs its own confirmation identity, even with identical JSON/settings')

    def test_consumed_revision_cannot_replay_after_another_identical_prepare(self):
        self.preset(openObs=False, openPreview=False)
        with patch.object(self.api, '_start_host', return_value={'ok': True, 'mode': 'preview'}) as start:
            first = self.api.prepare_startup_plugin('preset')
            self.assertTrue(self.api.run_startup_plugin('preset', first['revision'], True)['ok'])
            self.assertFalse(self.api.run_startup_plugin('preset', first['revision'], True)['ok'])
            self.assertTrue(self.api.prepare_startup_plugin('preset')['ok'])
            replay = self.api.run_startup_plugin('preset', first['revision'], True)
        self.assertFalse(replay['ok'], 'a new preview must not reactivate an already consumed revision')
        self.assertEqual(start.call_count, 1)

    def test_expired_confirmation_performs_no_startup_action(self):
        self.preset(openObs=False, openPreview=False)
        with patch.object(launcher.time, 'monotonic', return_value=100):
            prepared = self.api.prepare_startup_plugin('preset')
        with patch.object(launcher.time, 'monotonic', return_value=401), \
                patch.object(self.api, '_start_host', return_value={'ok': True, 'mode': 'preview'}) as start:
            result = self.api.run_startup_plugin('preset', prepared['revision'], True)
        self.assertFalse(result['ok'])
        start.assert_not_called()

    def test_parallel_confirmed_execution_is_exclusive_and_then_nonreplayable(self):
        self.preset(openObs=False, openPreview=False)
        prepared = self.api.prepare_startup_plugin('preset')
        entered, release = threading.Event(), threading.Event()
        results = []

        def start(mode):
            entered.set()
            if not release.wait(3):
                raise AssertionError('review fixture timed out')
            return {'ok': True, 'mode': mode}

        with patch.object(self.api, '_start_host', side_effect=start) as action:
            worker = threading.Thread(target=lambda: results.append(
                self.api.run_startup_plugin('preset', prepared['revision'], True)))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                concurrent = self.api.run_startup_plugin('preset', prepared['revision'], True)
                self.assertFalse(concurrent['ok'])
            finally:
                release.set()
                worker.join(4)
            self.assertFalse(worker.is_alive())
            self.assertTrue(results[0]['ok'])
            self.assertFalse(self.api.run_startup_plugin('preset', prepared['revision'], True)['ok'])
            self.assertEqual(action.call_count, 1)
        self.assertFalse(self.state['busy'])

    def test_runtime_mode_changed_since_preview_prevents_all_actions(self):
        self.preset()
        prepared = self.api.prepare_startup_plugin('preset')
        self.health.return_value = True
        with patch.object(self.api, '_current_host_mode', return_value='live'), \
                patch.object(self.api, '_start_host') as start, \
                patch.object(self.api, '_open_obs') as obs, \
                patch.object(self.api, 'open_preview') as preview:
            result = self.api.run_startup_plugin('preset', prepared['revision'], True)
        self.assertFalse(result['ok'])
        start.assert_not_called()
        obs.assert_not_called()
        preview.assert_not_called()

    def test_changed_settings_disabled_and_uninstalled_presets_are_blocked(self):
        for change in ('settings', 'disabled', 'uninstalled'):
            with self.subTest(change=change):
                plugin_id = 'preset-' + change
                folder = self.install(plugin_id, 'startup', {'schema': 1, 'hostMode': 'preview'})
                prepared = self.api.prepare_startup_plugin(plugin_id)
                self.assertTrue(prepared['ok'], prepared)
                if change == 'settings':
                    self.config['server'] = {'port': 19876}
                elif change == 'disabled':
                    support.plugin_market.set_enabled(plugin_id, False)
                else:
                    (folder / 'plugin.json').unlink()
                with patch.object(self.api, '_start_host') as start:
                    result = self.api.run_startup_plugin(plugin_id, prepared['revision'], True)
                self.assertFalse(result['ok'])
                start.assert_not_called()

    def test_startup_json_cannot_select_an_executable_or_custom_command(self):
        for field in ('command', 'args', 'shell', 'script', 'url'):
            with self.subTest(field=field):
                plugin_id = 'unsafe-' + field
                self.install(plugin_id, 'startup', {'schema': 1, 'hostMode': 'preview', field: 'review-never-run'})
                with patch.object(launcher.subprocess, 'Popen', side_effect=AssertionError('unexpected process')) as spawn, \
                        patch.object(self.api, '_start_host') as start, \
                        patch.object(self.api, '_open_obs') as obs:
                    self.assertFalse(self.api.prepare_startup_plugin(plugin_id)['ok'])
                    self.assertFalse(self.api.run_startup_plugin(plugin_id, 'unprepared', True)['ok'])
                spawn.assert_not_called()
                start.assert_not_called()
                obs.assert_not_called()


REVIEW_JS = r'''
function themeDocument(h) {
  const colors = {};
  h.doc.documentElement = h.doc.querySelector('html');
  h.doc.documentElement.style.setProperty = (key, value) => { colors[key] = value; };
  h.doc.documentElement.style.removeProperty = key => { delete colors[key]; };
  const select = h.$('launcherTheme');
  let selected = select.value;
  // Native HTMLSelectElement.value cannot select a value absent from options.
  // The shared small DOM intentionally omits this rule; enforce it for this race.
  Object.defineProperty(select, 'value', {
    get() { return select.options.some(option => option.value === selected) ? selected : ''; },
    set(value) { selected = select.options.some(option => option.value === String(value)) ? String(value) : ''; },
  });
  return colors;
}
const installedTheme = {...samplePlugin, id:'review-theme', name:'Review theme',
  type:'theme', installedType:'theme', installed:true, enabled:true, installedCompatible:true};
tests.review_theme_before_catalog_keeps_the_saved_selection = async h => {
  const colors = themeDocument(h);
  const catalog = deferred();
  h.api.list_plugins = () => catalog.promise;
  h.api.get_launcher_theme = async () => ({ok:true,pluginId:'review-theme',tokens:{accent:'#123456'}});
  const loading = h.run('loadPlugins()');
  await h.run('loadLauncherTheme()');
  assert.equal(colors['--accent'], '#123456');
  catalog.resolve({ok:true,items:[installedTheme]});
  await loading;
  assert.equal(h.$('launcherTheme').value, 'review-theme',
    'saved theme response arriving before catalog must not leave the selector on Default');
};
tests.review_explicit_default_choice_survives_late_theme_response = async h => {
  themeDocument(h);
  const read = deferred();
  h.api.list_plugins = async () => ({ok:true,items:[installedTheme]});
  h.api.get_launcher_theme = () => read.promise;
  h.bind();
  await tick();
  h.$('launcherTheme').value = 'review-theme';
  await h.$('launcherTheme').emit('change');
  h.$('launcherTheme').value = '';
  await h.$('launcherTheme').emit('change');
  read.resolve({ok:true,pluginId:'review-theme',tokens:{accent:'#123456'}});
  await tick();
  assert.equal(h.$('launcherTheme').value, '', 'the explicit Default draft is not absence of user choice');
};
tests.review_startup_cancel_revokes_prepared_confirmation = async h => {
  let pending = false, executions = 0;
  h.ctx.item = {...samplePlugin,type:'startup',installedType:'startup',installed:true,enabled:true};
  h.api.prepare_startup_plugin = async () => {
    pending = true;
    return {ok:true,revision:'review-once',steps:[{id:'host',label:'preview'}]};
  };
  h.api.run_startup_plugin = async (id, revision, confirmed) => {
    assert.equal(revision, 'review-once');
    if (confirmed === true) executions++;
    pending = false;
    return {ok:false,cancelled:true};
  };
  h.ctx.window.confirm = () => false;
  await h.run('runPluginAction(item,"startup")');
  assert.equal(executions, 0);
  assert.equal(pending, false, 'Cancel must revoke the backend preparation, not merely close the dialog');
};
tests.review_startup_success_does_not_invent_host_restart_requirement = async h => {
  h.ctx.item = {...samplePlugin,type:'startup',installedType:'startup',installed:true,enabled:true};
  h.run('state.hostAlive = true; pluginRestartRequired = false;');
  h.api.prepare_startup_plugin = async () => ({ok:true,revision:'review-once',steps:[{id:'preview',label:'preview'}]});
  h.api.run_startup_plugin = async () => reviewStartupResult;
  h.api.list_plugins = async () => ({ok:true,items:[],hostRunning:true,restartRequired:false});
  await h.run('runPluginAction(item,"startup")');
  assert.equal(h.run('pluginRestartRequired'), false,
    'a successful launcher-only startup preset must not suggest restarting the host');
};
tests.review_theme_preview_and_save_preserve_setting_and_persona_drafts = async h => {
  themeDocument(h);
  h.render(h.settings([], 'saved-room'));
  h.$('set-env-ROOM').value = 'draft-room';
  h.$('personaText').value = 'draft-persona';
  const group = h.$('settingsBody').children[0];
  let saves = 0;
  h.api.save_env_config = async () => { saves++; return {ok:true}; };
  h.api.get_env_config = async () => { throw Error('theme must not reload settings'); };
  h.api.preview_launcher_theme = h.api.set_launcher_theme = async id =>
    ({ok:true,pluginId:id,tokens:{accent:'#123456'}});
  await h.run('changeLauncherTheme("review-theme", true)');
  await h.run('changeLauncherTheme("review-theme", false)');
  assert.equal(h.$('set-env-ROOM').value, 'draft-room');
  assert.equal(h.$('personaText').value, 'draft-persona');
  assert.equal(h.$('settingsBody').children[0], group);
  assert.equal(saves, 0);
};
tests.review_uninstalled_or_disabled_data_actions_never_reach_bridge = async h => {
  let calls = 0;
  h.api.prepare_startup_plugin = h.api.set_launcher_theme = async () => { calls++; return {ok:false}; };
  for (const action of ['apply','startup']) {
    for (const flags of [{installed:false,enabled:true},{installed:true,enabled:false},{installed:true,enabled:true,installedCompatible:false}]) {
      h.ctx.item = {...samplePlugin,...flags};
      h.ctx.action = action;
      await h.run('runPluginAction(item,action)');
    }
  }
  assert.equal(calls, 0);
};
(async () => {
  const results = [];
  for (const [name, test] of Object.entries(tests)) {
    if (!name.startsWith('review_')) continue;
    try { await test(fixture()); results.push({name,ok:true}); }
    catch (error) { results.push({name,ok:false,error:error.stack}); }
  }
  console.log(JSON.stringify(results));
})().catch(error => { console.error(error); process.exitCode = 1; });
'''


@unittest.skipUnless(frontend.NODE, 'installed Node required for existing offline DOM harness')
class LauncherDataFrontendReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Feed the real API result into the frontend, so either a backend
        # restartRequired=False or a frontend launcher-only exemption is valid.
        case = LauncherDataReviewTests()
        try:
            case.setUp()
            case.preset(hostMode='none', openObs=False, openPreview=True)
            case.health.return_value = True
            with patch.object(case.api, 'open_preview', return_value={'ok': True}):
                plan = case.api.prepare_startup_plugin('preset')
                startup_result = case.api.run_startup_plugin('preset', plan['revision'], True)
            if not startup_result.get('ok'):
                raise AssertionError(startup_result)
        finally:
            case.doCleanups()
        prefix = frontend.HARNESS.rsplit('\n(async () => {', 1)[0]
        result_fixture = '\nconst reviewStartupResult = ' + json.dumps(startup_result) + ';\n'
        code = (prefix + result_fixture + REVIEW_JS).replace(
            'const root = process.argv[1];', 'const root = process.argv[2];')
        result = subprocess.run([frontend.NODE, '-', str(frontend.ROOT)], input=code,
                                capture_output=True, text=True, encoding='utf-8', timeout=30,
                                cwd=Path(__file__).resolve().parents[1])
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.results = {item['name']: item for item in json.loads(result.stdout)}

    def check(self, name):
        result = self.results[name]
        self.assertTrue(result['ok'], result.get('error', name))

    def test_theme_before_catalog_keeps_the_saved_selection(self):
        self.check('review_theme_before_catalog_keeps_the_saved_selection')

    def test_explicit_default_choice_survives_late_theme_response(self):
        self.check('review_explicit_default_choice_survives_late_theme_response')

    def test_startup_cancel_revokes_prepared_confirmation(self):
        self.check('review_startup_cancel_revokes_prepared_confirmation')

    def test_startup_success_does_not_invent_host_restart_requirement(self):
        self.check('review_startup_success_does_not_invent_host_restart_requirement')

    def test_theme_preview_and_save_preserve_setting_and_persona_drafts(self):
        self.check('review_theme_preview_and_save_preserve_setting_and_persona_drafts')

    def test_uninstalled_or_disabled_data_actions_never_reach_bridge(self):
        self.check('review_uninstalled_or_disabled_data_actions_never_reach_bridge')


if __name__ == '__main__':
    unittest.main()
