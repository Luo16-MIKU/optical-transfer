"""选窗口的对话框：把当前运行的程序窗口列出来让用户挑。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from . import win32

__all__ = ["WindowPickerDialog"]


class WindowPickerDialog(QDialog):
    """列出当前可见的窗口（标题 / 程序 / 尺寸），双击或选中后确认。"""

    def __init__(self, parent=None, exclude_pid: int = 0) -> None:
        super().__init__(parent)
        self.setWindowTitle("选择要锁定的窗口")
        self.resize(780, 480)

        self._exclude = exclude_pid
        self._rows: list[tuple[int, str, int]] = []

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("按标题或程序名筛选…")
        self.filter.textChanged.connect(self._fill_table)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["窗口标题", "程序", "尺寸"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setColumnWidth(0, 410)
        self.table.setColumnWidth(1, 175)
        self.table.setColumnWidth(2, 115)
        self.table.doubleClicked.connect(lambda *_: self._accept())

        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.reload)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("锁定这个窗口")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        top = QHBoxLayout()
        top.addWidget(self.filter, 1)
        top.addWidget(refresh)

        hint = QLabel("锁定后可以在该窗口内框选二维码区域；窗口移动、缩放时会自动跟随。")
        hint.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addWidget(hint)
        layout.addWidget(buttons)

        self.reload()

    # ---------------- 数据 ----------------

    def reload(self) -> None:
        rows = win32.list_windows(exclude_pid=self._exclude)

        def area(item):
            rect = win32.client_rect(item[0])
            return rect[2] * rect[3] if rect else 0

        self._rows = sorted(rows, key=area, reverse=True)
        self._fill_table()

    def _fill_table(self) -> None:
        needle = self.filter.text().strip().lower()
        self.table.setRowCount(0)
        for hwnd, caption, pid in self._rows:
            program = win32.process_name(pid)
            if needle and needle not in caption.lower() and needle not in program.lower():
                continue
            rect = win32.client_rect(hwnd)
            row = self.table.rowCount()
            self.table.insertRow(row)
            title_item = QTableWidgetItem(caption)
            title_item.setData(Qt.ItemDataRole.UserRole, hwnd)
            title_item.setToolTip(caption)
            self.table.setItem(row, 0, title_item)
            self.table.setItem(row, 1, QTableWidgetItem(program))
            size = f"{rect[2]} × {rect[3]}" if rect else "—"
            self.table.setItem(row, 2, QTableWidgetItem(size))
        if self.table.rowCount():
            self.table.selectRow(0)

    def selected_hwnd(self) -> int:
        items = self.table.selectedItems()
        if not items:
            return 0
        row = items[0].row()
        item = self.table.item(row, 0)
        return int(item.data(Qt.ItemDataRole.UserRole) or 0) if item else 0

    def _accept(self) -> None:
        if self.selected_hwnd():
            self.accept()
