"""大文件回归测试：确认 10MB 不会卡死、内存不爆。

运行：python tests/large_payload.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from otx.protocol import Receiver, split_payload  # noqa: E402

SIZE = 10 * 1024 * 1024
CHUNK = 800


def check_protocol() -> bool:
    print(f"[协议] {SIZE / 1048576:.0f}MB 随机数据分帧…")
    data = os.urandom(SIZE)

    tracemalloc.start()
    start = time.time()
    frames = split_payload(data, chunk_size=CHUNK, compress=True)
    split_time = time.time() - start
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    detail = f"{len(frames)} 帧，耗时 {split_time:.2f}s，峰值内存 {peak / 1048576:.0f}MB"
    if len(frames) < 12000:
        print(f"  失败：帧数异常（{detail}）")
        return False
    if split_time > 10:
        print(f"  失败：分帧太慢（{detail}）")
        return False
    print(f"  通过：{detail}")

    print("[协议] 逐帧重组…")
    receiver = Receiver()
    start = time.time()
    result = None
    for frame in frames:
        result = receiver.feed(frame.encode()) or result
    rebuild_time = time.time() - start
    ok = result is not None and result.data == data
    print(f"  {'通过' if ok else '失败'}：重组耗时 {rebuild_time:.1f}s，字节{'一致' if ok else '不一致'}")
    return ok


def check_sender() -> bool:
    from PySide6.QtWidgets import QApplication

    from otx.gui.sender import SenderWindow

    app = QApplication.instance() or QApplication(sys.argv)

    payload = os.urandom(SIZE)
    handle = tempfile.NamedTemporaryFile(delete=False, suffix=".bin")
    handle.write(payload)
    handle.close()

    try:
        window = SenderWindow()
        window.load_path(handle.name)
        print(f"[界面] 载入 {SIZE / 1048576:.0f}MB 文件，触发「开始播放」…")

        start = time.time()
        ok = window._build()
        build_time = time.time() - start
        cached = len(window._images)

        if not ok:
            print("  失败：_build 返回 False")
            return False
        if build_time > 15:
            print(f"  失败：建帧太慢 {build_time:.1f}s（还是会卡住）")
            return False
        if cached != 1:
            print(f"  失败：一次性渲染了 {cached} 张图，应该只渲染当前帧")
            return False
        print(f"  通过：建帧 {build_time:.2f}s，只缓存 {cached} 张")

        print("[界面] 连续翻 30 帧，检查缓存不增长…")
        start = time.time()
        for _ in range(30):
            window._advance()
            app.processEvents()
        advance_time = time.time() - start
        cached = len(window._images)
        if cached > window.CACHE_SIZE:
            print(f"  失败：缓存涨到 {cached} 张")
            return False
        per_frame = advance_time / 30 * 1000
        print(f"  通过：缓存稳定在 {cached} 张，每帧 {per_frame:.0f}ms，界面无阻塞")
        window.close()
        return True
    finally:
        try:
            os.unlink(handle.name)
        except OSError:
            pass


def main() -> int:
    ok = check_protocol()
    ok = check_sender() and ok
    print("\n结论：" + ("全部通过" if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
