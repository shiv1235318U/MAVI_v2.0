# -*- coding: utf-8 -*-
"""Windows desktop control: windows, apps, volume, scrolling, keyboard/mouse, power.
(Original MAVI code; only the GUI hooks changed from Tk to the toolkit-neutral core.)"""
from __future__ import annotations

import ctypes
import difflib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .common import (APP_TITLE, IS_WINDOWS, MaviError, comtypes, log, need, pyautogui, pycaw_mod,
                     pyperclip, sbc, winreg)

# --------------------------------------------------------------------------
# Win32 helpers (window enumeration/focus via ctypes - no extra dependencies)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    exe: str
    pid: int
    rect: tuple


WINDOW_ALIASES = {"vs code": "visual studio code", "vscode": "visual studio code",
                  "code": "visual studio code", "file explorer": "explorer", "files": "explorer",
                  "google chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge",
                  "word": "winword", "powerpoint": "powerpnt", "terminal": "windowsterminal"}
BROWSER_EXES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}


class Win32:
    def __init__(self) -> None:
        if not IS_WINDOWS:
            raise MaviError("Desktop control only works on Windows 10/11.")
        from ctypes import wintypes
        self.wt = wintypes
        u = self.u = ctypes.windll.user32
        k = self.k = ctypes.windll.kernel32
        self._enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.GetForegroundWindow.restype = wintypes.HWND
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.EnumWindows.argtypes = [self._enum_proc, wintypes.LPARAM]
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]

    def _exe_of(self, pid: int) -> str:
        h = self.k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(520)
            size = self.wt.DWORD(520)
            if self.k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
        finally:
            self.k.CloseHandle(h)
        return ""

    def _cloaked(self, hwnd: int) -> bool:
        try:
            val = self.wt.DWORD(0)
            ctypes.windll.dwmapi.DwmGetWindowAttribute(self.wt.HWND(hwnd), 14, ctypes.byref(val), ctypes.sizeof(val))
            return bool(val.value)
        except Exception:
            return False

    def _info(self, hwnd: int, strict: bool = True) -> Optional[WindowInfo]:
        u = self.u
        if strict and (not u.IsWindowVisible(hwnd) or self._cloaked(hwnd)
                       or (u.GetWindowLongW(hwnd, -20) & 0x80)):   # WS_EX_TOOLWINDOW
            return None
        n = u.GetWindowTextLengthW(hwnd)
        if n == 0:
            return None
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value == "Program Manager":
            return None
        rect = self.wt.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rect))
        pid = self.wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return WindowInfo(int(hwnd), buf.value, self._exe_of(pid.value), pid.value,
                          (rect.left, rect.top, rect.right, rect.bottom))

    def list_windows(self) -> list[WindowInfo]:
        found: list[WindowInfo] = []

        def cb(hwnd, _lparam):
            try:
                info = self._info(hwnd)
                if info:
                    found.append(info)
            except Exception:
                pass
            return True

        self.u.EnumWindows(self._enum_proc(cb), 0)
        return found          # EnumWindows order = top of the z-order first

    def foreground(self) -> Optional[WindowInfo]:
        hwnd = self.u.GetForegroundWindow()
        return self._info(hwnd, strict=False) if hwnd else None

    def find(self, query: str, include_self: bool = False) -> Optional[WindowInfo]:
        q = query.lower().strip()
        q = WINDOW_ALIASES.get(q, q)
        best, best_score = None, 0
        for w in self.list_windows():
            if not include_self and w.title.startswith(APP_TITLE):
                continue
            t = w.title.lower()
            stem = w.exe[:-4] if w.exe.endswith(".exe") else w.exe
            if t == q:
                s = 100
            elif stem == q:
                s = 95
            elif t.startswith(q):
                s = 80
            elif re.search(r"\b" + re.escape(q) + r"\b", t):
                s = 60
            elif q in t:
                s = 50
            elif q and q in stem:
                s = 40
            else:
                s = 0
            if s > best_score:
                best, best_score = w, s
        return best

    def focus(self, hwnd: int) -> bool:
        if self.u.IsIconic(hwnd):
            self.u.ShowWindow(hwnd, 9)          # SW_RESTORE
        self.u.keybd_event(0x12, 0, 0, 0)       # tap ALT so Windows allows the focus change
        self.u.keybd_event(0x12, 0, 2, 0)
        self.u.SetForegroundWindow(hwnd)
        time.sleep(0.2)
        return int(self.u.GetForegroundWindow() or 0) == hwnd

    def show(self, hwnd: int, cmd: int) -> None:
        self.u.ShowWindow(hwnd, cmd)            # 6 minimize, 3 maximize

    def close(self, hwnd: int) -> None:
        self.u.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE (the app may ask to save)

    def exists(self, hwnd: int) -> bool:
        return any(w.hwnd == hwnd for w in self.list_windows())


