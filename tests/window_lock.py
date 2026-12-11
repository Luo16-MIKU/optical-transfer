"""锁定窗口的集成测试。

覆盖：锁定窗口 → 窗口内框选 → 跟随移动 → 最小化暂停 → 恢复继续 → 关闭解锁。

运行：python tests/window_lock.py
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from otx.gui import win32  # noqa: E402
from otx.gui.receiver import ReceiverWindow  # noqa: E402
from otx.gui.window_lock import to_logical  # noqa: E402

_user32 = ctypes.WinDLL("user32", use_last_error=True)
SW_MINIMIZE = 6
SW_RESTORE = 9

SUB_W = 181  # 拖选 80,60 → 260,210，矩形含两端像素
SUB_H = 151


def pump(app: QApplication, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    app = QApplication(sys.argv)

    payload = Path(tempfile.gettempdir()) / "otx_lock_target.bin"
    payload.write_bytes(os.urandom(200_000))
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
        # 按进程号找，避免匹配到上一轮残留的窗口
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
    print(f"目标窗口 {hex(hwnd)}：{win32.title(hwnd)}")

    ok = True
    receiver = ReceiverWindow()
    receiver.show()
    pump(app, 0.3)

    # ---- 1) 锁定后自动弹出"窗口内框选" ----
    if not receiver._start_lock(hwnd):
        print("失败：锁定被拒绝")
        sender.terminate()
        return 1
    pump(app, 0.7)

    overlay = receiver._selector
    print(f"锁定成功｜窗口内框选遮罩：{'已弹出' if overlay is not None else '没弹出'}")
    ok = ok and overlay is not None

    if overlay is not None:
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(80, 60))
        for step in range(1, 4):
            QTest.mouseMove(overlay, QPoint(80 + step * 60, 60 + step * 50))
        pump(app, 0.1)
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(260, 210))
        pump(app, 0.8)

    region = receiver.region.to_qrect() if receiver.region else None
    base = to_logical(win32.client_rect(hwnd))
    matched = (
        region is not None
        and abs(region.left() - (base.left() + 80)) <= 3
        and abs(region.top() - (base.top() + 60)) <= 3
        and abs(region.width() - SUB_W) <= 4
    )
    print(f"窗口内框选：区域 {region}｜客户区 {base}｜位置 {matched}｜扫描中 {receiver._timer.isActive()}")
    ok = ok and matched

    # ---- 2) 跟随移动，保持窗口内的相对位置 ----
    frame = win32.frame_rect(hwnd)
    _user32.MoveWindow(wintypes.HWND(hwnd), frame[0] + 90, frame[1] + 70, frame[2], frame[3], True)
    pump(app, 1.0)
    moved = receiver.region.to_qrect() if receiver.region else None
    base2 = to_logical(win32.client_rect(hwnd))
    follow = (
        moved is not None
        and abs(moved.left() - (base2.left() + 80)) <= 4
        and abs(moved.top() - (base2.top() + 60)) <= 4
        and abs(moved.width() - SUB_W) <= 4
    )
    print(f"移动跟随：区域 {moved}｜新客户区 {base2}｜相对位置保持 {follow}")
    ok = ok and follow

    # ---- 3) 最小化暂停 ----
    _user32.ShowWindow(wintypes.HWND(hwnd), SW_MINIMIZE)
    pump(app, 1.0)
    paused = not receiver._timer.isActive()
    print(f"最小化：已暂停 {paused}｜提示「{receiver.lbl_lock.text()}」")
    ok = ok and paused

    # ---- 4) 恢复继续 ----
    _user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
    pump(app, 1.2)
    resumed = receiver._timer.isActive()
    print(f"恢复：继续扫描 {resumed}")
    ok = ok and resumed

    # ---- 5) 关闭目标 → 自动解锁 ----
    sender.terminate()
    try:
        sender.wait(timeout=5)
    except subprocess.TimeoutExpired:
        sender.kill()
    pump(app, 1.5)
    unlocked = receiver._tracker is None
    restored = not bool(receiver.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    print(f"关闭目标：已解锁 {unlocked}｜取消置顶 {restored}｜提示「{receiver.lbl_warn.text()}」")
    ok = ok and unlocked and restored

    receiver.close()
    print("\n结论：" + ("全部通过" if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
