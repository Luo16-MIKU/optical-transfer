"""OTX —— 用二维码把文本从一块屏幕传到另一台设备。

最小用法：

    from otx import split_payload, Receiver, render_pil
"""

from .encoder import export_gif, export_pngs, render_pil, render_terminal
from .protocol import Frame, FrameError, Receiver, Transfer, split_payload

__version__ = "1.1.0"

__all__ = [
    "__version__",
    "Frame",
    "FrameError",
    "Receiver",
    "Transfer",
    "split_payload",
    "render_pil",
    "render_terminal",
    "export_pngs",
    "export_gif",
]
