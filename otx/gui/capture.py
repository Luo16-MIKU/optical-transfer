"""屏幕区域抓取。

直接用 Qt 的 QScreen.grabWindow，坐标系与界面完全一致，
不需要在逻辑像素和物理像素之间换算——多显示器、不同缩放的机器上也不会错位。
只读取屏幕像素，不碰摄像头、不联网。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication, QImage

__all__ = ["Region", "ScreenGrabber", "virtual_bounds"]


@dataclass(frozen=True)
class Region:
    """屏幕矩形，单位与 Qt 界面一致（逻辑像素，全局坐标）。"""

    x: int
    y: int
    w: int
    h: int

    def to_qrect(self) -> QRect:
        return QRect(self.x, self.y, self.w, self.h)

    @classmethod
    def from_qrect(cls, rect: QRect) -> "Region":
        return cls(rect.x(), rect.y(), rect.width(), rect.height())

    @property
    def valid(self) -> bool:
        return self.w >= 16 and self.h >= 16

    def __str__(self) -> str:
        return f"({self.x}, {self.y})  {self.w}×{self.h}"


def virtual_bounds() -> QRect:
    """所有显示器拼起来的范围。"""
    rect = QRect()
    for screen in QGuiApplication.screens():
        rect = rect.united(screen.geometry())
    return rect


class ScreenGrabber:
    """把屏幕上的一块区域读成 BGR numpy 数组。"""

    def grab(self, region: Region) -> np.ndarray:
        target = region.to_qrect()
        screen = QGuiApplication.screenAt(target.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            raise RuntimeError("没有可用的显示器")

        geometry = screen.geometry()
        pixmap = screen.grabWindow(
            0,
            target.x() - geometry.x(),
            target.y() - geometry.y(),
            target.width(),
            target.height(),
        )
        if pixmap.isNull() or pixmap.width() == 0 or pixmap.height() == 0:
            raise RuntimeError("抓屏返回空画面，检查区域是否在屏幕范围内")

        image = pixmap.toImage()
        if image.format() != QImage.Format.Format_RGB888:
            image = image.convertToFormat(QImage.Format.Format_RGB888)

        width, height = image.width(), image.height()
        buffer = image.constBits().tobytes()
        stride = image.bytesPerLine()
        raw = np.frombuffer(buffer, dtype=np.uint8, count=stride * height).reshape(height, stride)
        rgb = raw[:, : width * 3].reshape(height, width, 3)
        return np.ascontiguousarray(rgb[:, :, ::-1])

    def close(self) -> None:  # 保留接口，Qt 抓屏无需释放资源
        return
