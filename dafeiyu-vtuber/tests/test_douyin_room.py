"""直播间解析单测：不连网，用构造的 HTML 页面喂 resolve_room。

重点覆盖正则做不到的两件事：React RSC 分块被拆进多个 script、
room 对象里嵌套 owner/stream_url（`[^{}]*?` 写法一遇嵌套就失效）。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from host.douyin_room import (  # noqa: E402
    DouyinOffline, DouyinUnavailable, extract_room_input, page_room, resolve_room,
)

ROOM_ID = '7123456789012345678'


class FakeResponse:
    def __init__(self, text='', status_code=200, headers=None):
        self.text, self.status_code, self.headers = text, status_code, headers or {}
        self.encoding = None

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')


class FakeSession:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, timeout=None, allow_redirects=True):
        self.calls.append(url)
        page = self.pages.get(url)
        if page is None:
            raise RuntimeError(f'unexpected url: {url}')
        return page


def rsc_page(payload, pieces=2):
    """模拟 React RSC 流式数据：把一段 JSON 拆进多个 self.__rsc_f.push([1,"..."])"""
    line = '1:' + json.dumps(payload, ensure_ascii=False)
    size = max(1, len(line) // pieces)
    chunks = [line[i:i + size] for i in range(0, len(line), size)]
    return ''.join(
        f'<script>self.__rsc_f.push([1,{json.dumps(chunk, ensure_ascii=False)}])</script>'
        for chunk in chunks
    )


class InputTests(unittest.TestCase):
    def test_plain_number(self):
        self.assertEqual(extract_room_input('123456'), '123456')
        self.assertEqual(extract_room_input('  123456  '), '123456')

    def test_live_url_and_query(self):
        self.assertEqual(extract_room_input('https://live.douyin.com/123456'), '123456')
        self.assertEqual(
            extract_room_input('https://live.douyin.com/?web_rid=654321'), '654321')

    def test_no_scheme(self):
        self.assertEqual(extract_room_input('live.douyin.com/123456'), '123456')

    def test_share_text(self):
        text = '7- #在抖音，记录美好生活# 来看看 https://v.douyin.com/iAbCdEf/ 复制此链接'
        self.assertEqual(extract_room_input(text), 'https://v.douyin.com/iAbCdEf/')

    def test_profile_link_rejected(self):
        with self.assertRaises(DouyinUnavailable):
            extract_room_input('https://www.douyin.com/user/MS4wLjABAAAA')

    def test_foreign_host_rejected(self):
        for url in ('https://evil.com/live.douyin.com/1', 'https://douyin.com.evil.com/1'):
            with self.assertRaises(DouyinUnavailable):  # noqa: PT027
                extract_room_input(url)

    def test_empty_rejected(self):
        for value in ('', '   ', None, 123):
            with self.assertRaises(DouyinUnavailable):
                extract_room_input(value)


class PageParseTests(unittest.TestCase):
    def test_rsc_split_across_scripts(self):
        page = rsc_page({'room': {'idStr': ROOM_ID, 'status': 2}})
        self.assertGreaterEqual(page.count('__rsc_f.push'), 2)
        self.assertEqual(page_room(page), (ROOM_ID, '2'))

    def test_room_object_with_nested_children(self):
        # 这条是回归测试：room 里嵌 owner/stream_url 时，`"room":{[^{}]*?` 一定会失效
        payload = {'room': {'idStr': ROOM_ID, 'status': 2,
                            'owner': {'id': '999', 'nickname': '主播'},
                            'stream_url': {'hls_pull_url_map': {'FULL_HD1': 'https://x/y.m3u8'}}}}
        self.assertEqual(page_room(rsc_page(payload)), (ROOM_ID, '2'))

    def test_regex_fallback_without_scripts(self):
        page = '<html>{"roomIdStr":"' + ROOM_ID + '"}</html>'
        self.assertEqual(page_room(page)[0], ROOM_ID)

    def test_no_room_returns_none(self):
        self.assertEqual(page_room('<html>nothing here</html>'), (None, None))


class ResolveTests(unittest.TestCase):
    def base_pages(self, body, url=f'https://live.douyin.com/{ROOM_ID}'):
        return {'https://live.douyin.com/': FakeResponse('<html></html>'),
                url: FakeResponse(body)}

    def test_resolves_room_id(self):
        pages = self.base_pages(rsc_page({'room': {'idStr': ROOM_ID, 'status': 2}}))
        self.assertEqual(resolve_room(FakeSession(pages), ROOM_ID), ROOM_ID)

    def test_status_3_is_offline(self):
        pages = self.base_pages(rsc_page({'room': {'idStr': ROOM_ID, 'status': 3}}))
        with self.assertRaises(DouyinOffline):
            resolve_room(FakeSession(pages), ROOM_ID)

    def test_offline_hint_is_offline(self):
        pages = self.base_pages('<html><body>直播已结束</body></html>')
        with self.assertRaises(DouyinOffline):
            resolve_room(FakeSession(pages), ROOM_ID)

    def test_no_room_is_unavailable(self):
        pages = self.base_pages('<html><body>登录后查看</body></html>')
        with self.assertRaises(DouyinUnavailable):
            resolve_room(FakeSession(pages), ROOM_ID)

    def test_redirect_to_foreign_host_blocked(self):
        pages = {'https://live.douyin.com/': FakeResponse('<html></html>'),
                 f'https://live.douyin.com/{ROOM_ID}':
                     FakeResponse('', 302, {'Location': 'https://evil.com/steal'})}
        with self.assertRaises(DouyinUnavailable):
            resolve_room(FakeSession(pages), ROOM_ID)

    def test_short_link_redirect_followed(self):
        pages = {'https://live.douyin.com/': FakeResponse('<html></html>'),
                 'https://v.douyin.com/abc/':
                     FakeResponse('', 302, {'Location': f'https://live.douyin.com/{ROOM_ID}'}),
                 f'https://live.douyin.com/{ROOM_ID}':
                     FakeResponse(rsc_page({'room': {'idStr': ROOM_ID, 'status': 2}}))}
        self.assertEqual(resolve_room(FakeSession(pages), 'https://v.douyin.com/abc/'), ROOM_ID)


if __name__ == '__main__':
    unittest.main()
