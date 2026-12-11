"""一点点 Win32 调用：找窗口、读客户区、判断状态。

只服务于"锁定窗口"功能。非 Windows 平台上所有函数返回空值，
调用方需要自己兜底（界面上会提示不支持）。
"""

from __future__ import annotations

import os
import sys

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND

    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND

    for _name in ("IsWindow", "IsIconic", "IsWindowVisible"):
        _fn = getattr(_user32, _name)
        _fn.argtypes = [wintypes.HWND]
        _fn.restype = wintypes.BOOL

    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetClientRect.restype = wintypes.BOOL

    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL

    _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.ClientToScreen.restype = wintypes.BOOL

    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int

    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL

    GA_ROOT = 2
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_TOPMOST = 0x00000008
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOACTIVATE = 0x0010
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    _user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    _ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = [_ENUM_PROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL

    GA_ROOT = 2
    DWMWA_EXTENDED_FRAME_BOUNDS = 9

__all__ = [
    "IS_WINDOWS",
    "find_window",
    "list_windows",
    "set_topmost",
    "is_topmost",
    "process_name",
    "root_window",
    "window_at",
    "is_window",
    "is_minimized",
    "is_visible",
    "title",
    "process_id",
    "client_rect",
    "frame_rect",
]

Rect = tuple[int, int, int, int]  # left, top, width, height（物理像素）


def root_window(hwnd: int) -> int:
    """取顶层窗口——点在标题栏或子控件上时，需要往上找。"""
    if not IS_WINDOWS or not hwnd:
        return 0
    return int(_user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT) or 0)


def window_at(x: int, y: int) -> int:
    """屏幕坐标处最上层的窗口（物理像素）。"""
    if not IS_WINDOWS:
        return 0
    point = wintypes.POINT(int(x), int(y))
    return int(_user32.WindowFromPoint(point) or 0)


def is_window(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.IsWindow(wintypes.HWND(hwnd)))


def is_minimized(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.IsIconic(wintypes.HWND(hwnd)))


def is_visible(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.IsWindowVisible(wintypes.HWND(hwnd)))


def title(hwnd: int) -> str:
    if not IS_WINDOWS or not hwnd:
        return ""
    length = _user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(wintypes.HWND(hwnd), buffer, length + 1)
    return buffer.value


def process_id(hwnd: int) -> int:
    if not IS_WINDOWS or not hwnd:
        return 0
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def is_topmost(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.GetWindowLongW(int(hwnd), GWL_EXSTYLE) & WS_EX_TOPMOST)


def set_topmost(hwnd: int, on: bool) -> bool:
    """直接改窗口的置顶属性，不重建窗口——setWindowFlags 会把窗口藏起来。"""
    if not IS_WINDOWS or not hwnd:
        return False
    target = ctypes.c_void_p(HWND_TOPMOST if on else HWND_NOTOPMOST)
    return bool(
        _user32.SetWindowPos(
            wintypes.HWND(int(hwnd)),
            target,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    )


def process_name(pid: int) -> str:
    """进程对应的可执行文件名，取不到就返回空串。"""
    if not IS_WINDOWS or not pid:
        return ""
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return os.path.basename(buffer.value)
    finally:
        _kernel32.CloseHandle(handle)


def list_windows(exclude_pid: int = 0) -> list[tuple[int, str, int]]:
    """当前可见、有标题的顶层窗口：(句柄, 标题, 进程号)。"""
    if not IS_WINDOWS:
        return []

    found: list[tuple[int, str, int]] = []

    def callback(hwnd, _param):
        handle = int(hwnd)
        if not _user32.IsWindowVisible(handle) or _user32.IsIconic(handle):
            return True
        if _user32.GetWindowLongW(handle, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        caption = title(handle)
        if not caption:
            return True
        pid = process_id(handle)
        if exclude_pid and pid == exclude_pid:
            return True
        rect = client_rect(handle)
        if not rect or rect[2] < 80 or rect[3] < 80:
            return True
        found.append((handle, caption, pid))
        return True

    _user32.EnumWindows(_ENUM_PROC(callback), 0)
    return found


def find_window(text: str) -> int:
    """按标题找第一个可见的顶层窗口，找不到返回 0。"""
    if not IS_WINDOWS or not text:
        return 0
    hits: list[int] = []

    def callback(hwnd, _param):
        if _user32.IsWindowVisible(hwnd) and text in title(int(hwnd)):
            hits.append(int(hwnd))
            return False
        return True

    _user32.EnumWindows(_ENUM_PROC(callback), 0)
    return hits[0] if hits else 0


def client_rect(hwnd: int) -> Rect | None:
    """客户区（不含标题栏和边框）在屏幕上的矩形。"""
    if not IS_WINDOWS or not hwnd:
        return None
    rect = wintypes.RECT()
    if not _user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return None
    origin = wintypes.POINT(0, 0)
    if not _user32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(origin)):
        return None
    return (origin.x, origin.y, rect.right - rect.left, rect.bottom - rect.top)


def frame_rect(hwnd: int) -> Rect | None:
    """窗口外框，优先用 DWM 的可见边界（去掉不可拖拽的透明边）。"""
    if not IS_WINDOWS or not hwnd:
        return None
    rect = wintypes.RECT()
    status = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if status != 0 or rect.right <= rect.left:
        if not _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
            return None
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
