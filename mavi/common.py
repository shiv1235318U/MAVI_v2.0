# -*- coding: utf-8 -*-
"""Shared infrastructure for MAVI: optional dependencies, errors, paths, settings, logging.

Every other module imports from here, so nothing in this file may import the rest of MAVI.
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import re
import sys
import threading
import traceback
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Optional

IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    import winreg
    import winsound
else:  # lets the pure-Python logic be imported and tested on any OS
    winreg = None  # type: ignore
    winsound = None  # type: ignore

APP_TITLE = "MAVI AI ASSISTANT"
APP_NAME = "MAVI"
VERSION = "2.0.0"

# --------------------------------------------------------------------------
# Optional third-party packages. MAVI still starts if some are missing and says
# exactly what to install when a feature needs them.
# --------------------------------------------------------------------------
MISSING: dict[str, str] = {}


def _optional(module_name: str, pip_name: Optional[str] = None):
    try:
        return importlib.import_module(module_name)
    except Exception:
        MISSING[module_name] = pip_name or module_name
        return None


requests = _optional("requests")
numpy = _optional("numpy")
edge_tts = _optional("edge_tts", "edge-tts")          # optional: natural online voice
miniaudio = _optional("miniaudio")                    # optional: decodes the online voice
sounddevice = _optional("sounddevice")
pyautogui = _optional("pyautogui")
pyperclip = _optional("pyperclip")
pyttsx3 = _optional("pyttsx3")
sr = _optional("speech_recognition", "SpeechRecognition")
mss = _optional("mss")
PILImage = _optional("PIL.Image", "pillow")
PILImageOps = _optional("PIL.ImageOps", "pillow")
PILImageStat = _optional("PIL.ImageStat", "pillow")
PILImageDraw = _optional("PIL.ImageDraw", "pillow")
PILImageGrab = _optional("PIL.ImageGrab", "pillow")
pytesseract = _optional("pytesseract")
pycaw_mod = _optional("pycaw.pycaw", "pycaw")
comtypes = _optional("comtypes")
sbc = _optional("screen_brightness_control", "screen-brightness-control")
keyring = _optional("keyring")

def _data_dir() -> Path:
    override = os.environ.get("MAVI_DATA_DIR")      # used by the tests
    if override:
        return Path(override)
    # same folder as the original MAVI, so existing settings.json / alarms carry over
    return Path(os.environ.get("APPDATA") or (Path.home() / ".mavi")) / "MAVI"


DATA_DIR = _data_dir()
log = logging.getLogger("mavi")


class MaviError(Exception):
    """An error whose message is safe and useful to show to the user."""


def need(module: Any, feature: str, pip_name: str) -> Any:
    if module is None:
        raise MaviError(f"{feature} needs the Python package '{pip_name}'. "
                        f"Install it with:  pip install {pip_name}")
    return module


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
def _env_bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


class Config:
    """Settings. Secrets are never written to settings.json: the API key comes from the
    OPENROUTER_API_KEY environment variable, the Windows Credential Manager (if the optional
    'keyring' package is installed and the user opted in), or memory only."""

    PERSISTED = (
        "openrouter_model", "vision_model", "ollama_model", "ollama_vision_model",
        "speech_rate", "tts_enabled", "wake_enabled", "confirm_cloud", "language",
        "language_fallback", "tesseract_cmd", "ocr_lang", "ptt_key", "ptt_fallback_key",
        "swallow_ptt", "stt_engine", "whisper_model", "voice_id", "autostart_hint",
        "start_hidden", "trust_follow", "trusted_recipients", "projects_root", "extra_allowed_dirs",
        "browser_channel", "browser_headless", "social_daily_limit", "social_min_gap_s",
        "planner_use_llm", "allow_cloud_screenshots", "remember_key", "overlay_enabled",
        "globe_fps", "voice_input_consent", "sms_provider", "prefer_vscode", "default_country_code",
        "own_browser_only", "youtube_in_own_browser", "chrome_profile",
        "memory_enabled", "memory_days", "memory_summarize", "voice_engine", "voice_name", "online_voice_consent", "overlay_captions", "globe_quality", "overlay_size", "gesture_camera", "gesture_preview", "gesture_model_path", "gesture_enabled",
    )

    def __init__(self, load: bool = True) -> None:
        self.api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        self.openrouter_model = os.environ.get("MAVI_MODEL", "openrouter/auto")
        self.vision_model = os.environ.get("MAVI_VISION_MODEL", "")
        self.ollama_model = os.environ.get("MAVI_OLLAMA_MODEL", "")
        self.ollama_vision_model = os.environ.get("MAVI_OLLAMA_VISION_MODEL", "")
        host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").strip()
        if "://" not in host:
            host = "http://" + host
        self.ollama_host = host.replace("0.0.0.0", "localhost").rstrip("/")
        # speech
        self.language = os.environ.get("MAVI_LANG", "en-IN")        # en-IN copes best with Hinglish
        self.language_fallback = os.environ.get("MAVI_LANG_FALLBACK", "hi-IN")
        self.stt_engine = "google"                                   # "google" | "whisper"
        self.whisper_model = "tiny"
        self.speech_rate = 172
        self.voice_id = ""
        self.tts_enabled = True
        self.wake_enabled = _env_bool("MAVI_WAKE", True)
        self.voice_input_consent = False
        # push-to-talk
        self.ptt_key = "f8"
        self.ptt_fallback_key = "ctrl+alt+space"
        self.swallow_ptt = False            # True = the focused app never sees F8
        self.overlay_enabled = True
        self.globe_fps = 60
        self.globe_quality = "auto"        # "auto" (sharpest the PC can afford) | "ultra" (always full resolution) | "performance"
        self.overlay_size = 132            # px (logical) of the floating orbit
        # Webcam hand-gesture controller. Enabled by default; can be switched off in Settings.
        self.gesture_enabled = True
        self.gesture_camera = 0  # DroidCam phone front camera commonly appears as OpenCV index 0
        self.gesture_preview = True
        self.gesture_model_path = ""
        # privacy / safety
        self.confirm_cloud = True
        self.allow_cloud_screenshots = True
        self.trust_follow = False           # follow/unfollow without asking (off by default)
        self.trusted_recipients: list = []  # recipients that may be messaged without asking
        self.social_daily_limit = 15
        self.social_min_gap_s = 8
        # OCR / vision
        self.tesseract_cmd = os.environ.get("TESSERACT_CMD", "")
        self.ocr_lang = "eng"
        try:
            self.ocr_psm = int(os.environ.get("MAVI_OCR_PSM", "3"))
        except ValueError:
            self.ocr_psm = 3
        # projects / browser / misc
        self.projects_root = ""            # blank = the real Windows Desktop
        self.extra_allowed_dirs: list = []
        self.browser_channel = "chrome"    # "chrome" | "msedge" | "chromium"
        self.browser_headless = False
        # YouTube: True = play in the user's OWN, signed-in Chrome (recommended). False = MAVI's automation browser
        # (a separate profile; Google does not allow sign-in inside automated browsers).
        self.youtube_in_own_browser = True
        # Master switch: True = MAVI NEVER starts its own automation browser. Everything opens in the user's own Chrome.
        # MAVI can then open pages but cannot click or read them (no follow/unfollow, no sending, no status checks).
        self.own_browser_only = True
        # Conversation memory (stored on this PC only): MAVI remembers what you talked about, across restarts.
        self.memory_enabled = True
        self.memory_days = 365             # how long turns are kept
        self.memory_summarize = True       # fold old turns into a short summary using your AI provider
        # Voice: MAVI speaks with a woman's voice. "auto" = natural online neural voice if you allowed it, else a female Windows voice.
        self.voice_engine = "auto"         # "auto" | "natural" (online) | "offline" (Windows voices only)
        self.voice_name = "en-IN-NeerjaNeural"
        self.online_voice_consent = None   # None = ask once, True/False = the answer (spoken text is sent to Microsoft when True)
        self.overlay_captions = True       # show what MAVI heard / is saying under the floating orbit
        self.chrome_profile = ""           # "" = Chrome's last-used profile; or a folder name such as "Default" / "Profile 1"
        self.prefer_vscode = True
        self.planner_use_llm = True
        self.sms_provider = ""             # "" | "twilio"
        self.default_country_code = "+91"  # prepended to 10-digit phone numbers
        self.start_hidden = False
        self.autostart_hint = False
        self.remember_key = False
        self.max_tokens = 700
        self.history_turns = 16
        if load:
            self.load()
            self._load_key_from_keyring()

    # -- persistence
    def load(self) -> None:
        try:
            data = json.loads((DATA_DIR / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for key in self.PERSISTED:
            if key in data and hasattr(self, key):
                cur = getattr(self, key)
                val = data[key]
                if cur is None or isinstance(val, type(cur)) or (isinstance(cur, float) and isinstance(val, int)):
                    setattr(self, key, val)

    def save(self) -> None:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            data = {k: getattr(self, k) for k in self.PERSISTED}
            (DATA_DIR / "settings.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("Could not save settings: %s", exc)

    # -- API key handling (never in settings.json)
    def _load_key_from_keyring(self) -> None:
        if self.api_key or not self.remember_key or keyring is None:
            return
        try:
            self.api_key = (keyring.get_password("MAVI", "openrouter") or "").strip()
        except Exception:
            log.warning("keyring read failed")

    def set_api_key(self, key: str, remember: bool) -> None:
        self.api_key = key.strip()
        self.remember_key = bool(remember and keyring is not None)
        if keyring is not None:
            try:
                if self.remember_key and self.api_key:
                    keyring.set_password("MAVI", "openrouter", self.api_key)
                else:
                    keyring.delete_password("MAVI", "openrouter")
            except Exception:
                pass
        self.save()


# --------------------------------------------------------------------------
# Logging: secrets redacted everywhere, including tracebacks
# --------------------------------------------------------------------------
_SECRET_PAT = re.compile(r"(sk-[\w\-]{8,}|Bearer\s+[\w\-.]+|(?i:api[_-]?key|token|password|passwd|secret|auth_token)"
                         r"\s*[=:]\s*['\"]?[^\s'\"]{6,})")


def redact(text: str, extra_secret: str = "") -> str:
    if extra_secret:
        text = text.replace(extra_secret, "[REDACTED]")
    return _SECRET_PAT.sub("[REDACTED]", text)


class RedactingFormatter(logging.Formatter):
    def __init__(self, secret_getter: Callable[[], str]) -> None:
        super().__init__("%(asctime)s %(levelname)s [%(threadName)s] %(message)s")
        self._get = secret_getter

    def format(self, record: logging.LogRecord) -> str:   # redacts message AND traceback text
        try:
            secret = self._get()
        except Exception:
            secret = ""
        return redact(super().format(record), secret)


def setup_logging(secret_getter: Callable[[], str] = lambda: "", level: int = logging.INFO) -> None:
    log.setLevel(level)
    if log.handlers:
        return
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(DATA_DIR / "mavi.log", maxBytes=1_000_000,
                                                       backupCount=3, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter(secret_getter))
    log.addHandler(handler)


def log_failure(where: str, exc: BaseException) -> str:
    """Write a full (redacted) traceback to the log and return a short id the user can search for."""
    err_id = "E-" + uuid.uuid4().hex[:6].upper()
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log.error("%s failed [%s]: %s: %s\n%s", where, err_id, type(exc).__name__, exc, tb)
    return err_id


def friendly_error(where: str, exc: BaseException) -> str:
    """Concise message for the UI; the full traceback goes only to the log."""
    if isinstance(exc, MaviError):
        return str(exc)
    err_id = log_failure(where, exc)
    return f"That failed unexpectedly ({type(exc).__name__}) while {where}. Log id {err_id}."


def run_thread(fn: Callable, *args: Any, name: str = "mavi-worker") -> threading.Thread:
    t = threading.Thread(target=fn, args=args, name=name, daemon=True)
    t.start()
    return t
