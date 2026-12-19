# -*- coding: utf-8 -*-
"""The holographic energy circle: black background, a bright golden-orange ring with a glowing edge, concentric circles, radial energy
lines, particles, orbiting trails, a bright core, two control points on the left/right circumference and a minimal HUD.

Drawn with QPainter in the same gold palette as MAVI's globe (software-rendered: no shaders, light on integrated graphics), ~170 primitives
per frame at 30 fps, and the timer only runs while the widget is visible."""
from __future__ import annotations

import math
import random
from typing import Optional

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from ..ui.scene import PALETTE
from .geometry import ControlState, MAX_RADIUS

CORE, GOLD, ORANGE, BG = PALETTE["core"], PALETTE["gold"], PALETTE["orange"], QColor(*PALETTE["bg"])
MODE_COLOUR = {"resizing": (255, 214, 112), "confirming": (255, 172, 48), "ready": (200, 170, 120), "paused": (150, 190, 255),
               "lost": (255, 110, 90), "one_hand": (255, 172, 48), "idle": (140, 120, 90)}
N_PARTICLES, N_RAYS, N_COMETS = 80, 36, 4


def _c(rgb, a: float) -> QColor:
    return QColor(rgb[0], rgb[1], rgb[2], max(0, min(255, int(a * 255))))


