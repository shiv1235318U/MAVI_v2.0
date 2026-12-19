# -*- coding: utf-8 -*-
"""Optional start with Windows (HKCU Run key). Off by default; the registry is the single source of truth."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .common import IS_WINDOWS, MaviError, winreg

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "MAVI"


def launch_command(launcher: str = "") -> str:
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    interpreter = str(pyw if pyw.exists() else exe)
    script = launcher or str(Path(__file__).resolve().parent.parent / "mavi_app.py")
    return f'"{interpreter}" "{script}" --background'


def is_enabled() -> bool:
    if not IS_WINDOWS or winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, VALUE)
            return True
    except OSError:
        return False


def set_enabled(enabled: bool, launcher: str = "") -> None:
    if not IS_WINDOWS or winreg is None:
        raise MaviError("Start-with-Windows is only available on Windows.")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, launch_command(launcher))
        else:
            try:
                winreg.DeleteValue(k, VALUE)
            except FileNotFoundError:
                pass
