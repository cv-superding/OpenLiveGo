"""彩排实验室单测：真实 ingress→scheduler→worker→hub.play 管线，假形象页注入故障。

付费/网络边界（Brain/TTS）默认用快速假件加速断言；另有一条用真实 offline 提供商，
证明零成本也能跑通整条管线。不连网、不接平台、不开浏览器。
"""
import asyncio
from types import SimpleNamespace
import unittest
import uuid

from host.rehearsal import Rehearsal, evaluate, make_item, matches, run_scenario


class FastBrain:
    async def generate(self, topic, game, context=None):
        return {'text': '彩排台词', 'emotion': 'neutral'}


class FastTTS:
    def __init__(self):
        self.store = SimpleNamespace(protected=set())

    async def synthesize(self, text):
        return {'id': uuid.uuid4().hex, 'duration_s': 0.05, 'audio_url': '/audio/x.wav', 'visemes': []}


def danmaku(name='小明', text='在吗？', uid='1'):
    return {'kind': 'danmaku', 'name': name, 'text': text, 'uid': uid}


class RehearsalTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, steps, settle=0.5, real=False, **kw):
        brain, tts = (None, None) if real else (FastBrain(), FastTTS())
        harness = Rehearsal(brain=brain, tts=tts, **kw)
        await harness.start()
        try:
            await harness.run(steps)
            await asyncio.sleep(settle)
            return harness.report()
        finally:
            await harness.close()

    async def test_happy_path_with_real_offline_providers(self):
        report = await self._run([
            {'action': 'inject', 'events': [
                danmaku('海盐汽水', '为什么先防御？', '101'),
                {'kind': 'sc', 'name': '深海潜水员', 'text': '这牌好厉害！', 'uid': '102'},
                {'kind': 'follow', 'name': '新朋友', 'uid': '104'},
                {'kind': 'like', 'name': '珍珠泡泡', 'text': '点了 12 个赞', 'uid': '105'},
            ]},
            {'action': 'wait', 'seconds': 2.5},
        ], settle=0.3, real=True)
        self.assertGreaterEqual(report['accepted'], 4)
        self.assertGreaterEqual(report['outcomes'].get('ended', 0), 3)
        self.assertEqual(report['dropped_full'], 0)

    async def test_ack_drop_times_out_and_backs_off(self):
        report = await self._run([
            {'action': 'inject', 'events': [danmaku()]},
            {'action': 'wait', 'seconds': 0.6},
        ], fault='drop', audio_grace=0.05)
        self.assertGreaterEqual(report['outcomes'].get('timeout', 0), 1)
        self.assertGreaterEqual(report['avatar']['ack_timeouts'], 1)

    async def test_ack_delay_within_grace_ends(self):
        report = await self._run([
            {'action': 'inject', 'events': [danmaku()]},
            {'action': 'wait', 'seconds': 0.6},
        ], fault='delay', delay=0.02, audio_grace=0.3)
        self.assertGreaterEqual(report['outcomes'].get('ended', 0), 1)

    async def test_ack_delay_beyond_grace_times_out(self):
        report = await self._run([
            {'action': 'inject', 'events': [danmaku()]},
            {'action': 'wait', 'seconds': 0.7},
        ], fault='delay', delay=0.4, audio_grace=0.05)
        self.assertGreaterEqual(report['outcomes'].get('timeout', 0), 1)

    async def test_ack_error_is_reported(self):
        report = await self._run([
            {'action': 'inject', 'events': [danmaku()]},
            {'action': 'wait', 'seconds': 0.5},
        ], fault='error')
        self.assertGreaterEqual(report['outcomes'].get('error', 0), 1)

    async def test_rate_limit_bounds_spoken_lines(self):
        report = await self._run([
            {'action': 'inject', 'events': [danmaku(f'观众{i}', f'第{i}条？', str(i)) for i in range(5)]},
            {'action': 'wait', 'seconds': 0.8},
        ], scheduler_overrides={'requests_per_minute': 1})
        self.assertEqual(report['popped_total'], 1)
        self.assertGreaterEqual(report['peak_scheduler_queue'], 4)

    async def test_queue_flood_is_bounded(self):
        report = await self._run([
            {'action': 'flood', 'count': 100, 'kind': 'danmaku'},
            {'action': 'wait', 'seconds': 0.5},
        ], queue_size=20)
        self.assertEqual(report['injected'], 100)
        self.assertEqual(report['dropped_full'], 80)
        self.assertEqual(report['peak_ingress_queue'], 20)

    async def test_avatar_reconnect_resumes_speech(self):
        report = await self._run([
            {'action': 'disconnect'},
            {'action': 'inject', 'events': [danmaku('小明', '断线时发的？', '1')]},
            {'action': 'wait', 'seconds': 0.6},
            {'action': 'set_fault', 'fault': 'ok'},
            {'action': 'reconnect'},
            {'action': 'inject', 'events': [danmaku('小红', '重连后发的？', '2')]},
            {'action': 'wait', 'seconds': 0.8},
        ])
        self.assertGreaterEqual(report['outcomes'].get('ended', 0), 1)
        self.assertEqual(report['avatar']['player_id'], 'rehearsal-avatar')

    async def test_follow_and_sc_are_accepted_and_spoken(self):
        report = await self._run([
            {'action': 'inject', 'events': [
                {'kind': 'follow', 'name': '新粉', 'uid': '11'},
                {'kind': 'sc', 'name': '老板', 'text': '醒目留言支持一下！', 'uid': '12'},
            ]},
            {'action': 'wait', 'seconds': 0.8},
        ])
        self.assertGreaterEqual(report['accepted'], 2)
        self.assertGreaterEqual(report['outcomes'].get('ended', 0), 2)
        self.assertGreaterEqual(report['popped_by_kind'].get('chat', 0), 2)

    async def test_run_scenario_evaluates_expectations(self):
        report = await run_scenario({
            'name': 'mini-error', 'fault': 'error',
            'steps': [{'action': 'inject', 'events': [danmaku()]}, {'action': 'wait', 'seconds': 0.4}],
            'settle': 0.4, 'expect': {'outcomes.error': '>=1'},
        })
        self.assertTrue(report['ok'], report['failures'])
        self.assertEqual(report['scenario'], 'mini-error')

    async def test_playback_receipt_links_source_event(self):
        report = await self._run([
            {'action': 'inject', 'events': [{'kind': 'danmaku', 'name': '小明', 'text': '在吗？',
                                             'uid': '1', 'id': 'evt-42'}]},
            {'action': 'wait', 'seconds': 0.6},
        ])
        self.assertGreaterEqual(report['outcomes'].get('ended', 0), 1)
        self.assertTrue(any('evt-42' in r.get('source_ids', []) for r in report['receipts']), report['receipts'])
        self.assertTrue(all(r.get('topic_kind') == 'chat' for r in report['receipts']))

    async def test_enter_aggregation_dedups_same_uid(self):
        report = await self._run([
            {'action': 'inject', 'events': [
                {'kind': 'enter', 'name': '甲', 'uid': '7'},
                {'kind': 'enter', 'name': '甲', 'uid': '7'},
                {'kind': 'enter', 'name': '乙', 'uid': '8'},
            ]},
            {'action': 'wait', 'seconds': 0.4},
        ])
        self.assertEqual(report['injected'], 3)
        self.assertEqual(report['accepted'], 2)


