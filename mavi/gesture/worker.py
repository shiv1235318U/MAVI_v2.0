# -*- coding: utf-8 -*-
"""The gesture worker: ONE background thread does everything heavy (read camera -> mirror -> track hands -> controller -> preview
overlay). The UI thread only receives small, finished results through Qt signals, so MAVI stays responsive whatever the camera does.

Tuned for a modest CPU (Core i3-4150): 640x480 capture, tracking on a 320x240 copy, CPU-only MediaPipe, the preview drawn on a 320x240 copy at
<= 15 fps, and - if tracking cannot keep up - every second frame is tracked (frame skipping) until there is headroom again."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal

from ..common import log
from . import camera as cam
from .geometry import CircleController, ControlState, HandPose, resolve_hands
from .overlay import draw_overlay
from .tracker import TrackerUnavailable, create_tracker, default_model_path

TARGET_FPS = 30
PREVIEW_FPS = 15
CAPTURE_SIZE = (640, 480)
INFER_SIZE = (320, 240)
PREVIEW_SIZE = (320, 240)
OWNER = "gesture"


class FrameBudget:
    """Decides whether to track every frame or every second one, from the measured tracking time (with hysteresis: no flapping)."""

    def __init__(self, target_fps: float = TARGET_FPS) -> None:
        self.period_ms = 1000.0 / target_fps
        self.ema = 0.0
        self.skip = 1

    def record(self, track_ms: float) -> int:
        self.ema = track_ms if self.ema == 0.0 else 0.85 * self.ema + 0.15 * track_ms
        if self.skip == 1 and self.ema > 0.85 * self.period_ms:
            self.skip = 2
        elif self.skip == 2 and self.ema < 0.50 * self.period_ms:
            self.skip = 1
        return self.skip


@dataclass
class GestureUpdate:
    control: ControlState
    fps: float = 0.0
    track_ms: float = 0.0
    hands: dict = field(default_factory=dict)         # label -> (pinch ratio, score)
    backend: str = ""
    skip: int = 1


class GestureSignals(QObject):
    state = Signal(object)            # GestureUpdate
    frame = Signal(object)            # QImage (preview)
    status = Signal(str)
    failed = Signal(str, str)         # (code, user-readable message)
    started = Signal()
    stopped = Signal()


class GestureWorker:
    def __init__(self, cfg: Any, controller: CircleController, signals: GestureSignals,
                 capture_factory: Optional[Callable[[int], Any]] = None, tracker_factory: Optional[Callable[[], Any]] = None,
                 target_fps: float = TARGET_FPS, preview: bool = True, cv2_module: Any = None) -> None:
        self.cfg, self.controller, self.signals = cfg, controller, signals
        self._capture_factory = capture_factory or (lambda idx: cam.open_camera(idx, *CAPTURE_SIZE, fps=30))
        self._tracker_factory = tracker_factory or (lambda: create_tracker(default_model_path(cfg)))
        self.target_fps = target_fps
        self._cv2 = cv2_module
        self._stop = threading.Event()
        self._recal = threading.Event()
        self._preview = preview
        self._thread: Optional[threading.Thread] = None

    # ---- control (UI thread)
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="mavi-gesture", daemon=True)   # daemon: a hung camera driver never blocks exit
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> bool:
        """Ask the thread to finish and wait for it. True if it ended (camera released)."""
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
            if t.is_alive():
                log.warning("gesture worker did not stop within %.1fs (camera driver busy?)", timeout)
                return False
        return True

    def request_recalibrate(self) -> None:
        self._recal.set()

    def set_preview(self, on: bool) -> None:
        self._preview = bool(on)

    # ---- the thread
    def _fail(self, code: str, message: str) -> None:
        log.info("gesture: %s: %s", code, message.splitlines()[0])
        self.signals.failed.emit(code, message)

    def _run(self) -> None:
        cap = tracker = None
        got_camera = False
        try:
            try:
                cv2 = self._cv2 or cam.import_cv2()
            except cam.CameraError as exc:
                self._fail(exc.code, exc.message)
                return
            if not cam.acquire(OWNER):
                self._fail("busy", f"The camera is already being used by another MAVI feature ({cam.current_owner()}). Stop it first.")
                return
            got_camera = True
            self.signals.status.emit("Opening the camera...")
            try:
                cap = self._capture_factory(int(getattr(self.cfg, "gesture_camera", 0) or 0))
            except cam.CameraError as exc:
                self._fail(exc.code, exc.message)
                return
            try:
                self.signals.status.emit("Loading hand tracking...")
                tracker = self._tracker_factory()
            except TrackerUnavailable as exc:
                self._fail(exc.code, exc.message)
                return
            self.signals.started.emit()
            self.signals.status.emit("Show both hands to the camera")
            self._loop(cv2, cap, tracker)
        except Exception as exc:                                    # never let a worker exception vanish silently
            log.exception("gesture worker crashed")
            self._fail("crashed", f"Gesture control stopped unexpectedly ({type(exc).__name__}).")
        finally:
            for closer in (getattr(tracker, "close", None), getattr(cap, "release", None)):
                try:
                    if closer:
                        closer()
                except Exception:
                    pass
            if got_camera:
                cam.release(OWNER)
            self.signals.stopped.emit()

    def _loop(self, cv2: Any, cap: Any, tracker: Any) -> None:
        period = 1.0 / self.target_fps
        budget = FrameBudget(self.target_fps)
        hands: dict[str, HandPose] = {}
        control: Optional[ControlState] = None
        idx = fails = tracker_errors = black = 0
        t_prev = t_preview = time.perf_counter()
        fps = 0.0
        track_ms = 0.0
        while not self._stop.is_set():
            t0 = time.perf_counter()
            ok, frame = cap.read()
            if not ok or frame is None:
                fails += 1
                if fails >= 30:
                    self._fail("lost", "The camera stopped sending pictures (unplugged, or another app took it).")
                    return
                time.sleep(0.02)
                continue
            fails = 0
            frame = cv2.flip(frame, 1)                              # mirror like a mirror: moves feel natural AND MediaPipe's labels are the real hands
            h, w = frame.shape[:2]
            small = cv2.resize(frame, INFER_SIZE, interpolation=cv2.INTER_AREA) if (w, h) != INFER_SIZE else frame
            if idx % 15 == 0:                                       # a covered lens / closed privacy shutter gives a black picture
                black = black + 1 if (sum(cv2.mean(small)[:3]) / 3.0) < 3.0 else 0
                if black == 6:
                    self.signals.status.emit("The camera picture is black - is the lens covered or the privacy shutter closed?")
            if self._recal.is_set():
                self._recal.clear()
                self.controller.recalibrate()
            if idx % budget.skip == 0:
                t1 = time.perf_counter()
                try:
                    raws = tracker.process(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
                    tracker_errors = 0
                except Exception as exc:
                    tracker_errors += 1
                    log.info("hand tracking error: %s", type(exc).__name__)
                    if tracker_errors >= 8:
                        self._fail("tracker", f"Hand tracking keeps failing ({type(exc).__name__}). Restart gesture control.")
                        return
                    raws = []
                track_ms = (time.perf_counter() - t1) * 1000.0
                skip = budget.record(track_ms)
                hands = resolve_hands(raws, w, h, input_was_mirrored=True)
                control = self.controller.update(hands, time.perf_counter())
                now = time.perf_counter()
                fps = 0.9 * fps + 0.1 * (1.0 / max(1e-3, now - t_prev)) if fps else 1.0 / max(1e-3, now - t_prev)
                t_prev = now
                self.signals.state.emit(GestureUpdate(control, fps, track_ms, {k: (p.pinch_ratio, p.score) for k, p in hands.items()},
                                                      getattr(tracker, "backend", ""), skip))
            if self._preview and time.perf_counter() - t_preview >= 1.0 / PREVIEW_FPS:
                t_preview = time.perf_counter()
                self._emit_preview(cv2, frame, hands, control, (w, h), fps, track_ms)
            idx += 1
            spare = period - (time.perf_counter() - t0)
            if spare > 0:
                self._stop.wait(spare)                              # (wakes immediately on stop)

    def _emit_preview(self, cv2: Any, frame: Any, hands: dict, control: Optional[ControlState], src: tuple[int, int], fps: float, ms: float) -> None:
        from PySide6.QtGui import QImage
        small = cv2.resize(frame, PREVIEW_SIZE, interpolation=cv2.INTER_AREA)
        draw_overlay(cv2, small, hands, control, src, fps, ms)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        img = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format.Format_RGB888).copy()   # copy: the buffer is reused
        self.signals.frame.emit(img)
