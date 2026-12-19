# -*- coding: utf-8 -*-
"""The gesture window: hologram on the left, camera preview + status + controls on the right. One instance, reused (never duplicated).
Window-level shortcuts only (R, P, Esc) - nothing global, so F8 push-to-talk, Ctrl+Alt+Space and Ctrl+K are untouched."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..ui.main_window import STYLE
from .camera import PRIVACY_SETTINGS_URL
from .hologram import HologramWidget

EXTRA_STYLE = """
QLabel#preview { background: #000; border: 1px solid #3a2410; border-radius: 6px; color: #5a4425; }
QLabel#gstatus { color: #ffd98a; font-size: 13px; }
QLabel#ghands, QLabel#ginfo { color: #9c7a47; font-size: 11px; }
QFrame#errbox { background: rgba(60, 14, 10, 220); border: 1px solid #8a3026; border-radius: 10px; }
QLabel#errtext { color: #ffb4a8; font-size: 12px; }
QPushButton:checked { background: #3a2210; color: #ffd08a; border: 1px solid #ff8c1e; }
"""
STATE_TEXT = {"pinching": "pinching", "confirming": "hold...", "open": "open", "none": "not seen"}


class GestureWindow(QWidget):
    closed = Signal()                       # the user closed the window (the service then stops the camera)
    recalibrate_requested = Signal()
    preview_toggled = Signal(bool)
    retry_requested = Signal()

    def __init__(self, preview_on: bool = True) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle("MAVI - Gesture control")
        self.setObjectName("root")                      # picks up MAVI's dark gradient background (STYLE targets QWidget#root)
        self.setStyleSheet(STYLE + EXTRA_STYLE)
        self.setMinimumSize(QSize(820, 480))
        self.resize(940, 540)
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(12)
        self.holo = HologramWidget(self)
        root.addWidget(self.holo, 1)
        side = QVBoxLayout()
        side.setSpacing(8)
        root.addLayout(side)
        self.preview = QLabel("Camera preview")
        self.preview.setObjectName("preview")
        self.preview.setFixedSize(320, 240)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.preview)
        self.status = QLabel("Starting...")
        self.status.setObjectName("gstatus")
        self.status.setWordWrap(True)
        side.addWidget(self.status)
        self.hands = QLabel("Left: -    Right: -")
        self.hands.setObjectName("ghands")
        side.addWidget(self.hands)
        self.info = QLabel("")
        self.info.setObjectName("ginfo")
        self.info.setWordWrap(True)
        side.addWidget(self.info)
        # error panel (hidden until something goes wrong)
        self.err_box = QFrame()
        self.err_box.setObjectName("errbox")
        eb = QVBoxLayout(self.err_box)
        self.err_text = QLabel()
        self.err_text.setObjectName("errtext")
        self.err_text.setWordWrap(True)
        eb.addWidget(self.err_text)
        row = QHBoxLayout()
        self.btn_privacy = QPushButton("Camera privacy settings")
        self.btn_retry = QPushButton("Try again")
        row.addWidget(self.btn_privacy)
        row.addWidget(self.btn_retry)
        eb.addLayout(row)
        self.err_box.hide()
        side.addWidget(self.err_box)
        side.addStretch(1)
        self.btn_recal = QPushButton("Recalibrate  (R)")
        self.btn_recal.setToolTip("Back to the neutral size; your next two-hand pinch defines the new neutral spacing")
        self.btn_preview = QPushButton("Camera preview  (P)")
        self.btn_preview.setCheckable(True)
        self.btn_preview.setChecked(preview_on)
        self.btn_stop = QPushButton("Stop  (Esc)")
        side.addWidget(self.btn_recal)
        side.addWidget(self.btn_preview)
        side.addWidget(self.btn_stop)
        self.btn_recal.clicked.connect(self.recalibrate_requested.emit)
        self.btn_preview.toggled.connect(self._on_preview_toggled)
        self.btn_stop.clicked.connect(self.close)
        self.btn_retry.clicked.connect(self.retry_requested.emit)
        self.btn_privacy.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(PRIVACY_SETTINGS_URL)))
        QShortcut(QKeySequence("R"), self, activated=self.recalibrate_requested.emit)
        QShortcut(QKeySequence("P"), self, activated=self.btn_preview.toggle)
        QShortcut(QKeySequence("Esc"), self, activated=self.close)

    # ---- from the service
    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def set_frame(self, img: QImage) -> None:
        if self.btn_preview.isChecked():
            self.preview.setPixmap(QPixmap.fromImage(img))

    def apply_update(self, upd: Any) -> None:
        c = upd.control
        self.holo.set_control(c)
        self.status.setText(c.message)
        self.hands.setText(f"Left: {STATE_TEXT.get(c.left, c.left)}    Right: {STATE_TEXT.get(c.right, c.right)}")
        extra = f"{upd.backend or 'tracker'}  |  {upd.fps:.0f} fps  |  tracking {upd.track_ms:.0f} ms" + ("  |  every 2nd frame" if upd.skip > 1 else "")
        self.info.setText(extra)
        self.holo.set_info(extra)

    def show_error(self, code: str, message: str) -> None:
        self.err_text.setText(message)
        self.btn_privacy.setVisible(code in ("not_found", "busy", "no_frames"))
        self.btn_retry.setVisible(True)
        self.err_box.show()
        self.status.setText("Gesture control is not running")
        self.preview.clear()
        self.preview.setText("No camera picture")

    def clear_error(self) -> None:
        self.err_box.hide()
        self.err_text.clear()

    def reset_preview(self) -> None:
        self.preview.clear()
        self.preview.setText("Camera preview")

    def _on_preview_toggled(self, on: bool) -> None:
        if not on:
            self.reset_preview()
            self.preview.setText("Preview off")
        self.preview_toggled.emit(on)

    def closeEvent(self, e) -> None:
        e.accept()
        self.closed.emit()
