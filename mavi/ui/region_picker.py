# -*- coding: utf-8 -*-
"""Full-screen drag-to-select region picker (used by 'select a region and explain it')."""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget


def pil_to_qimage(img: Any) -> QImage:
    rgb = img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    return QImage(data, rgb.width, rgb.height, 3 * rgb.width, QImage.Format.Format_RGB888).copy()


class RegionPicker(QWidget):
    def __init__(self, pil_image: Any) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self._img = pil_image
        self._pix = QPixmap.fromImage(pil_to_qimage(pil_image))
        self._a: Optional[QPoint] = None
        self._b: Optional[QPoint] = None
        self.result: Optional[tuple] = None
        self.done = False
        self.on_close = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        geo = QGuiApplication.primaryScreen().geometry()
        self.setGeometry(geo)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.drawPixmap(self.rect(), self._pix)
        p.fillRect(self.rect(), QColor(0, 0, 0, 120))
        if self._a and self._b:
            r = QRect(self._a, self._b).normalized()
            p.drawPixmap(r, self._pix, QRect(int(r.x() * self._pix.width() / self.width()), int(r.y() * self._pix.height() / self.height()),
                                             int(r.width() * self._pix.width() / self.width()), int(r.height() * self._pix.height() / self.height())))
            p.setPen(QPen(QColor(255, 180, 60), 2))
            p.drawRect(r)
        p.setPen(QColor(255, 220, 150))
        p.drawText(20, 30, "Drag to select the area - Esc to cancel")

    def mousePressEvent(self, e) -> None:
        self._a = self._b = e.position().toPoint()

    def mouseMoveEvent(self, e) -> None:
        self._b = e.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        self._b = e.position().toPoint()
        r = QRect(self._a, self._b).normalized()
        if r.width() > 8 and r.height() > 8:
            sx, sy = self._img.width / self.width(), self._img.height / self.height()
            self.result = (int(r.x() * sx), int(r.y() * sy), int((r.x() + r.width()) * sx), int((r.y() + r.height()) * sy))
        self.done = True
        self.close()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.done = True
            self.close()

    def closeEvent(self, e) -> None:
        if callable(self.on_close):
            cb, self.on_close = self.on_close, None
            cb()
        super().closeEvent(e)