class HelperTests(unittest.TestCase):
    def test_make_item_defaults(self):
        self.assertEqual(make_item({'kind': 'enter', 'name': '甲'})['text'], '来到直播间')
        self.assertEqual(make_item({'kind': 'follow', 'name': '乙'})['text'], '关注了主播')
        self.assertIn('小花花 × 1', make_item({'kind': 'gift', 'name': '丙'})['text'])
        self.assertEqual(make_item({'kind': 'sc', 'name': '丁', 'text': '支持'})['text'], '支持')
        self.assertEqual(make_item({'kind': 'danmaku', 'name': '戊', 'text': '你好'})['uid'],
                         make_item({'kind': 'danmaku', 'name': '戊', 'text': '再见'})['uid'])

    def test_matches_operators(self):
        self.assertTrue(matches(3, '>=3'))
        self.assertTrue(matches(3, '<=3'))
        self.assertTrue(matches(3, '>2'))
        self.assertTrue(matches(3, '<4'))
        self.assertTrue(matches(3, 3))
        self.assertTrue(matches(0, 0))
        self.assertTrue(matches(True, True))
        self.assertFalse(matches(2, '>=3'))
        self.assertFalse(matches(None, '>=1'))

    def test_evaluate_reports_failures(self):
        report = {'outcomes': {'ended': 3}, 'injected': 6, 'dropped_full': 0}
        self.assertEqual(evaluate(report, {'outcomes.ended': '>=3', 'injected': 6, 'dropped_full': 0}), [])
        failures = evaluate(report, {'outcomes.ended': '>=5'})
        self.assertEqual(len(failures), 1)
        self.assertIn('outcomes.ended', failures[0])


if __name__ == '__main__':
    unittest.main()