# --------------------------------------------------------------------------
# Application discovery and safe launching
# --------------------------------------------------------------------------
DENIED_APPS = {"cmd", "command prompt", "powershell", "windows powershell", "pwsh", "terminal",
               "windows terminal", "regedit", "registry editor", "wscript", "cscript", "mshta",
               "wsl", "bash", "git bash", "run"}

# name -> (kind, target, window-title hint, exe hint)
APP_ALIASES: dict[str, tuple] = {
    "calculator": ("exe", "calc.exe", "Calculator", None),
    "calc": ("exe", "calc.exe", "Calculator", None),
    "notepad": ("exe", "notepad.exe", "Notepad", None),
    "file explorer": ("exe", "explorer.exe", None, None),
    "explorer": ("exe", "explorer.exe", None, None),
    "files": ("exe", "explorer.exe", None, None),
    "settings": ("uri", "ms-settings:", "Settings", None),
    "windows settings": ("uri", "ms-settings:", "Settings", None),
    "paint": ("exe", "mspaint.exe", "Paint", None),
    "task manager": ("exe", "taskmgr.exe", "Task Manager", None),
    "snipping tool": ("exe", "snippingtool.exe", "Snipping Tool", None),
    "control panel": ("exe", "control.exe", "Control Panel", None),
    "word": ("exe", "winword.exe", None, "winword.exe"),
    "excel": ("exe", "excel.exe", None, "excel.exe"),
    "powerpoint": ("exe", "powerpnt.exe", None, "powerpnt.exe"),
    "vs code": ("vscode", "", "Visual Studio Code", None),
    "vscode": ("vscode", "", "Visual Studio Code", None),
    "visual studio code": ("vscode", "", "Visual Studio Code", None),
    "code": ("vscode", "", "Visual Studio Code", None),
    "chrome": ("chrome", "", None, "chrome.exe"),
    "google chrome": ("chrome", "", None, "chrome.exe"),
    "edge": ("exe", "msedge.exe", None, "msedge.exe"),
    "microsoft edge": ("exe", "msedge.exe", None, "msedge.exe"),
    "firefox": ("exe", "firefox.exe", None, "firefox.exe"),
}

SETTINGS_PAGES = {
    "wifi": "ms-settings:network-wifi", "wi-fi": "ms-settings:network-wifi",
    "network": "ms-settings:network", "bluetooth": "ms-settings:bluetooth",
    "display": "ms-settings:display", "screen": "ms-settings:display",
    "sound": "ms-settings:sound", "audio": "ms-settings:sound",
    "notifications": "ms-settings:notifications", "apps": "ms-settings:appsfeatures",
    "update": "ms-settings:windowsupdate", "windows update": "ms-settings:windowsupdate",
    "privacy": "ms-settings:privacy", "microphone": "ms-settings:privacy-microphone",
    "camera": "ms-settings:privacy-webcam", "battery": "ms-settings:batterysaver",
    "power": "ms-settings:powersleep", "storage": "ms-settings:storagesense",
    "personalization": "ms-settings:personalization", "default apps": "ms-settings:defaultapps",
    "mouse": "ms-settings:mousetouchpad", "keyboard": "ms-settings:typing",
    "date": "ms-settings:dateandtime", "time": "ms-settings:dateandtime",
    "about": "ms-settings:about", "accessibility": "ms-settings:easeofaccess",
    "startup": "ms-settings:startupapps",
}


def find_chrome() -> Optional[str]:
    if not IS_WINDOWS:
        return shutil.which("google-chrome") or shutil.which("chrome")
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as k:
                p, _ = winreg.QueryValueEx(k, None)
                if p and Path(p).exists():
                    return str(p)
        except OSError:
            pass
    for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            p = Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if p.exists():
                return str(p)
    return None


