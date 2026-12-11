"""锁定目标窗口：记住它，跟着它动。

坐标要跨两套体系：Win32 返回物理像素，Qt 界面用逻辑像素（受缩放影响）。
多显示器上两块屏的缩放可能不同，所以换算要看窗口落在哪块屏。
"""

from __future__ import annotations

import os

from PySide6.QtCore import QObject, QPoint, QRect, QTimer, Signal
from PySide6.QtGui import QGuiApplication

from . import win32

__all__ = [
    "WindowTracker",
    "check_target",
    "supported",
    "window_under",
    "to_logical",
    "to_physical",
    "title_of",
    "supported",
]


def supported() -> bool:
    return win32.IS_WINDOWS


def _screen_for_physical(x: int, y: int) -> tuple[object, float, QRect]:
    """物理坐标落在哪块屏上，顺便给出它的缩放比和逻辑几何。"""
    for screen in QGuiApplication.screens():
        ratio = screen.devicePixelRatio() or 1.0
        geometry = screen.geometry()
        physical = QRect(
            geometry.left(),
            geometry.top(),
            round(geometry.width() * ratio),
            round(geometry.height() * ratio),
        )
        if physical.contains(x, y):
            return screen, ratio, geometry
    return None, 1.0, QRect()


def to_logical(rect: "win32.Rect | None") -> QRect | None:
    """Win32 的物理矩形 → Qt 逻辑矩形。"""
    if not rect:
        return None
    left, top, width, height = rect
    screen, ratio, geometry = _screen_for_physical(left, top)
    if screen is None:
        return None
    if ratio == 1.0:
        return QRect(left, top, width, height)
    return QRect(
        geometry.left() + round((left - geometry.left()) / ratio),
        geometry.top() + round((top - geometry.top()) / ratio),
        max(1, round(width / ratio)),
        max(1, round(height / ratio)),
    )


def to_physical(x: int, y: int) -> tuple[int, int]:
    """Qt 逻辑坐标 → Win32 物理坐标。"""
    screen = QGuiApplication.screenAt(QPoint(x, y))
    if screen is None:
        return x, y
    ratio = screen.devicePixelRatio() or 1.0
    if ratio == 1.0:
        return x, y
    geometry = screen.geometry()
    return (
        geometry.left() + round((x - geometry.left()) * ratio),
        geometry.top() + round((y - geometry.top()) * ratio),
    )


def window_under(x: int, y: int) -> int:
    """屏幕物理坐标处最上层的顶层窗口。"""
    return win32.root_window(win32.window_at(x, y))


def title_of(hwnd: int) -> str:
    return win32.title(hwnd) or "未命名窗口"


def check_target(hwnd: int) -> str | None:
    """能不能锁这个窗口。返回 None 表示可以，否则是给用户看的原因。"""
    if not win32.IS_WINDOWS:
        return "当前系统不支持锁定窗口，请改用「框选二维码区域」。"
    if not hwnd:
        return "没有选中窗口。"
    if not win32.is_window(hwnd):
        return "这个窗口已经不存在了，请重新选择。"
    if win32.process_id(hwnd) == os.getpid():
        return "不能锁定接收端自己，请选择正在显示二维码的那个窗口。"
    if not win32.is_visible(hwnd):
        return "这个窗口当前不可见，请先切到它再锁定。"
    if not win32.title(hwnd):
        return "这个窗口没有标题，通常是桌面或系统组件，换一个试试。"
    rect = win32.client_rect(hwnd)
    if not rect or rect[2] < 80 or rect[3] < 80:
        return "这个窗口太小了，放不下二维码。"
    return None


class WindowTracker(QObject):
    """盯着一个窗口，位置变了、最小化了、关掉了都发信号。"""

    moved = Signal(QRect)
    minimized = Signal(bool)
    closed = Signal()

    INTERVAL = 300

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._hwnd = 0
        self._rect = QRect()
        self._minimized = False
        self._timer = QTimer(self)
        self._timer.setInterval(self.INTERVAL)
        self._timer.timeout.connect(self._poll)

    @property
    def hwnd(self) -> int:
        return self._hwnd

    @property
    def rect(self) -> QRect:
        return QRect(self._rect)

    def attach(self, hwnd: int) -> bool:
        self.detach()
        if not win32.is_window(hwnd):
            return False
        self._hwnd = hwnd
        self._rect = QRect()
        self._minimized = False
        self._poll()
        self._timer.start()
        return True

    def detach(self) -> None:
        self._timer.stop()
        self._hwnd = 0
        self._rect = QRect()
        self._minimized = False

    def _poll(self) -> None:
        hwnd = self._hwnd
        if not hwnd:
            return

        if not win32.is_window(hwnd):
            self.detach()
            self.closed.emit()
            return

        minimized = win32.is_minimized(hwnd)
        if minimized != self._minimized:
            self._minimized = minimized
            self.minimized.emit(minimized)

        if minimized:
            return

        rect = to_logical(win32.client_rect(hwnd))
        if rect is None or rect.width() < 40 or rect.height() < 40:
            return
        if rect != self._rect:
            self._rect = rect
            self.moved.emit(rect)
