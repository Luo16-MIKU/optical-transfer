"""打包后自检：确认二维码生成、渲染、解码在冻结环境里都还能跑。

用法（不显示窗口，只写一份报告）：
    OTX-Sender.exe --selftest report.txt
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

__all__ = ["run"]


def _check_protocol() -> str:
    from .protocol import Receiver, split_payload

    payload = ("OTX 自检：" + "库存周转率 = 出库成本 / 平均库存。" * 12).encode("utf-8")
    frames = split_payload(payload, chunk_size=300)
    receiver = Receiver()
    result = None
    for frame in reversed(frames):  # 顺手验证乱序
        result = receiver.feed(frame.encode()) or result
    if result is None or result.data != payload:
        raise RuntimeError("协议往返失败")
    return f"协议往返 OK（{len(frames)} 帧，{len(payload)} 字节）"


def _check_encode() -> str:
    from .encoder import qr_version

    from .protocol import split_payload

    texts = [f.encode() for f in split_payload(b"selftest" * 30, chunk_size=200)]
    version = qr_version(texts, "M")
    return f"二维码生成 OK（version {version}）"


def _check_decode() -> str:
    try:
        import numpy as np
    except ImportError:
        return "跳过（本构建未包含 NumPy）"

    from .decoder import QrScanner, engine_name
    from .encoder import render_pil
    from .protocol import split_payload

    payload = ("OTX 解码自检 " * 30).encode("utf-8")
    frames = split_payload(payload, chunk_size=400)
    texts = [f.encode() for f in frames]

    image = render_pil(texts[0], box_size=6, ec="M")
    array = np.array(image.convert("RGB"))[:, :, ::-1]

    scanner = QrScanner()
    found = scanner.read_frames(array)
    if not found or found[0] != texts[0]:
        raise RuntimeError("解码结果与原文不一致")
    return f"二维码解码 OK（引擎 {engine_name()}）"


def _check_qt() -> str:
    from PySide6 import QtCore
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication(sys.argv[:1])  # 必须建起来才验证得了 Qt
    image = QImage(64, 64, QImage.Format.Format_RGB888)
    image.fill(QtCore.Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.drawText(4, 40, "OTX")
    painter.end()
    if image.isNull():
        raise RuntimeError("Qt 画面构造失败")
    return f"Qt 界面 OK（Qt {QtCore.qVersion()}）"


def _check_capture() -> str:
    try:
        import numpy  # noqa: F401
    except ImportError:
        return "跳过（本构建未包含 NumPy）"

    from PySide6.QtGui import QGuiApplication

    from .gui.capture import ScreenGrabber, Region, virtual_bounds

    _app = QGuiApplication.instance()  # 抓屏需要 QGuiApplication
    bounds = virtual_bounds()
    if bounds.isEmpty():
        raise RuntimeError("拿不到屏幕范围")
    probe = Region(bounds.x() + 4, bounds.y() + 4, 48, 48)
    frame = ScreenGrabber().grab(probe)
    if frame.size == 0:
        raise RuntimeError("抓屏返回空画面")
    return f"屏幕抓取 OK（{frame.shape[1]}×{frame.shape[0]}）"


def _check_window() -> str:
    from .gui import win32

    if not win32.IS_WINDOWS:
        return "跳过（非 Windows 平台）"

    probe = win32.window_at(8, 8)
    if not probe:
        raise RuntimeError("WindowFromPoint 没有返回窗口句柄")

    root = win32.root_window(probe)
    name = win32.title(root)[:24] or "（无标题）"
    rect = win32.client_rect(root)
    if not rect or rect[2] <= 0:
        raise RuntimeError("读不到窗口客户区")
    return f"窗口 API OK（{name} · {rect[2]}×{rect[3]}）"


CHECKS = [
    ("协议", _check_protocol),
    ("编码", _check_encode),
    ("解码", _check_decode),
    ("Qt", _check_qt),
    ("抓屏", _check_capture),
    ("窗口", _check_window),
]


def run(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    target = None
    if "--selftest" in argv:
        index = argv.index("--selftest")
        if index + 1 < len(argv):
            target = Path(argv[index + 1])

    lines: list[str] = []
    ok = True
    for name, check in CHECKS:
        try:
            lines.append(f"[通过] {name}：{check()}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"[失败] {name}：{exc}")
            lines.append(traceback.format_exc())

    lines.append("")
    lines.append("总体：全部通过" if ok else "总体：存在失败项")
    report = "\n".join(lines)

    if target is not None:
        target.write_text(report, encoding="utf-8")
    else:
        print(report)
    return 0 if ok else 1
