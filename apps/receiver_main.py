"""OTX 接收端 —— Windows 可执行程序入口。

源码方式运行：python apps/receiver_main.py
打包后：OTX-Receiver.exe
"""

from __future__ import annotations

import sys
import tempfile
import traceback
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LOG = Path(tempfile.gettempdir()) / "otx-receiver-error.log"


def _fatal(message: str) -> None:
    """--noconsole 下看不到控制台，用弹窗把错误交给用户。"""
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication(sys.argv[:1])
        QMessageBox.critical(None, "OTX 接收端出错", message)
        app.quit()
    except Exception:  # noqa: BLE001
        pass


def _install_excepthook() -> None:
    """槽函数里抛异常时别悄悄退出：写日志 + 弹窗。"""

    def hook(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            LOG.write_text(text, encoding="utf-8")
        except OSError:
            pass
        _fatal(f"{text}\n\n日志已写入：{LOG}")

    sys.excepthook = hook


def main() -> int:
    if "--selftest" in sys.argv:
        from otx.selftest import run

        return run()

    _install_excepthook()
    try:
        from otx.gui.receiver import run

        return run()
    except Exception:  # noqa: BLE001
        text = traceback.format_exc()
        try:
            LOG.write_text(text, encoding="utf-8")
        except OSError:
            pass
        _fatal(text)
        return 1


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    sys.exit(main())
