"""两个自绘控件：二维码展示区、捕获画面预览。"""

from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

try:  # 发送端用不到 NumPy，打包时能整个省掉
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

__all__ = ["pil_to_qimage", "numpy_to_qimage", "QrView", "RegionPreview"]


def pil_to_qimage(image) -> QImage:
    """PIL.Image -> QImage（拷贝一份，脱离 Python 缓冲区）。"""
    rgb = image.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimage = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
    return qimage.copy()


def numpy_to_qimage(frame: "np.ndarray") -> QImage:
    """BGR 的 numpy 数组 -> QImage。"""
    if np is None:
        raise RuntimeError("当前构建没有包含 NumPy，无法把抓屏数据转成图像")
    height, width = frame.shape[:2]
    rgb = np.ascontiguousarray(frame[:, :, ::-1])
    qimage = QImage(rgb.data, width, height, width * 3, QImage.Format.Format_RGB888)
    return qimage.copy()


class QrView(QWidget):
    """铺满可用空间的二维码画布。

    缩放用最近邻，保持模块边缘锐利——双线性插值产生的灰边会明显降低扫码成功率。
    """

    def __init__(self, placeholder: str = "输入内容后，点击「开始播放」", parent=None) -> None:
        super().__init__(parent)
        self._image: QImage | None = None
        self._placeholder = placeholder
        self.setMinimumSize(240, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_image(self, image: QImage | None) -> None:
        self._image = image
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#05070a"))

        if self._image is None:
            painter.setPen(QColor("#4c5666"))
            painter.setFont(QFont("Microsoft YaHei UI", 12))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder)
            return

        # 必须按画布本身的宽高比缩放：一屏多个码时画布是宽的，
        # 硬塞进正方形会被横向压扁，二维码就变形了。
        canvas = self._image
        # 全程用**物理像素**算位置：125% 缩放下居中偏移很容易落在半像素上，
        # 一旦不是整数就会被重采样，模块糊掉、成片识别失败。
        ratio = canvas.devicePixelRatio() or 1.0
        device_w = self.width() * ratio
        device_h = self.height() * ratio
        if canvas.width() <= device_w and canvas.height() <= device_h:
            width, height = canvas.width(), canvas.height()   # 放得下就 1:1，绝不缩放
        else:
            scale = min(device_w / canvas.width(), device_h / canvas.height())
            width = max(1, int(canvas.width() * scale))
            height = max(1, int(canvas.height() * scale))

        # 偏移取整到物理像素，再换算回逻辑坐标交给 QRectF
        left = int((device_w - width) / 2)
        top = int((device_h - height) / 2)
        target = QRectF(left / ratio, top / ratio, width / ratio, height / ratio)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawImage(target, canvas)


class RegionPreview(QWidget):
    """显示正在扫描的那块屏幕区域，边框颜色反映识别状态。"""

    IDLE = "#39424f"
    SCANNING = "#8a6a2f"
    HIT = "#2ea36b"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._image: QImage | None = None
        self._state = self.IDLE
        self._caption = ""
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_frame(self, frame: np.ndarray | None, caption: str = "") -> None:
        self._image = None if frame is None else numpy_to_qimage(frame)
        self._caption = caption
        self.update()

    def set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.update()

    def clear(self) -> None:
        self._image = None
        self._caption = ""
        self._state = self.IDLE
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#05070a"))

        if self._image is None:
            painter.setPen(QColor("#4c5666"))
            painter.setFont(QFont("Microsoft YaHei UI", 11))
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter,
                "尚未选择区域\n点击上方「框选二维码区域」，在屏幕上拖一个方框",
            )
            self._stroke(painter, QColor(self.IDLE))
            return

        area = self.rect().adjusted(1, 1, -1, -1)
        scaled = self._image.size().scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRect(
            area.center().x() - scaled.width() // 2,
            area.center().y() - scaled.height() // 2,
            scaled.width(),
            scaled.height(),
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(target, self._image)

        if self._caption:
            painter.setFont(QFont("Consolas", 9))
            metrics = painter.fontMetrics()
            width = metrics.horizontalAdvance(self._caption) + 16
            height = metrics.height() + 8
            box = QRect(target.left() + 6, target.top() + 6, width, height)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(10, 12, 16, 200))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor(190, 198, 210))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self._caption)

        self._stroke(painter, QColor(self._state))

    def _stroke(self, painter: QPainter, color: QColor) -> None:
        pen = QPen(color)
        pen.setWidth(2)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -2, -2), 6, 6)
