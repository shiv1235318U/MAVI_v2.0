# -*- coding: utf-8 -*-
"""`python mavi_app.py --diagnose`: checks the environment WITHOUT starting the GUI and prints real results."""
from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path

from . import common
from .common import DATA_DIR, MISSING, Config, IS_WINDOWS


def run() -> str:
    cfg = Config()
    lines: list[str] = []

    def add(status: str, name: str, detail: str = "") -> None:
        lines.append(f"[{status}] {name}" + (f": {detail}" if detail else ""))

    add("OK", "Python", f"{platform.python_version()} on {platform.platform()}")
    add("OK" if IS_WINDOWS else "SKIP", "Windows", "yes" if IS_WINDOWS else "not Windows - tray/hotkey/desktop control are Windows-only")
    try:
        import PySide6
        add("OK", "PySide6", PySide6.__version__)
    except Exception:
        add("FAIL", "PySide6", "pip install PySide6")
    required = {"requests": "core AI calls", "numpy": "audio", "sounddevice": "microphone + playback", "pyttsx3": "voice output",
                "speech_recognition": "speech to text (SpeechRecognition)", "PIL.Image": "screenshots (pillow)",
                "pytesseract": "OCR", "mss": "fast screenshots", "pyautogui": "keyboard/mouse control", "pyperclip": "clipboard"}
    for mod, why in required.items():
        add("FAIL" if mod in MISSING else "OK", f"package {mod}", why if mod in MISSING else "")
    if IS_WINDOWS:
        for mod in ("pycaw.pycaw", "comtypes", "screen_brightness_control"):
            add("OK" if mod not in MISSING else "WARN", f"package {mod}", "volume/brightness control" if mod in MISSING else "")
    try:
        import playwright  # noqa: F401
        add("OK", "Playwright package", "browser automation available")
    except Exception:
        add("WARN", "Playwright package", "pip install playwright  (YouTube/Instagram automation will fall back to simply opening pages)")
    from .projects import find_code, find_python
    add("OK" if find_code() else "WARN", "VS Code", find_code() or "not found - 'open in VS Code' will explain how to install it")
    add("OK" if find_python() else "FAIL", "python.exe for running projects", find_python() or "not found")
    from .voice.stt import MicRecorder
    ok, why = MicRecorder.usable()
    add("OK" if ok else "FAIL", "Microphone", why or "an input device exists")
    from .voice.tts import SoundDevicePlayer, WinsoundPlayer
    add("OK" if (SoundDevicePlayer.usable() or WinsoundPlayer.usable()) else "FAIL", "Audio playback",
        "sounddevice" if SoundDevicePlayer.usable() else ("winsound fallback" if WinsoundPlayer.usable() else "no usable output"))
    from .voice.hotkey import parse_combo
    for k in (cfg.ptt_key, cfg.ptt_fallback_key):
        try:
            parse_combo(k)
            add("OK", f"Hotkey '{k}'", "valid")
        except ValueError as exc:
            add("FAIL", f"Hotkey '{k}'", str(exc))
    from .vision import locate_tesseract, INSTALL_HELP
    t = locate_tesseract(cfg.tesseract_cmd)
    add("OK" if t.found else "FAIL", "Tesseract OCR", f"{t.path} v{t.version}, languages {', '.join(t.langs)}" if t.found else INSTALL_HELP)
    add("OK" if cfg.api_key else "WARN", "OpenRouter API key", "set" if cfg.api_key else "not set (chat answers need a key or an Ollama model)")
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        probe = DATA_DIR / ".write_test"
        probe.write_text("x")
        probe.unlink()
        add("OK", "Data folder", str(DATA_DIR))
    except OSError as exc:
        add("FAIL", "Data folder", f"{DATA_DIR}: {exc}")
    add("OK", "Log file", str(DATA_DIR / "mavi.log"))
    return "\n".join(lines)
