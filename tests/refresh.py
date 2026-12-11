"""「重新识别」回归测试：收完之后不清空区域、不解除锁定，还能再收一次。

运行：python tests/refresh.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from otx.gui import win32  # noqa: E402
from otx.gui.receiver import ReceiverWindow  # noqa: E402


def pump(app: QApplication, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def wait_transfer(app: QApplication, receiver: ReceiverWindow, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        pump(app, 0.1)
        if receiver._transfer is not None:
            return True
    return False


def main() -> int:
    app = QApplication(sys.argv)

    payload = Path(tempfile.gettempdir()) / "otx_refresh.txt"
    payload.write_text("刷新测试：短文本反复接收。", encoding="utf-8")
    sender = subprocess.Popen(
        [sys.executable, str(ROOT / "apps" / "sender_main.py"), str(payload), "--autoplay"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    hwnd = 0
    deadline = time.time() + 20
    while time.time() < deadline:
        pump(app, 0.3)
        for handle, _title, pid in win32.list_windows():
            if pid == sender.pid:
                hwnd = handle
                break
        if hwnd:
            break
    if not hwnd:
        print("失败：目标窗口没有出现")
        sender.terminate()
        return 1

    receiver = ReceiverWindow()
    receiver.show()
    pump(app, 0.3)

    ok = True
    if not receiver._start_lock(hwnd):
        print("失败：锁定被拒绝")
        sender.terminate()
        return 1
    pump(app, 0.6)
    # 直接用整个窗口，不拖选
    receiver._on_whole_window()
    pump(app, 0.3)

    first = wait_transfer(app, receiver, 15)
    print(f"第一次接收：{'成功' if first else '超时'}｜内容 {receiver.result.toPlainText()[:20]!r}")
    ok = ok and first

    region_before = receiver.region.to_qrect() if receiver.region else None
    tracker_before = receiver._tracker

    receiver._restart_scan()

    cleared = receiver._transfer is None and not receiver.result.toPlainText()
    still_locked = receiver._tracker is tracker_before
    kept_region = receiver.region is not None and receiver.region.to_qrect() == region_before
    scanning = receiver._timer.isActive()
    print(f"重新识别：已清空 {cleared}｜锁定保留 {still_locked}｜区域保留 {kept_region}｜扫描中 {scanning}")
    ok = ok and cleared and still_locked and kept_region and scanning

    second = wait_transfer(app, receiver, 20)
    print(f"第二次接收：{'成功' if second else '超时'}｜内容 {receiver.result.toPlainText()[:20]!r}")
    ok = ok and second

    receiver.close()
    sender.terminate()
    try:
        sender.wait(timeout=5)
    except subprocess.TimeoutExpired:
        sender.kill()

    print("\n结论：" + ("全部通过" if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
