# -*- coding: utf-8 -*-
"""Qt painter for the energy globe. Geometry comes from mavi.ui.scene.GlobeScene (shared with the tests)."""
from __future__ import annotations

import math
import time
from typing import Callable, Optional

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from ..voice.tts import LevelSmoother
from .scene import PALETTE, STRANDS, GlobeScene

BG = QColor(3, 2, 1)
CORE, GOLD, ORANGE = PALETTE["core"], PALETTE["gold"], PALETTE["orange"]


def _c(rgb: tuple, a: float) -> QColor:
    return QColor(rgb[0], rgb[1], rgb[2], int(max(0.0, min(1.0, a)) * 255))


class GlobeWidget(QWidget):
    """Draws the globe. ``level_source`` returns the REAL audio level (0..1) of whatever is currently producing
    sound: the TTS meter while speaking, the microphone meter while listening."""

    # Sharpness. The globe is drawn at the screen's NATIVE device resolution (so it is crisp on 4K / scaled displays).
    #   "auto"        full resolution; only if painting cannot keep up with the frame rate is the resolution lowered step by
    #                 step (never below RES_FLOOR) and raised again when there is headroom - dynamic resolution scaling.
    #   "ultra"       always full resolution, whatever the cost.
    #   "performance" a fixed, much smaller render (PERF_SIDE device px) scaled up - for weak PCs.
    QUALITIES = ("auto", "ultra", "performance")
    RES_FLOOR = 0.8          # never blurrier than this: big orbs stay sharp
    PERF_SIDE = 360
    ADAPT_EVERY = 24          # paints between resolution decisions

    def __init__(self, parent: Optional[QWidget] = None, transparent: bool = False, fps: int = 30, quality: str = "auto") -> None:
        super().__init__(parent)
        self._buf: Optional[QImage] = None
        self.quality = quality if quality in self.QUALITIES else "auto"
        self._res = 1.0                                       # fraction of native device resolution currently painted
        self._cost_ms, self._cost_n = 0.0, 0
        self.scene = GlobeScene()
        self.smoother = LevelSmoother()
        self.transparent = transparent
        self.fps = max(10, min(60, fps))
        self.level_source: Callable[[], float] = lambda: 0.0
        self._frame = self.scene.frame()
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self.setMinimumSize(120, 120)
        if transparent:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

    # ---- control
    def set_state(self, state: str) -> None:
        self.scene.set_state(state)

    def start(self) -> None:
        if not self._timer.isActive():
            self._clock.start()
            self._timer.start(int(1000 / self.fps))

    def stop(self) -> None:                       # nothing is drawn or computed while hidden
        self._timer.stop()

    def showEvent(self, e) -> None:
        self.start()
        super().showEvent(e)

    def hideEvent(self, e) -> None:
        self.stop()
        super().hideEvent(e)

    def _tick(self) -> None:
        dt = self._clock.restart() / 1000.0
        state = self.scene.state
        target = self.level_source() if state in ("speaking", "listening") else 0.0
        level = self.smoother.update(target, dt)
        self.scene.step(dt, level)
        self._frame = self.scene.frame()
        self.update()

    # ---- painting
    def set_quality(self, quality: str) -> None:
        self.quality = quality if quality in self.QUALITIES else "auto"
        self._res, self._cost_ms, self._cost_n = 1.0, 0.0, 0

    def effective_resolution(self) -> float:
        """Fraction of native device resolution the globe is painted at right now (1.0 = full)."""
        if self.quality == "ultra":
            return 1.0
        if self.quality == "performance":
            native = max(1.0, min(self.width(), self.height()) * self.devicePixelRatioF())
            return max(0.2, min(1.0, self.PERF_SIDE / native))
        return self._res

    def _adapt(self, cost_ms: float) -> None:
        """Dynamic resolution: called with every paint's cost. Lowers the resolution when painting eats most of the frame
        budget, raises it again when there is plenty of headroom (cost scales roughly with resolution)."""
        if self.quality != "auto":
            return
        self._cost_ms = cost_ms if self._cost_n == 0 else 0.8 * self._cost_ms + 0.2 * cost_ms
        self._cost_n += 1
        if self._cost_n < self.ADAPT_EVERY:
            return
        self._cost_n = 0
        budget = 1000.0 / min(self.fps, 30)                 # judge cost against 30 fps: the eye prefers sharp over a few extra frames
        if self._cost_ms > 0.70 * budget and self._res > self.RES_FLOOR:
            self._res = max(self.RES_FLOOR, self._res * 0.85)
        elif self._res < 1.0 and self._cost_ms / 0.9 < 0.55 * budget:     # would still be comfortable one step up
            self._res = min(1.0, self._res / 0.9)

    def paintEvent(self, _e) -> None:
        t0 = time.perf_counter()
        w, h = self.width(), self.height()
        if (w, h) != getattr(self, "_seen", None):          # while the size is changing, costs say nothing about the steady state
            self._seen, self._cost_n = (w, h), 0
        res = self.effective_resolution()
        if res >= 0.98:
            p = QPainter(self)
            if not self.transparent:
                p.fillRect(self.rect(), BG)
            self._paint_globe(p, w, h)
        else:
            dpr = self.devicePixelRatioF()
            size = QSize(max(1, int(w * dpr * res)), max(1, int(h * dpr * res)))
            if self._buf is None or self._buf.size() != size:
                self._buf = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
            self._buf.setDevicePixelRatio(dpr * res)            # the painting code keeps working in logical units
            self._buf.fill(QColor(0, 0, 0, 0) if self.transparent else BG)
            bp = QPainter(self._buf)
            self._paint_globe(bp, w, h)
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawImage(self.rect(), self._buf)
            p.end()
        self._adapt((time.perf_counter() - t0) * 1000.0)

    def _paint_globe(self, p: QPainter, w: int, h: int) -> None:
        """Paints the globe into ``p`` (the widget itself, or the reduced-size buffer of a big globe) and ends it."""
        f = self._frame
        cx, cy = w / 2.0, h / 2.0
        R = min(w, h) / 2.0 * 0.86 * f.scale
        R = min(R, min(w, h) / 2.0 - 4.0)                   # at loud peaks the outer ring must not be cut off by the widget edge
        k = max(0.8, min(60.0, (R / 110.0) ** 0.72))        # strokes grow slower than the orb: a big orb gets finer, not blobbier
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)       # additive: overlapping light adds up
        c0 = QPointF(cx, cy)
        # yellow glow filling the whole sphere
        Rg = min(R * 1.22, min(w, h) / 2.0 - 1.0)            # the glow must fade to nothing before the widget edge (no visible box)
        g = QRadialGradient(c0, Rg)
        g.setColorAt(0.0, _c(CORE, 0.80 * f.glow))
        g.setColorAt(0.30, _c(GOLD, 0.62 * f.glow))
        g.setColorAt(0.70, _c(GOLD, 0.34 * f.glow))
        g.setColorAt(0.90, _c(ORANGE, 0.08 * f.glow))
        g.setColorAt(1.0, _c(ORANGE, 0.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(c0, Rg, Rg)
        p.setBrush(Qt.BrushStyle.NoBrush)
        # long soft beams radiating from the flare
        for i, (x1, y1, x2, y2, a, wd) in enumerate(f.spokes):
            if i % 4 == 0:                                   # a few wide, very soft rays: the light burst of the flare
                for wmul, am in ((7.0, 0.09), (4.4, 0.10), (2.2, 0.12)):       # nested, round-capped: a gradual fall-off, no hard edge
                    pen = QPen(_c(GOLD, a * am), wd * wmul * k)
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    p.setPen(pen)
                    p.drawLine(QPointF(cx + x1 * R, cy + y1 * R), QPointF(cx + x2 * R, cy + y2 * R))
            p.setPen(QPen(_c(GOLD, a), wd * 0.8 * k))
            p.drawLine(QPointF(cx + x1 * R, cy + y1 * R), QPointF(cx + x2 * R, cy + y2 * R))
        for rr, ra in f.ripples:                             # voice ripples: a soft band with a bright edge, expanding with her voice
            p.setPen(QPen(_c(GOLD, ra * 0.35), max(4.0, 5.0 * k)))
            p.drawEllipse(c0, rr * R, rr * R)
            p.setPen(QPen(_c(CORE, min(1.0, ra * 1.4)), max(1.4, 1.8 * k)))
            p.drawEllipse(c0, rr * R, rr * R)
        # orbital rings: tilted ellipses, each a bundle of thin streaks with a soft glow underneath
        small = R < 80                                       # the 132 px orbit: sub-pixel detail would only cost CPU
        n_str = len(STRANDS)
        for idx, (rx, ry, tilt, a, wd, glow, _head) in enumerate(f.rings):
            if small and idx % n_str == n_str - 1:           # skip the faintest strand of each bundle
                continue
            p.save()
            p.translate(cx, cy)
            p.rotate(math.degrees(tilt))
            if glow:                                         # soft underlay: only the main streak of each bundle
                p.setPen(QPen(_c(GOLD, a * 0.16), wd * k * 2.4))
                p.drawEllipse(QPointF(0, 0), rx * R, ry * R)
            p.setPen(QPen(_c(GOLD, a), wd * k * 0.62))
            p.drawEllipse(QPointF(0, 0), rx * R, ry * R)
            p.restore()
        # white-gold travelling highlights (three nested arcs fade the head out)
        for rx, ry, tilt, st, span, a, wd in f.arcs:
            pen = QPen(_c(CORE, a), wd * k * 0.7)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.save()
            p.translate(cx, cy)
            p.rotate(math.degrees(tilt))
            p.drawArc(QRectF(-rx * R, -ry * R, 2 * rx * R, 2 * ry * R), int(-math.degrees(st) * 16), int(-math.degrees(span) * 16))
            p.restore()
        # comet trails and sparks
        for x1, y1, x2, y2, a, wd in f.trails:
            p.setPen(QPen(_c(GOLD, a), wd * k))
            p.drawLine(QPointF(cx + x1 * R, cy + y1 * R), QPointF(cx + x2 * R, cy + y2 * R))
        for x1, y1, x2, y2, a in f.sparks:
            p.setPen(QPen(_c(CORE, a), max(1.0, k / 1.9)))          # (proportional on very large renders)
            p.drawLine(QPointF(cx + x1 * R, cy + y1 * R), QPointF(cx + x2 * R, cy + y2 * R))
        # gold dust and particles (large ones get a soft halo, like the bokeh dots in the picture)
        p.setPen(Qt.PenStyle.NoPen)
        for i, (x, y, sz, a, hot) in enumerate(f.particles[::2] if small else f.particles):
            r = max(0.8, sz * R * (0.9 + 0.3 * min(k, 2.0)))
            pt = QPointF(cx + x * R, cy + y * R)
            if sz > 0.0085:                                 # bokeh: soft translucent discs, no hard centre (size-relative)
                p.setBrush(_c(GOLD, a * 0.12))
                p.drawEllipse(pt, r * 1.9, r * 1.9)
                p.setBrush(_c(GOLD, a * 0.28))
                p.drawEllipse(pt, r, r)
                continue
            p.setBrush(_c(CORE if hot else (ORANGE if i % 3 == 0 else GOLD), a))     # a mix of white, gold and amber sparks
            p.drawEllipse(pt, r, r)
        # flare core: a small white-gold point inside a large soft bloom
        cr = f.core * R
        cg = QRadialGradient(c0, cr * 11.0)
        cg.setColorAt(0.0, _c((255, 255, 245), f.core_light))
        cg.setColorAt(0.06, _c(CORE, 0.90 * f.core_light))
        cg.setColorAt(0.16, _c(CORE, 0.34 * f.core_light))
        cg.setColorAt(0.38, _c(GOLD, 0.16 * f.core_light))
        cg.setColorAt(0.70, _c(ORANGE, 0.05 * f.core_light))
        cg.setColorAt(1.0, _c(ORANGE, 0.0))
        p.setBrush(QBrush(cg))
        p.drawEllipse(c0, cr * 11.0, cr * 11.0)
        p.setBrush(_c((255, 255, 250), min(1.0, f.core_light + 0.1)))
        p.drawEllipse(c0, cr * 0.5, cr * 0.5)
        p.end()
