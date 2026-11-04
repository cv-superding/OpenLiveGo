"""抖音直播间解析：数字房间号、直播间链接、手机分享短链、整段分享文字都收。

思路参考 fish-shift-workbench（MIT）的 integrations/douyin/room_resolver.py：
**不走 webcast enter 接口**。那条路要 a_bogus + __ac_signature，抖音一改风控就返回 HTML，
解析必然失败。改成直接请求直播页，从页面内嵌数据里取 roomIdStr —— 少一个签名依赖，
风控换算法时也不用跟着改。

对外只暴露 resolve_room()，失败时抛 DouyinOffline（没开播）或 DouyinUnavailable（认不出/取不到）。
"""
import html
import json
import re
import unicodedata
from urllib.parse import unquote, urljoin, urlparse

# 只允许抖音自家的直播域名，避免被分享文字里的其它链接带偏
HOSTS = {'live.douyin.com', 'v.douyin.com', 'webcast.amemv.com', 'webcast.iesdouyin.com'}
SHORT_HOSTS = {'v.douyin.com'}
OFFLINE_HINTS = ('直播已结束', '尚未开播', '暂未开播', '直播结束', '主播暂时不在')

MAX_REDIRECTS = 8

# 房间 id 出现在这些键里；先找 room 作用域的，再退化到通用键
# 注意：直播页内嵌 JSON 里的引号是转义过的（\"roomIdStr\":\"123\"），
# 正则必须容忍反斜杠，否则会在真实页面上一个都匹配不到。
# 另外必须用 roomIdStr 而不是 roomId——后者是数字，JS 精度只有 15-16 位，
# 19 位的 id 末尾会被舍入成 000（实测 roomId 是 ...487000，roomIdStr 才是 ...486490）。
ROOM_PATTERNS = (
    r'\\?"roomIdStr\\?"\s*:\s*\\?"(\d{15,20})\\?"',
    r'\\?"id_str\\?"\s*:\s*\\?"(\d{15,20})\\?"',
    r'"room"\s*:\s*\{[^{}]*?"(?:idStr|id_str|roomIdStr)"\s*:\s*"(\d{1,20})"',
    r'"room_id_str"\s*:\s*"(\d{1,20})"',
    r'roomId\\?"\s*:\s*\\?"(\d{15,20})',
)
STATUS_PATTERNS = (
    r'"room"\s*:\s*\{[^{}]*?"status"\s*:\s*(\d+)',
    r'"room_status"\s*:\s*(\d+)',
)


class DouyinOffline(RuntimeError):
    """直播间存在但当前没开播。"""


class DouyinUnavailable(RuntimeError):
    """认不出直播间，或页面里拿不到 roomId。"""


def extract_room_input(value):
    """把用户粘进来的东西归一成「数字房间号」或「受支持的 URL」。

    支持：纯数字、live.douyin.com/123、v.douyin.com/abc 短链、
    以及整段分享文字（"7- #在抖音，记录美好生活# ... https://v.douyin.com/xxx/ ..."）。
    """
    if not isinstance(value, str):
        raise DouyinUnavailable('请填写直播间号或直播间链接')
    text = unicodedata.normalize('NFKC', value).strip()
    if not text:
        raise DouyinUnavailable('请填写直播间号或直播间链接')
    if re.fullmatch(r'\d{1,20}', text):
        return text

    found = re.search(r'https?://[^\s\[\]()<>"\'，。；、【】《》（）]+', text, re.I)
    candidate = (found.group(0) if found else text).rstrip(')]}!！?？,，。')
    if not re.match(r'^https?://', candidate, re.I):
        candidate = 'https://' + candidate

    parsed = urlparse(candidate)
    if parsed.scheme not in ('http', 'https') or parsed.username or parsed.password or parsed.port:
        raise DouyinUnavailable('直播间链接格式不正确')
    host = (parsed.hostname or '').lower()
    if host not in HOSTS:
        if host in ('www.douyin.com', 'www.iesdouyin.com'):
            raise DouyinUnavailable('这是抖音个人主页链接，请复制直播间的分享链接')
        raise DouyinUnavailable('未识别到抖音直播间：支持数字房间号、live.douyin.com 链接或 v.douyin.com 短链')

    if host == 'live.douyin.com':
        match = re.fullmatch(r'/(\d{1,20})/?', parsed.path)
        if match:
            return match.group(1)
        rid = _query_value(parsed.query, 'web_rid')
        if rid and re.fullmatch(r'\d{1,20}', rid):
            return rid
    return candidate


