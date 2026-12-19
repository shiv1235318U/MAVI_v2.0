# -*- coding: utf-8 -*-
"""Application wiring: tray, window, floating orbit, push-to-talk, single instance."""
from __future__ import annotations

import concurrent.futures
import sys
from typing import Any, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .common import APP_TITLE, Config, IS_WINDOWS, MaviError, log, setup_logging
from .core import MaviCore
from .singleton import SingleInstance
from .ui.bridge import QtBridge
from .ui.main_window import MainWindow
from .ui.memory_dialog import MemoryDialog
from .ui.overlay import OrbitOverlay
from .ui.region_picker import RegionPicker
from .ui.settings_dialog import SettingsDialog
from .voice.hotkey import WindowsHotkeys, resolve_combos
from .voice.stt import MicRecorder, Transcriber
from .voice.tts import AmplitudeMeter, TTSEngine
from .gesture.service import GestureService

IPC_NAME = "MAVI-AI-ASSISTANT-IPC"


def make_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QRadialGradient(32, 32, 30)
    g.setColorAt(0.0, QColor(255, 250, 235))
    g.setColorAt(0.35, QColor(255, 196, 92))
    g.setColorAt(1.0, QColor(255, 120, 20, 0))
    p.setBrush(g)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(2, 2, 60, 60)
    p.setPen(QPen(QColor(255, 170, 60), 3))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(8, 8, 48, 48)
    p.end()
    return QIcon(pm)


