"""发送端窗口：把文本或文件变成循环播放的二维码。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QInputDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..encoder import code_bitmap
from ..protocol import MAX_CHUNK, parse_ranges, split_payload
from . import win32
from .codes import code_image, compose
from .render_pool import RenderPool
from .theme import QSS, SUCCESS
from .widgets import QrView

EC_LEVEL = "L"          # 屏幕像素是精确的，不必为摄像头模糊预留纠错
DEFAULT_INTERVAL = 0.35  # 秒；不用等相机对焦
DEFAULT_GAP = 12         # 码与码之间的留白（像素）

# 极速模式：把影响速度的几项一次性拉到最激进
FAST_INTERVAL = 0.18     # 帧间隔：多进程渲染一屏约 90ms，留出刷新余量
FAST_GAP = 0             # 不留额外留白：二维码自带 4 模块静区，够了
FAST_MAX_CODES = 55      # 一屏最多排几个码；55 个解码约 100ms，接收端跟得上

# 手动排列的预设
LAYOUT_PRESETS = {
    "1×1": (1, 1),
    "2×1": (2, 1),
    "2×2": (2, 2),
    "3×2": (3, 2),
    "3×3": (3, 3),
    "4×3": (4, 3),
    "4×4": (4, 4),
}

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
        self._raw_side = 0
        self._cols = 1
        self._rows = 1
        self._box = 2
        self._per_screen = 1
        self._groups = 0
        self._gap_px = 12
        self._gap_py = 12
        self._play_groups: list[int] = []
        self._pool = RenderPool()
        self._range_text = ""
        self._index = 0
        self._tid = ""
        self._raw_size = 0
        self._file_bytes: bytes | None = None
        self._file_name = ""

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._advance)

        self.setAcceptDrops(True)
        QShortcut(QKeySequence("F11"), self, activated=self._toggle_full)

        self._build_ui()
        self._apply_on_top(self.chk_on_top.isChecked())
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
        self.input_card = card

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
        self.spin_interval.setRange(0.15, 5.0)
        self.spin_interval.setSingleStep(0.1)
        self.spin_interval.setValue(DEFAULT_INTERVAL)
        self.spin_interval.setSuffix(" 秒")
        self.spin_interval.setFixedWidth(96)
        self.spin_interval.valueChanged.connect(self._on_interval_changed)
        options.addWidget(self.spin_interval)

        options.addSpacing(6)
        options.addWidget(self._muted("排列"))
        self.combo_layout = QComboBox()
        self.combo_layout.addItems(["自动", "1×1", "2×1", "2×2", "3×2", "3×3", "4×3", "4×4"])
        self.combo_layout.setFixedWidth(72)
        self.combo_layout.currentTextChanged.connect(self._relayout_now)
        options.addWidget(self.combo_layout)

        options.addSpacing(6)
        options.addWidget(self._muted("模块"))
        self.combo_box = QComboBox()
        self.combo_box.addItems(["自动", "1 px", "2 px", "3 px", "4 px", "6 px"])
        self.combo_box.setFixedWidth(72)
        self.combo_box.currentTextChanged.connect(self._relayout_now)
        options.addWidget(self.combo_box)

        options.addSpacing(6)
        options.addWidget(self._muted("间距"))
        self.spin_gap = QSpinBox()
        self.spin_gap.setRange(0, 48)
        self.spin_gap.setValue(DEFAULT_GAP)
        self.spin_gap.setSuffix(" px")
        self.spin_gap.setFixedWidth(78)
        self.spin_gap.setToolTip("码与码之间的留白。勾选「铺满」时由程序自动分配，这一项不可改。")
        self.spin_gap.valueChanged.connect(self._relayout_now)
        options.addWidget(self.spin_gap)

        self.chk_fill = QCheckBox("铺满")
        self.chk_fill.setChecked(True)
        self.chk_fill.setToolTip(
            "勾选时自动分配间距、把画布铺满窗口（此时「间距」不生效）。\n"
            "取消勾选后用下面的「间距」原样排布，画布居中，四周可能留白。"
        )
        self.chk_fill.toggled.connect(self._on_fill_toggled)
        options.addWidget(self.chk_fill)
        self.spin_gap.setEnabled(not self.chk_fill.isChecked())

        options.addSpacing(6)
        self.chk_fast = QCheckBox("极速模式")
        self.chk_fast.setToolTip(
            "全屏 + 1 像素/模块 + 不留间距，单屏最多 55 个码，把屏幕铺满，约 270 KB/s。\n"
            "要求显示缩放 100%（125% 会把模块糊掉），接收端也要跟得上。"
        )
        self.chk_fast.toggled.connect(self._toggle_fast)
        options.addWidget(self.chk_fast)

        options.addSpacing(6)
        self.btn_full = QPushButton("全屏")
        self.btn_full.setObjectName("Ghost")
        self.btn_full.setCheckable(True)
        self.btn_full.setFixedWidth(72)
        self.btn_full.toggled.connect(self._toggle_fullscreen)
        options.addWidget(self.btn_full)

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
        self.btn_repair = QPushButton("补播")
        self.btn_repair.setObjectName("Ghost")
        self.btn_repair.setToolTip("只播放指定的帧区间，用来补齐漏掉的分片")
        self.btn_repair.clicked.connect(self._ask_repair)
        self.btn_next = QPushButton("▶")
        self.btn_next.setFixedWidth(44)
        self.btn_next.setEnabled(False)
        self.btn_next.clicked.connect(lambda: self._step(1))
        bottom.addWidget(self.btn_repair)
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

    CACHE_SIZE = 3           # 整屏画布较大，缓存几屏就够
    MAX_CODES = 30           # 一屏塞太多码，解码会变慢，30 个约 60ms

    def _clear_cache(self) -> None:
        self._images.clear()
        self._cache.clear()

    def _invalidate(self) -> None:
        """输入或参数变了，作废已生成的帧。"""
        self._stop()
        self._frames = []
        self._clear_cache()
        self._index = 0
        self._tid = ""
        self._packed_size = 0
        self._raw_side = 0
        self._groups = 0
        self.view.set_image(None)
        self.btn_play.setText("开始播放")
        self.btn_prev.setEnabled(False)
        self.btn_next.setEnabled(False)
        has_input = bool(self.editor.toPlainText()) or self._file_bytes is not None
        self.btn_play.setEnabled(has_input)
        self.lbl_status.setStyleSheet("")
        self.lbl_status.setText("等待输入" if not has_input else "点击「开始播放」生成二维码")

    def _manual_box(self) -> int | None:
        """「模块」下拉框选的是自动还是固定像素。"""
        text = self.combo_box.currentText() if hasattr(self, "combo_box") else "自动"
        if not text or text == "自动":
            return None
        try:
            return max(1, int(text.split()[0]))
        except ValueError:
            return None

    @staticmethod
    def _fit(area_w: int, area_h: int, raw: int, box: int, gap: int) -> tuple[int, int]:
        cell = raw * box
        return (
            max(0, (area_w - gap) // (cell + gap)),
            max(0, (area_h - gap) // (cell + gap)),
        )

    def _layout(self) -> None:
        """决定每屏排几行几列、每个模块占几像素。

        自动模式下：先用 2 像素/模块（屏幕是像素级信道，2 像素足够清楚），
        按空间排满，再把剩余空间还给模块，让二维码尽量大。
        """
        # 排版全用**物理像素**：125%/150% 缩放下 1 逻辑像素不是 1 物理像素，
        # 按逻辑像素排出来的 1px 模块会被插值成 1.25px，二维码就糊了。
        dpr = self.devicePixelRatioF() or 1.0
        # 只留 4 像素边距：多留一点就可能少排一整行
        area_w = max(160, int((self.view.width() - 4) * dpr))
        area_h = max(160, int((self.view.height() - 4) * dpr))
        raw = self._raw_side or 165
        manual_gap = int(
            (self.spin_gap.value() if hasattr(self, "spin_gap") else DEFAULT_GAP) * dpr
        )
        filling = self.chk_fill.isChecked() if hasattr(self, "chk_fill") else False
        # 铺满时排布按 0 间距算，码与码之间靠二维码自带的静区隔开；
        # 不铺满才尊重用户填的间距
        gap = 0 if filling else manual_gap
        self._gap_px = gap
        cap = FAST_MAX_CODES if self.chk_fast.isChecked() else self.MAX_CODES
        need = min(max(1, len(self._frames)), cap)
        preset = self.combo_layout.currentText() if hasattr(self, "combo_layout") else "自动"
        box_choice = self._manual_box()

        if preset != "自动" and preset in LAYOUT_PRESETS:
            # 手动排列：行列固定，模块尽量大但不溢出
            cols, rows = LAYOUT_PRESETS[preset]
            cols = max(1, min(cols, need))
            cell_w = max(40, (area_w - (cols + 1) * gap) // cols)
            cell_h = max(40, (area_h - (rows + 1) * gap) // rows)
            cell = min(cell_w, cell_h)
            box = box_choice or max(1, cell // raw)
        else:
            if box_choice is None:
                # 先挑"能塞下最多码"的模块尺寸；码数相同就选更大的模块（更清晰）
                best = None
                for candidate in (1, 2, 3, 4, 6, 8):
                    c, r = self._fit(area_w, area_h, raw, candidate, gap)
                    if c * r == 0:
                        continue
                    score = (min(c * r, need), candidate)
                    if best is None or score > best[0]:
                        best = (score, c, r, candidate)
                if best is None:
                    cols = rows = 1
                    box = 1
                else:
                    _, cols, rows, box = best

                # 格子比需要的多就按需要收缩，别用重复的码填满屏
                rows = min(rows, max(1, -(-need // max(1, cols))))
                cols = min(cols, max(1, -(-need // max(1, rows))))
                # 收缩后空出来的空间还给模块
                fit_w = max(1, (area_w - (cols + 1) * gap) // (cols * raw))
                fit_h = max(1, (area_h - (rows + 1) * gap) // (rows * raw))
                box = max(box, min(fit_w, fit_h))
            else:
                box = box_choice
                cols, rows = self._fit(area_w, area_h, raw, box, gap)
                cols, rows = max(1, cols), max(1, rows)
                while cols * rows > need and rows > 1:
                    rows -= 1
                while cols * rows > need and cols > 1:
                    cols -= 1

        while cols * rows > cap:
            if cols >= rows:
                cols -= 1
            else:
                rows -= 1

        cols, rows, box = max(1, cols), max(1, rows), max(1, box)

        # 铺满：把零头摊进间距，画布正好铺到窗口边缘。
        # 注意是摊间距而不是放大画布——非整数放大会让模块宽度忽大忽小，
        # 实测放大 1.04 倍时 55 个码一个都认不出来。
        # 不勾铺满就严格按用户设的间距排，画布居中，四周留白。
        cell = raw * box
        if filling:
            spare_w = max(0, area_w - cols * cell)
            spare_h = max(0, area_h - rows * cell)
            self._gap_px = min(spare_w // (cols + 1), 48)
            self._gap_py = min(spare_h // (rows + 1), 48)
        else:
            self._gap_px = self._gap_py = manual_gap

        self._cols = cols
        self._rows = rows
        self._box = box
        self._per_screen = self._cols * self._rows
        self._groups = (
            (len(self._frames) + self._per_screen - 1) // self._per_screen
            if self._frames
            else 0
        )
        wanted = set()
        if self._range_text:
            try:
                wanted = parse_ranges(self._range_text)
            except ValueError:
                wanted = set()
        if wanted:
            self._play_groups = sorted(
                {i // self._per_screen for i in wanted if 0 <= i < len(self._frames)}
            )
        if not self._play_groups:
            self._play_groups = list(range(self._groups))
        if self._index >= len(self._play_groups):
            self._index = 0

    def _on_fill_toggled(self, enabled: bool) -> None:
        """铺满和手动间距互斥：勾上铺满就把间距框灰掉，别让人以为调了有用。"""
        self.spin_gap.setEnabled(not enabled)
        self._relayout_now()

    def _relayout_now(self) -> None:
        """改了排列/模块/间距，就地重排，不用重新分帧。"""
        if not self._frames:
            return
        self._layout()
        # 顺便预热渲染进程池：子进程启动要几百毫秒，别等第一屏才付这笔钱
        if self._frames:
            self._pool.render([self._frames[0]])
        self._clear_cache()
        self.view.set_image(self._canvas_at(self._index))
        self._update_status()

    def _canvas_at(self, group: int):
        """取第 group 屏：把这一屏要显示的若干个码拼成一张画布。"""
        cached = self._images.get(group)
        if cached is not None:
            return cached

        total = len(self._frames)
        start = group * self._per_screen
        blobs = [self._frames[(start + offset) % total] for offset in range(self._per_screen)]
        # 一屏几十个码，单进程编码是大头（每个约 7ms）。进程池起不来就退回串行。
        rendered = self._pool.render(blobs)
        if rendered:
            tiles = [
                QImage(data, side, side, side, QImage.Format.Format_Grayscale8).copy()
                for data, side in rendered
            ]
        else:
            tiles = [code_image(blob, EC_LEVEL) for blob in blobs]
        cell = (self._raw_side or tiles[0].width()) * self._box
        canvas = compose(
            tiles,
            self._cols,
            self._rows,
            cell,
            gap=self._gap_px,
            gap_y=self._gap_py,
            dpr=self.devicePixelRatioF() or 1.0,
        )

        self._images[group] = canvas
        self._cache.append(group)
        while len(self._cache) > self.CACHE_SIZE:
            self._images.pop(self._cache.pop(0), None)
        return canvas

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
        # 所有帧长度一致，二维码边长也就固定，量一次即可
        _, self._raw_side = code_bitmap(texts[0], ec=EC_LEVEL)
        self._layout()

        self.view.set_image(self._canvas_at(0))
        self.btn_prev.setEnabled(len(self._play_groups) > 1)
        self.btn_next.setEnabled(len(self._play_groups) > 1)
        self._update_status()
        return True

    def _current_group(self) -> int:
        if not self._play_groups:
            return 0
        return self._play_groups[self._index % len(self._play_groups)]

    def _ask_repair(self) -> None:
        """只播指定的帧区间，用来补齐接收端漏掉的片。"""
        if not self._frames:
            QMessageBox.information(self, "还没生成", "先点「开始播放」生成二维码。")
            return
        text, ok = QInputDialog.getText(
            self,
            "补播区间",
            "只循环这些帧（例：12-18,204）。留空恢复完整播放：",
            text=self._range_text,
        )
        if not ok:
            return
        try:
            wanted = parse_ranges(text)
        except ValueError:
            QMessageBox.warning(self, "格式不对", "用逗号和连字符表示，例如：12-18,204")
            return
        self._range_text = text.strip()
        if not wanted:
            self._play_groups = list(range(self._groups))
            self.btn_repair.setText("补播")
        else:
            valid = {i for i in wanted if 0 <= i < len(self._frames)}
            groups = sorted({i // max(1, self._per_screen) for i in valid})
            if not groups:
                QMessageBox.warning(self, "帧号越界", f"总共只有 {len(self._frames)} 帧。")
                return
            self._play_groups = groups
            self.btn_repair.setText(f"补播 {len(groups)} 屏")
        self._index = 0
        self.view.set_image(self._canvas_at(self._current_group()))
        self._update_status()

    def _update_status(self) -> None:
        if not self._frames:
            return
        total_screens = len(self._play_groups) or self._groups
        parts = [f"第 {self._index + 1}/{total_screens} 屏"]
        if self._range_text:
            parts.append("补播中")
        if self.chk_fast.isChecked():
            parts.append("极速")
        if self._per_screen > 1:
            parts.append(f"每屏 {self._cols}×{self._rows}（{self._per_screen} 码）")
        else:
            parts.append("单码")
        start = self._index * self._per_screen
        shown = min(self._per_screen, max(0, len(self._frames) - start)) or 1
        average = self._packed_size / max(1, len(self._frames))
        parts.append(f"约 {_human(int(average * shown))}/屏")
        seconds = total_screens * self.spin_interval.value()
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

        if self._groups == 1:
            self._update_status()
        self._timer.start(int(self.spin_interval.value() * 1000))
        self.btn_play.setText("暂停")

    def _stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def _advance(self) -> None:
        if len(self._play_groups) <= 1:
            return
        self._index = (self._index + 1) % len(self._play_groups)
        self.view.set_image(self._canvas_at(self._current_group()))
        self._update_status()

    def _step(self, delta: int) -> None:
        if not self._frames:
            return
        self._stop()
        self.btn_play.setText("继续播放")
        self._index = (self._index + delta) % max(1, len(self._play_groups))
        self.view.set_image(self._canvas_at(self._current_group()))
        self._update_status()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._frames:
            return
        self._layout()
        self._clear_cache()
        self.view.set_image(self._canvas_at(self._index))
        self._update_status()

    def _on_interval_changed(self) -> None:
        if self._timer.isActive():
            self._timer.start(int(self.spin_interval.value() * 1000))

    def _toggle_fast(self, enabled: bool) -> None:
        """极速模式：一键接管几个影响速度的设置，关掉后原样恢复。"""
        controls = (self.combo_layout, self.combo_box, self.spin_gap, self.spin_interval)

        if enabled:
            self._saved_settings = (
                self.combo_layout.currentText(),
                self.combo_box.currentText(),
                self.spin_gap.value(),
                self.spin_interval.value(),
            )
            self.combo_layout.setCurrentText("自动")
            self.combo_box.setCurrentText("1 px")
            self.spin_gap.setValue(FAST_GAP)
            self.spin_interval.setValue(FAST_INTERVAL)
            # 输入区在这一模式下用不上，收起来给画布腾高度——常常正好多排一行
            self.input_card.setVisible(False)
            if not self.isFullScreen():
                self.btn_full.setChecked(True)
        else:
            saved = getattr(self, "_saved_settings", None)
            if saved:
                self.combo_layout.setCurrentText(saved[0])
                self.combo_box.setCurrentText(saved[1])
                self.spin_gap.setValue(saved[2])
                self.spin_interval.setValue(saved[3])
            self.input_card.setVisible(True)
            if self.isFullScreen():
                self.btn_full.setChecked(False)

        for widget in controls:
            widget.setEnabled(not enabled)
        self.spin_gap.setEnabled(not enabled and not self.chk_fill.isChecked())

        # 布局要等 Qt 重新排完再算，否则拿到的还是旧尺寸
        self.layout().activate()
        QTimer.singleShot(0, self._relayout_now)

    def _toggle_full(self) -> None:
        self.btn_full.setChecked(not self.btn_full.isChecked())

    def _toggle_fullscreen(self, enabled: bool) -> None:
        """全屏能多排不少码——窗口越大一屏塞得越多。"""
        if enabled:
            self.showFullScreen()
        else:
            self.showNormal()
        self.btn_full.setText("退出全屏" if enabled else "全屏")

    def _apply_on_top(self, enabled: bool) -> None:
        """改置顶。优先走 Win32：setWindowFlags 会重建窗口，窗口会被藏起来甚至丢位置。"""
        if win32.set_topmost(int(self.winId()), enabled):
            return
        # 非 Windows 退回 Qt 的做法，注意 setWindowFlag 之后窗口是隐藏的，必须重新 show
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        self.show()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._pool.close()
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
