"""把二维码位图拼成一张画布。

刻意只用 Qt，不依赖 NumPy——发送端打包时把 NumPy 整个剔掉了（省 8.7MB）。
"""

from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter

from ..encoder import code_bitmap

__all__ = ["code_image", "compose", "GAP"]

GAP = 12
BACKGROUND = 255


def code_image(text: str, ec: str = "L") -> QImage:
    """一个二维码，1 像素/模块。"""
    data, side = code_bitmap(text, ec=ec)
    return QImage(data, side, side, side, QImage.Format.Format_Grayscale8).copy()


def compose(
    images,
    cols: int,
    rows: int,
    cell: int,
    gap: int = GAP,
    dpr: float = 1.0,
    gap_y: int | None = None,
) -> QImage:
    """把若干二维码按 cols×rows 排到一张画布上，每个占 cell×cell 像素。

    cell、gap 都是**物理像素**；dpr 只影响 Qt 绘制时的逻辑尺寸，
    这样每个模块正好落在整数个物理像素上，缩放屏也不会被插值糊掉。
    gap_y 单独给纵向间距，用来把余量摊开、让画布正好铺满可用区域。
    """
    if not images:
        raise ValueError("没有可排版的二维码")

    spacing_y = gap if gap_y is None else gap_y
    width = cols * cell + (cols + 1) * gap
    height = rows * cell + (rows + 1) * spacing_y
    canvas = QImage(width, height, QImage.Format.Format_Grayscale8)
    canvas.fill(BACKGROUND)

    painter = QPainter(canvas)
    # 关掉平滑，整数倍放大才不会把模块边缘糊掉
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    for index, image in enumerate(images[: cols * rows]):
        row, col = divmod(index, cols)
        x = gap + col * (cell + gap)
        y = spacing_y + row * (cell + spacing_y)
        painter.drawImage(QRect(x, y, cell, cell), image)
    painter.end()
    if dpr and abs(dpr - 1.0) > 0.01:
        canvas.setDevicePixelRatio(dpr)
    return canvas
