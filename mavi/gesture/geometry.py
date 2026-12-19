"""Robust two-hand pinch controller for the orb.

The pinch ratio is thumb-tip to index-tip distance divided by palm length.  A
small amount of landmark jitter is expected, so pinch detection is deliberately
forgiving and the controller keeps its calibration briefly through missed frames.
"""
from __future__ import annotations
from dataclasses import dataclass
import math, time
from typing import Any

MIN_RADIUS, MAX_RADIUS = 35.0, 150.0
PINCH_ENTER_RATIO = 0.58

@dataclass
class HandPose:
    label: str
    x: float
    y: float
    pinch_ratio: float
    score: float = 1.0
    pinching: bool = False

@dataclass
class ControlState:
    radius: float = 82.0
    mode: str = "idle"
    message: str = "Show both hands to the camera"
    left: str = "none"
    right: str = "none"


def _landmarks(raw: Any):
    if isinstance(raw, dict): return raw.get("landmarks", []), raw.get("label", "Right"), raw.get("score", 1.0)
    return getattr(raw, "landmarks", []), getattr(raw, "label", "Right"), getattr(raw, "score", 1.0)


def resolve_hands(raws: Any, frame_w: int, frame_h: int, input_was_mirrored: bool = False) -> dict[str, HandPose]:
    """Convert MediaPipe or test landmarks into two stable hand poses."""
    candidates: list[HandPose] = []
    for raw in raws or []:
        lm, label, score = _landmarks(raw)
        if lm is None or len(lm) < 21: continue
        def xy(i):
            p = lm[i]
            if isinstance(p, dict): return float(p.get("x", 0)), float(p.get("y", 0))
            return float(p.x), float(p.y)
        tx, ty = xy(4); ix, iy = xy(8)
        wx, wy = xy(0); mx, my = xy(9)
        palm = max(0.035, math.hypot(mx-wx, my-wy))
        ratio = math.hypot(tx-ix, ty-iy) / palm
        side = "Left" if str(label).lower().startswith("left") else "Right"
        candidates.append(HandPose(side, (tx+ix)/2, (ty+iy)/2, ratio, float(score), ratio < PINCH_ENTER_RATIO))
    if len(candidates) >= 2:
        # MediaPipe occasionally reports duplicate handedness labels.  In that
        # case use the mirrored preview's screen positions to keep both hands.
        if candidates[0].label == candidates[1].label:
            ordered = sorted(candidates[:2], key=lambda p: p.x)
            ordered[0].label, ordered[1].label = "Left", "Right"
            candidates = ordered
    result: dict[str, HandPose] = {}
    for pose in candidates:
        if pose.label not in result:
            result[pose.label] = pose
        if len(result) == 2: break
    return result


class CircleController:
    """Maps the distance between two pinching hands to orb size."""
    def __init__(self) -> None:
        self.radius = 82.0
        self._baseline: float | None = None
        self._base_radius = self.radius
        self._smooth = self.radius
        self._lost_since: float | None = None
        self._release_since: float | None = None

    def recalibrate(self) -> None:
        self._baseline = None
        self._lost_since = None
        self._release_since = None

    def update(self, hands: dict[str, HandPose], now: float | None = None) -> ControlState:
        now = time.perf_counter() if now is None else now
        left, right = hands.get("Left"), hands.get("Right")
        ls = "none" if left is None else ("pinching" if left.pinching else "open")
        rs = "none" if right is None else ("pinching" if right.pinching else "open")
        if left is None or right is None:
            if self._lost_since is None: self._lost_since = now
            if now - self._lost_since > 0.65:
                self._baseline = None
                self._release_since = None
            mode = "one_hand" if left or right else "lost"
            msg = "Show both hands" if not (left or right) else "Bring your other hand into view"
            return ControlState(self.radius, mode, msg, ls, rs)

        self._lost_since = None
        if left.pinching and right.pinching:
            self._release_since = None
            distance = math.hypot(left.x-right.x, left.y-right.y)
            if self._baseline is None or self._baseline < 0.04:
                self._baseline = max(0.04, distance)
                self._base_radius = self._smooth = self.radius     # a new pinch continues from the current size
                return ControlState(self.radius, "confirming", "Pinch both hands, then move them apart or together", ls, rs)
            ratio = distance / self._baseline
            target = max(MIN_RADIUS, min(MAX_RADIUS, self._base_radius * ratio))
            # Responsive but smooth enough to avoid visible orb jitter.
            self._smooth += (target-self._smooth) * 0.34
            self.radius = max(MIN_RADIUS, min(MAX_RADIUS, self._smooth))
            return ControlState(self.radius, "resizing", "Move hands apart to expand • together to shrink", ls, rs)

        # Do not discard calibration on one missed landmark frame.  This is the
        # common cause of a pinch gesture appearing to do nothing on webcams.
        if self._release_since is None: self._release_since = now
        if now - self._release_since > 0.55: self._baseline = None
        msg = "Pinch thumb + index on BOTH hands" if not (left.pinching or right.pinching) else "Pinch with your other hand too"
        return ControlState(self.radius, "ready", msg, ls, rs)
