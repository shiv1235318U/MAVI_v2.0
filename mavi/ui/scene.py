# -*- coding: utf-8 -*-
"""The energy globe as plain geometry (no Qt): the same ``Frame`` is painted by Qt in the app and by Pillow in
the tests/preview, so the animation logic and its audio response can be checked without a GUI.

All coordinates are in "globe units": the outermost ring has radius 1.0 and the centre is (0, 0).
Audio comes in as ``level`` (0..1, already normalised and smoothed from REAL RMS) - random numbers are used only for
the fixed positions of decorative particles and never for the size or brightness changes that follow the voice."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

TAU = math.tau

# warm yellow-gold like the reference picture (white-gold core, gold streaks, amber only at the fringes)
PALETTE = {"bg": (3, 2, 1), "core": (255, 250, 228), "gold": (255, 214, 112), "orange": (255, 172, 48), "deep": (255, 120, 16)}

STATES = {
    #            rotation  glow  rings  particle-speed  sparks/s
    "idle":      dict(rot=0.16, glow=0.34, act=0.25, pspeed=0.45, sparks=3.0, core=0.85),
    "listening": dict(rot=0.55, glow=0.70, act=0.80, pspeed=1.30, sparks=14.0, core=1.10),
    "thinking":  dict(rot=1.70, glow=0.88, act=1.00, pspeed=3.20, sparks=30.0, core=1.20),
    "speaking":  dict(rot=0.60, glow=0.55, act=0.65, pspeed=1.00, sparks=8.0, core=1.05),
}

# (radius, y/x ratio, tilt, direction, dashed, alpha, width) - nine large tilted ellipses, like the reference picture.
# The y/x ratio is the ring's *resting* shape; the scene slowly flips each ring about its long axis (see GlobeScene.frame).
RINGS = [
    (1.00, 0.90, 0.35, +1, False, 0.95, 1.5), (0.96, 0.72, 1.05, -1, False, 0.85, 1.4), (0.92, 0.84, 2.05, +1, False, 0.90, 1.5),
    (0.88, 0.62, 2.75, -1, False, 0.75, 1.2), (0.80, 0.95, 0.00, +1, False, 0.70, 1.2), (0.98, 0.56, 0.65, +1, False, 0.60, 1.0),
    (0.92, 0.78, 1.55, -1, False, 0.80, 1.3), (0.74, 0.66, 2.35, +1, False, 0.55, 1.0), (1.00, 0.80, 1.30, -1, False, 0.45, 0.9),
]
# each ring is a bundle of three thin neighbouring streaks: (radius offset, tilt offset, alpha factor, width factor)
STRANDS = ((-0.016, -0.010, 0.42, 0.70), (0.0, 0.0, 1.00, 1.00), (0.014, 0.012, 0.50, 0.75))


@dataclass
class Frame:
    scale: float = 1.0
    glow: float = 0.3                 # 0..1 strength of the soft halo
    core: float = 0.1                 # core radius (globe units)
    core_light: float = 0.8
    rings: list = field(default_factory=list)       # (rx, ry, tilt, alpha, width, glow, highlight_angle)
    arcs: list = field(default_factory=list)        # (rx, ry, tilt, start_rad, span_rad, alpha, width)
    spokes: list = field(default_factory=list)      # (x1, y1, x2, y2, alpha, width)
    trails: list = field(default_factory=list)      # (x1, y1, x2, y2, alpha, width)
    particles: list = field(default_factory=list)   # (x, y, size, alpha, hot)
    sparks: list = field(default_factory=list)      # (x1, y1, x2, y2, alpha)
    ripples: list = field(default_factory=list)     # (radius, alpha): rings that pulse outward with MAVI's voice


class _Spark:
    __slots__ = ("a", "r", "v", "life", "age", "ln")

    def __init__(self, a, r, v, life, ln):
        self.a, self.r, self.v, self.life, self.age, self.ln = a, r, v, life, 0.0, ln


class GlobeScene:
    N_SPOKES, N_PARTICLES, N_COMETS, N_DUST = 40, 110, 12, 280
    MAX_SPARKS = 90

    def __init__(self, seed: int = 11) -> None:
        rnd = random.Random(seed)
        self.rnd = random.Random(seed + 1)                                   # decorative sparks only
        self.state = "idle"
        self.p = dict(STATES["idle"])                                         # eased parameters
        self.t = 0.0
        self.level = 0.0
        self.rot = 0.0
        self.spokes = [(k * TAU / self.N_SPOKES + rnd.uniform(-0.04, 0.04), rnd.uniform(0.03, 0.10), rnd.uniform(0.40, 1.0),
                        rnd.uniform(0.10, 0.36), rnd.choice((0.8, 1.2, 1.6)), rnd.uniform(0, TAU)) for k in range(self.N_SPOKES)]
        self.parts = []
        for _ in range(self.N_PARTICLES):
            ring = rnd.randrange(len(RINGS))
            self.parts.append([ring, rnd.uniform(0, TAU), rnd.uniform(0.25, 1.1) * rnd.choice((-1, 1)), rnd.uniform(0.003, 0.009),
                               rnd.uniform(0.35, 1.0), rnd.random() < 0.18])
        self.comets = [(rnd.randrange(len(RINGS)), rnd.uniform(0, TAU), rnd.uniform(0.5, 1.3)) for _ in range(self.N_COMETS)]
        # free dust: dense around the rings, scattered well outside them (a few large soft "bokeh" dots)
        self.dust = []
        for _ in range(self.N_DUST):
            bokeh = rnd.random() < 0.035
            self.dust.append((min(1.18, abs(rnd.gauss(0.82, 0.32))), rnd.uniform(0, TAU), rnd.uniform(-1.0, 1.0),
                              rnd.uniform(0.012, 0.022) if bokeh else rnd.uniform(0.004, 0.010), rnd.uniform(0.45, 1.0),
                              rnd.uniform(0.8, 3.0), rnd.uniform(0, TAU), rnd.random() < 0.3))
        self.ripples: list[list[float]] = []                     # [radius, alpha], only while speaking
        self._ripple_gap = 0.0
        self.sparks: list[_Spark] = []
        self._spark_acc = 0.0

    def set_state(self, state: str) -> None:
        self.state = state if state in STATES else "idle"

    # ---- animation ------------------------------------------------------------------------------
    def step(self, dt: float, level: float) -> None:
        dt = min(max(dt, 0.0), 0.1)
        self.t += dt
        self.level = max(0.0, min(1.0, level))
        tgt = STATES[self.state]
        k = 1.0 - math.exp(-dt / 0.35)                                      # smooth state transitions
        for key, val in tgt.items():
            self.p[key] += (val - self.p[key]) * k
        self.rot += self.p["rot"] * dt
        spark_rate = self.p["sparks"] + (70.0 * self.level if self.state == "speaking" else 0.0)
        self._spark_acc += spark_rate * dt
        while self._spark_acc >= 1.0 and len(self.sparks) < self.MAX_SPARKS:
            self._spark_acc -= 1.0
            r = self.rnd
            self.sparks.append(_Spark(r.uniform(0, TAU), r.uniform(0.12, 0.5), r.uniform(0.25, 0.8) * (1 + self.level), r.uniform(0.5, 1.2), r.uniform(0.03, 0.09)))
        self._spark_acc = min(self._spark_acc, 2.0)
        for s in self.sparks:
            s.age += dt
            s.r += s.v * dt
        self.sparks = [s for s in self.sparks if s.age < s.life and s.r < 1.15]
        # ripples: each loud syllable sends a ring outward (REAL output level; never when she is silent)
        self._ripple_gap -= dt
        if self.state == "speaking" and self.level > 0.30 and self._ripple_gap <= 0 and len(self.ripples) < 4:
            self.ripples.append([0.55, min(0.6, 0.25 + 0.45 * self.level)])
            self._ripple_gap = 0.34
        for rp in self.ripples:
            rp[0] += 0.70 * dt
            rp[1] -= 0.95 * dt
        self.ripples = [rp for rp in self.ripples if rp[1] > 0.0 and rp[0] < 0.96]

    # ---- geometry -------------------------------------------------------------------------------
    @staticmethod
    def _pt(ring, ang, rot):
        rx, ratio, tilt = ring[0], ring[1], ring[2]
        x, y = rx * math.cos(ang), rx * ratio * math.sin(ang)
        c, s = math.cos(tilt + rot * 0.15 * ring[3]), math.sin(tilt + rot * 0.15 * ring[3])
        return x * c - y * s, x * s + y * c

    def frame(self) -> Frame:
        p, lv, t = self.p, self.level, self.t
        speaking = self.state == "speaking"
        # the voice makes the whole globe expand/contract and brighten (REAL audio level)
        expand = 0.20 * lv if speaking else (0.05 * lv if self.state == "listening" else 0.0)
        pulse = 0.018 * math.sin(t * 6.0) if self.state == "thinking" else 0.008 * math.sin(t * 1.2)
        f = Frame(scale=1.0 + expand + pulse)
        f.ripples = [(rp[0], rp[1]) for rp in self.ripples]
        act = p["act"] + (0.35 * lv if self.state in ("speaking", "listening") else 0.0)
        f.glow = min(1.0, p["glow"] + (0.45 * lv if speaking else 0.3 * lv))
        f.core = 0.044 + 0.020 * p["core"] + (0.040 * lv if speaking else 0.014 * lv)
        f.core_light = min(1.0, 0.6 + 0.25 * p["core"] + 0.4 * lv)
        cur = []                                                    # the rings' current shape (also used by particles/comets)
        for i, (r, ratio, tilt, d, dashed, alpha, width) in enumerate(RINGS):
            ratio_now = ratio * (0.86 + 0.14 * math.cos(self.rot * 0.8 * d + i * 1.1))   # slow flip about the long axis = 3-D feel
            cur.append((r, ratio_now, tilt, d))
            tilt_now = tilt + self.rot * 0.15 * d
            head = (t * (0.4 + act) * d + i * 1.7) % TAU             # where this ring's highlight is
            for dr, dt, af, wf in STRANDS:
                f.rings.append((r + dr, (r + dr) * ratio_now, tilt_now + dt, min(1.0, alpha * (0.50 + 0.55 * act) * af),
                                width * wf * (1 + 0.5 * lv), dr == 0.0, head))     # 6th item: carries the glow underlay
            if act > 0.15:                                           # travelling highlight: three nested arcs taper it off
                span = 0.9 + 1.5 * act
                for frac, af in ((1.0, 0.28), (0.62, 0.55), (0.30, 0.95)):
                    f.arcs.append((r, r * ratio_now, tilt_now, head + span * (1.0 - frac), span * frac,
                                   min(1.0, af * (0.25 + 0.75 * min(1.0, act + 0.2)) * (0.6 + 0.4 * alpha)), width * 1.5))
        for a, r0, r1, al, w, ph in self.spokes:
            ang = a + self.rot * 0.35
            length = r0 + (r1 - r0) * (0.55 + 0.45 * math.sin(t * 0.8 + ph)) * (1 + 0.35 * lv)
            length = min(length, 1.0)
            alpha = al * (0.5 + 0.5 * p["glow"]) * (0.75 + 0.25 * math.sin(t * 2.0 + ph))
            c, s = math.cos(ang), math.sin(ang)
            f.spokes.append((r0 * c, r0 * s, length * c, length * s, min(1.0, alpha + 0.3 * lv), w))
        speed = p["pspeed"]
        for part in self.parts:
            ring_i, ang, w, size, al, hot = part
            a = ang + w * speed * t * 0.35
            x, y = self._pt(cur[ring_i], a, self.rot)
            f.particles.append((x, y, size * (1 + 0.8 * lv), min(1.0, al * (0.6 + 0.5 * act)), hot))
        for rad, ang, w, size, al, tw, ph, hot in self.dust:
            a = ang + w * (0.3 + 0.2 * speed) * t * 0.1
            tw_a = 0.55 + 0.45 * math.sin(t * tw + ph)                # gentle twinkle
            f.particles.append((rad * math.cos(a), rad * math.sin(a), size * (1 + 0.5 * lv),
                                min(1.0, al * tw_a * (0.80 + 0.5 * act)), hot))
        for ring_i, ang, w in self.comets:
            ring = cur[ring_i]
            head = ang + w * speed * t * 0.55 * (1 if ring[3] > 0 else -1)
            prev = self._pt(ring, head, self.rot)
            for k in range(1, 8):
                nxt = self._pt(ring, head - k * 0.09 * (1 if ring[3] > 0 else -1) * (0.6 + act), self.rot)
                f.trails.append((prev[0], prev[1], nxt[0], nxt[1], (1 - k / 8.0) * (0.5 + 0.4 * act), 1.8 * (1 - k / 10.0)))
                prev = nxt
        for s in self.sparks:
            fade = 1.0 - s.age / s.life
            c, sn = math.cos(s.a + self.rot * 0.2), math.sin(s.a + self.rot * 0.2)
            f.sparks.append((s.r * c, s.r * sn, (s.r + s.ln) * c, (s.r + s.ln) * sn, fade))
        return f
