# -*- coding: utf-8 -*-
"""Animated desktop Dynamic Island for MAVI's global F8 push-to-talk.

The island sits just below the monitor's top-centre webcam.  It unfolds from a
small black capsule, shows MAVI's live orb and listening/thinking/speaking state,
then folds back into the bezel area without taking keyboard focus.
"""
from __future__ import annotations
import re
from typing import Callable

from PySide6.QtCore import QPropertyAnimation, QEasingCurve, Qt, QTimer, QRect, QPointF
from PySide6.QtGui import QFont, QGuiApplication, QPainter, QColor, QPen, QLinearGradient, QRadialGradient
from PySide6.QtWidgets import QLabel, QHBoxLayout, QVBoxLayout, QWidget, QGraphicsDropShadowEffect, QLayout
from ..common import IS_WINDOWS
from .globe_widget import GlobeWidget

LABELS = {"listening": "LISTENING", "thinking": "THINKING", "speaking": "MAVI IS SPEAKING", "idle": ""}
CAPTION_CHARS = 150


def caption_text(text: str) -> str:
    t = re.sub(r"```.*?```", " (code) ", text or "", flags=re.S)
    t = re.sub(r"[*_`#>]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > CAPTION_CHARS:
        t = t[:CAPTION_CHARS].rsplit(" ", 1)[0].rstrip(",;:. ") + "…"
    return t


class OrbitOverlay(QWidget):
    """No-focus floating island positioned below the monitor webcam."""
    COLLAPSED_W, COLLAPSED_H = 68, 14
    EXPANDED_W, EXPANDED_H = 448, 88

    def __init__(self, fps: int = 24, size: int = 132, quality: str = "auto") -> None:
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool |
                 Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint)
        super().__init__(None, flags)
        for attr in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                     Qt.WidgetAttribute.WA_TransparentForMouseEvents, Qt.WidgetAttribute.WA_NoSystemBackground):
            self.setAttribute(attr, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.SIZE = max(96, min(150, int(size)))
        self.globe = GlobeWidget(self, transparent=True, fps=fps, quality=quality)
        self.globe.setFixedSize(54, 54)
        self.label = QLabel("M A V I", self)
        self.label.setStyleSheet("color:#f6b95f; background:transparent; letter-spacing:3px; font-size:9px; font-weight:700;")
        self.state_label = QLabel("", self)
        self.state_label.setStyleSheet("color:#fff0d6; background:transparent; letter-spacing:2px; font-size:11px; font-weight:650;")
        self.caption = QLabel("", self); self.caption.setWordWrap(False)
        self.caption.setStyleSheet("color:rgba(255,235,205,220); background:transparent; font-size:10px;")
        self.caption.setMinimumWidth(0)
        self.captions = True
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(18, 12, 20, 12)
        self._layout.setSpacing(13)
        self._layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._layout.addWidget(self.globe, 0, Qt.AlignmentFlag.AlignVCenter)
        text_col = QVBoxLayout(); text_col.setContentsMargins(0, 0, 0, 0); text_col.setSpacing(5)
        text_col.addWidget(self.label); text_col.addWidget(self.state_label); text_col.addWidget(self.caption)
        self._layout.addLayout(text_col, 1)
        self.setStyleSheet("background:transparent;")
        shadow = QGraphicsDropShadowEffect(self); shadow.setBlurRadius(28); shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 190)); self.setGraphicsEffect(shadow)
        self.setWindowOpacity(0.0)
        self._geometry_anim = QPropertyAnimation(self, b"geometry", self)
        self._geometry_anim.setDuration(440); self._geometry_anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._opacity_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._opacity_anim.setDuration(300); self._opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hide_timer = QTimer(self); self._hide_timer.setSingleShot(True); self._hide_timer.timeout.connect(self.fade_out)
        self._fading_out = False
        self._state = "idle"
        self.setMinimumSize(0, 0)
        self.globe.hide(); self.label.hide(); self.state_label.hide(); self.caption.hide()
        self.resize(self.COLLAPSED_W, self.COLLAPSED_H)

    def paintEvent(self, event) -> None:
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect().adjusted(1, 1, -1, -1)
        if self.width() < 100:
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(5, 6, 9, 245))
            p.drawRoundedRect(r, 7, 7)
            p.end(); return
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0, QColor(29, 31, 37, 250)); grad.setColorAt(.45, QColor(8, 10, 14, 248)); grad.setColorAt(1, QColor(2, 3, 5, 252))
        p.setPen(QPen(QColor(255, 255, 255, 42), 1)); p.setBrush(grad)
        p.drawRoundedRect(r, 40, 40)
        p.setPen(QPen(QColor(255, 180, 83, 75), 1)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 39, 39)
        # Thin glass highlight along the top edge and a tiny sensor-like glint.
        p.setPen(QPen(QColor(255, 255, 255, 42), 1)); p.drawLine(42, 3, self.width()-42, 3)
        cx = self.width() * .5
        p.setPen(QPen(QColor(100, 105, 118, 150), 1)); p.setBrush(QColor(2, 3, 6, 255))
        p.drawEllipse(QPointF(cx, 10), 4.2, 4.2)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QRadialGradient(QPointF(cx-1, 9), 3, QPointF(cx-1, 9)))
        p.drawEllipse(QPointF(cx, 10), 1.5, 1.5)
        p.end()

    def set_level_source(self, fn: Callable[[], float]) -> None: self.globe.level_source = fn
    def set_captions_enabled(self, on: bool) -> None:
        self.captions = bool(on)
        if not on: self.set_caption("")
    def set_caption(self, text: str, error: bool = False) -> None:
        t = caption_text(text) if (self.captions and text) else ""
        self.caption.setStyleSheet(f"color:{'#ffaaa0' if error else 'rgba(255,235,205,220)'}; background:transparent; font-size:10px;")
        self.caption.setText(t); self.caption.setVisible(bool(t))
    def _rect(self, width: int, height: int) -> QRect:
        screen = QGuiApplication.primaryScreen(); geo = screen.availableGeometry() if screen else QRect(0, 0, 1280, 800)
        # Desktop webcam is normally on the top bezel; leave a clear gap below it.
        return QRect(geo.x() + (geo.width()-width)//2, geo.y()+38, width, height)
    def _no_activate(self) -> None:
        if not IS_WINDOWS: return
        try:
            import ctypes
            hwnd = int(self.winId()); GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT, WS_EX_LAYERED = -20, 0x08000000, 0x80, 0x20, 0x80000
            u = ctypes.windll.user32; u.GetWindowLongW.restype = ctypes.c_long
            ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            u.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_LAYERED)
        except Exception: pass
    def show_state(self, state: str) -> None:
        self._hide_timer.stop(); self._state = state
        self.globe.set_state(state); self.state_label.setText(LABELS.get(state, state.upper()))
        self.globe.show(); self.label.show(); self.state_label.show()
        if not self.isVisible():
            self.setGeometry(self._rect(self.COLLAPSED_W, self.COLLAPSED_H)); self.setWindowOpacity(0.0); self.show(); self._no_activate()
        self._fading_out = False; self._geometry_anim.stop(); self._opacity_anim.stop()
        self._geometry_anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._geometry_anim.setStartValue(self.geometry()); self._geometry_anim.setEndValue(self._rect(self.EXPANDED_W, self.EXPANDED_H)); self._geometry_anim.start()
        self._opacity_anim.setStartValue(self.windowOpacity()); self._opacity_anim.setEndValue(1.0); self._opacity_anim.start()
        self.update()
    def schedule_hide(self, ms: int = 900) -> None: self._hide_timer.start(ms)
    def fade_out(self) -> None:
        if not self.isVisible(): return
        self._fading_out = True; self._geometry_anim.stop(); self._opacity_anim.stop()
        self._geometry_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._geometry_anim.setStartValue(self.geometry()); self._geometry_anim.setEndValue(self._rect(self.COLLAPSED_W, self.COLLAPSED_H)); self._geometry_anim.start()
        self._opacity_anim.setStartValue(self.windowOpacity()); self._opacity_anim.setEndValue(0.0); self._opacity_anim.start()
        try: self._opacity_anim.finished.disconnect(self._finish_fade)
        except (TypeError, RuntimeError): pass
        self._opacity_anim.finished.connect(self._finish_fade)
    def _finish_fade(self) -> None:
        try: self._opacity_anim.finished.disconnect(self._finish_fade)
        except (TypeError, RuntimeError): pass
        if self._fading_out:
            self.hide(); self._fading_out = False; self.caption.clear()
            self.globe.hide(); self.label.hide(); self.state_label.hide(); self.caption.hide()
