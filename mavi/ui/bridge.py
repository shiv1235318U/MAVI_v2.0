# -*- coding: utf-8 -*-
"""Thread-safe bridge between the Qt-free core and the windows."""
from __future__ import annotations

import threading
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal

from ..core import UIBridge


class _Holder:
    def __init__(self) -> None:
        self.event = threading.Event()
        self.value: Any = None


class QtBridge(QObject, UIBridge):
    sig_show = Signal(str, str)
    sig_state = Signal(str)
    sig_status = Signal(str)
    sig_confirm = Signal(str, str, object)
    sig_region = Signal(object, object)
    sig_hide_main = Signal()
    sig_show_main = Signal()
    sig_alarm = Signal(object)
    sig_dismiss_alarms = Signal()
    sig_volume = Signal(int)
    sig_capture = Signal(str)
    sig_notify = Signal(str, str)
    sig_ptt = Signal(str)          # "start" | "stop"

    def __init__(self) -> None:
        QObject.__init__(self)

    def confirm(self, title: str, message: str) -> bool:
        h = _Holder()
        self.sig_confirm.emit(title, message, h)
        if not h.event.wait(180):
            return False                      # no answer = no
        return bool(h.value)

    def show(self, kind: str, text: str) -> None:
        self.sig_show.emit(kind, text)

    def set_state(self, state: str) -> None:
        self.sig_state.emit(state)

    def set_status(self, text: str) -> None:
        self.sig_status.emit(text)

    def pick_region(self, image: Any) -> Optional[tuple]:
        h = _Holder()
        self.sig_region.emit(image, h)
        h.event.wait(120)
        return h.value

    def hide_main(self) -> None:
        self.sig_hide_main.emit()

    def show_main(self) -> None:
        self.sig_show_main.emit()

    def alarm_fired(self, alarm: Any) -> None:
        self.sig_alarm.emit(alarm)

    def dismiss_alarms(self) -> None:
        self.sig_dismiss_alarms.emit()

    def volume_changed(self, percent: Optional[int]) -> None:
        if percent is not None:
            self.sig_volume.emit(int(percent))

    def capture_state(self, state: Optional[str]) -> None:
        self.sig_capture.emit(state or "")

    def notify(self, title: str, text: str) -> None:
        self.sig_notify.emit(title, text)
