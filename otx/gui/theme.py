"""统一样式：深色、高对比，让二维码在暗色界面里格外清楚。"""

from __future__ import annotations

QSS = """
QWidget {
    background: #0f1219;
    color: #e6e9ef;
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
    font-size: 13px;
}
QWidget#Card {
    background: #161b24;
    border: 1px solid #232a36;
    border-radius: 10px;
}
QLabel#Title { font-size: 17px; font-weight: 600; }
QLabel#Subtitle { color: #7f8a9a; font-size: 12px; }
QLabel#Muted { color: #8b94a3; }
QLabel#Stat { color: #9aa4b2; font-size: 12px; }
QLabel#Badge {
    background: #1b2431; border: 1px solid #2b3543; border-radius: 9px;
    padding: 2px 8px; color: #9fb0c6; font-size: 12px;
}
QLabel#Warn {
    background: #2a2117; border: 1px solid #5b4426; border-radius: 8px;
    color: #e0a860; padding: 6px 10px;
}

QPlainTextEdit {
    background: #0c1017;
    border: 1px solid #232a36;
    border-radius: 8px;
    padding: 8px;
    selection-background-color: #2b5ea8;
}
QPlainTextEdit:focus { border-color: #356fa8; }

QPushButton {
    background: #1d2531;
    border: 1px solid #2b3543;
    border-radius: 8px;
    padding: 7px 14px;
}
QPushButton:hover { background: #253040; }
QPushButton:pressed { background: #1a222d; }
QPushButton:disabled { color: #5c6675; background: #141a22; border-color: #1e2530; }
QPushButton#Primary {
    background: #2f6fd0; border-color: #3d80e6; color: #ffffff; font-weight: 600;
    padding: 9px 20px;
}
QPushButton#Primary:hover { background: #3a7ce0; }
QPushButton#Primary:pressed { background: #2a63bb; }
QPushButton#Primary:disabled { background: #1b2c44; color: #4e6b92; border-color: #22344e; }
QPushButton#Ghost { background: transparent; border-color: #2b3543; color: #9aa4b2; }

QComboBox, QSpinBox, QDoubleSpinBox {
    background: #0c1017; border: 1px solid #232a36; border-radius: 6px;
    padding: 4px 8px; min-height: 18px;
}
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView {
    background: #12171f; border: 1px solid #2b3543; selection-background-color: #2b5ea8;
}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 14px; background: #1a212b; border: none; }

QProgressBar {
    background: #0c1017; border: 1px solid #232a36; border-radius: 7px;
    min-height: 10px; max-height: 10px; text-align: center;
}
QProgressBar::chunk { background: #2ea36b; border-radius: 6px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #2b3543; border-radius: 5px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #3a4759; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #2b3543; border-radius: 5px; min-width: 24px; }

QSplitter::handle { background: transparent; }
QToolTip {
    background: #1b2431; color: #dbe2ec; border: 1px solid #2b3543; padding: 4px 8px;
}
"""

ACCENT = "#2f6fd0"
SUCCESS = "#2ea36b"
WARN = "#e0a860"
MUTED = "#8b94a3"
DANGER = "#d9534f"
