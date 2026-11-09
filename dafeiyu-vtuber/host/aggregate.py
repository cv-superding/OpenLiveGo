"""跨平台事件聚合：进场/关注按同一 uid 冷却去重，礼物按相同文本短窗口去重。

B站和抖音都喂同一个 ChatIngress，这层在收弹幕的共享入口做最终去重与冷却，
两个平台一视同仁。抖音上游已把连击礼物合成总量、点赞合成窗口，这里不重复累计，
只拦截短时间内重复的同类事件，减少活动流刷屏和重复道谢。所有表都有 key 上限。
"""
import time


class EventAggregator:
    def __init__(self, config=None, clock=time.monotonic):
        c = config or {}
        self.clock = clock
        self.enter_gap = max(0, c.get('enter_gap_seconds', 60))
        self.follow_gap = max(0, c.get('follow_gap_seconds', 90))
        self.gift_gap = max(0, c.get('gift_gap_seconds', 10))
        self.max_keys = max(1, int(c.get('aggregate_max_keys', 2000)))
        self._enter = {}
        self._follow = {}
        self._gift = {}

    def admit(self, item):
        """True 放行；False 表示冷却窗口内的重复事件，应丢弃。弹幕/醒目留言/点赞永远放行。"""
        kind = item.get('kind')
        uid = str(item.get('uid', ''))
        now = self.clock()
        if kind == 'enter':
            return self._cooldown(self._enter, uid, self.enter_gap, now)
        if kind == 'follow':
            return self._cooldown(self._follow, uid, self.follow_gap, now)
        if kind == 'gift':
            return self._cooldown(self._gift, (uid, item.get('text', '')), self.gift_gap, now)
        return True

    def _cooldown(self, table, key, gap, now):
        if gap <= 0:
            return True
        if len(table) > self.max_keys:
            for old in [k for k, at in table.items() if now - at >= gap]:
                table.pop(old, None)
            while len(table) > self.max_keys:
                table.pop(next(iter(table)))
        last = table.get(key)
        if last is not None and now - last < gap:
            return False
        table[key] = now
        if len(table) > self.max_keys:
            table.pop(next(iter(table)))
        return True