# -*- coding: utf-8 -*-
"""Full-screen orb-first MAVI interface.

The idle surface is deliberately only the animated energy orb. Recognised speech is
shown as a quiet lower-screen caption. A two-hand pinch can enlarge the orb and reveal
the embedded conversation/text panel; global F8 remains owned by the application.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Iterable

from PySide6.QtCore import QElapsedTimer, QRectF, QSize, Qt, QTimer, Signal, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QKeySequence, QPainter, QPainterPath, QShortcut
from PySide6.QtWidgets import (QCompleter, QFrame, QGraphicsEffect, QGridLayout, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QPushButton, QVBoxLayout, QWidget)

from ..common import APP_TITLE
from .chat_view import ChatView
from .globe_widget import GlobeWidget

STYLE = """
QMainWindow, QWidget#root { background: qradialgradient(cx:0.5, cy:0.43, radius:0.8, fx:0.5, fy:0.43, stop:0 #100902, stop:0.55 #070402, stop:1 #020202); }
* { font-family: "Segoe UI", "Inter", sans-serif; }
QLabel { color: #ffcf8a; background: transparent; }
QLabel#transcript { color: #f6d7a6; font-size: 15px; background: rgba(5,3,1,175); border: 1px solid rgba(255,165,55,55); border-radius: 18px; padding: 10px 20px; }
QLabel#hint { color: #987448; font-size: 10px; letter-spacing: 2px; }
QFrame#expanded { background: qradialgradient(cx:0.2, cy:0, radius:1.2, fx:0.2, fy:0, stop:0 #2a1804, stop:0.5 #0d0803, stop:1 #040302); }
QFrame#rail { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,170,60,26), stop:1 rgba(255,120,20,8)); border: 1px solid rgba(255,170,60,55); border-radius: 26px; }
QLabel#railcap { color: #a07a40; font-size: 10px; letter-spacing: 3px; }
QLabel#head { color: #fff0d2; font-size: 20px; font-weight: 600; letter-spacing: 1px; }
QLabel#activity { color: #ffb454; font-size: 13px; padding-left: 6px; }
QPushButton#tile { text-align: left; padding: 11px 12px; border-radius: 14px; font-size: 12px; background: rgba(255,150,40,22); border: 1px solid rgba(255,170,60,60); }
QPushButton#tile:hover { background: rgba(255,150,40,60); border-color: #ffb454; }
QListView { background: #120a04; color: #ffe9c4; border: 1px solid #6b4115; border-radius: 12px; padding: 4px; font-size: 14px; selection-background-color: #4a2b0a; }
QLabel#paneltitle { color: #fff0d2; font-size: 24px; font-weight: 600; letter-spacing: 3px; }
QLabel#panelstate { color: #d89a45; font-size: 13px; }
QPushButton#chip { font-size: 13px; border-radius: 17px; padding: 8px 16px; }
QLineEdit { background: rgba(22,13,5,245); color: #ffe7bd; border: 1px solid #6b4115; border-radius: 25px; padding: 14px 22px; font-size: 15px; }
QLineEdit:focus { border: 1px solid #ff9a2e; }
QPushButton { background: rgba(255,140,30,18); color: #e6a24a; border: 1px solid #573714; border-radius: 10px; padding: 7px 12px; font-size: 11px; }
QPushButton:hover { background: rgba(255,140,30,45); color: #ffd08a; }
QPushButton#send { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #ffd070, stop:1 #ff7a14); color: #1a0d02; border: none; border-radius: 20px; padding: 14px 28px; font-size: 14px; font-weight: 600; }
QScrollArea#chat, QWidget#chatbody { background: transparent; border: none; }
QFrame#bubble { border-radius: 18px; border: 1px solid #3a2816; background: rgba(24,14,6,235); }
QFrame#bubble[kind="user"] { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4a2b0a, stop:1 #2c1505); border: 1px solid #7a4716; }
QFrame#bubble[kind="mavi"] { border-top-left-radius: 4px; border-left: 3px solid #ff9a2a; background: rgba(255,255,255,9); }
QFrame#bubble[kind="error"] { border: 1px solid #8a3026; background: rgba(60,14,10,220); }
QTextBrowser#bubbletext { background: transparent; color: #ffe9c4; font-size: 15px; border: none; }
QLabel#stamp { color: #6f5530; font-size: 9px; }
QToolButton#copy { color: #c99650; background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 7px; }
QScrollBar::handle:vertical { background: #493018; border-radius: 3px; min-height: 22px; }
"""


def status_for(state: str, hotkey: str = "F8") -> str:
    return {"idle": f"READY  •  HOLD {hotkey.upper()} TO TALK", "listening": "LISTENING...",
            "thinking": "THINKING...", "speaking": "SPEAKING..."}.get(state, "")


class _Reveal(QGraphicsEffect):
    """Shows the panel through a rounded window that grows out of the orb.

    The panel keeps its full-screen size throughout, so no text is re-wrapped during the animation."""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.progress = 1.0
        self.origin = QRectF()

    def draw(self, p) -> None:
        t, a, b = self.progress, self.origin, self.boundingRect()
        mix = lambda x, y: x + (y - x) * t
        r = QRectF(mix(a.x(), b.x()), mix(a.y(), b.y()), mix(a.width(), b.width()), mix(a.height(), b.height()))
        radius = min(r.width(), r.height()) / 2.0 * (1.0 - t)
        path = QPainterPath()
        path.addRoundedRect(r, radius, radius)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setClipPath(path)
        p.setOpacity(min(1.0, t * 2.2))
        p.drawPixmap(0, 0, self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates))
        p.restore()


class MainWindow(QMainWindow):
    sig_text = Signal(str)

    def __init__(self, level_source: Callable[[], float], fps: int = 30, hotkey: str = "F8", quality: str = "auto") -> None:
        super().__init__()
        self.hotkey = hotkey or "F8"
        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(QSize(480, 480))
        self.resize(1100, 760)
        self.setStyleSheet(STYLE)
        self._orb_diameter = 430
        self._expanded = False
        self._last_state = "idle"
        self._orb_target = self._orb_diameter
        self._pinch_open = False

        root = QWidget(self); root.setObjectName("root"); self.setCentralWidget(root)
        self.root = root
        self.globe = GlobeWidget(root, fps=fps, quality=quality, transparent=True)
        self.globe.level_source = level_source
        self.globe.set_state("idle")

        self.transcript = QLabel("", root); self.transcript.setObjectName("transcript")
        self.transcript.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.transcript.setWordWrap(True); self.transcript.setMaximumWidth(820); self.transcript.hide()
        self.hint = QLabel(status_for("idle", self.hotkey), root); self.hint.setObjectName("hint")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.hide()

        # Command deck: a live rail on the left (status + one-tap actions), the conversation on the right.
        self.expanded_panel = QFrame(root); self.expanded_panel.setObjectName("expanded")
        shell = QHBoxLayout(self.expanded_panel); shell.setContentsMargins(28, 26, 28, 26); shell.setSpacing(24)

        self.rail = QFrame(); self.rail.setObjectName("rail"); self.rail.setFixedWidth(300)
        rail = QVBoxLayout(self.rail); rail.setContentsMargins(18, 18, 18, 18); rail.setSpacing(8)
        self.mini = GlobeWidget(fps=30, quality=quality, transparent=True); self.mini.setFixedSize(220, 220)
        self.mini.level_source = level_source
        rail.addWidget(self.mini, 0, Qt.AlignmentFlag.AlignHCenter)
        self.panel_title = QLabel("MAVI"); self.panel_title.setObjectName("paneltitle")
        self.panel_state = QLabel("Ready"); self.panel_state.setObjectName("panelstate")
        for lab in (self.panel_title, self.panel_state):
            lab.setAlignment(Qt.AlignmentFlag.AlignHCenter); rail.addWidget(lab)
        cap = QLabel("QUICK ACTIONS"); cap.setObjectName("railcap"); rail.addSpacing(10); rail.addWidget(cap)
        grid = QGridLayout(); grid.setSpacing(8)
        for i, (label, cmd) in enumerate((
                ("Read screen", "what's on my screen?"), ("Next tab", "go ahead one tab"),
                ("Previous tab", "go back one tab"), ("Switch window", "go to this window"),
                ("Play / pause", "pause the video"), ("Full screen", "full screen"),
                ("Show desktop", "show desktop"), ("Page top", "go to the top of the page"))):
            tile = QPushButton(label); tile.setObjectName("tile"); tile.setCursor(Qt.CursorShape.PointingHandCursor)
            tile.clicked.connect(lambda _=False, c=cmd: self.sig_text.emit(c))
            grid.addWidget(tile, i // 2, i % 2)
        rail.addLayout(grid); rail.addStretch(1)
        self.btn_settings = QPushButton("Settings"); self.btn_memory = QPushButton("Memory")
        self.btn_clear = QPushButton("New chat"); self.btn_hide = QPushButton("Hide")
        self.btn_close = QPushButton("Back to orb"); self.btn_close.setObjectName("send")
        self.btn_close.clicked.connect(lambda: self.set_expanded(False))
        foot = QGridLayout(); foot.setSpacing(8)
        foot.addWidget(self.btn_settings, 0, 0); foot.addWidget(self.btn_memory, 0, 1)
        foot.addWidget(self.btn_clear, 1, 0); foot.addWidget(self.btn_hide, 1, 1)
        rail.addLayout(foot); rail.addWidget(self.btn_close)
        shell.addWidget(self.rail)

        column = QWidget(); column.setMaximumWidth(900)
        panel = QVBoxLayout(column); panel.setContentsMargins(0, 0, 0, 0); panel.setSpacing(12)
        head = QLabel("Conversation"); head.setObjectName("head"); panel.addWidget(head)
        self.response = ChatView(); panel.addWidget(self.response, 1)
        self.response.edit_requested.connect(self._edit_message)
        self.activity = QLabel(""); self.activity.setObjectName("activity"); self.activity.hide(); panel.addWidget(self.activity)
        self._dots = 0
        self._dot_timer = QTimer(self); self._dot_timer.timeout.connect(self._tick_activity); self._dot_timer.setInterval(380)
        self.chips = QWidget(); chips = QHBoxLayout(self.chips); chips.setContentsMargins(0, 0, 0, 0)
        for text in ("What’s on my screen?", "Play the first video on my screen", "Open YouTube", "Set a timer for 10 minutes"):
            chip = QPushButton(text); chip.setObjectName("chip")
            chip.clicked.connect(lambda _=False, t=text: self._edit_message(t))
            chips.addWidget(chip)
        chips.addStretch(1); panel.addWidget(self.chips)
        row = QHBoxLayout(); self.input = QLineEdit(); self.input.setPlaceholderText("Ask MAVI, or tell it what to do...")
        self.input.setCompleter(QCompleter(["what's on my screen?", "play the first video on my screen", "click on the sign in button",
                                            "go ahead one tab", "go back one tab", "go to this window", "pause the video",
                                            "next video", "full screen", "show desktop", "open youtube", "set a timer for 10 minutes",
                                            "take a screenshot", "volume up", "volume down"], self.input))
        self.input.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.input.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.btn_send = QPushButton("Send"); self.btn_send.setObjectName("send")
        row.addWidget(self.input, 1); row.addWidget(self.btn_send); panel.addLayout(row)
        shell.addWidget(column, 1)
        self.expanded_panel.hide()

        self._reveal = _Reveal(self.expanded_panel)
        self._reveal.setEnabled(False)
        self.expanded_panel.setGraphicsEffect(self._reveal)
        self._panel_anim = QVariantAnimation(self)
        self._panel_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._panel_anim.valueChanged.connect(self._on_reveal)
        self._panel_anim.finished.connect(self._reveal_done)

        # pinch resizing: ease towards the camera's latest value instead of jumping to it
        self._orb_clock = QElapsedTimer()
        self._orb_timer = QTimer(self)
        self._orb_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._orb_timer.timeout.connect(self._ease_orb)

        self._caption_fx = QGraphicsOpacityEffect(self.transcript)
        self._caption_fx.setEnabled(False)
        self.transcript.setGraphicsEffect(self._caption_fx)
        self._caption_anim = QVariantAnimation(self)
        self._caption_anim.setDuration(220)
        self._caption_anim.setStartValue(0.0)
        self._caption_anim.setEndValue(1.0)
        self._caption_anim.valueChanged.connect(lambda v: self._caption_fx.setOpacity(float(v)))
        self._caption_anim.finished.connect(lambda: self._caption_fx.setEnabled(False))

        # Compatibility controls remain available to existing app wiring, but no clutter is shown in orb-only mode.
        self.btn_type = QPushButton("Type", root); self.btn_exit = QPushButton("Exit", root)
        self.btn_type.hide(); self.btn_exit.hide()
        self.input.returnPressed.connect(self._send); self.btn_send.clicked.connect(self._send)
        self.btn_type.clicked.connect(self.toggle_input)
        self.btn_hide.clicked.connect(self.hide); self.btn_clear.clicked.connect(self.clear_chat)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.expand_for_text)
        QShortcut(QKeySequence("Escape"), self, activated=self.collapse_or_hide)
        self.set_state("idle")

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._layout_scene()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._layout_scene()

    def _layout_scene(self) -> None:
        if not hasattr(self, "root"):
            return
        w, h = self.root.width(), self.root.height()
        fit = max(260, min(w - 24, h - 100))
        d = int(self._orb_diameter if self._orb_diameter > 430 else min(self._orb_diameter, fit)) & ~1     # even: no wobble
        self.globe.setGeometry((w-d)//2, (h-d)//2 - 18, d, d)
        self._layout_caption()
        self.hint.setGeometry(20, h-43, w-40, 22)
        self.expanded_panel.setGeometry(self.root.rect())
        self.rail.setVisible(w >= 980)                      # narrow windows: conversation only

    def _layout_caption(self) -> None:
        w, h = self.root.width(), self.root.height()
        width = max(100, min(820, w - 40))
        height = max(44, min(160, self.transcript.heightForWidth(width)))         # long answers wrap instead of being cut
        self.transcript.setGeometry((w - width)//2, h - 53 - height, width, height)

    def set_orb_scale(self, radius: float, mode: str = "") -> None:
        """Map the hand controller's radius (35..150) to a smooth on-screen orb diameter."""
        r = max(35.0, min(150.0, float(radius)))
        full = max(600.0, 1.3 * min(self.root.width(), self.root.height()))      # past the screen edges
        grow = (r - 82.0) / (132.0 - 82.0)
        self._orb_target = 430 + (full - 430) * min(1.0, grow) if grow > 0 else max(300.0, 430 + (r - 82.0) * 2.8)
        if not self._orb_timer.isActive() and self._orb_target != self._orb_diameter:
            self._orb_clock.start()
            self._orb_timer.start(16)
        # Act only when a pinch crosses a threshold, so idle camera updates never close a chat opened by keyboard.
        if r >= 132:
            if not self._pinch_open:
                self._pinch_open = True
                self.set_expanded(True)
        elif r <= 112:
            if self._pinch_open or (mode == "resizing" and r <= 72):
                self._pinch_open = False
                self.set_expanded(False)

    def _ease_orb(self) -> None:
        dt = min(0.1, self._orb_clock.restart() / 1000.0)
        self._orb_diameter += (self._orb_target - self._orb_diameter) * (1.0 - math.exp(-dt / 0.09))
        if abs(self._orb_target - self._orb_diameter) < 1.0:
            self._orb_diameter = self._orb_target
            self._orb_timer.stop()
        self._layout_scene()

    def set_expanded(self, on: bool) -> None:
        """Open the conversation out of the orb, or fold it back. Reversible at any point."""
        on = bool(on)
        if self._expanded == on:
            return
        self._expanded = on
        start = self._reveal.progress if self._reveal.isEnabled() else (0.0 if on else 1.0)
        self._panel_anim.stop()
        self.globe.show()
        side = min(self.globe.width(), 0.8 * min(self.root.width(), self.root.height()))
        self._reveal.origin = QRectF((self.root.width() - side) / 2, (self.root.height() - side) / 2, side, side)
        self._reveal.progress = start
        self._reveal.setEnabled(True)
        self.expanded_panel.setGeometry(self.root.rect())
        self.expanded_panel.show()
        self.expanded_panel.raise_()
        end = 1.0 if on else 0.0
        self._panel_anim.setStartValue(float(start))
        self._panel_anim.setEndValue(end)
        self._panel_anim.setDuration(max(120, int((420 if on else 320) * abs(end - start))))
        self._panel_anim.start()
        if on:
            self.input.setFocus(Qt.FocusReason.OtherFocusReason)       # type straight away, no waiting

    def _on_reveal(self, value) -> None:
        self._reveal.progress = float(value)
        self._reveal.update()

    def _reveal_done(self) -> None:
        self._reveal.setEnabled(False)
        if self._expanded:
            self.globe.hide()                                          # fully covered: stop painting it
        else:
            self.expanded_panel.hide()

    def expand_for_text(self) -> None:
        self.set_expanded(True)

    def collapse_or_hide(self) -> None:
        if self._expanded: self.set_expanded(False)
        else: self.hide()

    def toggle_input(self) -> None:
        self.set_expanded(not self._expanded)
        if self._expanded: self.input.setFocus()

    def _tick_activity(self) -> None:
        self._dots = (self._dots + 1) % 4
        self.activity.setText("●  " + self._activity_word + "." * self._dots)

    def _edit_message(self, text: str) -> None:
        """Put text in the input box to change before sending."""
        self.input.setText(text)
        self.input.setFocus()
        self.input.setCursorPosition(len(text))

    def mouseDoubleClickEvent(self, e) -> None:
        if not self._expanded:
            self.set_expanded(True)

    def _send(self) -> None:
        t = self.input.text().strip()
        if t:
            self.input.clear(); self.sig_text.emit(t)

    def set_state(self, state: str) -> None:
        self._last_state = state
        self.globe.set_state(state)
        self.mini.set_state(state)
        self.panel_state.setText("Ready" if state == "idle" else state.capitalize())
        self._activity_word = {"listening": "Listening", "thinking": "Thinking", "speaking": "Speaking"}.get(state, "")
        if self._activity_word:
            self._dots = 0; self._tick_activity(); self.activity.show(); self._dot_timer.start()
        else:
            self.activity.hide(); self._dot_timer.stop()
        self.hint.setText(status_for(state, self.hotkey))
        self.hint.setVisible(state != "idle")

    def set_status(self, text: str) -> None:
        value = (text or "")[:100].upper()
        self.hint.setText(value)
        self.hint.setVisible(bool(value) and value != status_for("idle", self.hotkey).upper())

    def show_message(self, kind: str, text: str) -> None:
        if not text or not text.strip(): return
        if kind == "user":
            self.transcript.setText("“" + text.strip() + "”")
            self._show_caption()
        elif kind in ("mavi", "error"):
            self.transcript.setText(text.strip())
            self._show_caption()
        # Always retain the turn in the embedded history, even while the panel is collapsed.
        self.response.add_message(kind, text)
        if kind in ("user", "mavi"):
            self.chips.hide()

    def _show_caption(self) -> None:
        self._caption_anim.stop()
        self._caption_fx.setOpacity(0.0)
        self._caption_fx.setEnabled(True)
        self.transcript.show()
        self._layout_caption()
        self._caption_anim.start()

    def load_history(self, turns: Iterable[Any]) -> None:
        turns = list(turns)
        if not turns: return
        self.response.add_divider("EARLIER CONVERSATION")
        for t in turns:
            self.response.add_message("user" if t.role == "user" else "mavi", t.text, ts=t.ts)
        self.response.add_divider("NOW")
        self.chips.hide()

    def clear_chat(self) -> None:
        self.response.clear_messages(); self.chips.show(); self.transcript.clear(); self.transcript.hide()

    def closeEvent(self, e) -> None:
        e.ignore(); self.hide()
