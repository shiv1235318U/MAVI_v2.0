# -*- coding: utf-8 -*-
"""GestureService: starts / stops two-hand gesture control for MAVI and owns its single window.

* start() never blocks the UI: the camera, MediaPipe import and tracking all live in the worker thread.
* If the MediaPipe version needs the hand-model file and it is missing, the user is asked ONCE before it is downloaded (about 8 MB).
* Stopping (or closing the window, or exiting MAVI) always releases the camera.
* It never shows MAVI's main window: if that is minimised or hidden in the tray it stays that way."""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox

from ..common import log
from .geometry import CircleController
from .tracker import MODEL_URL, TrackerUnavailable, default_model_path, download_model
from .window import GestureWindow
from .worker import GestureSignals, GestureWorker


def ask_download(window: Any, url: str, path: Any) -> bool:
    box = QMessageBox(window)
    box.setWindowTitle("Hand-tracking model")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText("Gesture control needs MediaPipe's hand-tracking model (about 8 MB).")
    box.setInformativeText(f"Download it once from Google's storage?\n{url}\n\nIt is saved to:\n{path}\n(Only this file is downloaded; "
                           "your camera pictures never leave your PC.)")
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    return box.exec() == QMessageBox.StandardButton.Yes


class GestureService(QObject):
    running_changed = Signal(bool)
    control_changed = Signal(float, str, str)  # orb radius, gesture mode, user-facing status
    _download_done = Signal(bool, str)              # (ok, message) - emitted from the download thread

    def __init__(self, cfg: Any, parent: Optional[QObject] = None, worker_factory: Optional[Callable[..., Any]] = None,
                 window_factory: Optional[Callable[[bool], GestureWindow]] = None, model_prompt: Optional[Callable[[str, Any], bool]] = None,
                 downloader: Optional[Callable[..., Any]] = None, presentation_only: bool = False) -> None:
        super().__init__(parent)
        self.presentation_only = bool(presentation_only)
        self.cfg = cfg
        self.controller = CircleController()         # kept between runs: the circle keeps its size when you stop and start again
        self._worker_factory = worker_factory or (lambda c, ctl, sig, preview: GestureWorker(c, ctl, sig, preview=preview))
        self._window_factory = window_factory or (lambda preview: GestureWindow(preview))
        self._model_prompt = model_prompt
        self._downloader = downloader or download_model
        self.window: Optional[GestureWindow] = None
        self.worker: Optional[Any] = None
        self._signals: Optional[GestureSignals] = None
        self._downloading = False
        self._download_offered = False
        self._download_done.connect(self._on_download_done)

    # ---- state
    @property
    def running(self) -> bool:
        return (self.worker is not None and bool(self.worker.running)) or self._downloading

    # ---- window
    def _ensure_window(self) -> GestureWindow:
        if self.window is None:
            self.window = self._window_factory(bool(getattr(self.cfg, "gesture_preview", True)))
            self.window.closed.connect(self.stop)
            self.window.recalibrate_requested.connect(self.recalibrate)
            self.window.preview_toggled.connect(lambda on: self.worker and self.worker.set_preview(on))
            self.window.retry_requested.connect(self.start)
        return self.window

    # ---- commands
    def start(self) -> str:
        """Start hand tracking. In orb presentation mode, tracking drives the main UI without opening a separate window."""
        self._download_offered = False                # an explicit start/retry may offer the model download again
        win = self._ensure_window()
        win.clear_error()
        if not self.presentation_only:
            win.show()
            win.raise_()
            win.activateWindow()
        if self.worker is not None and self.worker.running:
            return "Gesture control is already running."
        if self._downloading:
            return "Still downloading the hand-tracking model..."
        self._spawn_worker()
        self.running_changed.emit(True)
        return "Starting gesture control. Pinch with the thumb and index finger of BOTH hands, then move your hands apart or together."

    def _spawn_worker(self) -> None:
        self._release_worker()
        win = self._ensure_window()
        sig = GestureSignals()
        sig.state.connect(win.apply_update)
        sig.state.connect(self._forward_control)
        sig.frame.connect(win.set_frame)
        sig.status.connect(win.set_status)
        if self.presentation_only:
            sig.status.connect(self._forward_status)
        sig.failed.connect(self._on_failed)
        sig.stopped.connect(self._on_stopped)
        self._signals = sig
        win.reset_preview()
        self.worker = self._worker_factory(self.cfg, self.controller, sig, False if self.presentation_only else win.btn_preview.isChecked())
        self.worker.start()

    def stop(self) -> str:
        """Stop tracking, release the camera and hide the window."""
        was = self.running
        self._release_worker()
        if self.window is not None and self.window.isVisible():
            self.window.hide()
        if was:
            self.running_changed.emit(False)
            return "Gesture control stopped."
        return "Gesture control is not running."

    def toggle(self) -> str:
        return self.stop() if (self.running or (self.window is not None and self.window.isVisible())) else self.start()

    def recalibrate(self) -> None:
        if self.worker is not None and self.worker.running:
            self.worker.request_recalibrate()
        else:
            self.controller.recalibrate()

    def shutdown(self) -> None:
        """MAVI is exiting: the camera and the thread must be released."""
        self._download_offered = True
        self._release_worker()
        if self.window is not None:
            try:
                self.window.closed.disconnect(self.stop)
            except (TypeError, RuntimeError):
                pass
            self.window.close()
            self.window.deleteLater()
            self.window = None

    def _release_worker(self) -> None:
        w, self.worker = self.worker, None
        sig, self._signals = self._signals, None
        if sig is not None:
            for s in (sig.state, sig.frame, sig.status, sig.failed, sig.stopped):
                try:
                    s.disconnect()
                except (TypeError, RuntimeError):
                    pass
        if w is not None:
            w.stop()

    # ---- worker events (GUI thread)
    def _forward_status(self, message: str) -> None:
        try:
            self.control_changed.emit(float(self.controller.radius), "status", str(message))
        except Exception:
            pass

    def _forward_control(self, update: Any) -> None:
        try:
            c = update.control
            self.control_changed.emit(float(c.radius), str(c.mode), str(c.message))
        except Exception:
            pass

    def _on_stopped(self) -> None:
        if self.worker is not None and not self.worker.running and not self._downloading:
            self.running_changed.emit(False)

    def _drop_worker(self) -> None:
        """The worker thread has failed and is ending: let go of it (so 'running' is False and Retry can start a fresh one)."""
        w, self.worker = self.worker, None
        if w is not None:
            w.stop()

    def _on_failed(self, code: str, message: str) -> None:
        log.info("gesture control failed: %s", code)
        self._drop_worker()
        if code in ("model_missing", "model_invalid") and not self._download_offered and not getattr(self.cfg, "gesture_model_path", ""):
            self._download_offered = True
            path = default_model_path(self.cfg)
            prompt = self._model_prompt or (lambda url, p: ask_download(self.window, url, p))
            if prompt(MODEL_URL, path):
                self._begin_download(path)
                return
        win = self._ensure_window()
        if self.presentation_only:
            self.control_changed.emit(float(self.controller.radius), "error", message)
        else:
            win.show_error(code, message)
        self.running_changed.emit(False)

    def _begin_download(self, path: Any) -> None:
        self._downloading = True
        win = self._ensure_window()
        win.set_status("Downloading the hand-tracking model...")
        sig = self._signals

        def work() -> None:
            def progress(done: int, total: int) -> None:
                if sig is not None and total:
                    try:
                        sig.status.emit(f"Downloading the hand-tracking model... {done * 100 // total}%")
                    except RuntimeError:
                        pass
            try:
                self._downloader(path, progress=progress)
                self._download_done.emit(True, "")
            except TrackerUnavailable as exc:
                self._download_done.emit(False, exc.message)
            except Exception as exc:
                self._download_done.emit(False, f"Download failed ({type(exc).__name__}).")
        threading.Thread(target=work, name="mavi-gesture-model", daemon=True).start()

    def _on_download_done(self, ok: bool, message: str) -> None:
        self._downloading = False
        if self.window is None:                       # MAVI is shutting down
            return
        if ok:
            self.window.set_status("Model downloaded. Starting...")
            self._spawn_worker()
        else:
            if self.presentation_only:
                self.control_changed.emit(float(self.controller.radius), "error", message)
            else:
                self.window.show_error("model_missing", message)
            self.running_changed.emit(False)
