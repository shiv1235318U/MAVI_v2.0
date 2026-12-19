# -*- coding: utf-8 -*-
"""Prevent duplicate instances: a named Windows mutex (fallback: an exclusive lock file elsewhere)."""
from __future__ import annotations

import os
import tempfile

from .common import IS_WINDOWS


class SingleInstance:
    def __init__(self, name: str = "MAVI-AI-ASSISTANT-SINGLETON") -> None:
        self.name = name
        self._handle = None
        self._fh = None

    def acquire(self) -> bool:
        if IS_WINDOWS:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.CreateMutexW.restype = ctypes.c_void_p
            self._handle = k32.CreateMutexW(None, False, "Local\\" + self.name)
            return k32.GetLastError() != 183            # ERROR_ALREADY_EXISTS
        import fcntl
        self._fh = open(os.path.join(tempfile.gettempdir(), self.name + ".lock"), "w")
        try:
            fcntl.flock(self._fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def release(self) -> None:
        if IS_WINDOWS and self._handle:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self._handle))
        if self._fh:
            self._fh.close()
        self._handle = self._fh = None
