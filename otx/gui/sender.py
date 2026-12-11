"""发送端窗口：把文本或文件变成循环播放的二维码。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..encoder import make_qr, render_fit
from ..protocol import MAX_CHUNK, split_payload
from .theme import QSS, SUCCESS
from .widgets import QrView, pil_to_qimage

EC_LEVEL = "L"          # 屏幕像素是精确的，不必为摄像头模糊预留纠错
DEFAULT_INTERVAL = 0.35  # 秒；不用等相机对焦

SAMPLE = (
    "OTX 光传输：把内容变成一串二维码，另一台设备截图识别即可还原。\n"
    "全程离线，不联网、不调接口、不使用摄像头。"
)


def _human(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.2f} MB"


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} 秒"
    if seconds < 3600:
        return f"{seconds / 60:.0f} 分钟"
    return f"{seconds / 3600:.1f} 小时"


class SenderWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("OTX 发送端 · 生成二维码")
        self.resize(780, 960)
        self.setStyleSheet(QSS)

        self._frames: list[str] = []
        self._images: dict[int, object] = {}
        self._cache: list[int] = []
        self._packed_size = 0
        self._qr_version: int | None = None
        self._index = 0
        self._tid = ""
        self._raw_size = 0
        self._file_bytes: bytes | None = None
        self._file_name = ""

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._advance)

        self.setAcceptDrops(True)
        self._build_ui()
        self._center()

    # ---------------- 界面 ----------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # 标题
        header = QVBoxLayout()
        header.setSpacing(2)
        title = QLabel("OTX 发送端")
        title.setObjectName("Title")
        subtitle = QLabel("纯离线 · 屏幕对屏幕 · 不使用摄像头与网络")
        subtitle.setObjectName("Subtitle")
        header.addWidget(title)
        header.addWidget(subtitle)
        root.addLayout(header)

        # 输入卡片
        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 12, 12, 10)
        card_layout.setSpacing(8)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("在这里粘贴或输入要传输的文本…")
        self.editor.setFixedHeight(126)
        self.editor.textChanged.connect(self._on_text_changed)
        card_layout.addWidget(self.editor)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.btn_file = QPushButton("打开文件…")
        self.btn_file.clicked.connect(self._pick_file)
        self.btn_sample = QPushButton("填入示例")
        self.btn_sample.clicked.connect(self._fill_sample)
        self.btn_clear = QPushButton("清空")
        self.btn_clear.setObjectName("Ghost")
        self.btn_clear.clicked.connect(self._clear_input)
        tools.addWidget(self.btn_file)
        tools.addWidget(self.btn_sample)
        tools.addWidget(self.btn_clear)
        tools.addStretch(1)
        self.lbl_count = QLabel("0 字符")
        self.lbl_count.setObjectName("Stat")
        tools.addWidget(self.lbl_count)
        card_layout.addLayout(tools)

        self.lbl_source = QLabel("")
        self.lbl_source.setObjectName("Stat")
        self.lbl_source.setVisible(False)
        card_layout.addWidget(self.lbl_source)
        root.addWidget(card)

        # 参数
        options = QHBoxLayout()
        options.setSpacing(8)
        options.addWidget(self._muted("每帧"))
        self.spin_chunk = QSpinBox()
        self.spin_chunk.setRange(200, MAX_CHUNK)
        self.spin_chunk.setSingleStep(100)
        self.spin_chunk.setValue(MAX_CHUNK)
        self.spin_chunk.setSuffix(" 字节")
        self.spin_chunk.setFixedWidth(110)
        self.spin_chunk.valueChanged.connect(self._invalidate)
        options.addWidget(self.spin_chunk)

        options.addSpacing(6)
        options.addWidget(self._muted("停留"))
        self.spin_interval = QDoubleSpinBox()
        self.spin_interval.setRange(0.2, 5.0)
        self.spin_interval.setSingleStep(0.1)
        self.spin_interval.setValue(DEFAULT_INTERVAL)
        self.spin_interval.setSuffix(" 秒")
        self.spin_interval.setFixedWidth(96)
        self.spin_interval.valueChanged.connect(self._on_interval_changed)
        options.addWidget(self.spin_interval)

        options.addSpacing(6)
        self.chk_on_top = QCheckBox("窗口置顶")
        self.chk_on_top.setChecked(True)
        self.chk_on_top.toggled.connect(self._apply_on_top)
        options.addWidget(self.chk_on_top)
        options.addStretch(1)
        root.addLayout(options)

        # 二维码画布
        self.view = QrView()
        root.addWidget(self.view, 1)

        # 状态与播放控制
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.lbl_status = QLabel("等待输入")
        self.lbl_status.setObjectName("Stat")
        bottom.addWidget(self.lbl_status, 1)

        self.btn_prev = QPushButton("◀")
        self.btn_prev.setFixedWidth(44)
        self.btn_prev.setEnabled(False)
        self.btn_prev.clicked.connect(lambda: self._step(-1))
        self.btn_play = QPushButton("开始播放")
        self.btn_play.setObjectName("Primary")
        self.btn_play.setEnabled(False)
        self.btn_play.clicked.connect(self._toggle_play)
        self.btn_next = QPushButton("▶")
        self.btn_next.setFixedWidth(44)
        self.btn_next.setEnabled(False)
        self.btn_next.clicked.connect(lambda: self._step(1))
        bottom.addWidget(self.btn_prev)
        bottom.addWidget(self.btn_play)
        bottom.addWidget(self.btn_next)
        root.addLayout(bottom)

        self._apply_on_top(True)

    @staticmethod
    def _muted(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("Muted")
        return label

    def _center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        area = screen.availableGeometry()
        width = min(self.width(), area.width() - 40)
        height = min(self.height(), area.height() - 40)
        self.resize(width, height)
        self.move(area.center().x() - width // 2, area.center().y() - height // 2)

    # ---------------- 输入 ----------------

    def _on_text_changed(self) -> None:
        if self._file_bytes is not None:
            # 手动改动文本即视为切换到文本模式
            self._file_bytes = None
            self._file_name = ""
            self.lbl_source.setVisible(False)
        text = self.editor.toPlainText()
        self.lbl_count.setText(f"{len(text)} 字符")
        self._invalidate()

    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择要传输的文件")
        if path:
            self.load_path(path)

    def load_path(self, path: str) -> None:
        """载入文件：一律按原始字节传输，不解析内容。"""
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            QMessageBox.warning(self, "打开失败", f"读不了这个文件：\n{exc}")
            return

        name = Path(path).name
        self._file_bytes = data
        self._file_name = name

        self.editor.blockSignals(True)
        self.editor.clear()
        self.editor.setEnabled(False)  # 文件模式下不接文本输入，避免误改
        self.editor.setPlaceholderText("文件模式：内容不解析，按原始字节传输")
        self.editor.blockSignals(False)

        self.lbl_count.setText("")
        self.lbl_source.setText(f"文件：{name} · {_human(len(data))}（原始字节，不做解析）")
        self.lbl_source.setVisible(True)
        self._invalidate()

    def set_text(self, text: str) -> None:
        self._file_bytes = None
        self._file_name = ""
        self.lbl_source.setVisible(False)
        self.editor.setEnabled(True)
        self.editor.setPlaceholderText("在这里粘贴或输入要传输的文本…")
        self.editor.setPlainText(text)

    def start_playback(self) -> None:
        """外部调用：直接开始播放（会先按当前输入重建二维码）。"""
        if not self._frames:
            self._stop()
            if not self._build():
                return
        self._timer.start(int(self.spin_interval.value() * 1000))
        self.btn_play.setText("暂停")

    # 拖文件进来就传它
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path:
                self.load_path(path)
                event.acceptProposedAction()
                return

    def _fill_sample(self) -> None:
        self.set_text(SAMPLE)

    def _clear_input(self) -> None:
        self._file_bytes = None
        self._file_name = ""
        self.lbl_source.setVisible(False)
        self.editor.setEnabled(True)
        self.editor.setPlaceholderText("在这里粘贴或输入要传输的文本…")
        self.editor.setPlainText("")
        self._invalidate()

    def _payload(self) -> tuple[bytes, str]:
        if self._file_bytes is not None:
            return self._file_bytes, f"文件 {self._file_name}"
        return self.editor.toPlainText().encode("utf-8"), "文本"

    # ---------------- 生成与播放 ----------------

    def _invalidate(self) -> None:
        self._stop()
        self._frames = []
        self._clear_cache()
        self._index = 0
        self._tid = ""
        self._packed_size = 0
        self._qr_version = None
        self.view.set_image(None)
        self.btn_play.setText("开始播放")
        self.btn_prev.setEnabled(False)
        self.btn_next.setEnabled(False)
        has_input = bool(self.editor.toPlainText()) or self._file_bytes is not None
        self.btn_play.setEnabled(has_input)
        self.lbl_status.setStyleSheet("")
        self.lbl_status.setText("等待输入" if not has_input else "点击「开始播放」生成二维码")

    # 只缓存最近几张，十万帧也不会把内存吃光
    CACHE_SIZE = 6

    def _clear_cache(self) -> None:
        self._images.clear()
        self._cache.clear()

    def _image_at(self, index: int):
        """按需渲染某一帧，避免一次性生成全部二维码。"""
        cached = self._images.get(index)
        if cached is not None:
            return cached

        side = max(240, min(self.view.width(), self.view.height()) - 28)
        try:
            image = pil_to_qimage(
                render_fit(
                    self._frames[index], ec=EC_LEVEL, target=side, version=self._qr_version
                )
            )
        except Exception:  # 版本对不上就退回自动适配
            image = pil_to_qimage(render_fit(self._frames[index], ec=EC_LEVEL, target=side))
        self._images[index] = image
        self._cache.append(index)
        while len(self._cache) > self.CACHE_SIZE:
            self._images.pop(self._cache.pop(0), None)
        return image

    def _build(self) -> bool:
        data, _source = self._payload()
        if not data:
            QMessageBox.information(self, "没有内容", "先输入文本或选择一个文件。")
            return False

        app = QGuiApplication.instance()
        if app is not None:
            app.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            frames = split_payload(
                data,
                chunk_size=self.spin_chunk.value(),
                compress=True,
            )
            texts = [frame.encode() for frame in frames]
            packed = sum(len(frame.payload) for frame in frames)
        except ValueError as exc:
            QMessageBox.warning(self, "内容太大", str(exc))
            return False
        finally:
            if app is not None:
                app.restoreOverrideCursor()

        self._frames = texts
        self._clear_cache()
        self._index = 0
        self._tid = frames[0].tid
        self._raw_size = len(data)
        self._packed_size = packed
        # 整批帧长度一致，版本算一次就够，省掉每帧的版本搜索
        self._qr_version = make_qr(texts[0], ec=EC_LEVEL).version
        self.view.set_image(self._image_at(0))
        self.btn_prev.setEnabled(len(texts) > 1)
        self.btn_next.setEnabled(len(texts) > 1)
        self._update_status()
        return True

    def _update_status(self) -> None:
        if not self._frames:
            return
        total = len(self._frames)
        parts = [f"第 {self._index + 1}/{total} 帧"]
        if self._packed_size and self._packed_size < self._raw_size:
            parts.append(f"{_human(self._raw_size)} → {_human(self._packed_size)}")
        else:
            parts.append(_human(self._raw_size))
        seconds = total * self.spin_interval.value()
        if seconds >= 90:
            parts.append(f"一轮约 {_duration(seconds)}")
        parts.append(f"ID {self._tid}")
        self.lbl_status.setText(" · ".join(parts))
        self.lbl_status.setStyleSheet(f"color: {SUCCESS};")

    def _toggle_play(self) -> None:
        if self._timer.isActive():
            self._stop()
            self.btn_play.setText("继续播放")
            return

        if not self._frames and not self._build():
            return

        if len(self._frames) == 1:
            self._update_status()
        self._timer.start(int(self.spin_interval.value() * 1000))
        self.btn_play.setText("暂停")

    def _stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def _advance(self) -> None:
        if len(self._frames) <= 1:
            return
        self._index = (self._index + 1) % len(self._frames)
        self.view.set_image(self._image_at(self._index))
        self._update_status()

    def _step(self, delta: int) -> None:
        if not self._frames:
            return
        self._stop()
        self.btn_play.setText("继续播放")
        self._index = (self._index + delta) % len(self._frames)
        self.view.set_image(self._image_at(self._index))
        self._update_status()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._frames:
            self._clear_cache()
            self.view.set_image(self._image_at(self._index))

    def _on_interval_changed(self) -> None:
        if self._timer.isActive():
            self._timer.start(int(self.spin_interval.value() * 1000))

    def _apply_on_top(self, enabled: bool) -> None:
        flags = self.windowFlags()
        if enabled:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if self.isVisible():
            self.show()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop()
        super().closeEvent(event)


def run(argv: list[str] | None = None) -> int:
    """启动发送端窗口。

    可选参数（也方便从资源管理器拖文件到 exe 上）：
        OTX-Sender.exe 报告.txt          直接载入并播放这个文件
        OTX-Sender.exe --text "内容" --autoplay
    """
    import argparse

    from PySide6.QtWidgets import QApplication

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("path", nargs="?")
    parser.add_argument("--text")
    parser.add_argument("--autoplay", action="store_true")
    known, _ = parser.parse_known_args(sys.argv[1:] if argv is None else argv)

    app = QApplication.instance() or QApplication(sys.argv)
    window = SenderWindow()
    if known.path and Path(known.path).is_file():
        window.load_path(known.path)
    elif known.text:
        window.set_text(known.text)
    window.show()
    if known.autoplay:
        window.start_playback()
    return app.exec()
