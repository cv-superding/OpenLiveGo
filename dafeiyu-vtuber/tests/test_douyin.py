"""抖音接入的帧级单测：不连网，直接构造 protobuf 帧喂给 Bridge._wsOnMessage。

覆盖历史上只能靠真实弹幕才能验证的部分：gzip/非 gzip 帧、连击礼物去重、
点赞聚合窗口、关注、在线人数、下播控制帧、粉丝团等级、need_ack 回执。
"""
import gzip
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'vendor'))

import websocket  # noqa: E402
from douyin_live.douyin_pb.douyin import (  # noqa: E402
    ChatMessage, ControlMessage, FansClub, FansClubData, GiftMessage, GiftStruct, LikeMessage,
    MemberMessage, Message, PushFrame, Response, RoomUserSeqMessage, SocialMessage, User,
)
from host.douyin import Bridge, _to_count, COMBO_IDLE_SECONDS  # noqa: E402


class Sink:
    """假的 asyncio.Queue：只收集，不阻塞。"""

    def __init__(self):
        self.items = []

    def put_nowait(self, item):
        self.items.append(item)

    def kinds(self):
        return [i.get('kind') for i in self.items]


class Loop:
    """假事件循环：call_soon_threadsafe 直接同步执行，测试里就不用真跑 loop。"""

    def call_soon_threadsafe(self, fn, *args):
        fn(*args)


class Ws:
    def __init__(self):
        self.sent = []

    def send(self, data, opcode=None):
        self.sent.append((data, opcode))


def user(uid=1001, name='小鱼干', club=None, level=0):
    return User(id=uid, nick_name=name,
                fans_club=FansClub(data=FansClubData(club_name=club or '', level=level)))


def frame(method, payload, *, need_ack=False, internal_ext='', gz=False, log_id=7):
    msg = Message(method=method, payload=payload.SerializeToString(), msg_id=1)
    body = Response(messages_list=[msg], need_ack=need_ack, internal_ext=internal_ext).SerializeToString()
    if gz:
        body = gzip.compress(body)
    return PushFrame(payload=body, log_id=log_id).SerializeToString()


def make_bridge(like_seconds=180):
    sink = Sink()
    return Bridge('12345', Loop(), sink, like_seconds=like_seconds), sink


def feed(bridge, method, payload, **kwargs):
    bridge._wsOnMessage(Ws(), frame(method, payload, **kwargs))


class FrameTests(unittest.TestCase):
    def test_danmaku_gzip_and_plain_both_parse(self):
        for gz in (True, False):
            bridge, sink = make_bridge()
            feed(bridge, 'WebcastChatMessage', ChatMessage(content='这波打得稳', user=user()), gz=gz)
            self.assertEqual(sink.kinds(), ['danmaku'], f'gz={gz}')
            self.assertEqual(sink.items[0]['text'], '这波打得稳')
            self.assertEqual(sink.items[0]['name'], '小鱼干')
            self.assertEqual(sink.items[0]['uid'], '1001')

    def test_medal_read_from_fans_club(self):
        bridge, sink = make_bridge()
        feed(bridge, 'WebcastChatMessage',
             ChatMessage(content='来了', user=user(club='深海团', level=12)))
        self.assertEqual(sink.items[0]['medal'], {'name': '深海团', 'level': 12})

    def test_missing_fans_club_gives_empty_medal(self):
        bridge, sink = make_bridge()
        feed(bridge, 'WebcastChatMessage', ChatMessage(content='来了', user=User(id=1, nick_name='路人')))
        self.assertEqual(sink.items[0]['medal'], {'name': '', 'level': 0})

    def test_enter_event(self):
        bridge, sink = make_bridge()
        feed(bridge, 'WebcastMemberMessage', MemberMessage(user=user()))
        self.assertEqual(sink.kinds(), ['enter'])
        self.assertEqual(sink.items[0]['text'], '来到直播间')

    def test_need_ack_replies_binary_frame(self):
        bridge, sink = make_bridge()
        ws = Ws()
        bridge._wsOnMessage(ws, frame('WebcastChatMessage', ChatMessage(content='hi', user=user()),
                                      need_ack=True, internal_ext='cursor-1'))
        self.assertEqual(len(ws.sent), 1)
        ack, opcode = ws.sent[0]
        self.assertEqual(opcode, websocket.ABNF.OPCODE_BINARY)
        parsed = PushFrame().parse(ack)
        self.assertEqual(parsed.payload_type, 'ack')
        self.assertEqual(parsed.log_id, 7)
        self.assertEqual(parsed.payload.decode(), 'cursor-1')

    def test_broken_frame_does_not_raise(self):
        bridge, sink = make_bridge()
        bridge._wsOnMessage(Ws(), b'\x00\x01\x02not-a-frame')
        self.assertEqual(sink.items, [])