class HologramWidget(QWidget):
    def __init__(self, parent: Optional[QWidget] = None, fps: int = 30) -> None:
        super().__init__(parent)
        self.setMinimumSize(360, 300)
        self.control = ControlState()
        self.display_radius = self.control.radius
        self.fps_text = ""
        self._t = 0.0
        self._last = 0.0
        rnd = random.Random(11)
        # particles: (radius fraction, angle, angular speed, size px, base alpha, twinkle speed, phase)
        self._parts = [(rnd.uniform(0.12, 1.18), rnd.uniform(0, math.tau), rnd.uniform(-0.6, 0.6) or 0.2, rnd.uniform(1.0, 2.6),
                        rnd.uniform(0.35, 1.0), rnd.uniform(1.0, 3.5), rnd.uniform(0, math.tau)) for _ in range(N_PARTICLES)]
        self._comets = [(0.80 + 0.16 * (i % 3), rnd.uniform(0, math.tau), (0.9 + 0.35 * i) * (1 if i % 2 == 0 else -1)) for i in range(N_COMETS)]
        self._timer = QTimer(self)
        self._timer.setInterval(int(1000 / fps))
        self._timer.timeout.connect(self._tick)

    # ---- updates from the worker (via the window)
    def set_control(self, state: ControlState) -> None:
        self.control = state

    def set_info(self, text: str) -> None:
        self.fps_text = text

    def showEvent(self, e) -> None:
        self._last = 0.0
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e) -> None:
        self._timer.stop()                         # hidden = no animation = no CPU
        super().hideEvent(e)

    def _tick(self) -> None:
        import time
        now = time.perf_counter()
        dt = 0.033 if not self._last else min(0.1, now - self._last)
        self._last = now
        self._t += dt
        self.display_radius += (self.control.radius - self.display_radius) * (1.0 - math.exp(-dt * 25.0))
        if abs(self.display_radius - self.control.radius) < 0.02:
            self.display_radius = self.control.radius
        self.update()

    # ---- geometry helpers (also used by the tests)
    def unit_scale(self) -> float:
        """Pixels per radius unit: the largest allowed circle fills 40% of the shorter side, leaving room for the particles and the glow."""
        return min(self.width(), self.height()) * 0.40 / MAX_RADIUS

    def radius_px(self) -> float:
        return self.display_radius * self.unit_scale()

    def centre(self) -> QPointF:
        return QPointF(self.width() / 2.0, self.height() / 2.0)

    def control_points(self) -> tuple[QPointF, QPointF]:
        """Left and right circumference points = where the two pinch hands 'hold' the circle."""
        c, r = self.centre(), self.radius_px()
        return QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y())

    def hud_lines(self) -> list[str]:
        s = self.control
        r = self.display_radius if abs(self.display_radius - s.radius) < 0.5 else s.radius
        return [f"RADIUS         {r:7.1f} u", f"DIAMETER       {2 * r:7.1f} u", f"CIRCUMFERENCE  {2 * math.pi * r:7.1f} u"]

    # ---- painting
    def paintEvent(self, _e) -> None:
        s = self.control
        w, h = self.width(), self.height()
        c = self.centre()
        R = max(4.0, self.radius_px())
        t = self._t
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), BG)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        energy = {"resizing": 1.0, "confirming": 0.75}.get(s.mode, 0.55)
        # interior glow
        glow_r = min(R * 1.4, min(w, h) / 2.0 - 1.0)           # fades to nothing before the widget edge (no visible box)
        g = QRadialGradient(c, glow_r)
        g.setColorAt(0.0, _c(GOLD, 0.45 * energy))
        g.setColorAt(0.55, _c(GOLD, 0.16 * energy))
        g.setColorAt(0.85, _c(ORANGE, 0.06 * energy))
        g.setColorAt(1.0, _c(ORANGE, 0.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(c, glow_r, glow_r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        # concentric circles (the outer one dashed and slowly turning)
        for i, f in enumerate((0.22, 0.44, 0.66, 0.86)):
            pen = QPen(_c(ORANGE if i % 2 else GOLD, 0.30 + 0.05 * i), 1.0)
            if i == 3:
                pen.setStyle(Qt.PenStyle.CustomDashLine)
                pen.setDashPattern([2.0, 5.0])
                pen.setDashOffset(-t * 8.0)
            p.setPen(pen)
            p.drawEllipse(c, R * f, R * f)
        # radial energy lines
        for k in range(N_RAYS):
            a = k * math.tau / N_RAYS + t * 0.12
            long_ray = k % 3 == 0
            r0, r1 = R * 0.16, R * (0.96 if long_ray else 0.62 + 0.12 * math.sin(t * 2.0 + k))
            alpha = (0.28 if long_ray else 0.14) * energy * (0.7 + 0.3 * math.sin(t * 2.4 + k * 0.9))
            p.setPen(QPen(_c(GOLD, alpha), 1.0))
            p.drawLine(QPointF(c.x() + r0 * math.cos(a), c.y() + r0 * math.sin(a)), QPointF(c.x() + r1 * math.cos(a), c.y() + r1 * math.sin(a)))
        # the main ring: soft outer glow, orange body, bright golden-white edge
        p.setPen(QPen(_c(ORANGE, 0.14 * energy), max(10.0, R * 0.09)))
        p.drawEllipse(c, R, R)
        p.setPen(QPen(_c(ORANGE, 0.45 * energy), max(4.0, R * 0.03)))
        p.drawEllipse(c, R, R)
        p.setPen(QPen(_c(CORE, 0.95), max(2.0, R * 0.012)))
        p.drawEllipse(c, R, R)
        # orbiting energy trails
        for rf, a0, spd in self._comets:
            for seg in range(12):
                a1 = a0 + spd * t - seg * 0.07 * (1 if spd > 0 else -1)
                a2 = a1 - 0.07 * (1 if spd > 0 else -1)
                fade = (1 - seg / 12.0)
                p.setPen(QPen(_c(CORE if seg < 2 else GOLD, 0.8 * fade * energy), 2.2 * fade + 0.6))
                p.drawLine(QPointF(c.x() + R * rf * math.cos(a1), c.y() + R * rf * math.sin(a1)),
                           QPointF(c.x() + R * rf * math.cos(a2), c.y() + R * rf * math.sin(a2)))
        # particles
        p.setPen(Qt.PenStyle.NoPen)
        for rf, a0, spd, size, al, tw, ph in self._parts:
            a = a0 + spd * t * 0.4
            alpha = al * (0.55 + 0.45 * math.sin(t * tw + ph)) * energy
            p.setBrush(_c(CORE if size > 2.2 else GOLD, alpha))
            p.drawEllipse(QPointF(c.x() + R * rf * math.cos(a), c.y() + R * rf * math.sin(a)), size, size)
        # bright central core
        cr = R * (0.16 + 0.015 * math.sin(t * 3.0))
        cg = QRadialGradient(c, cr * 3.2)
        cg.setColorAt(0.0, _c((255, 255, 246), 1.0))
        cg.setColorAt(0.18, _c(CORE, 0.85))
        cg.setColorAt(0.5, _c(GOLD, 0.25))
        cg.setColorAt(1.0, _c(ORANGE, 0.0))
        p.setBrush(QBrush(cg))
        p.drawEllipse(c, cr * 3.2, cr * 3.2)
        # the two pinch control points
        left, right = self.control_points()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_c(GOLD, 0.25), 1.0, Qt.PenStyle.DashLine))
        p.drawLine(left, right)
        k = max(0.55, min(1.0, R / 70.0))                       # markers shrink with a small circle instead of swallowing it
        for pt, st, lab in ((left, s.left, "L"), (right, s.right, "R")):
            self._control_point(p, pt, st, lab, t, k)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        self._hud(p, w, h)
        p.end()

    def _control_point(self, p: QPainter, pt: QPointF, state: str, label: str, t: float, k: float = 1.0) -> None:
        if state == "pinching":
            col, glow, dot = CORE, 0.55, 6.5
        elif state == "confirming":
            col, glow, dot = ORANGE, 0.35, 5.5
        elif state == "open":
            col, glow, dot = (150, 125, 85), 0.0, 4.0
        else:
            col, glow, dot = (90, 80, 65), 0.0, 3.0
        if glow:
            g = QRadialGradient(pt, 26.0 * k)
            g.setColorAt(0.0, _c(col, glow))
            g.setColorAt(1.0, _c(col, 0.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(pt, 26.0 * k, 26.0 * k)
        ring = (11.0 + (1.5 * math.sin(t * 6.0) if state == "confirming" else 0.0)) * k
        dot *= k
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_c(col, 0.9 if state in ("pinching", "confirming") else 0.5), 1.6))
        p.drawEllipse(pt, ring, ring)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(col, 1.0 if state in ("pinching", "confirming") else 0.55))
        p.drawEllipse(pt, dot, dot)

    def _hud(self, p: QPainter, w: int, h: int) -> None:
        s = self.control
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(10)
        p.setFont(mono)
        y = 22
        for line in self.hud_lines():
            p.setPen(_c(GOLD, 0.95))
            p.drawText(QPointF(14, y), line)
            y += 17
        mc = MODE_COLOUR.get(s.mode, (200, 200, 200))
        p.setPen(_c(mc, 1.0))
        fm = QFontMetrics(mono)
        p.drawText(QPointF(14, y + 6), fm.elidedText(s.message, Qt.TextElideMode.ElideRight, max(60, w - 28)))      # never cut off mid-word
        dot = {"pinching": "\u25CF pinching", "confirming": "\u25D0 hold...", "open": "\u25CB open", "none": "- not seen"}
        p.setPen(_c((170, 140, 95), 1.0))
        p.drawText(QPointF(14, h - 26), f"LEFT  {dot.get(s.left, s.left)}      RIGHT  {dot.get(s.right, s.right)}")
        if self.fps_text:
            p.setPen(_c((120, 100, 70), 1.0))
            p.drawText(QPointF(14, h - 9), self.fps_text)