def find_vscode() -> Optional[str]:
    for env, sub in (("LOCALAPPDATA", "Programs/Microsoft VS Code/Code.exe"),
                     ("PROGRAMFILES", "Microsoft VS Code/Code.exe"),
                     ("PROGRAMFILES(X86)", "Microsoft VS Code/Code.exe")):
        base = os.environ.get(env)
        if base and (Path(base) / sub).exists():
            return str(Path(base) / sub)
    return None


class StartMenuIndex:
    """Index of installed apps: Start-menu shortcuts plus Store apps (one fixed, read-only
    'Get-StartApps' query - no user text is ever passed to PowerShell)."""

    def __init__(self) -> None:
        self._lnk: dict[str, str] = {}
        self._uwp: dict[str, str] = {}
        self._built = 0.0
        self._lock = threading.Lock()

    def _build(self) -> None:
        lnk: dict[str, str] = {}
        for root in (Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
                     Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"):
            if root.is_dir():
                for p in root.rglob("*.lnk"):
                    name = p.stem.lower()
                    if "uninstall" not in name:
                        lnk.setdefault(name, str(p))
        uwp: dict[str, str] = {}
        try:
            out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                  "Get-StartApps | ConvertTo-Json -Compress"],
                                 capture_output=True, text=True, timeout=25, creationflags=0x08000000)
            data = json.loads(out.stdout or "[]")
            for d in ([data] if isinstance(data, dict) else data):
                n, a = str(d.get("Name", "")).lower(), str(d.get("AppID", ""))
                if n and a and "uninstall" not in n:
                    uwp[n] = a
        except Exception:
            pass
        self._lnk, self._uwp, self._built = lnk, uwp, time.time()

    def lookup(self, query: str) -> Optional[tuple[str, str, str]]:
        with self._lock:
            if time.time() - self._built > 600:
                self._build()
        q = query.lower().strip()
        cands = {**{k: ("lnk", v) for k, v in self._lnk.items()}, **{k: ("uwp", v) for k, v in self._uwp.items()}}
        if q in cands:
            return (q, *cands[q])
        for k in cands:
            if k.startswith(q):
                return (k, *cands[k])
        for k in cands:
            if re.search(r"\b" + re.escape(q) + r"\b", k):
                return (k, *cands[k])
        close = difflib.get_close_matches(q, list(cands), n=1, cutoff=0.78)
        return (close[0], *cands[close[0]]) if close else None