class GiftTests(unittest.TestCase):
    def test_single_gift_reported_immediately(self):
        bridge, sink = make_bridge()
        gift = GiftStruct(name='玫瑰', combo=False)
        feed(bridge, 'WebcastGiftMessage',
             GiftMessage(gift_id=11, repeat_count=1, group_id=0, gift=gift, user=user()))
        self.assertEqual(sink.kinds(), ['gift'])
        self.assertIn('玫瑰 × 1', sink.items[0]['text'])

    def test_combo_reports_total_once_at_end(self):
        bridge, sink = make_bridge()
        gift = GiftStruct(name='小心心', combo=True)
        for count, end in ((1, 0), (3, 0), (5, 1)):
            feed(bridge, 'WebcastGiftMessage',
                 GiftMessage(gift_id=22, repeat_count=count, group_id=9001, repeat_end=end,
                             gift=gift, user=user()))
        self.assertEqual(sink.kinds(), ['gift'], '连击中间帧不该播报')
        self.assertIn('小心心 × 5', sink.items[0]['text'], '应报连击总量而不是增量')

    def test_combo_flushed_when_repeat_end_missing(self):
        bridge, sink = make_bridge()
        gift = GiftStruct(name='跑车', combo=True)
        feed(bridge, 'WebcastGiftMessage',
             GiftMessage(gift_id=33, repeat_count=2, group_id=777, repeat_end=0, gift=gift, user=user()))
        self.assertEqual(sink.items, [], '还在连击中，先不报')
        for entry in bridge._combo_pending.values():
            entry['at'] -= COMBO_IDLE_SECONDS + 1
        bridge._flush_stale_combos()
        self.assertEqual(sink.kinds(), ['gift'])
        self.assertIn('跑车 × 2', sink.items[0]['text'])

    def test_two_combo_groups_stay_independent(self):
        bridge, sink = make_bridge()
        gift = GiftStruct(name='小心心', combo=True)
        feed(bridge, 'WebcastGiftMessage', GiftMessage(gift_id=22, repeat_count=3, group_id=1,
                                                       gift=gift, user=user(uid=1)))
        feed(bridge, 'WebcastGiftMessage', GiftMessage(gift_id=22, repeat_count=2, group_id=2,
                                                       gift=gift, user=user(uid=2)))
        feed(bridge, 'WebcastGiftMessage', GiftMessage(gift_id=22, repeat_count=5, group_id=1, repeat_end=1,
                                                       gift=gift, user=user(uid=1)))
        self.assertEqual(len(sink.items), 1)
        self.assertIn('× 5', sink.items[0]['text'])


