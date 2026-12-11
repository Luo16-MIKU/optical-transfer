"""图形界面：发送端与接收端两个独立窗口。

只依赖 Qt，全部在本机跑，不联网、不调用摄像头。
"""

from __future__ import annotations

__all__ = ["run_sender", "run_receiver"]


def run_sender() -> int:
    from .sender import run

    return run()


def run_receiver() -> int:
    from .receiver import run

    return run()
