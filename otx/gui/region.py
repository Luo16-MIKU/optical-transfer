"""全屏框选遮罩：拖出一个矩形，告诉接收端"二维码在这里"。"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .theme import ACCENT

__all__ = ["RegionSelector", "SelectionSession", "show_selector", "show_region_in"]


class RegionSelector(QWidget):
    """铺满整个虚拟桌面的半透明遮罩，按住左键拖出选区。

    松开鼠标即确认，Esc 或右键取消。
    """

    selected = Signal(QRect)  # 全局屏幕坐标（逻辑像素）
    picked = Signal(QPoint)   # 点击选窗口模式：点中的全局坐标
    cancelled = Signal()

    MIN_SIDE = 24

    def __init__(self, screen=None, click_mode: bool = False, bounds: QRect | None = None) -> None:
        super().__init__()
        self._click_mode = click_mode
        self._bounds = QRect(bounds) if bounds is not None else None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setWindowTitle("选择窗口" if click_mode else "框选二维码区域")

        self._screen = screen or QGuiApplication.primaryScreen() or QGuiApplication.screens()[0]
        self.setScreen(self._screen)
        self.setGeometry(self._screen.geometry())

        self._origin: QPoint | None = None
        self._current: QPoint | None = None
        self._has_selection = False

    def start(self) -> None:
        """铺满当前这块屏幕；给了 bounds 就只覆盖那一块。"""
        if self._bounds is not None:
            self.setGeometry(self._bounds)
            self.show()
        else:
            self.setGeometry(self._screen.geometry())
            self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def is_visible(self) -> bool:
        return self.isVisible()

    # ---------------- 绘制 ----------------

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        dim = QColor(6, 8, 12, 170)
        rect = self._selection_rect()
        if rect is not None and rect.width() > 0 and rect.height() > 0:
            # 只画选区四周，选区本身一个像素都不碰，自然透出下面的画面
            full = self.rect()
            painter.fillRect(
                QRect(full.left(), full.top(), full.width(), rect.top() - full.top()), dim
            )
            painter.fillRect(
                QRect(full.left(), rect.bottom() + 1, full.width(), full.bottom() - rect.bottom()),
                dim,
            )
            painter.fillRect(
                QRect(full.left(), rect.top(), rect.left() - full.left(), rect.height()), dim
            )
            painter.fillRect(
                QRect(rect.right() + 1, rect.top(), full.right() - rect.right(), rect.height()),
                dim,
            )

            pen = QPen(QColor(ACCENT))
            pen.setWidth(2)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(0, 0, -1, -1))

            self._draw_handles(painter, rect)
            self._draw_size_tag(painter, rect)
        else:
            painter.fillRect(self.rect(), dim)

        self._draw_hint(painter)

    def _draw_handles(self, painter: QPainter, rect: QRect) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(ACCENT))
        size = 6
        corners = [
            rect.topLeft(),
            rect.topRight(),
            rect.bottomLeft(),
            rect.bottomRight(),
        ]
        for point in corners:
            painter.drawRect(QRect(point.x() - size // 2, point.y() - size // 2, size, size))

        # 中间贴几条短线，方便对齐
        painter.setBrush(QColor(ACCENT))
        painter.drawRect(QRect(rect.center().x() - 10, rect.top() - 2, 20, 4))
        painter.drawRect(QRect(rect.center().x() - 10, rect.bottom() - 2, 20, 4))

    def _draw_size_tag(self, painter: QPainter, rect: QRect) -> None:
        text = f"{rect.width()} × {rect.height()}"
        painter.setFont(QFont("Consolas", 9))
        metrics = painter.fontMetrics()
        pad = 6
        width = metrics.horizontalAdvance(text) + pad * 2
        height = metrics.height() + pad
        x = rect.left()
        y = rect.top() - height - 6
        if y < 8:
            y = rect.top() + 6
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 18, 25, 225))
        painter.drawRoundedRect(QRect(x, y, width, height), 4, 4)
        painter.setPen(QColor(230, 233, 239))
        painter.drawText(QRect(x, y, width, height), Qt.AlignmentFlag.AlignCenter, text)

    def _draw_hint(self, painter: QPainter) -> None:
        if self._bounds is not None:
            text = "在这个窗口里拖选二维码区域    Esc 或右键：使用整个窗口"
        elif self._click_mode:
            text = "点击要锁定的窗口（正在显示二维码的那个）    Esc 或右键取消"
        else:
            text = "拖动鼠标框选二维码所在区域    Esc 或右键取消"
        painter.setFont(QFont("Microsoft YaHei UI", 11))
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 36
        height = metrics.height() + 20
        x = self.rect().center().x() - width // 2
        y = 36
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 18, 25, 235))
        painter.drawRoundedRect(QRect(x, y, width, height), 10, 10)
        painter.setPen(QColor(214, 221, 232))
        painter.drawText(QRect(x, y, width, height), Qt.AlignmentFlag.AlignCenter, text)

    # ---------------- 交互 ----------------

    def _selection_rect(self) -> QRect | None:
        if self._origin is None or self._current is None:
            return None
        return QRect(self._origin, self._current).normalized()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._click_mode:
            if event.button() == Qt.MouseButton.LeftButton:
                self._origin = event.position().toPoint()
            return

        if event.button() == Qt.MouseButton.RightButton:
            self._finish(None)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self._has_selection = True
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._has_selection:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._click_mode:
            if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
                return
            self._origin = None
            point = self.mapToGlobal(event.position().toPoint())
            self.picked.emit(point)
            self.close()
            return

        if not self._has_selection or event.button() != Qt.MouseButton.LeftButton:
            return
        self._has_selection = False
        rect = self._selection_rect()
        if rect is None or rect.width() < self.MIN_SIDE or rect.height() < self.MIN_SIDE:
            # 太小视为误触，重新框
            self._origin = None
            self._current = None
            self.update()
            return
        self._finish(self._to_global(rect))

    def _to_global(self, rect: QRect) -> QRect:
        """控件内坐标 → 全局屏幕坐标。副屏的控件原点不在 (0,0)，必须换算。"""
        return QRect(self.mapToGlobal(rect.topLeft()), rect.size())

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._finish(None)

    def _finish(self, rect: QRect | None) -> None:
        if rect is None:
            self.cancelled.emit()
        else:
            self.selected.emit(rect)
        self.close()


class SelectionSession:
    """多屏框选：每块屏幕各铺一层遮罩，在哪块屏拖选都算数。

    合成为一个"会话"来管理，是因为必须有人一直持有这些窗口的引用，
    否则 Python 会立刻回收，表现为"点了框选，窗口一闪就没了"。
    """

    def __init__(self, on_selected, on_cancelled, screens=None, click_mode=False) -> None:
        self._on_selected = on_selected
        self._on_cancelled = on_cancelled
        self._click_mode = click_mode
        self._done = False
        self._selectors: list[RegionSelector] = []

        targets = list(screens) if screens else list(QGuiApplication.screens())
        for screen in targets:
            selector = RegionSelector(screen, click_mode=click_mode)
            if click_mode:
                selector.picked.connect(self._on_picked)
            else:
                selector.selected.connect(self._on_finished)
            selector.cancelled.connect(self._on_aborted)
            self._selectors.append(selector)

    def start(self) -> None:
        for selector in self._selectors:
            selector.start()
        # 把焦点交给鼠标所在的那块屏，Esc 才按得顺手
        cursor_screen = QGuiApplication.screenAt(QCursor.pos())
        for selector in self._selectors:
            if selector.screen() is cursor_screen:
                selector.raise_()
                selector.activateWindow()
                selector.setFocus(Qt.FocusReason.OtherFocusReason)

    def is_visible(self) -> bool:
        return any(selector.isVisible() for selector in self._selectors)

    def _close_all(self) -> None:
        for selector in self._selectors:
            try:
                selector.close()
            except RuntimeError:  # 已经随 selected 自己关掉了
                pass
        self._selectors = []

    def _on_finished(self, rect: QRect) -> None:
        if self._done:
            return
        self._done = True
        self._close_all()
        self._on_selected(rect)

    def _on_picked(self, point: QPoint) -> None:
        if self._done:
            return
        self._done = True
        self._close_all()
        self._on_selected(point)

    def _on_aborted(self) -> None:
        if self._done:
            return
        self._done = True
        self._close_all()
        self._on_cancelled()


def show_region_in(bounds: QRect, on_selected, on_whole) -> RegionSelector:
    """只在指定窗口范围内框选；按 Esc 表示"就用整个窗口"。"""
    screen = QGuiApplication.screenAt(bounds.center())
    selector = RegionSelector(screen, bounds=bounds)
    selector.selected.connect(on_selected)
    selector.cancelled.connect(on_whole)
    selector.start()
    return selector


def show_selector(
    on_selected, on_cancelled, screens=None, click_mode: bool = False
) -> SelectionSession:
    """弹出覆盖所有屏幕的遮罩。

    click_mode=False 时拖框选区域，回调拿 QRect；
    click_mode=True 时点一下选窗口，回调拿 QPoint。
    """
    session = SelectionSession(on_selected, on_cancelled, screens, click_mode=click_mode)
    session.start()
    return session