def _query_value(query, key):
    for pair in query.split('&'):
        name, _, value = pair.partition('=')
        if name == key:
            return value
    return ''


def _checked_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or (parsed.hostname or '').lower() not in HOSTS:
        raise DouyinUnavailable('跳转到了非抖音域名，已停止')
    if parsed.username or parsed.password or parsed.port:
        raise DouyinUnavailable('直播间链接格式不正确')
    return url


def _documents(body):
    """直播页把数据塞在两处：React RSC 流式分块（可能被拆进多个 script）+ 整段 script JSON。

    参考 fish-shift-workbench（MIT）的做法：先按 script 收集分块再拼，单独解析会漏。
    """
    documents = []
    chunks = []
    for raw in re.findall(r'self\.__rsc_f\.push\((\[.*?)\)\s*</script>', body, re.S):
        try:
            item = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if len(item) > 1 and isinstance(item[1], str):
            chunks.append(item[1])
    for line in chunks + [''.join(chunks)]:
        try:
            documents.append(json.loads(line.split(':', 1)[1]))
        except (ValueError, IndexError):
            continue
    for raw in re.findall(r'<script[^>]*>(.*?)</script>', body, re.S):
        try:
            documents.append(json.loads(unquote(html.unescape(raw))))
        except ValueError:
            continue
    return documents


def _walk_room(value):
    """在嵌套结构里找第一个 room 对象，返回 (roomId, status)；找不到返回 None。

    正则做不到这点：room 对象里还会嵌 owner / stream_url 等子对象，
    `[^{}]*?` 一类写法一旦碰到嵌套就整条失效。
    """
    if isinstance(value, dict):
        room = value.get('room')
        if isinstance(room, dict):
            rid = room.get('idStr') or room.get('id_str') or room.get('roomIdStr') or room.get('id')
            if rid and re.fullmatch(r'\d{1,20}', str(rid)):
                return str(rid), room.get('status')
        for child in value.values():
            found = _walk_room(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _walk_room(child)
            if found:
                return found
    return None


def page_room(body):
    """从直播页 HTML 里挖 (roomId, status)。结构化解析优先，取不到再退回正则。"""
    for document in _documents(body):
        found = _walk_room(document)
        if found:
            rid, status = found
            return rid, (str(status) if status is not None else None)

    plain = html.unescape(body).replace('\\"', '"')
    rid = None
    for pattern in ROOM_PATTERNS:
        match = re.search(pattern, plain)
        if match:
            rid = match.group(1)
            break
    status = None
    for pattern in STATUS_PATTERNS:
        match = re.search(pattern, plain)
        if match:
            status = match.group(1)
            break
    return rid, status


def page_room_id(body):
    """从直播页 HTML 里挖 roomId。挖不到返回 None。"""
    return page_room(body)[0]


def page_status(body):
    return page_room(body)[1]


def resolve_room(session, value):
    """返回 roomId 字符串。没开播抛 DouyinOffline，取不到抛 DouyinUnavailable。"""
    target = extract_room_input(value)
    if re.fullmatch(r'\d{1,20}', target):
        url = 'https://live.douyin.com/' + target
    else:
        url = _checked_url(target)

    # 先摸一次首页拿 ttwid，后面所有请求复用同一个 cookie 会话
    try:
        session.get('https://live.douyin.com/', timeout=15).raise_for_status()
    except Exception as error:
        raise DouyinUnavailable(f'打不开抖音直播首页：{type(error).__name__}') from None

    for _ in range(MAX_REDIRECTS):
        try:
            response = session.get(_checked_url(url), timeout=20, allow_redirects=False)
            response.raise_for_status()
        except DouyinUnavailable:
            raise
        except Exception as error:
            raise DouyinUnavailable(f'打开直播间失败：{type(error).__name__}') from None

        if response.status_code in (301, 302, 303, 307, 308):
            url = _checked_url(urljoin(url, response.headers.get('Location', '')))
            continue

        response.encoding = 'utf-8'
        body = response.text
        rid, status = page_room(body)
        if str(status) in ('3', '4'):
            raise DouyinOffline('直播间当前没开播')
        if rid:
            return rid
        if any(hint in body for hint in OFFLINE_HINTS):
            raise DouyinOffline('直播间当前没开播')
        raise DouyinUnavailable('页面里没找到直播间信息（可能需要登录 Cookie）')

    raise DouyinUnavailable('跳转次数过多，已停止')
