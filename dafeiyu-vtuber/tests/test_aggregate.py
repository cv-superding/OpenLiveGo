"""跨平台事件聚合与 config 驱动的社交阈值单测。不连网。"""
import random
import tempfile
import unittest

from host.aggregate import EventAggregator
from host.memory import Memory
from host.social import Social


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class AggregatorTests(unittest.TestCase):
    def test_enter_dedup_per_uid_and_expiry(self):
        clock = Clock()
        agg = EventAggregator({'enter_gap_seconds': 60}, clock)
        item = {'kind': 'enter', 'uid': '1', 'text': '来到直播间'}
        self.assertTrue(agg.admit(item))
        self.assertFalse(agg.admit(item))
        self.assertTrue(agg.admit({'kind': 'enter', 'uid': '2'}))
        clock.now = 61
        self.assertTrue(agg.admit(item))

    def test_follow_dedup_per_uid(self):
        agg = EventAggregator({'follow_gap_seconds': 90}, Clock())
        self.assertTrue(agg.admit({'kind': 'follow', 'uid': '1'}))
        self.assertFalse(agg.admit({'kind': 'follow', 'uid': '1'}))
        self.assertTrue(agg.admit({'kind': 'follow', 'uid': '2'}))

    def test_gift_dedup_by_uid_and_text(self):
        clock = Clock()
        agg = EventAggregator({'gift_gap_seconds': 10}, clock)
        a = {'kind': 'gift', 'uid': '1', 'text': '送出 小花花 × 1'}
        self.assertTrue(agg.admit(a))
        self.assertFalse(agg.admit(a))
        self.assertTrue(agg.admit({'kind': 'gift', 'uid': '1', 'text': '送出 跑车 × 1'}))
        self.assertTrue(agg.admit({'kind': 'gift', 'uid': '2', 'text': '送出 小花花 × 1'}))
        clock.now = 11
        self.assertTrue(agg.admit(a))

    def test_danmaku_sc_like_guard_always_admitted(self):
        agg = EventAggregator({}, Clock())
        for kind in ('danmaku', 'sc', 'like', 'guard'):
            for _ in range(3):
                self.assertTrue(agg.admit({'kind': kind, 'uid': '1', 'text': 'x'}))

    def test_zero_gap_disables_dedup(self):
        agg = EventAggregator({'enter_gap_seconds': 0, 'follow_gap_seconds': 0, 'gift_gap_seconds': 0}, Clock())
        for kind in ('enter', 'follow', 'gift'):
            self.assertTrue(agg.admit({'kind': kind, 'uid': '1', 'text': 'x'}))
            self.assertTrue(agg.admit({'kind': kind, 'uid': '1', 'text': 'x'}))

    def test_tables_are_bounded(self):
        agg = EventAggregator({'enter_gap_seconds': 1000, 'follow_gap_seconds': 1000,
                               'gift_gap_seconds': 1000, 'aggregate_max_keys': 5}, Clock())
        for i in range(50):
            agg.admit({'kind': 'enter', 'uid': str(i)})
            agg.admit({'kind': 'follow', 'uid': str(i)})
            agg.admit({'kind': 'gift', 'uid': str(i), 'text': f'礼物{i}'})
        self.assertLessEqual(len(agg._enter), 5)
        self.assertLessEqual(len(agg._follow), 5)
        self.assertLessEqual(len(agg._gift), 5)

    def test_defaults_match_config_yaml(self):
        agg = EventAggregator(None, Clock())
        self.assertEqual((agg.enter_gap, agg.follow_gap, agg.gift_gap, agg.max_keys), (60, 90, 10, 2000))

    def test_both_platform_shapes_normalize_the_same(self):
        # B站 Handler 与抖音 Bridge 出队结构一致：kind/uid/text。同一套聚合规则适用。
        clock = Clock()
        agg = EventAggregator({'follow_gap_seconds': 90}, clock)
        bili = {'id': 'sc-1', 'kind': 'follow', 'uid': '42', 'name': '小明', 'text': '关注了主播'}
        douyin = {'id': 'dy-1', 'kind': 'follow', 'uid': '42', 'name': '小明', 'text': '关注了主播'}
        self.assertTrue(agg.admit(bili))
        self.assertFalse(agg.admit(douyin))


class SocialConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.memory = Memory(self.tmp.name)
        self.memory.ensure()
        self.clock = Clock()

    def tearDown(self):
        self.tmp.cleanup()

    def test_cheer_gap_from_config(self):
        s = Social(self.memory, clock=self.clock, config={'cheer_gap_seconds': 10})
        item = {'kind': 'like', 'uid': '1', 'name': '甲', 'text': '点了 5 个赞'}
        self.assertIsNotNone(s.cheer(item))
        self.assertIsNone(s.cheer(item))
        self.clock.now = 11
        self.assertIsNotNone(s.cheer(item))

    def test_follow_gap_from_config(self):
        s = Social(self.memory, clock=self.clock, config={'follow_gap_seconds': 5})
        item = {'kind': 'follow', 'uid': '1', 'name': '甲'}
        self.assertIsNotNone(s.followed(item))
        self.assertIsNone(s.followed(item))
        self.clock.now = 6
        self.assertIsNotNone(s.followed(item))

    def test_greet_gap_from_config(self):
        s = Social(self.memory, clock=self.clock, config={'greet_gap_seconds': 7})
        self.assertEqual(s.greet_gap, 7)

    def test_gift_chance_from_config(self):
        item = {'kind': 'gift', 'uid': '1', 'name': '甲', 'text': '送出 小花花 × 1'}
        always = Social(self.memory, clock=self.clock, config={'gift_chance': 1.0}, rng=random.Random(0))
        never = Social(self.memory, clock=self.clock, config={'gift_chance': 0.0})
        self.assertEqual(always.chance(item, False), 1.0)
        self.assertEqual(never.chance(item, False), 0.0)

    def test_defaults_match_legacy_when_no_config(self):
        s = Social(self.memory, clock=self.clock)
        self.assertEqual((s.cheer_gap, s.follow_gap, s.greet_gap, s.gift_chance), (240, 90, 150, 0.7))

    def test_pick_exposes_source_ids(self):
        s = Social(self.memory, clock=self.clock, rng=random.Random(0), config={'gift_chance': 1.0})
        items = [{'id': 'e1', 'kind': 'gift', 'uid': '1', 'name': '甲', 'text': '送出 小花花 × 1', 'count': 1, 'at': 0}]
        text = s.pick(items)
        self.assertIsNotNone(text)
        self.assertIn('e1', s.last_ids)


if __name__ == '__main__':
    unittest.main()