# --------------------------------------------------------------------------
# Audio (volume), scrolling, and general Windows control
# --------------------------------------------------------------------------
class AudioController:
    def __init__(self, app: "Any") -> None:
        self.app = app

    class _Com:
        def __enter__(self):
            comtypes.CoInitialize()

        def __exit__(self, *exc):
            comtypes.CoUninitialize()

    def _endpoint(self):
        need(pycaw_mod, "Precise volume control", "pycaw comtypes")
        dev = pycaw_mod.AudioUtilities.GetSpeakers()
        iface = getattr(dev, "EndpointVolume", None)     # newer pycaw versions
        if iface is None:                                # older pycaw versions
            raw = dev.Activate(pycaw_mod.IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None)
            iface = ctypes.cast(raw, ctypes.POINTER(pycaw_mod.IAudioEndpointVolume))
        return iface

    def get(self) -> Optional[int]:
        if pycaw_mod is None or comtypes is None:
            return None
        try:
            with self._Com():
                return int(round(self._endpoint().GetMasterVolumeLevelScalar() * 100))
        except Exception:
            return None

    def is_muted(self) -> Optional[bool]:
        try:
            with self._Com():
                return bool(self._endpoint().GetMute())
        except Exception:
            return None

    def set(self, percent: int) -> int:
        percent = max(0, min(100, percent))
        if pycaw_mod is not None and comtypes is not None:
            try:
                with self._Com():
                    ep = self._endpoint()
                    if percent > 0 and ep.GetMute():
                        ep.SetMute(0, None)
                    ep.SetMasterVolumeLevelScalar(percent / 100.0, None)
                    return int(round(ep.GetMasterVolumeLevelScalar() * 100))
            except Exception as exc:
                log.warning("pycaw volume failed: %s", type(exc).__name__)
        pg = need(pyautogui, "Volume control", "pyautogui")   # fallback: each media key = 2 %
        pg.press("volumedown", presses=50, interval=0.005)
        pg.press("volumeup", presses=round(percent / 2), interval=0.005)
        return percent

    def change(self, delta: int) -> int:
        cur = self.get()
        if cur is None:
            pg = need(pyautogui, "Volume control", "pyautogui")
            pg.press("volumeup" if delta > 0 else "volumedown", presses=max(1, abs(delta) // 2), interval=0.005)
            return -1
        return self.set(cur + delta)

    def mute(self, state: bool) -> None:
        if pycaw_mod is not None and comtypes is not None:
            try:
                with self._Com():
                    self._endpoint().SetMute(1 if state else 0, None)
                    return
            except Exception as exc:
                log.warning("pycaw mute failed: %s", type(exc).__name__)
        pg = need(pyautogui, "Mute control", "pyautogui")
        cur = self.is_muted()
        if cur is None or cur != state:
            pg.press("volumemute")

    def set_app_volume(self, procs: tuple, percent: int, relative: bool = False) -> int:
        need(pycaw_mod, "Per-app (browser) volume", "pycaw comtypes")
        n = 0
        with self._Com():
            for s in pycaw_mod.AudioUtilities.GetAllSessions():
                p = getattr(s, "Process", None)
                try:
                    pname = p.name().lower() if p else ""
                except Exception:
                    pname = ""
                if pname in procs:
                    vol = s.SimpleAudioVolume
                    cur = vol.GetMasterVolume()
                    new = max(0.0, min(1.0, (cur + percent / 100.0) if relative else percent / 100.0))
                    vol.SetMasterVolume(new, None)
                    n += 1
        return n


class ScrollController:
    """Continuous scrolling in one cancellable thread: start, change direction/speed live, stop."""
    LEVELS = {1: 12, 2: 24, 3: 48, 4: 96, 5: 192}   # wheel units per 50 ms tick (120 = one notch)
    INTERVAL = 0.05
    MAX_SECONDS = 600

    def __init__(self, on_ended: Callable[[str], None]) -> None:
        self._on_ended = on_ended
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.direction = -1          # +1 up, -1 down (pyautogui convention)
        self.level = 3

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def start(self, direction: int, level: Optional[int]) -> None:
        self.direction = direction
        if level:
            self.level = max(1, min(5, level))
        if self.running:
            return
        self._stop = ev = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(ev,), name="mavi-scroll", daemon=True)
        self._thread.start()

    def stop(self) -> bool:
        was = self.running
        self._stop.set()
        return was

    def _loop(self, ev: threading.Event) -> None:
        deadline, reason = time.time() + self.MAX_SECONDS, "stopped"
        try:
            while not ev.wait(self.INTERVAL):
                if time.time() > deadline:
                    reason = "reached the 10-minute safety limit"
                    break
                pyautogui.scroll(self.direction * self.LEVELS[self.level])
        except Exception as exc:
            reason = f"aborted ({type(exc).__name__}; moving the mouse to a screen corner triggers the failsafe)"
        finally:
            ev.set()
            if reason != "stopped":
                self._on_ended(reason)


KEY_ALIASES = {"control": "ctrl", "ctl": "ctrl", "escape": "esc", "return": "enter", "windows": "win",
               "spacebar": "space", "page up": "pageup", "page down": "pagedown", "up arrow": "up",
               "down arrow": "down", "left arrow": "left", "right arrow": "right",
               "caps lock": "capslock", "print screen": "printscreen", "del": "delete", "windows key": "win"}


class WindowsController:
    def __init__(self, app: "Any") -> None:
        self.app = app
        self.w32 = Win32()
        self.audio = AudioController(app)
        self.scroller = ScrollController(lambda why: app.post_chat("MAVI", f"Scrolling stopped: {why}.", "mavi"))
        self.index = StartMenuIndex()
        self.last_launched: Optional[tuple[int, float]] = None
        if pyautogui is not None:
            pyautogui.FAILSAFE = True      # slam the mouse into a screen corner to abort automation
            pyautogui.PAUSE = 0.02

    def _pg(self):
        return need(pyautogui, "Keyboard/mouse control", "pyautogui")

    # ---- focus helpers
    def ensure_target_focus(self) -> WindowInfo:
        """Return the window that should receive keyboard/mouse input (never MAVI itself)."""
        pg = self._pg()
        if self.last_launched and time.time() - self.last_launched[1] < 8:
            hwnd = self.last_launched[0]
            if self.w32.exists(hwnd) and self.w32.focus(hwnd):
                fg = self.w32.foreground()
                if fg:
                    return fg
        fg = self.w32.foreground()
        if fg is None or fg.title.startswith(APP_TITLE):
            pg.hotkey("alt", "tab")
            time.sleep(0.5)
            fg = self.w32.foreground()
            if fg is None or fg.title.startswith(APP_TITLE):
                self.app.hide_main_window()
                time.sleep(0.6)
                fg = self.w32.foreground()
        if fg is None or fg.title.startswith(APP_TITLE):
            raise MaviError("I couldn't find another window to act on. Open or click the target window first.")
        return fg

    def focus_target(self, query: Optional[str] = None) -> WindowInfo:
        if query:
            w = self.w32.find(query)
            if not w:
                raise MaviError(f"I can't find an open window matching '{query}'.")
            if not self.w32.focus(w.hwnd):
                raise MaviError(f"Windows wouldn't let me bring '{w.title}' to the front. Click it once and retry.")
            return self.w32.foreground() or w
        return self.ensure_target_focus()

    def _wait_window(self, title_hint: Optional[str], exe_hint: Optional[str], timeout: float = 7.0):
        end = time.time() + timeout
        while time.time() < end:
            for w in self.w32.list_windows():
                if w.title.startswith(APP_TITLE):
                    continue
                if (title_hint and title_hint.lower() in w.title.lower()) or (exe_hint and w.exe == exe_hint):
                    self.last_launched = (w.hwnd, time.time())
                    return w
            time.sleep(0.3)
        return None

    # ---- applications
    def open_app(self, name: str) -> str:
        q = re.sub(r"^(?:the|my)\s+|\s+(?:app|application|program)$", "", name.lower().strip()).strip()
        if not q:
            raise MaviError("Which application should I open?")
        if q in DENIED_APPS:
            raise MaviError("For safety MAVI doesn't launch command shells or system-level tools. "
                            "Open those yourself if you really need them.")
        spec = APP_ALIASES.get(q)
        if spec:
            kind, target, title_hint, exe_hint = spec
            try:
                if kind == "vscode":
                    path = find_vscode()
                    if not path:
                        raise FileNotFoundError
                    subprocess.Popen([path])
                elif kind == "chrome":
                    path = find_chrome()
                    if not path:
                        raise FileNotFoundError
                    subprocess.Popen([path])
                else:
                    os.startfile(target)  # type: ignore[attr-defined]
                if title_hint or exe_hint:
                    w = self._wait_window(title_hint, exe_hint)
                    return f"Opened {q.title()}." if w else \
                        f"Launched {q.title()}, but I couldn't confirm its window appeared yet."
                return f"Opened {q.title()}."
            except (OSError, AttributeError):
                pass   # not installed at the expected place -> fall through to search
        hit = self.index.lookup(q)
        if not hit:
            raise MaviError(f"I couldn't find an installed application called '{name}'.")
        display, kind, target = hit
        if display in DENIED_APPS or Path(target).stem.lower() in DENIED_APPS:
            raise MaviError("For safety MAVI doesn't launch command shells or system-level tools.")
        try:
            if kind == "lnk":
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + target])
        except OSError as exc:
            raise MaviError(f"Windows refused to start '{display}': {exc}")
        w = self._wait_window(display, None, 8.0)
        return f"Opened {display.title()}." if w else f"Launched {display.title()} (window not confirmed yet)."

    def open_settings(self, page: str) -> str:
        uri = SETTINGS_PAGES[page]
        os.startfile(uri)  # type: ignore[attr-defined]
        return f"Opened Windows Settings > {page}."

    def switch_window(self, name: str) -> str:
        w = self.focus_target(name)
        return f"Switched to '{w.title}'."

    def window_op(self, op: str, name: Optional[str]) -> str:
        w = self.focus_target(name) if not name or name in ("this", "current", "active") else self.w32.find(name)
        if w is None:
            raise MaviError(f"I can't find an open window matching '{name}'.")
        if op == "minimize":
            self.w32.show(w.hwnd, 6)
            return f"Minimized '{w.title}'."
        if op == "maximize":
            self.w32.show(w.hwnd, 3)
            return f"Maximized '{w.title}'."
        self.w32.close(w.hwnd)
        time.sleep(1.2)
        if self.w32.exists(w.hwnd):
            return f"Sent a close request to '{w.title}'. It is still open - it may be asking whether to save."
        return f"Closed '{w.title}'."

    # ---- keyboard / mouse
    def type_text(self, text: str, target: Optional[str] = None) -> str:
        pg = self._pg()
        if target:
            w = self.w32.find(target)
            if w is None:
                self.open_app(target)
                w = self._wait_window(target, None, 8.0) or self.w32.find(target)
            if w is None:
                raise MaviError(f"I couldn't open or find '{target}' to type into.")
            if not self.w32.focus(w.hwnd):
                raise MaviError(f"I couldn't bring '{w.title}' to the front to type.")
            time.sleep(0.3)
            dest = w.title
        else:
            dest = self.ensure_target_focus().title
        gen, i = self.app.cancel_gen, 0
        while i < len(text):
            if self.app.cancel_gen != gen:
                return f"Typing stopped after {i} of {len(text)} characters."
            chunk = text[i:i + 24]
            if chunk.isascii():
                pg.write(chunk, interval=0.008)
            else:
                self._paste(chunk)
            i += 24
        return f"Typed {len(text)} characters into '{dest}'."

    def _paste(self, chunk: str) -> None:
        need(pyperclip, "Typing non-English text", "pyperclip")
        old = pyperclip.paste()
        pyperclip.copy(chunk)
        self._pg().hotkey("ctrl", "v")
        time.sleep(0.12)
        pyperclip.copy(old)

    def press_keys(self, spec: str, times: int = 1) -> str:
        pg = self._pg()
        s = spec.lower().strip()
        for k in sorted(KEY_ALIASES, key=len, reverse=True):
            if " " in k:
                s = s.replace(k, KEY_ALIASES[k])
        s = s.replace(" plus ", "+")
        keys = [KEY_ALIASES.get(p, p) for p in re.split(r"[+\s]+", s) if p and p not in ("key", "button")]
        if not keys or len(keys) > 4:
            raise MaviError("Tell me which key(s) to press, e.g. 'press enter' or 'press ctrl+shift+t'.")
        bad = [k for k in keys if k not in pg.KEYBOARD_KEYS]
        if bad:
            raise MaviError(f"I don't know the key '{bad[0]}'.")
        if set(keys) == {"win", "r"}:
            raise MaviError("MAVI doesn't open the Windows Run dialog (shell access is disabled).")
        self.ensure_target_focus()
        for _ in range(times):
            if len(keys) == 1:
                pg.press(keys[0])
            else:
                pg.hotkey(*keys)
        return f"Pressed {'+'.join(keys)}" + (f" x{times}." if times > 1 else ".")

    SHORTCUTS = {"select all": ("ctrl", "a"), "copy": ("ctrl", "c"), "cut": ("ctrl", "x"),
                 "paste": ("ctrl", "v"), "undo": ("ctrl", "z"), "redo": ("ctrl", "y"), "save": ("ctrl", "s")}

    def shortcut(self, name: str) -> str:
        pg = self._pg()
        w = self.ensure_target_focus()
        pg.hotkey(*self.SHORTCUTS[name])
        return f"Sent {name} to '{w.title}'."

    def _pointer_over_self(self) -> bool:
        me = self.w32.find(APP_TITLE, include_self=True)
        if not me or not me.title.startswith(APP_TITLE):
            return False
        x, y = self._pg().position()
        l, t, r, b = me.rect
        return l <= x <= r and t <= y <= b

    def click(self, kind: str) -> str:
        pg = self._pg()
        if self._pointer_over_self():
            raise MaviError("The mouse pointer is over MAVI. Move it over your target first, or say "
                            "'click at 800 400'.")
        {"left": pg.click, "double": pg.doubleClick, "right": pg.rightClick}[kind]()
        return f"{kind.title()} click done at {tuple(pg.position())}."

    def click_at(self, x: int, y: int, kind: str) -> str:
        pg = self._pg()
        self._check_xy(x, y)
        pg.moveTo(x, y, duration=0.25)
        {"left": pg.click, "double": pg.doubleClick, "right": pg.rightClick}[kind]()
        return f"{kind.title()} click at ({x}, {y})."

    def _check_xy(self, x: int, y: int) -> None:
        w, h = self._pg().size()
        if not (0 <= x < w and 0 <= y < h):
            raise MaviError(f"({x}, {y}) is outside the screen ({w}x{h}).")

    def move_to(self, x: int, y: int) -> str:
        self._check_xy(x, y)
        self._pg().moveTo(x, y, duration=0.25)
        return f"Moved the mouse to ({x}, {y})."

    def move_by(self, direction: str, pixels: int) -> str:
        pg = self._pg()
        dx, dy = {"left": (-pixels, 0), "right": (pixels, 0), "up": (0, -pixels), "down": (0, pixels)}[direction]
        x, y = pg.position()
        w, h = pg.size()
        pg.moveTo(max(1, min(w - 2, x + dx)), max(1, min(h - 2, y + dy)), duration=0.2)
        return f"Moved the mouse {direction} by {pixels} px."

    # ---- scrolling
    def scroll(self, direction: str, speed: Optional[str]) -> str:
        sc = self.scroller
        names = {"very slow": 1, "slow": 2, "normal": 3, "fast": 4, "very fast": 5}
        level: Optional[int] = None
        if speed in names:
            level = names[speed]
        elif speed == "faster":
            level = min(5, sc.level + 1)
        elif speed == "slower":
            level = max(1, sc.level - 1)
        if direction == "reverse":
            d = -sc.direction
        elif direction == "keep":
            d = sc.direction
        else:
            d = 1 if direction == "up" else -1
        if not sc.running:
            self._pg()
            self.prepare_scroll_target()
        sc.start(d, level)
        return (f"Scrolling {'up' if d > 0 else 'down'} (speed {sc.level}/5). "
                "Say 'stop' or press the Stop button to end it; the pointer decides which window scrolls.")

    def prepare_scroll_target(self) -> None:
        pg = self._pg()
        w = self.ensure_target_focus()
        x, y = pg.position()
        l, t, r, b = w.rect
        if not (l <= x <= r and t <= y <= b):
            pg.moveTo((max(l, 0) + min(r, pg.size()[0])) // 2, (max(t, 0) + min(b, pg.size()[1])) // 2, duration=0.2)

    def scroll_step(self, direction: str) -> str:
        self.prepare_scroll_target()
        self._pg().scroll((1 if direction == "up" else -1) * 600)
        return f"Scrolled {direction} a little."

    # ---- system
    def lock(self) -> str:
        if not ctypes.windll.user32.LockWorkStation():
            raise MaviError("Windows refused to lock the session.")
        return "Locking the PC."

    def power(self, kind: str) -> str:
        cmds = {
            "shutdown": ["shutdown", "/s", "/t", "20", "/c", "MAVI: shutting down in 20 seconds. Say 'cancel shutdown' to abort."],
            "restart": ["shutdown", "/r", "/t", "20", "/c", "MAVI: restarting in 20 seconds. Say 'cancel shutdown' to abort."],
            "signout": ["shutdown", "/l"],
            "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
        }
        subprocess.run(cmds[kind], check=False, creationflags=0x08000000)
        return {"shutdown": "Shutting down in 20 seconds - say 'cancel shutdown' to abort.",
                "restart": "Restarting in 20 seconds - say 'cancel shutdown' to abort.",
                "signout": "Signing out.",
                "sleep": "Putting the PC to sleep (if hibernation is enabled Windows may hibernate instead)."}[kind]

    def cancel_power(self) -> str:
        r = subprocess.run(["shutdown", "/a"], capture_output=True, creationflags=0x08000000)
        if r.returncode == 0:
            return "Cancelled the pending shutdown/restart."
        raise MaviError("There is no shutdown or restart in progress.")

    def brightness(self, mode: str, value: int = 0) -> str:
        need(sbc, "Brightness control", "screen-brightness-control")
        try:
            cur = sbc.get_brightness()
            cur = int(cur[0] if isinstance(cur, list) else cur)
            if mode == "show":
                return f"Screen brightness is {cur}%."
            new = max(0, min(100, value if mode == "set" else cur + value))
            sbc.set_brightness(new)
            return f"Brightness set to {new}%."
        except MaviError:
            raise
        except Exception:
            raise MaviError("Brightness control isn't supported on this display (it works on most laptop "
                            "screens and monitors with DDC/CI enabled).")