class MaviQtApp:
    def __init__(self, qapp: QApplication, background: bool, enable_hotkey: bool = True) -> None:
        self.qapp = qapp
        self.cfg = Config()
        setup_logging(lambda: self.cfg.api_key)
        self.bridge = QtBridge()
        self.tts_meter = AmplitudeMeter()
        self.mic_meter = AmplitudeMeter()
        self.recorder = MicRecorder(self.mic_meter)
        self.transcriber = Transcriber(self.cfg)
        self.tts = TTSEngine(self.cfg, self.tts_meter, on_speaking=self._tts_speaking,
                             on_error=lambda m: self.bridge.show("error", m), consent=self._ask_online_voice)
        self.core = MaviCore(self.cfg, self.bridge, self.tts, self.recorder, self.transcriber)
        self.gesture = GestureService(self.cfg, presentation_only=True)  # hand tracking drives the main orb; no separate gesture window
        self.gesture.running_changed.connect(self._gesture_running_changed)
        self.gesture.control_changed.connect(self._orb_gesture_update)
        self.overlay_session = False
        self._ptt_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="mavi-ptt")   # keeps start/stop ordered
        self._alarm_boxes: list = []
        self._was_visible = True

        level = lambda: self.mic_meter.level() if self.recorder.recording else self.tts_meter.level()
        self.window = MainWindow(level, self.cfg.globe_fps, hotkey=self.cfg.ptt_key, quality=self.cfg.globe_quality)
        self.overlay = OrbitOverlay(fps=self.cfg.globe_fps, size=self.cfg.overlay_size, quality=self.cfg.globe_quality)
        self.overlay.set_level_source(level)
        self.overlay.set_captions_enabled(self.cfg.overlay_captions)
        if self.cfg.memory_enabled:                    # the conversation MAVI remembers appears (hidden) above the first new message
            self.window.load_history(self.core.memory.recent(14))
        self._connect()
        self._make_tray()
        self.ipc = QLocalServer()
        QLocalServer.removeServer(IPC_NAME)
        self.ipc.listen(IPC_NAME)
        self.ipc.newConnection.connect(self.show_window)
        self.hotkeys: Optional[WindowsHotkeys] = None
        if enable_hotkey:
            self._start_hotkeys()
        if not (background or self.cfg.start_hidden):
            self.window.showFullScreen()
        # Start webcam hand tracking by default so pinch-to-expand works immediately.
        # The user can disable this in Settings -> General.
        if self.cfg.gesture_enabled:
            QTimer.singleShot(1400, self._start_default_gesture)
        self._greet()

    # ------------------------------------------------------------------ wiring
    def _connect(self) -> None:
        b, w = self.bridge, self.window
        b.sig_show.connect(self._on_show)
        b.sig_status.connect(w.set_status)
        b.sig_state.connect(self._on_state)
        b.sig_confirm.connect(self._on_confirm)
        b.sig_region.connect(self._on_region)
        b.sig_hide_main.connect(self._hide_for_capture)
        b.sig_show_main.connect(self._restore_after_capture)
        b.sig_alarm.connect(self._on_alarm)
        b.sig_dismiss_alarms.connect(self._dismiss_alarms)
        b.sig_notify.connect(lambda t, m: self.tray.showMessage(t, m))
        b.sig_ptt.connect(self._on_ptt_ui)
        w.sig_text.connect(lambda t: self.core.submit(t, "text"))
        w.btn_settings.clicked.connect(self.open_settings)
        w.btn_memory.clicked.connect(self.open_memory)
        w.btn_exit.clicked.connect(self.exit)

    def _make_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_icon(), self.window)
        self.tray.setToolTip(f"{APP_TITLE} - hold {self.cfg.ptt_key.upper()} to talk")
        menu = QMenu()
        for text, fn in (("Show", self.show_window), ("Hide", self.window.hide)):
            a = QAction(text, menu)
            a.triggered.connect(fn)
            menu.addAction(a)
        self.gesture_action = QAction("Enable Orb Pinch Control...", menu)
        self.gesture_action.triggered.connect(self._toggle_gesture)
        menu.addAction(self.gesture_action)
        self.voice_action = QAction("Voice On", menu, checkable=True)
        self.voice_action.setChecked(self.cfg.tts_enabled)
        self.voice_action.toggled.connect(self._toggle_voice)
        menu.addAction(self.voice_action)
        for text, fn in (("Settings...", self.open_settings), ("Exit", self.exit)):
            a = QAction(text, menu)
            a.triggered.connect(fn)
            menu.addAction(a)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: self.show_window() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        self._menu = menu
        self.tray.show()
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("system tray not available; window will be minimised instead of hidden")

    def _start_hotkeys(self) -> None:
        combos, warnings = resolve_combos(self.cfg.ptt_key, self.cfg.ptt_fallback_key)   # a typo in Settings must not stop MAVI
        for w in warnings:
            log.warning(w)
            self.bridge.show("error", w)
        self.hotkeys = WindowsHotkeys(combos, self._ptt_down, self._ptt_up, self.cfg.swallow_ptt,
                                      is_recording=lambda: self.core.recording)
        ok, msg = self.hotkeys.start()
        self.bridge.show("muted" if ok else "error", msg)
        if not ok:
            self.window.show()

    def _greet(self) -> None:
        notes = []
        ok, why = MicRecorder.usable()
        if not ok:
            notes.append(why)
        if not (self.cfg.api_key or self.cfg.ollama_model):
            notes.append("No AI provider yet: open Settings and add an OpenRouter key (or an Ollama model) for chat answers. Commands work without one.")
        if notes:
            self.bridge.show("system", "\n".join(notes))
        self.bridge.set_status(f"Ready - hold {self.cfg.ptt_key.upper()} to talk")

    # ------------------------------------------------------------------ push-to-talk (hotkey thread -> ordered worker)
    def _ptt_down(self) -> None:
        self._ptt_pool.submit(self.core.begin_recording)

    def _ptt_up(self) -> None:
        self._ptt_pool.submit(self.core.end_recording)

    def _on_ptt_ui(self, _s: str) -> None:
        pass

    # ------------------------------------------------------------------ states
    def _ask_online_voice(self) -> bool:
        """Asked ONCE (from the voice thread, answered on the GUI thread) before MAVI uses the online natural voice."""
        return self.core.confirm(
            "Natural voice",
            "MAVI can speak with Microsoft's natural online voice - it sounds far more human.\n\n"
            "To do that, the TEXT MAVI is about to speak is sent to Microsoft's online voice service (your microphone audio is not).\n\n"
            "Use the natural voice? Choosing No keeps the offline Windows voice. You can change this any time in Settings > General.")

    def _tts_speaking(self, speaking: bool) -> None:
        if speaking:
            self.bridge.set_state("speaking")
        elif self.core.idle:                    # not while a recording is starting, a request runs or more speech is queued
            self.bridge.set_state("idle")

    def _on_show(self, kind: str, text: str) -> None:
        self.window.show_message(kind, text)
        if self.overlay_session and self.overlay.isVisible():          # captions under the orbit: what she heard, what she says
            if kind == "user":
                self.overlay.set_caption("\u201c" + text + "\u201d")
            elif kind in ("mavi", "error"):
                self.overlay.set_caption(text, error=(kind == "error"))
        if kind == "error" and not self.window.isVisible() and self.tray.isVisible():
            self.tray.showMessage(APP_TITLE, text[:240], QSystemTrayIcon.MessageIcon.Warning, 6000)   # hidden window: still tell the user

    def _on_state(self, state: str) -> None:
        # State events are queued from worker threads, so an 'idle' may arrive AFTER something new has started
        # (e.g. the interrupted speech reporting "finished" once F8 is already held). The core knows the truth now.
        if state == "idle" and not self.core.idle:
            return
        self.window.set_state(state)
        if state == "listening":                # a push-to-talk session (and its orbit) begins with the listening state
            self.overlay_session = self.cfg.overlay_enabled
            self.overlay.set_caption("")        # a new request: the previous caption goes away
        if self.overlay_session:
            if state == "idle":
                self.overlay.schedule_hide(800)
                self.overlay_session = False
            else:
                self.overlay.show_state(state)

    # ------------------------------------------------------------------ dialogs
    def _on_confirm(self, title: str, message: str, holder: Any) -> None:
        box = QMessageBox(QMessageBox.Icon.Question, title, message, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        holder.value = box.exec() == QMessageBox.StandardButton.Yes
        holder.event.set()

    def _on_region(self, image: Any, holder: Any) -> None:
        picker = RegionPicker(image)

        def done() -> None:
            holder.value = picker.result
            holder.event.set()
        picker.on_close = done
        picker.showFullScreen()
        picker.activateWindow()

    def _hide_for_capture(self) -> None:
        self._was_visible = self.window.isVisible()
        self.window.hide()
        self.overlay.hide()

    def _restore_after_capture(self) -> None:
        if self._was_visible:
            self.window.showFullScreen()

    def _on_alarm(self, alarm: Any) -> None:
        box = QMessageBox(QMessageBox.Icon.Information, "MAVI alarm", f"{alarm.label or 'Alarm'}")
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.button(QMessageBox.StandardButton.Ok).setText("Stop")
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        box.setModal(False)
        box.finished.connect(lambda _r: self.core.alarm_sound.stop())
        self._alarm_boxes.append(box)
        box.show()

    def _dismiss_alarms(self) -> None:
        for b in self._alarm_boxes:
            b.close()
        self._alarm_boxes.clear()

    def _orb_gesture_update(self, radius: float, mode: str, message: str) -> None:
        self.window.set_orb_scale(radius, mode)
        if mode == "error":
            self.window.set_status(message)
        elif mode not in ("resizing", "confirming"):
            self.window.set_status(message)

    def _gesture_running_changed(self, running: bool) -> None:
        if hasattr(self, "gesture_action"):
            self.gesture_action.setText("Disable Orb Pinch Control" if running else "Enable Orb Pinch Control...")
        if not running:
            self.window.set_orb_scale(82.0, "idle")

    def _start_default_gesture(self) -> None:
        """Start the optional webcam controller when its setting is enabled."""
        if getattr(self.cfg, "gesture_enabled", True) and not self.gesture.running:
            message = self.gesture.start()
            log.info("default gesture startup: %s", message)

    def _toggle_gesture(self) -> None:
        if self.gesture.running:
            self.gesture.stop()
        else:
            self.gesture.start()

    def _toggle_voice(self, on: bool) -> None:
        self.tts.set_muted(not on)

    def open_settings(self) -> None:
        self.show_window()
        SettingsDialog(self.core, self.window).exec()
        self.voice_action.setChecked(self.cfg.tts_enabled)
        self.overlay.set_captions_enabled(self.cfg.overlay_captions)

    def open_memory(self) -> None:
        self.show_window()
        MemoryDialog(self.core, self.window).exec()

    def show_window(self) -> None:
        self.window.showFullScreen()
        self.window.raise_()
        self.window.activateWindow()

    def exit(self) -> None:
        self.qapp.quit()

    def cleanup(self) -> None:
        try:
            if self.hotkeys:
                self.hotkeys.stop()
            self.gesture.shutdown()
            self.core.shutdown()
            self._ptt_pool.shutdown(wait=False, cancel_futures=True)
            self.overlay.hide()
            self.ipc.close()
            self.tray.hide()
        except Exception:
            log.exception("cleanup failed")


def main(argv: list[str]) -> int:
    background = "--background" in argv
    inst = SingleInstance()
    if not inst.acquire():
        app = QApplication(argv)
        sock = QLocalSocket()
        sock.connectToServer(IPC_NAME)
        if sock.waitForConnected(800):
            sock.write(b"show")
            sock.flush()
            sock.waitForBytesWritten(500)
        else:
            QMessageBox.information(None, APP_TITLE, "MAVI is already running (look for it in the system tray).")
        return 0
    app = QApplication(argv)
    app.setApplicationName("MAVI")
    app.setQuitOnLastWindowClosed(False)
    m = MaviQtApp(app, background, enable_hotkey="--no-hotkey" not in argv)
    app.aboutToQuit.connect(m.cleanup)
    code = app.exec()
    inst.release()
    return code
