"""一体化标题栏：去掉系统标题栏，但保留原生拖拽、贴边吸附、边缘缩放和最大化。

做法是 Windows 自定义外框的标准套路，窗口样式一点不改：

* ``WM_NCCALCSIZE`` 直接返回 0，客户区等于窗口区，系统不再画标题栏和边框。
  窗口仍然是可缩放窗口，所以拖动、贴边吸附、最大化/还原、拖动已最大化的窗口
  自动还原都还是系统行为。
* ``WM_GETMINMAXINFO`` 把最大化尺寸钉在显示器工作区上，不让系统再往外多出一圈
  看不见的边框；窗口和客户区始终一样大，内容不会被挤出屏幕。
* ``WM_NCHITTEST`` 自己判定边缘缩放（边框已经不可见）和页面顶部标题栏区域：
  标题栏返回 ``HTCAPTION``，拖动、双击最大化走系统；右上角窗口按钮区保持
  ``HTCLIENT``，按钮的 hover 和点击仍然交给网页。
* 页面盖满整个窗口，系统收不到标题栏和边框上的鼠标消息。页面按下时投一条 ``WM_DRAG``，
  这里放开鼠标捕获、带上真实光标位置，转成系统自己的标题栏/边框按下消息，之后的拖动、
  贴边吸附、缩放、双击最大化全是系统行为。

页面只负责画标题栏、三个窗口按钮和上报标题栏几何（CSS 像素），其余都在这里。
非 Windows 平台不做任何事，所有入口都返回 False。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import threading

_WM_NCCALCSIZE = 0x0083
_WM_NCHITTEST = 0x0084
_WM_SIZE = 0x0005
_WM_GETMINMAXINFO = 0x0024
_WM_WINDOWPOSCHANGING = 0x0046
_WM_ENTERSIZEMOVE = 0x0231
_WM_EXITSIZEMOVE = 0x0232
_WM_SYSCOMMAND = 0x0112
_WM_NCLBUTTONDOWN = 0x00A1
_WM_NCLBUTTONDBLCLK = 0x00A3
_WM_FRAME = 0x8001   # WM_APP + 1：装完外框后让窗口自己的线程重算一次非客户区
_WM_DRAG = 0x8002    # WM_APP + 2：页面按下标题栏/边缘后投过来，wParam 是命中码，lParam 是鼠标消息
_HTCLIENT = 1
_HTCAPTION = 2
_HTLEFT = 10
_HTRIGHT = 11
_HTTOP = 12
_HTTOPLEFT = 13
_HTTOPRIGHT = 14
_HTBOTTOM = 15
_HTBOTTOMLEFT = 16
_HTBOTTOMRIGHT = 17
_SIZE_MAXIMIZED = 2
_SC_MINIMIZE = 0xF020
_SC_MAXIMIZE = 0xF030
_SC_RESTORE = 0xF120
_SC_CLOSE = 0xF060
_GWLP_WNDPROC = -4
_GWL_STYLE = -16
_GWL_EXSTYLE = -20
_MONITOR_DEFAULTTONEAREST = 2
_VK_LBUTTON = 0x01
_SM_CXSIZEFRAME = 32
_SM_CYSIZEFRAME = 33
_SM_CXPADDEDBORDER = 92
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020

_EDGES = {
    'left': _HTLEFT, 'right': _HTRIGHT, 'top': _HTTOP, 'bottom': _HTBOTTOM,
    'top-left': _HTTOPLEFT, 'top-right': _HTTOPRIGHT,
    'bottom-left': _HTBOTTOMLEFT, 'bottom-right': _HTBOTTOMRIGHT,
}

_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

_lock = threading.RLock()
_ready = False
_user32 = None
_get_long = None
_set_long = None

_state = {
    'hwnd': 0,
    'proc': None,      # WNDPROC 回调；丢了引用会被回收，窗口立刻崩
    'old': None,
    'dpr': 1.0,
    'bar': 40.0,       # 标题栏高度（CSS px）
    'inset': 138.0,    # 右侧窗口按钮区宽度（CSS px）
    'inner': 0.0,      # 页面视口宽度（CSS px）；和窗口客户区宽度一除就是消息坐标里的缩放
    'maximized': False,
    'sizing': False,    # 用户正在拖动/缩放窗口
    'frame': (0, 0),    # 窗口样式自带的非客户区尺寸
    'fixed': 0,         # 拦下过几次 WinForms 的尺寸修正
    'drag_started': 0,  # 开始过几次系统拖动/缩放循环
    'drag_skipped': 0,  # 鼠标已经松开而放弃的次数
    'trace': None,     # 调试用：给了函数就在消息到达时回调 (hwnd, msg, wparam, lparam)
}


class _RECT(ctypes.Structure):
    _fields_ = [('left', wintypes.LONG), ('top', wintypes.LONG),
                ('right', wintypes.LONG), ('bottom', wintypes.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', _RECT),
                ('rcWork', _RECT), ('dwFlags', wintypes.DWORD)]


class _MINMAXINFO(ctypes.Structure):
    _fields_ = [('ptReserved', wintypes.POINT), ('ptMaxSize', wintypes.POINT),
                ('ptMaxPosition', wintypes.POINT), ('ptMinTrackSize', wintypes.POINT),
                ('ptMaxTrackSize', wintypes.POINT)]


class _WINDOWPOS(ctypes.Structure):
    _fields_ = [('hwnd', wintypes.HWND), ('hwndInsertAfter', wintypes.HWND), ('x', ctypes.c_int),
                ('y', ctypes.c_int), ('cx', ctypes.c_int), ('cy', ctypes.c_int), ('flags', wintypes.UINT)]


def _win():
    """返回签名配好的 user32；非 Windows 返回 None。"""
    global _ready, _user32, _get_long, _set_long
    if os.name != 'nt':
        return None
    if _ready:
        return _user32
    user32 = ctypes.windll.user32
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallWindowProcW.restype = ctypes.c_ssize_t
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.ReleaseCapture.argtypes = []
    user32.ReleaseCapture.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(_RECT), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.AdjustWindowRectEx.restype = wintypes.BOOL
    _get_long = getattr(user32, 'GetWindowLongPtrW', None) or user32.GetWindowLongW
    _set_long = getattr(user32, 'SetWindowLongPtrW', None) or user32.SetWindowLongW
    _get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_long.restype = ctypes.c_void_p
    _set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    _set_long.restype = ctypes.c_ssize_t
    _user32, _ready = user32, True
    return user32


def _monitor_box(user32, hwnd):
    """窗口所在显示器的 (显示器矩形, 工作区矩形)，都是 (left, top, right, bottom)。"""
    monitor = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
    if not monitor:
        return None
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    screen, work = info.rcMonitor, info.rcWork
    return (screen.left, screen.top, screen.right, screen.bottom), (work.left, work.top, work.right, work.bottom)


def _window_box(user32, hwnd):
    """窗口矩形 (left, top, right, bottom)。"""
    rect = _RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return rect.left, rect.top, rect.right, rect.bottom


def _frame_size(user32, hwnd):
    """窗口样式自带的非客户区尺寸 (宽, 高)。

    外框装上以后这个区域已经不存在了，但 WinForms 还原窗口时仍会按它把窗口放大一圈。
    """
    rect = _RECT(0, 0, 0, 0)
    style = int(_get_long(hwnd, _GWL_STYLE) or 0)
    exstyle = int(_get_long(hwnd, _GWL_EXSTYLE) or 0)
    if not user32.AdjustWindowRectEx(ctypes.byref(rect), style, False, exstyle):
        return 0, 0
    return rect.right - rect.left, rect.bottom - rect.top


def _forward_press(user32, old, hwnd, ht, message):
    """把页面在标题栏/边缘上的那一下按下转给系统，按系统自己的标题栏/边框消息处理。

    系统拖动/缩放循环自己管鼠标捕获和后面的鼠标消息，所以要先把网页子窗口的捕获放掉，
    并带上真实光标位置（系统按它算拖动起点）。少任何一样，循环都不会动窗口。
    鼠标已经松开就不开始，否则循环会一直等到下一次松开。
    """
    if message == _WM_NCLBUTTONDOWN:
        if not user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000:
            _state['drag_skipped'] += 1
            return 0
        user32.ReleaseCapture()
        _state['drag_started'] += 1
    point = wintypes.POINT()
    target = 0
    if user32.GetCursorPos(ctypes.byref(point)):
        target = ((point.y & 0xFFFF) << 16) | (point.x & 0xFFFF)
    return user32.CallWindowProcW(old, hwnd, message, ht, target)


def install(hwnd: int, on_state=None) -> bool:
    """给窗口装上自定义外框。on_state(maximized) 在最大化状态变化时回调。"""
    user32 = _win()
    if user32 is None or not hwnd:
        return False
    with _lock:
        if _state['proc'] is not None and _state['hwnd'] == hwnd:
            return True
        old = _get_long(hwnd, _GWLP_WNDPROC)
        if not old:
            return False

        def wndproc(hwnd_, msg, wparam, lparam):
            try:
                if _state['trace'] is not None:
                    _state['trace'](hwnd_, msg, wparam, lparam)
                if msg == _WM_FRAME:
                    # 必须在这个窗口自己的线程里改窗口；后台线程直接调 SetWindowPos
                    # 会等 UI 线程处理消息，UI 线程正在建窗口时两边就互相等死了
                    user32.SetWindowPos(hwnd_, None, 0, 0, 0, 0,
                                        _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED)
                    return 0
                if msg == _WM_DRAG:
                    return _forward_press(user32, old, hwnd_, wparam, lparam)
                if msg == _WM_ENTERSIZEMOVE:
                    _state['sizing'] = True
                elif msg == _WM_EXITSIZEMOVE:
                    _state['sizing'] = False
                elif msg == _WM_WINDOWPOSCHANGING and not _state['sizing']:
                    pos = ctypes.cast(lparam, ctypes.POINTER(_WINDOWPOS)).contents
                    box = _window_box(user32, hwnd_)
                    if box and not pos.flags & _SWP_NOSIZE:
                        width, height = box[2] - box[0], box[3] - box[1]
                        extra_w, extra_h = _state['frame']
                        if (abs(pos.cx - width - extra_w) <= 1 and abs(pos.cy - height - extra_h) <= 1
                                and (extra_w or extra_h)):
                            # WinForms 每次还原窗口都会把「客户区 + 默认非客户区」再设一遍。
                            # 客户区已经等于窗口区，再加一圈窗口就越大一圈，这里按回原尺寸。
                            pos.cx, pos.cy = width, height
                            _state['fixed'] += 1
                if msg == _WM_NCCALCSIZE:
                    # 客户区 = 窗口区：系统标题栏和边框不再画，但窗口样式没动，
                    # 拖动、贴边吸附、最大化还原都还是系统行为
                    return 0
                if msg == _WM_GETMINMAXINFO:
                    result = user32.CallWindowProcW(old, hwnd_, msg, wparam, lparam)
                    box = _monitor_box(user32, hwnd_)
                    if box:
                        screen, work = box
                        info = ctypes.cast(lparam, ctypes.POINTER(_MINMAXINFO)).contents
                        # 最大化只占工作区：不让系统再往外多出一圈看不见的边框，
                        # 也不改客户区，窗口和客户区始终一样大
                        info.ptMaxPosition.x = work[0] - screen[0]
                        info.ptMaxPosition.y = work[1] - screen[1]
                        info.ptMaxSize.x = work[2] - work[0]
                        info.ptMaxSize.y = work[3] - work[1]
                    return result
                if msg == _WM_NCHITTEST:
                    result = user32.CallWindowProcW(old, hwnd_, msg, wparam, lparam)
                    box = _window_box(user32, hwnd_)
                    if result == _HTCLIENT and box:
                        left, top, right, bottom = box
                        x = ctypes.c_short(lparam & 0xFFFF).value
                        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
                        dx, dy = x - left, y - top
                        if 0 <= dx < right - left and 0 <= dy < bottom - top:
                            if not user32.IsZoomed(hwnd_):
                                # 边框已经不可见，边缘缩放得自己判定
                                pad = user32.GetSystemMetrics(_SM_CXPADDEDBORDER)
                                border_x = user32.GetSystemMetrics(_SM_CXSIZEFRAME) + pad
                                border_y = user32.GetSystemMetrics(_SM_CYSIZEFRAME) + pad
                                edge_l, edge_r = dx < border_x, right - x <= border_x
                                edge_t, edge_b = dy < border_y, bottom - y <= border_y
                                if edge_t and edge_l:
                                    return _HTTOPLEFT
                                if edge_t and edge_r:
                                    return _HTTOPRIGHT
                                if edge_b and edge_l:
                                    return _HTBOTTOMLEFT
                                if edge_b and edge_r:
                                    return _HTBOTTOMRIGHT
                                if edge_l:
                                    return _HTLEFT
                                if edge_r:
                                    return _HTRIGHT
                                if edge_t:
                                    return _HTTOP
                                if edge_b:
                                    return _HTBOTTOM
                            scale = _hit_scale(user32, hwnd_)
                            bar = round(_state['bar'] * scale)
                            inset = round(_state['inset'] * scale)
                            if dy < bar and dx < right - left - inset:
                                return _HTCAPTION
                    return result
                if msg == _WM_SIZE:
                    maximized = wparam == _SIZE_MAXIMIZED
                    if maximized != _state['maximized']:
                        _state['maximized'] = maximized
                        if on_state is not None:
                            on_state(maximized)
            except Exception:
                pass
            return user32.CallWindowProcW(old, hwnd_, msg, wparam, lparam)

        callback = _WNDPROC(wndproc)
        if not _set_long(hwnd, _GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p)):
            return False
        _state.update(hwnd=hwnd, proc=callback, old=old, maximized=bool(user32.IsZoomed(hwnd)),
                      sizing=False, frame=_frame_size(user32, hwnd))
        # 不重算一次的话，已经画出来的系统标题栏不会消失；用投递消息，不阻塞后台线程
        user32.PostMessageW(hwnd, _WM_FRAME, 0, 0)
        if on_state is not None:
            on_state(_state['maximized'])
        return True


def frame_applied(hwnd: int) -> bool:
    """外框是否已经生效：窗口矩形和客户区矩形重合，说明系统标题栏和边框都没了。"""
    user32 = _win()
    if user32 is None or not hwnd:
        return False
    outer = _RECT()
    inner = _RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(outer)) or not user32.GetClientRect(hwnd, ctypes.byref(inner)):
        return False
    return (outer.right - outer.left == inner.right) and (outer.bottom - outer.top == inner.bottom)


def _hit_scale(user32, hwnd):
    """页面 CSS 像素到窗口消息坐标的缩放。

    命中测试收到的坐标和窗口矩形在同一个坐标系里（系统 DPI 感知时是逻辑像素，
    Per-Monitor 感知时是物理像素），页面报的 devicePixelRatio 不一定和它一致，
    所以直接拿「客户区宽度 ÷ 页面视口宽度」算，缩放和浏览器缩放都不会判错。
    """
    inner = _state['inner']
    if inner > 0:
        client = _RECT()
        if user32.GetClientRect(hwnd, ctypes.byref(client)) and client.right > 0:
            return min(4.0, max(0.25, client.right / inner))
    return _state['dpr']


def set_metrics(dpr, bar, inset, inner=0) -> None:
    """页面量到的标题栏高度、右侧按钮区宽度和视口宽度（都是 CSS px）。"""
    with _lock:
        try:
            _state['dpr'] = min(4.0, max(0.5, float(dpr) or 1.0))
            _state['bar'] = min(200.0, max(0.0, float(bar)))
            _state['inset'] = min(400.0, max(0.0, float(inset)))
            _state['inner'] = min(20000.0, max(0.0, float(inner) or 0.0))
        except (TypeError, ValueError):
            pass


def is_maximized(hwnd: int) -> bool:
    user32 = _win()
    return bool(user32 and hwnd and user32.IsZoomed(hwnd))


def command(hwnd: int, action: str) -> bool:
    """窗口命令。

    按钮走系统命令；拖动、双击、边缘缩放把页面的那一下按下转成系统自己的标题栏/边框消息。
    页面盖满整个窗口，系统收不到标题栏和边框上的鼠标消息，所以由页面在按下时转过来，
    之后的拖动、贴边吸附、缩放全是系统行为。
    """
    user32 = _win()
    if user32 is None or not hwnd:
        return False
    if action in ('drag', 'dblclick'):
        message = _WM_NCLBUTTONDOWN if action == 'drag' else _WM_NCLBUTTONDBLCLK
        return bool(user32.PostMessageW(hwnd, _WM_DRAG, _HTCAPTION, message))
    if action.startswith('resize-') and not user32.IsZoomed(hwnd):
        edge = _EDGES.get(action[7:])
        if edge is not None:
            return bool(user32.PostMessageW(hwnd, _WM_DRAG, edge, _WM_NCLBUTTONDOWN))
    code = {'minimize': _SC_MINIMIZE, 'close': _SC_CLOSE}.get(action)
    if action == 'toggle-maximize':
        code = _SC_RESTORE if user32.IsZoomed(hwnd) else _SC_MAXIMIZE
    if code is None:
        return False
    return bool(user32.PostMessageW(hwnd, _WM_SYSCOMMAND, code, 0))
