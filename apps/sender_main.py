"""OTX 发送端 —— Windows 可执行程序入口。

源码方式运行：python apps/sender_main.py
打包后：OTX-Sender.exe
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _fatal(message: str) -> None:
    """--noconsole 下看不到控制台，用弹窗把错误交给用户。"""
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication(sys.argv[:1])
        QMessageBox.critical(None, "OTX 发送端启动失败", message)
        app.quit()
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    if "--selftest" in sys.argv:
        from otx.selftest import run

        return run()

    try:
        from otx.gui.sender import run

        return run()
    except Exception:  # noqa: BLE001
        _fatal(traceback.format_exc())
        return 1


if __name__ == "__main__":
    # 渲染用多进程；Windows 下（尤其打包后）必须让 PyInstaller 的引导器
    # 能识别子进程，否则每开一个渲染进程就会再弹一个发送端窗口。
    import multiprocessing

    multiprocessing.freeze_support()
    sys.exit(main())
