"""锁定窗口的集成测试。

起一个独立进程当目标窗口，验证：跟随移动、最小化暂停、恢复继续、关闭解锁。

运行：python tests/window_lock.py
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import tempfile
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from otx.gui import win32  # noqa: E402
from otx.gui.receiver import ReceiverWindow  # noqa: E402
from otx.gui.window_lock import to_logical  # noqa: E402

_user32 = ctypes.WinDLL("user32", use_last_error=True)
SW_MINIMIZE = 6
SW_RESTORE = 9


def pump(app: QApplication, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    app = QApplication(sys.argv)
    # 命令行装不下几万字，写个临时文件让发送端去读
    payload = Path(tempfile.gettempdir()) / "otx_lock_target.txt"
    payload.write_bytes(os.urandom(200_000))  # 随机字节压不动，保证是多帧传输

    sender = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "apps" / "sender_main.py"),
            str(payload),
            "--autoplay",
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    hwnd = 0
    deadline = time.time() + 20
    while time.time() < deadline:
        pump(app, 0.3)
        hwnd = win32.find_window("OTX 发送端")
        if hwnd:
            break
    if not hwnd:
        print("失败：目标窗口没有出现")
        sender.terminate()
        return 1
    print(f"目标窗口 {hex(hwnd)}：{win32.title(hwnd)}")

    receiver = ReceiverWindow()
    receiver.show()
    pump(app, 0.3)

    if not receiver._lock(hwnd):
        print("失败：锁定被拒绝")
        sender.terminate()
        return 1
    pump(app, 0.6)

    expect = to_logical(win32.client_rect(hwnd))
    got = receiver.region.to_qrect() if receiver.region else None
    topmost = bool(receiver.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    print(f"锁定成功｜区域 {got}｜预期 {expect}｜置顶 {topmost}｜扫描中 {receiver._timer.isActive()}")
    ok = got is not None and abs(got.width() - expect.width()) <= 4
    ok = ok and topmost and receiver._timer.isActive()

    # 1) 跟随移动
    frame = win32.frame_rect(hwnd)
    _user32.MoveWindow(wintypes.HWND(hwnd), frame[0] + 100, frame[1] + 80, frame[2], frame[3], True)
    pump(app, 1.0)
    moved = receiver.region.to_qrect() if receiver.region else None
    expect2 = to_logical(win32.client_rect(hwnd))
    follow = (
        moved is not None
        and abs(moved.left() - expect2.left()) <= 4
        and abs(moved.top() - expect2.top()) <= 4
    )
    print(f"移动跟随：区域 {moved} → {'OK' if follow else '没跟上'}")
    ok = ok and follow

    # 2) 最小化暂停
    _user32.ShowWindow(wintypes.HWND(hwnd), SW_MINIMIZE)
    pump(app, 1.0)
    paused = not receiver._timer.isActive()
    print(f"最小化：扫描已暂停 {paused}｜提示「{receiver.lbl_lock.text()}」")
    ok = ok and paused

    # 3) 恢复继续
    _user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
    pump(app, 1.2)
    resumed = receiver._timer.isActive()
    print(f"恢复：扫描继续 {resumed}")
    ok = ok and resumed

    # 4) 目标关闭 → 自动解锁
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