class LikeTests(unittest.TestCase):
    def test_likes_aggregate_into_one_message(self):
        bridge, sink = make_bridge(like_seconds=180)
        bridge._last_like_flush = time.monotonic()
        feed(bridge, 'WebcastLikeMessage', LikeMessage(count=3, user=user(uid=1)))
        feed(bridge, 'WebcastLikeMessage', LikeMessage(count=4, user=user(uid=2)))
        self.assertEqual(sink.items, [], '窗口没到，先攒着')
        bridge._last_like_flush = time.monotonic() - 200
        feed(bridge, 'WebcastLikeMessage', LikeMessage(count=5, user=user(uid=2)))
        self.assertEqual(sink.kinds(), ['like'])
        self.assertIn('12 个赞', sink.items[0]['text'])
        self.assertIn('2 人', sink.items[0]['text'])
        self.assertEqual(bridge._likes, 0)

    def test_too_few_likes_stay_pending(self):
        bridge, sink = make_bridge(like_seconds=180)
        bridge._last_like_flush = time.monotonic() - 200
        feed(bridge, 'WebcastLikeMessage', LikeMessage(count=3, user=user()))
        self.assertEqual(sink.items, [], '3 个赞不值得单独占一条台词')
        self.assertEqual(bridge._likes, 3)

    def test_likes_hold_inside_window(self):
        bridge, sink = make_bridge(like_seconds=180)
        bridge._last_like_flush = time.monotonic()
        for _ in range(5):
            feed(bridge, 'WebcastLikeMessage', LikeMessage(count=2, user=user()))
        self.assertEqual(sink.items, [], '窗口没到不该播报')
        self.assertEqual(bridge._likes, 10)

    def test_like_seconds_zero_disables(self):
        bridge, sink = make_bridge(like_seconds=0)
        bridge._last_like_flush = time.monotonic() - 9999
        feed(bridge, 'WebcastLikeMessage', LikeMessage(count=9, user=user()))
        self.assertEqual(sink.items, [])

    def test_single_liker_has_no_people_suffix(self):
        bridge, sink = make_bridge(like_seconds=180)
        bridge._last_like_flush = time.monotonic() - 200
        feed(bridge, 'WebcastLikeMessage', LikeMessage(count=9, user=user(uid=9)))
        self.assertNotIn('人）', sink.items[0]['text'])


class SocialAndStatsTests(unittest.TestCase):
    def test_follow_action_emits(self):
        bridge, sink = make_bridge()
        feed(bridge, 'WebcastSocialMessage', SocialMessage(action=1, user=user(name='新朋友')))
        self.assertEqual(sink.kinds(), ['follow'])
        self.assertEqual(sink.items[0]['name'], '新朋友')

    def test_other_social_actions_ignored(self):
        bridge, sink = make_bridge()
        feed(bridge, 'WebcastSocialMessage', SocialMessage(action=3, user=user()))
        self.assertEqual(sink.items, [])

    def test_viewers_parsed_without_queueing(self):
        bridge, sink = make_bridge()
        feed(bridge, 'WebcastRoomUserSeqMessage', RoomUserSeqMessage(total_str='1.2万'))
        self.assertEqual(bridge.viewers, 12000)
        self.assertEqual(sink.items, [], '在线人数不是台词，不该进队列')

    def test_viewers_fallback_fields(self):
        bridge, sink = make_bridge()
        feed(bridge, 'WebcastRoomUserSeqMessage', RoomUserSeqMessage(online_user_for_anchor='3.4万'))
        self.assertEqual(bridge.viewers, 34000)

    def test_control_status_3_means_offline(self):
        bridge, sink = make_bridge()
        calls = []
        bridge.stop = lambda: calls.append(1)
        feed(bridge, 'WebcastControlMessage', ControlMessage(status=3))
        self.assertEqual(sink.kinds(), ['offline'])
        self.assertEqual(calls, [1], '下播后要主动断开连接')

    def test_control_status_other_ignored(self):
        bridge, sink = make_bridge()
        feed(bridge, 'WebcastControlMessage', ControlMessage(status=1))
        self.assertEqual(sink.items, [])


class CountParseTests(unittest.TestCase):
    def test_units_and_plain(self):
        cases = {'1.2万': 12000, '3万': 30000, '1.5亿': 150000000,
                 '1790': 1790, '0': 0, '': 0, 'abc': 0, None: 0, '12w': 120000}
        for raw, expect in cases.items():
            self.assertEqual(_to_count(raw), expect, f'{raw!r}')


if __name__ == '__main__':
    unittest.main()
