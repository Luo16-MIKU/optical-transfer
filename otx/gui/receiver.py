"""接收端窗口：在屏幕上框一块区域，自动识别里面的二维码。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QRect, QSize, QTimer
from PySide6.QtGui import QGuiApplication, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..decoder import QrScanner, engine_name
from ..protocol import Transfer, format_ranges
from .capture import Region, ScreenGrabber, virtual_bounds
from .window_lock import WindowTracker, check_target, supported, title_of
from .window_picker import WindowPickerDialog
from .region import show_region_in, show_selector
from .theme import QSS, SUCCESS
from .widgets import RegionPreview

POLL_MS = 45        # 抓屏间隔


def _human(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.2f} MB"


def _hexdump(data: bytes, width: int = 16) -> str:
    lines = []
    for offset in range(0, len(data), width):
        chunk = data[offset : offset + width]
        hex_part = " ".join(f"{b:02X}" for b in chunk)
        ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{offset:08X}  {hex_part:<{width * 3}}  {ascii_part}")
    return "\n".join(lines)


class CoordDialog(QDialog):
    """手动指定区域，坐标按屏幕逻辑像素填写。"""

    def __init__(self, parent=None, current: QRect | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("手动指定区域")
        self.setStyleSheet(QSS)
        self.setMinimumWidth(320)

        self.spin_x = QSpinBox()
        self.spin_y = QSpinBox()
        self.spin_w = QSpinBox()
        self.spin_h = QSpinBox()
        for spin, low, high, value in (
            (self.spin_x, -20000, 20000, current.x() if current else 0),
            (self.spin_y, -20000, 20000, current.y() if current else 0),
            (self.spin_w, 24, 20000, current.width() if current else 600),
            (self.spin_h, 24, 20000, current.height() if current else 600),
        ):
            spin.setRange(low, high)
            spin.setValue(value)

        form = QFormLayout()
        form.addRow("左上角 X", self.spin_x)
        form.addRow("左上角 Y", self.spin_y)
        form.addRow("宽度", self.spin_w)
        form.addRow("高度", self.spin_h)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        tip = QLabel("坐标与系统截图工具显示的一致；不确定就先用「框选」。")
        tip.setObjectName("Subtitle")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addWidget(buttons)

    def rect(self) -> QRect:
        return QRect(
            self.spin_x.value(), self.spin_y.value(),
            self.spin_w.value(), self.spin_h.value(),
        )


class ReceiverWindow(QWidget):
    MIN_SIDE = 24

    def __init__(self, out_path: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle("OTX 接收端 · 框选识别")
        QShortcut(QKeySequence("F5"), self, activated=self._restart_scan)
        self.resize(720, 900)
        self.setMinimumSize(460, 420)
        self.setStyleSheet(QSS)

        self.scanner = QrScanner()
        self.grabber = ScreenGrabber()
        self.region: Region | None = None
        self._ticks = 0
        self._transfer: Transfer | None = None
        self._is_text = False
        self._out_path = out_path
        self._selector = None  # 必须持有引用，否则遮罩会被回收
        self._tracker: WindowTracker | None = None
        self._locked_hwnd = 0
        self._lock_title = ""
        self._lock_offset = QRect()
        self._user_stopped = False

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)   # 解码完再排下一次，慢的时候自动拉长间隔
        self._timer.timeout.connect(self._tick)
        self._scanning = False

        self._build_ui()
        self._center()

        shortcut = QShortcut(QKeySequence("Ctrl+R"), self)
        shortcut.activated.connect(self._pick_region)

    # ---------------- 界面 ----------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header = QVBoxLayout()
        header.setSpacing(2)
        title = QLabel("OTX 接收端")
        title.setObjectName("Title")
        subtitle = QLabel("框选屏幕上二维码所在的区域，自动识别并还原内容")
        subtitle.setObjectName("Subtitle")
        header.addWidget(title)
        header.addWidget(subtitle)
        root.addLayout(header)

        # 操作卡片
        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 12, 12, 12)
        card_layout.setSpacing(8)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_pick = QPushButton("框选二维码区域")
        self.btn_pick.setObjectName("Primary")
        self.btn_pick.clicked.connect(self._pick_region)
        self.btn_lock = QPushButton("锁定窗口")
        self.btn_lock.clicked.connect(self._lock_window)
        self.btn_coords = QPushButton("手动输入坐标…")
        self.btn_coords.clicked.connect(self._ask_coords)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setObjectName("Ghost")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop_scan)
        self.btn_refresh = QPushButton("重新识别")
        self.btn_refresh.setToolTip("清空已收内容，按当前区域重新扫（区域和锁定都保留）F5")
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.clicked.connect(self._restart_scan)
        actions.addWidget(self.btn_pick)
        actions.addWidget(self.btn_lock)
        actions.addWidget(self.btn_coords)
        actions.addWidget(self.btn_refresh)
        actions.addWidget(self.btn_stop)
        actions.addStretch(1)
        card_layout.addLayout(actions)

        self.lbl_region = QLabel("区域：未选择")
        self.lbl_region.setObjectName("Stat")
        card_layout.addWidget(self.lbl_region)

        self.lbl_lock = QLabel("")
        self.lbl_lock.setObjectName("Muted")
        self.lbl_lock.setVisible(False)
        card_layout.addWidget(self.lbl_lock)

        self.lbl_warn = QLabel("")
        self.lbl_warn.setObjectName("Warn")
        self.lbl_warn.setWordWrap(True)
        self.lbl_warn.setVisible(False)
        card_layout.addWidget(self.lbl_warn)
        root.addWidget(card)

        # 实时预览
        self.preview = RegionPreview()
        root.addWidget(self.preview, 3)

        # 进度
        progress_row = QHBoxLayout()
        progress_row.setSpacing(10)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.lbl_progress = QLabel("等待框选")
        self.lbl_progress.setObjectName("Stat")
        self.lbl_progress.setMinimumWidth(210)
        progress_row.addWidget(self.bar, 1)
        progress_row.addWidget(self.lbl_progress)
        root.addLayout(progress_row)

        # 结果
        result_header = QHBoxLayout()
        result_label = QLabel("解析结果")
        result_label.setObjectName("Muted")
        result_header.addWidget(result_label)
        result_header.addStretch(1)
        self.lbl_meta = QLabel("")
        self.lbl_meta.setObjectName("Stat")
        result_header.addWidget(self.lbl_meta)
        root.addLayout(result_header)

        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("识别完成后，内容会显示在这里…")
        self.result.setMinimumHeight(150)
        root.addWidget(self.result, 2)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.btn_copy = QPushButton("复制")
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._copy)
        self.btn_save = QPushButton("保存到文件…")
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self._save)
        bottom.addWidget(self.btn_copy)
        bottom.addWidget(self.btn_save)
        bottom.addStretch(1)
        engine = QLabel(f"识别引擎 {engine_name()} · 全程本地")
        engine.setObjectName("Stat")
        bottom.addWidget(engine)
        root.addLayout(bottom)

    def _center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        area = screen.availableGeometry()
        width = min(self.width(), area.width() - 40)
        height = min(self.height(), area.height() - 40)
        self.resize(width, height)
        self.move(area.center().x() - width // 2, area.center().y() - height // 2)

    # ---------------- 选区 ----------------

    def _pick_region(self) -> None:
        self._unlock(silent=True)   # 手动框选优先于锁定
        self._stop_scan()
        self.hide()
        # 等窗口真正隐藏，避免把自己拍进去
        QTimer.singleShot(160, self._open_selector)

    def _open_selector(self) -> None:
        # 所有屏幕都铺遮罩，副屏上的二维码也能框
        self._selector = show_selector(self._on_selected, self._on_cancelled)
        # 遮罩没起来就把窗口还原，别让用户面对一个空桌面
        QTimer.singleShot(400, self._ensure_selector_alive)

    def _ensure_selector_alive(self) -> None:
        if self._selector is None:
            return
        if not self._selector.is_visible():
            self._selector = None
            self.show()
            self.lbl_warn.setText("框选没能启动，请再点一次。若反复失败，试试「手动输入坐标…」。")
            self.lbl_warn.setVisible(True)

    def _on_cancelled(self) -> None:
        self._selector = None
        self.show()

    def _on_selected(self, rect: QRect) -> None:
        self._selector = None
        self.show()
        self._apply_region(rect)

    # ---------------- 重新识别 ----------------

    def _restart_scan(self) -> None:
        """清空已收内容、按当前区域重扫。锁定和框选位置原样保留。"""
        if self.region is None:
            self.lbl_warn.setText("还没有选区域，先用「框选二维码区域」或「锁定窗口」。")
            self.lbl_warn.setVisible(True)
            return

        if self._tracker is not None:
            rect = self._tracker.rect
            if not rect.isValid():
                self.lbl_warn.setText("目标窗口当前不可用（可能已最小化），恢复后再试。")
                self.lbl_warn.setVisible(True)
                return
            rect = self._region_in_target(rect)
        else:
            rect = self.region.to_qrect()

        self.lbl_warn.setVisible(False)
        self._apply_region(rect, reset=True)
        self.lbl_progress.setText("正在寻找二维码…")

    # ---------------- 锁定窗口 ----------------

    def _lock_window(self) -> None:
        """先选窗口，再在该窗口里框选区域。"""
        if not supported():
            QMessageBox.information(
                self, "不支持", "当前系统不支持锁定窗口，请改用「框选二维码区域」。"
            )
            return
        if self._tracker is not None:
            self._unlock()
            return

        dialog = WindowPickerDialog(self, exclude_pid=os.getpid())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._start_lock(dialog.selected_hwnd())

    def _start_lock(self, hwnd: int) -> bool:
        reason = check_target(hwnd)
        if reason:
            QMessageBox.information(self, "无法锁定", reason)
            return False

        self._unlock(silent=True)
        tracker = WindowTracker(self)
        tracker.moved.connect(self._on_target_moved)
        tracker.minimized.connect(self._on_target_minimized)
        tracker.closed.connect(self._on_target_closed)
        if not tracker.attach(hwnd):
            QMessageBox.warning(self, "锁定失败", "这个窗口已经关闭，或者读不到它的位置。")
            return False

        self._tracker = tracker
        self._locked_hwnd = hwnd
        self._lock_title = title_of(hwnd)
        self.btn_lock.setText("解除锁定")
        self.lbl_lock.setText(f"已锁定：{self._lock_title}")
        self.lbl_lock.setVisible(True)
        self.lbl_warn.setVisible(False)
        # 不做置顶：接收端截的是屏幕，自己是否在最上层不影响识别

        rect = tracker.rect
        if not rect.isValid():
            self._on_target_minimized(True)
            return False

        # 默认整窗口，紧接着让用户在里面框选具体区域
        self._lock_offset = QRect(0, 0, rect.width(), rect.height())
        self._apply_region(rect, reset=True)
        self._pause_scan()
        self.hide()
        QTimer.singleShot(160, self._open_region_in_window)
        return True

    def _open_region_in_window(self) -> None:
        if self._tracker is None:
            self.show()
            return
        rect = self._tracker.rect
        if not rect.isValid():
            self.show()
            return
        self._selector = show_region_in(rect, self._on_window_region, self._on_whole_window)
        QTimer.singleShot(400, self._ensure_selector_alive)

    def _on_window_region(self, rect: QRect) -> None:
        self._selector = None
        self.show()
        self.raise_()
        if self._tracker is None:
            return
        client = self._tracker.rect
        self._lock_offset = QRect(rect.topLeft() - client.topLeft(), rect.size())
        self._apply_region(rect, reset=True)

    def _on_whole_window(self) -> None:
        self._selector = None
        self.show()
        self.raise_()
        if self._tracker is None:
            return
        client = self._tracker.rect
        self._lock_offset = QRect(0, 0, client.width(), client.height())
        self._apply_region(client, reset=True)

    def _unlock(self, silent: bool = False) -> None:
        if self._tracker is None:
            return
        self._tracker.detach()
        self._tracker.deleteLater()
        self._tracker = None
        self._locked_hwnd = 0
        self._lock_title = ""
        self._lock_offset = QRect()
        self.btn_lock.setText("锁定窗口")
        self.lbl_lock.setVisible(False)
        if not silent:
            self.lbl_warn.setText("已解除锁定，当前区域保持不变。")
            self.lbl_warn.setVisible(True)

    def _region_in_target(self, client: QRect) -> QRect:
        """把"窗口内的相对区域"换算成当前屏幕上的绝对区域。"""
        offset = self._lock_offset
        if offset.isNull() or offset.width() <= 0:
            return client
        width = min(offset.width(), client.width())
        height = min(offset.height(), client.height())
        return QRect(client.topLeft() + offset.topLeft(), QSize(width, height))

    def _on_target_moved(self, rect: QRect) -> None:
        if self._tracker is None or not rect.isValid():
            return
        self._apply_region(self._region_in_target(rect), reset=False, announce=False)

    def _on_target_minimized(self, minimized: bool) -> None:
        if self._tracker is None:
            return
        if minimized:
            self._pause_scan()
            self.lbl_lock.setText(f"已锁定：{self._lock_title}（目标已最小化，暂停识别）")
            self.lbl_warn.setText("目标窗口已最小化，恢复后会自动继续。")
            self.lbl_warn.setVisible(True)
            return

        self.lbl_warn.setVisible(False)
        self.lbl_lock.setText(f"已锁定：{self._lock_title}")
        rect = self._tracker.rect
        if rect.isValid():
            self._apply_region(self._region_in_target(rect), reset=False, announce=False)
        if not self._user_stopped:
            self._start_scan()

    def _on_target_closed(self) -> None:
        name = self._lock_title or "目标窗口"
        self._unlock(silent=True)
        self.lbl_warn.setText(f"「{name}」已关闭，锁定已解除。请重新锁定窗口或框选区域。")
        self.lbl_warn.setVisible(True)

    def _ask_coords(self) -> None:
        current = self.region.to_qrect() if self.region else None
        dialog = CoordDialog(self, current)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_region(dialog.rect())

    def _apply_region(self, rect: QRect, reset: bool = True, announce: bool = True) -> bool:
        """设置识别区域。

        reset=False 用于跟随目标窗口——只换区域，不清空已经收到的进度。
        """
        bounds = virtual_bounds()
        clipped = rect.intersected(bounds)
        if clipped.width() < self.MIN_SIDE or clipped.height() < self.MIN_SIDE:
            if reset:
                QMessageBox.warning(
                    self, "区域太小", "选中的区域太小，请重新框选一个能放下二维码的范围。"
                )
            return False

        self.region = Region.from_qrect(clipped)
        self.lbl_region.setText(f"区域：{self.region} 像素")
        self.btn_refresh.setEnabled(True)

        if reset:
            self.scanner.receiver.reset()
            self._ticks = 0
            self._transfer = None
            self.bar.setRange(0, 1)
            self.bar.setValue(0)
            self.result.clear()
            self.lbl_meta.setText("")
            self.lbl_progress.setStyleSheet("")
            self.btn_copy.setEnabled(False)
            self.btn_save.setEnabled(False)
            self.preview.clear()

        self._avoid_overlap(announce=announce)
        if reset or (not self._scanning and not self._user_stopped):
            self._start_scan()
        return True

    def _avoid_overlap(self, announce: bool = True) -> None:
        """接收窗口要是压在二维码上，抓到的就是自己，得先让开（放不下就缩小）。"""
        if self.region is None:
            return
        target = self.region.to_qrect()
        # 按二维码所在的那块屏幕来算空位，跨屏框选时也成立
        screen = QGuiApplication.screenAt(target.center()) or self.screen()
        if screen is None:
            return
        area = screen.availableGeometry()
        frame = self.frameGeometry()

        if not frame.intersects(target):
            self.lbl_warn.setVisible(False)
            return

        pad = 16
        spaces = {
            "left": QRect(area.left(), area.top(), max(0, target.left() - area.left()), area.height()),
            "right": QRect(target.right() + 1, area.top(), max(0, area.right() - target.right()), area.height()),
            "top": QRect(area.left(), area.top(), area.width(), max(0, target.top() - area.top())),
            "bottom": QRect(area.left(), target.bottom() + 1, area.width(), max(0, area.bottom() - target.bottom())),
        }

        fitting = [
            (name, space)
            for name, space in spaces.items()
            if space.width() >= frame.width() + pad * 2 and space.height() >= frame.height() + pad * 2
        ]

        if fitting:
            name, space = max(fitting, key=lambda item: item[1].width() * item[1].height())
            width, height = frame.width(), frame.height()
        else:
            name, space = max(spaces.items(), key=lambda item: item[1].width() * item[1].height())
            width = min(frame.width(), space.width() - pad * 2)
            height = min(frame.height(), space.height() - pad * 2)
            if width < self.minimumWidth() or height < self.minimumHeight():
                self.lbl_warn.setText(
                    "接收窗口压住了二维码区域，四周也放不下。请换一块屏幕，或手动把窗口挪开、缩小。"
                )
                self.lbl_warn.setVisible(True)
                return

        # 外框左上角贴到可用空间里，再换算成客户区坐标
        margin_left = self.geometry().left() - self.frameGeometry().left()
        margin_top = self.geometry().top() - self.frameGeometry().top()

        if name in ("left", "right"):
            x = space.left() + pad
            y = space.top() + pad
        else:
            x = space.left() + pad
            y = space.top() + pad

        self.setGeometry(
            x + margin_left,
            y + margin_top,
            max(self.minimumWidth(), width - (frame.width() - self.width())),
            max(self.minimumHeight(), height - (frame.height() - self.height())),
        )

        if announce:
            shrunk = "，并缩小了窗口" if not fitting else ""
            self.lbl_warn.setText(f"已自动移开窗口{shrunk}，避免挡住二维码。")
            self.lbl_warn.setVisible(True)

    # ---------------- 扫描 ----------------

    def _start_scan(self) -> None:
        self._user_stopped = False
        self._scanning = True
        self.btn_stop.setEnabled(True)
        self.lbl_progress.setText("正在寻找二维码…")
        self.preview.set_state(RegionPreview.SCANNING)
        self._timer.start(0)

    def _stop_scan(self) -> None:
        """用户按了「停止」——跟随刷新时不能自动把扫描又打开。"""
        self._user_stopped = True
        self._scanning = False
        self._timer.stop()
        self.btn_stop.setEnabled(False)

    def _pause_scan(self) -> None:
        """内部暂停（目标最小化等），恢复时还能自己接着扫。"""
        self._scanning = False
        self._timer.stop()
        self.btn_stop.setEnabled(False)

    def _tick(self) -> None:
        if self.region is None:
            return
        self._ticks += 1
        started = time.perf_counter()

        try:
            frame = self.grabber.grab(self.region)
        except Exception as exc:  # 抓屏失败（区域跑出屏幕等）
            self._stop_scan()
            self.lbl_progress.setText(f"抓屏失败：{exc}")
            return

        hit = False
        blobs = self.scanner.read_frames(frame)
        if blobs:
            hit = True
            transfer = self.scanner.feed_frames(blobs)
            if transfer is not None:
                self.preview.set_frame(frame)
                self._finish(transfer)
                return

        self.preview.set_frame(frame, caption=f"{self.region.w}×{self.region.h}")
        self.preview.set_state(RegionPreview.HIT if hit else RegionPreview.SCANNING)
        self._update_progress()
        self._schedule_next(started)

    def _schedule_next(self, started: float) -> None:
        """按这次解码的实际耗时排下一拍：一屏几十个码时别把界面卡死。"""
        if not self._scanning:
            return
        elapsed = (time.perf_counter() - started) * 1000
        self._timer.start(int(max(POLL_MS, elapsed * 0.8)))

    def _update_progress(self) -> None:
        receiver = self.scanner.receiver
        got, total = receiver.progress_of(receiver.last_tid)
        if total:
            self.bar.setRange(0, total)
            self.bar.setValue(got)
            missing = receiver.missing_of(receiver.last_tid)
            text = f"已收 {got}/{total} 帧 · ID {receiver.last_tid}"
            if missing:
                ranges = format_ranges(missing)
                if len(ranges) > 60:
                    ranges = ranges[:57] + "…"
                text = f"已收 {got}/{total} 帧 · 缺 {ranges}"
            self.lbl_progress.setText(text)
        else:
            self.bar.setRange(0, 1)
            self.bar.setValue(0)
            if self.scanner.receiver.foreign:
                self.lbl_progress.setText("识别到二维码，但内容不是 OTX 帧")
            else:
                self.lbl_progress.setText("正在寻找二维码…")

    def _finish(self, transfer: Transfer) -> None:
        self._stop_scan()
        self._transfer = transfer
        self.preview.set_state(RegionPreview.HIT)
        self.bar.setRange(0, transfer.frames)
        self.bar.setValue(transfer.frames)
        self.lbl_progress.setText(
            f"完成 · {transfer.frames} 帧 · {_human(len(transfer.data))}"
        )
        self.lbl_progress.setStyleSheet(f"color: {SUCCESS};")
        self.lbl_meta.setText(
            f"用时 {transfer.elapsed:.1f} 秒 · ID {transfer.tid} · 按 F5 或「重新识别」继续收下一个"
        )

        try:
            text = transfer.data.decode("utf-8")
        except UnicodeDecodeError:
            self._is_text = False
            head = transfer.data[:2048]
            self.result.setPlainText(
                f"（二进制数据，共 {len(transfer.data)} 字节，以下为前 {len(head)} 字节的十六进制）\n\n"
                + _hexdump(head)
            )
        else:
            self._is_text = True
            self.result.setPlainText(text)

        self.btn_copy.setEnabled(self._is_text)
        self.btn_save.setEnabled(True)

        if self._out_path:
            try:
                Path(self._out_path).write_bytes(transfer.data)
                self.lbl_meta.setText(f"已自动保存到 {self._out_path}")
            except OSError as exc:
                self.lbl_meta.setText(f"自动保存失败：{exc}")

    # ---------------- 结果操作 ----------------

    def _copy(self) -> None:
        if not self._is_text:
            return
        QGuiApplication.clipboard().setText(self.result.toPlainText())
        self.lbl_meta.setText("已复制到剪贴板")

    def _save(self) -> None:
        if self._transfer is None:
            return
        default = "otx_received.txt" if self._is_text else "otx_received.bin"
        path, _ = QFileDialog.getSaveFileName(self, "保存还原结果", default)
        if not path:
            return
        try:
            with open(path, "wb") as handle:
                handle.write(self._transfer.data)
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.lbl_meta.setText(f"已保存到 {path}")

    def closeEvent(self, event) -> None:  # noqa: N802
        self._unlock(silent=True)
        self._timer.stop()
        self.grabber.close()
        super().closeEvent(event)
        # 关掉主窗口就退出（因为下面把 quitOnLastWindowClosed 关了）
        from PySide6.QtWidgets import QApplication

        QApplication.quit()


def run(argv: list[str] | None = None) -> int:
    """启动接收端窗口。

    可选参数：
        OTX-Receiver.exe --region 600,300,700,600   直接指定区域并开始扫描
        OTX-Receiver.exe --region ... --out 结果.txt  收齐后自动保存
    """
    import argparse

    from PySide6.QtWidgets import QApplication

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--region", help="x,y,w,h，单位与系统截图工具一致")
    parser.add_argument("--out", help="收齐后自动保存到该文件")
    known, _ = parser.parse_known_args(sys.argv[1:] if argv is None else argv)

    app = QApplication.instance() or QApplication(sys.argv)
    # 框选时会临时藏起主窗口，绝不能让它以为"没窗口了"就退出
    app.setQuitOnLastWindowClosed(False)

    window = ReceiverWindow(out_path=known.out)
    window.show()

    if known.region:
        try:
            parts = [int(value) for value in known.region.replace(" ", "").split(",")]
            if len(parts) != 4:
                raise ValueError
        except ValueError:
            QMessageBox.warning(window, "参数不对", "--region 的格式是 x,y,w,h，例如 600,300,700,600")
        else:
            from PySide6.QtCore import QTimer

            rect = QRect(*parts)
            # 等窗口显示完再框，避免把自己算进去
            QTimer.singleShot(200, lambda: window._apply_region(rect))

    return app.exec()
