# -*- coding: utf-8 -*-
"""Global push-to-talk (hold F8).

* ``PushToTalkMachine`` is pure Python (unit-tested): debounces key auto-repeat, matches the primary and the
  fallback combo, and detects "stuck" keys (key-up never delivered, e.g. after a UAC prompt or lock screen).
* ``WindowsHotkeys`` feeds it from a WH_KEYBOARD_LL hook (real key-down AND key-up, works while MAVI is hidden,
  never takes focus) and runs a watchdog that polls GetAsyncKeyState only while recording.
* If the hook cannot be installed, ``RegisterHotKey`` is used in toggle mode (press = start, press again = stop),
  because RegisterHotKey cannot report key-up.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from ..common import IS_WINDOWS, log

VK = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08, "insert": 0x2D, "delete": 0x2E,
      "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "pause": 0x13, "scrolllock": 0x91,
      **{f"f{i}": 0x6F + i for i in range(1, 25)}, **{chr(c): c for c in range(0x30, 0x3A)},
      **{chr(c).lower(): c for c in range(0x41, 0x5B)}}
MODS = {"ctrl": (0x11, 0xA2, 0xA3), "alt": (0x12, 0xA4, 0xA5), "shift": (0x10, 0xA0, 0xA1), "win": (0x5B, 0x5C)}


def parse_combo(spec: str) -> tuple[frozenset, int]:
    parts = [p.strip().lower() for p in (spec or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    key = parts[-1]
    if key not in VK:
        raise ValueError(f"unknown key '{key}'")
    mods = frozenset(parts[:-1])
    bad = [m for m in mods if m not in MODS]
    if bad:
        raise ValueError(f"unknown modifier '{bad[0]}'")
    return mods, VK[key]


DEFAULT_PRIMARY, DEFAULT_FALLBACK = "f8", "ctrl+alt+space"


def resolve_combos(primary: str, fallback: str) -> tuple[list[str], list[str]]:
    """Validate the configured keys. A typo saved in Settings must never stop MAVI from starting: an invalid key
    is replaced by its default and reported. Returns (combos, warnings)."""
    out, warnings = [], []
    for spec, default, what in ((primary, DEFAULT_PRIMARY, "push-to-talk key"), (fallback, DEFAULT_FALLBACK, "fallback key")):
        spec = (spec or "").strip().lower()
        if not spec and what == "fallback key":
            continue                                       # an empty fallback is allowed: simply no fallback combo
        try:
            parse_combo(spec)
            out.append(spec)
        except ValueError as exc:
            warnings.append(f"The {what} '{spec}' is not valid ({exc}); using '{default}' instead. Fix it in Settings > Hotkeys.")
            out.append(default)
    return list(dict.fromkeys(out)), warnings


class PushToTalkMachine:
    """Feed it key events; it answers 'start', 'stop' or None. All timing/key state is injectable for tests.

    Thread-safe: the keyboard-hook thread (``on_key``) and the stuck-key watchdog (``check_stuck``) both change the
    state, so every change happens under a lock and a press is identified by ``serial`` - a stale watchdog can never
    stop (or double-stop) a newer press."""

    def __init__(self, combos: list[str], max_hold: float = 30.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.combos = [parse_combo(c) for c in combos if c]
        self.max_hold, self.clock = max_hold, clock
        self.active: Optional[tuple[frozenset, int]] = None
        self.started = 0.0
        self.serial = 0                                    # increments on every accepted press
        self._lock = threading.Lock()

    def _match(self, vk: int, mods_down: frozenset) -> Optional[tuple[frozenset, int]]:
        for combo in self.combos:
            if combo[1] == vk and combo[0] <= mods_down:
                return combo
        return None

    def on_key(self, kind: str, vk: int, mods_down: frozenset) -> Optional[str]:
        """kind: 'down' | 'up'. Returns (and consumes the event for) 'start' / 'stop' / None."""
        with self._lock:
            if kind == "down":
                if self.active is not None:
                    return None                        # auto-repeat or a second combo: ignore (no duplicate starts)
                combo = self._match(vk, mods_down)
                if combo:
                    self.active, self.started = combo, self.clock()
                    self.serial += 1
                    return "start"
                return None
            if self.active is not None:
                mods, key = self.active
                mod_codes = {c for m in mods for c in MODS[m]}
                if vk == key or vk in mod_codes:          # main key OR a required modifier released -> stop
                    self.active = None
                    return "stop"
            return None

    def matches(self, vk: int, mods_down: frozenset) -> bool:
        with self._lock:
            if self.active and self.active[1] == vk:
                return True
            return self._match(vk, mods_down) is not None

    def is_active(self, serial: Optional[int] = None) -> bool:
        with self._lock:
            return self.active is not None and (serial is None or serial == self.serial)

    def check_stuck(self, key_is_down: Callable[[int], bool], serial: Optional[int] = None) -> Optional[str]:
        """Called by the watchdog while recording. Stops if the physical key is up, or after max_hold seconds.
        ``serial`` pins the check to one press: if that press already ended (or a new one began) nothing happens."""
        with self._lock:
            if self.active is None or (serial is not None and serial != self.serial):
                return None
            key, seen = self.active[1], self.serial
        down = key_is_down(key)                            # OS call made OUTSIDE the lock
        with self._lock:
            if self.active is None or self.serial != seen:   # the real key-up (or a new press) won the race
                return None
            if not down or self.clock() - self.started > self.max_hold:
                self.active = None
                return "stop"
            return None


class WindowsHotkeys:
    """Installs the keyboard hook on its own thread. Call start(); callbacks must be quick and non-blocking."""

    WATCHDOG_GRACE = 0.25       # s: GetAsyncKeyState still reports the OLD state while the low-level hook is running

    def __init__(self, combos: list[str], on_start: Callable[[], None], on_stop: Callable[[], None],
                 swallow: bool = False, on_toggle_mode: Optional[Callable[[], None]] = None,
                 is_recording: Optional[Callable[[], bool]] = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.machine = PushToTalkMachine(combos, clock=clock)
        self.combos = combos
        self.on_start, self.on_stop, self.swallow = on_start, on_stop, swallow
        self.is_recording = is_recording            # toggle mode: lets the key re-sync if recording ended by itself
        self._clock = clock
        self.mode = "off"                           # "hold" | "toggle" | "off"
        self._tid = 0
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._error = ""
        self._watch_stop = threading.Event()
        self._recording_toggle = False
        self._toggle_t0 = 0.0
        self._toggle_timer: Optional[threading.Timer] = None
        self._toggle_lock = threading.Lock()
        self._proc = None

    # ---- win32 helpers
    @staticmethod
    def _async_down(vk: int) -> bool:
        import ctypes
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)

    def _mods_down(self) -> frozenset:
        out = set()
        for name, codes in MODS.items():
            if any(self._async_down(c) for c in codes):
                out.add(name)
        return frozenset(out)

    def start(self) -> tuple[bool, str]:
        if not IS_WINDOWS:
            return False, "Global hotkeys are implemented for Windows only."
        self._watch_stop.clear()
        self._thread = threading.Thread(target=self._hook_thread, name="mavi-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        if self.mode == "hold":
            return True, f"Hold {self.combos[0].upper()} to talk."
        log.warning("keyboard hook unavailable (%s); trying RegisterHotKey toggle mode", self._error)
        self._thread = threading.Thread(target=self._toggle_thread, name="mavi-hotkey-toggle", daemon=True)
        self._ready.clear()
        self._thread.start()
        self._ready.wait(5)
        if self.mode == "toggle":
            return True, f"Press {self.combos[0].upper()} to start talking and again to stop (hold mode isn't available: {self._error})."
        return False, f"Couldn't register {self.combos[0]} - another program may own it. Choose another key in Settings. ({self._error})"

    def stop(self) -> None:
        self._watch_stop.set()
        self._cancel_toggle_timer()
        if self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)    # WM_QUIT
        self.mode = "off"

    # ---- hold mode: low-level keyboard hook
    def _hook_thread(self) -> None:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        WH_KEYBOARD_LL = 13
        LRESULT = ctypes.c_ssize_t

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def proc(nCode, wParam, lParam):
            try:
                if nCode >= 0:
                    k = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    injected = bool(k.flags & 0x10)
                    is_down = wParam in (0x100, 0x104)
                    is_up = wParam in (0x101, 0x105)
                    if not injected and (is_down or is_up):
                        mods = self._mods_down()
                        mine = self.machine.matches(k.vkCode, mods)
                        action = self.machine.on_key("down" if is_down else "up", k.vkCode, mods)
                        if action == "start":
                            self._fire(self.on_start)
                            self._start_watchdog()
                        elif action == "stop":
                            self._fire(self.on_stop)
                        if mine and self.swallow:
                            return 1
            except Exception:
                log.exception("hotkey hook error")
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._proc = HOOKPROC(proc)                         # keep a reference or it gets garbage collected
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        if not hook:
            self._error = f"SetWindowsHookEx failed (error {ctypes.get_last_error() or kernel32.GetLastError()})"
            self._ready.set()
            return
        self._tid = kernel32.GetCurrentThreadId()
        self.mode = "hold"
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hook)
        self.mode = "off"

    def _fire(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            log.exception("hotkey callback failed")

    def _start_watchdog(self) -> None:
        serial = self.machine.serial                        # identifies THIS press; the thread ends when it ends

        def run() -> None:
            # The first poll waits: inside/just after a WH_KEYBOARD_LL callback the key still reads as "up", which
            # would end the recording the instant it began. Polling only happens while a key is held (no idle CPU).
            if self._watch_stop.wait(self.WATCHDOG_GRACE):
                return
            while not self._watch_stop.is_set() and self.machine.is_active(serial):
                if self.machine.check_stuck(self._async_down, serial) == "stop":
                    log.info("push-to-talk: released by watchdog (key-up was missed)")
                    self._fire(self.on_stop)
                    return
                if self._watch_stop.wait(0.06):
                    return
        threading.Thread(target=run, name="mavi-ptt-watchdog", daemon=True).start()

    # ---- toggle mode fallback
    def _toggle_action(self) -> str:
        """'start' or 'stop' for this key press. If the core says recording already ended by itself (microphone error,
        time limit) the flag is re-synced, so the user never has to press twice to get going again."""
        with self._toggle_lock:
            if (self._recording_toggle and self.is_recording is not None and not self.is_recording()
                    and self._clock() - self._toggle_t0 > 1.0):
                self._recording_toggle = False
            return "stop" if self._recording_toggle else "start"

    def _on_toggle_pressed(self) -> None:
        action = self._toggle_action()
        with self._toggle_lock:
            self._recording_toggle = action == "start"
            self._toggle_t0 = self._clock()
        self._cancel_toggle_timer()
        if action == "start":
            self._arm_toggle_timer()
            self._fire(self.on_start)
        else:
            self._fire(self.on_stop)

    def _arm_toggle_timer(self) -> None:
        """Toggle mode has no key-up to miss, but the user may forget to press again: stop after max_hold seconds."""
        t = threading.Timer(self.machine.max_hold, self._toggle_timeout)
        t.daemon = True
        with self._toggle_lock:
            self._toggle_timer = t
        t.start()

    def _cancel_toggle_timer(self) -> None:
        with self._toggle_lock:
            t, self._toggle_timer = self._toggle_timer, None
        if t is not None:
            t.cancel()

    def _toggle_timeout(self) -> None:
        with self._toggle_lock:
            if not self._recording_toggle:
                return
            self._recording_toggle = False
            self._toggle_timer = None
        log.info("push-to-talk (toggle mode): stopped automatically after the maximum recording time")
        self._fire(self.on_stop)

    def _toggle_thread(self) -> None:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        try:
            mods, vk = parse_combo(self.combos[0])
        except ValueError as exc:
            self._error = str(exc)
            self._ready.set()
            return
        flags = 0x4000                                      # MOD_NOREPEAT
        for m, bit in (("alt", 1), ("ctrl", 2), ("shift", 4), ("win", 8)):
            if m in mods:
                flags |= bit
        if not user32.RegisterHotKey(None, 0x4D41, flags, vk):
            self._error = f"RegisterHotKey failed (error {kernel32.GetLastError()}) - the key is probably used by another program"
            self._ready.set()
            return
        self._tid = kernel32.GetCurrentThreadId()
        self.mode = "toggle"
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:                       # WM_HOTKEY
                self._on_toggle_pressed()
        user32.UnregisterHotKey(None, 0x4D41)
        self.mode = "off"
