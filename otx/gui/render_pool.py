"""多进程渲染二维码。

zxing 的编码器在 C++ 里跑，但**不释放 GIL**——开线程实测只有 0.96x，
所以想并行只能开进程。一次编码约 7ms（v40），4 个进程能把一屏的
渲染从 450ms 压到 115ms 左右。

进程池可能在某些环境（打包、沙箱）里起不来，所有失败都退回单进程。
"""

from __future__ import annotations

import multiprocessing
import os

__all__ = ["RenderPool"]

# 一屏最多几十个码，给太长的超时没意义；真卡住就退回单进程
TIMEOUT = 5.0
MAX_WORKERS = 4


def _render(blob: bytes) -> tuple[bytes, int]:
    """子进程入口：把一个二维码渲染成灰度点阵。

    只 import encoder（zxing + PIL），不碰 Qt——子进程启动能快一半以上。
    必须是模块级函数才能 pickle。
    """
    from ..encoder import code_bitmap

    return code_bitmap(blob)


class RenderPool:
    """一组专门渲染二维码的进程；失败时 available 为 False。"""

    def __init__(self, workers: int | None = None) -> None:
        self.workers = workers or max(1, min(MAX_WORKERS, (os.cpu_count() or 2) - 1))
        self._pool = None
        self._broken = False

    @property
    def available(self) -> bool:
        return self.workers > 1 and not self._broken

    def _ensure(self):
        if self._pool is not None or self._broken or self.workers <= 1:
            return self._pool
        try:
            context = multiprocessing.get_context("spawn")
            self._pool = context.Pool(self.workers)
        except Exception:  # noqa: BLE001 - 起不来就单进程，别影响主流程
            self._broken = True
            self._pool = None
        return self._pool

    def render(self, blobs: list[bytes]) -> list[tuple[bytes, int]] | None:
        """并行渲染；返回 None 表示没戏，调用方走单进程。"""
        if not self.available or not blobs:
            return None
        pool = self._ensure()
        if pool is None:
            return None
        try:
            chunk = max(1, len(blobs) // (self.workers * 2))
            return pool.map_async(_render, blobs, chunksize=chunk).get(TIMEOUT)
        except Exception:  # noqa: BLE001 - 超时或子进程崩了
            self.close()
            self._broken = True
            return None

    def close(self) -> None:
        if self._pool is None:
            return
        try:
            self._pool.terminate()
            self._pool.join()
        except Exception:  # noqa: BLE001
            pass
        self._pool = None
