# -*- coding: utf-8 -*-
"""Alarms, timers and reminders (original MAVI code, unchanged in behaviour)."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Callable, Optional

from .common import DATA_DIR, log, winsound
from .textutil import words_to_digits

# --------------------------------------------------------------------------
# Time parsing (alarms, timers, reminders)
# --------------------------------------------------------------------------
class TimeParser:
    _DUR = re.compile(r"(\d+(?:\.\d+)?)\s*-?\s*(hours?|hrs?|minutes?|mins?|seconds?|secs?)\b")

    @staticmethod
    def prep(text: str) -> str:
        t = words_to_digits(text.lower())
        t = re.sub(r"\bhalf an hour\b", "30 minutes", t)
        t = re.sub(r"\ban hour and a half\b", "90 minutes", t)
        t = re.sub(r"\b(?:an|a)\s+(hour|minute|second)\b", r"1 \1", t)
        return re.sub(r"\b([ap])\.\s?m\.?", r"\1m", t)

    @classmethod
    def parse_duration(cls, text: str) -> Optional[int]:
        total, found = 0.0, False
        for m in cls._DUR.finditer(cls.prep(text)):
            total += float(m.group(1)) * {"h": 3600, "m": 60, "s": 1}[m.group(2)[0]]
            found = True
        return int(round(total)) if found else None

    @classmethod
    def parse_clock(cls, text: str, now: Optional[datetime] = None) -> datetime:
        """Absolute local time -> next matching datetime. Raises ValueError if invalid/ambiguous."""
        t = cls.prep(text)
        now = now or datetime.now()
        day_offset = 1 if re.search(r"\btomorrow\b", t) else 0
        hint = None
        if re.search(r"\bmorning\b", t):
            hint = "am"
        if re.search(r"\b(?:evening|afternoon|tonight|night)\b", t):
            hint = "pm"
        if re.search(r"\bnoon\b", t):
            hour, minute = 12, 0
        elif re.search(r"\bmidnight\b", t):
            hour, minute = 0, 0
        else:
            m = re.search(r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", t)
            if not m:
                raise ValueError("I couldn't find a time. Try: 'set an alarm for 7 AM'.")
            hour, minute, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
            if minute > 59:
                raise ValueError(f"'{m.group(0).strip()}' isn't a valid time (minutes must be 0-59).")
            if ap:
                if not 1 <= hour <= 12:
                    raise ValueError(f"'{hour} {ap.upper()}' isn't a valid 12-hour time.")
                hour = hour % 12 + (12 if ap == "pm" else 0)
            else:
                if hour > 23:
                    raise ValueError(f"'{hour}' isn't a valid hour (use 0-23).")
                if 1 <= hour <= 12:
                    if hint:
                        hour = hour % 12 + (12 if hint == "pm" else 0)
                    elif not (len(m.group(1)) == 2 and m.group(1).startswith("0")):
                        raise ValueError(f"Did you mean {hour} AM or {hour} PM? "
                                         "Please say AM or PM (or use 24-hour time like 19:30).")
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=day_offset)
        if due <= now:
            due += timedelta(days=1)
        return due


@dataclass
class Alarm:
    id: int
    kind: str      # alarm | timer | reminder
    due: float     # epoch seconds (local clock)
    label: str


class AlarmManager:
    """One scheduler thread sleeping on a Condition until the next alarm is due
    (no busy polling; waits are capped at 30 s so sleep/resume and clock changes are handled)."""

    def __init__(self, on_fire: Callable[[Alarm], None]) -> None:
        self._on_fire = on_fire
        self._items: dict[int, Alarm] = {}
        self._next_id = 1
        self._cv = threading.Condition()
        self._closed = False
        self._path = DATA_DIR / "alarms.json"
        self.missed: list[Alarm] = self._load()
        threading.Thread(target=self._run, name="mavi-alarms", daemon=True).start()

    def _load(self) -> list[Alarm]:
        missed: list[Alarm] = []
        try:
            for d in json.loads(self._path.read_text(encoding="utf-8")):
                a = Alarm(int(d["id"]), str(d["kind"]), float(d["due"]), str(d["label"]))
                self._next_id = max(self._next_id, a.id + 1)
                if a.due <= time.time():
                    missed.append(a)
                else:
                    self._items[a.id] = a
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self._save()
        return missed

    def _save(self) -> None:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps([asdict(a) for a in self._items.values()]), encoding="utf-8")
        except OSError as exc:
            log.warning("Could not save alarms: %s", exc)

    def add(self, kind: str, due: float, label: str) -> Alarm:
        with self._cv:
            a = Alarm(self._next_id, kind, due, label)
            self._next_id += 1
            self._items[a.id] = a
            self._save()
            self._cv.notify_all()
            return a

    def cancel(self, ids: list[int]) -> int:
        with self._cv:
            n = sum(1 for i in ids if self._items.pop(i, None) is not None)
            self._save()
            self._cv.notify_all()
            return n

    def list(self) -> list[Alarm]:
        with self._cv:
            return sorted(self._items.values(), key=lambda a: a.due)

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self._cv.notify_all()

    def _run(self) -> None:
        while True:
            with self._cv:
                if self._closed:
                    return
                now = time.time()
                fired = [a for a in self._items.values() if a.due <= now]
                for a in fired:
                    del self._items[a.id]
                if fired:
                    self._save()
                else:
                    wait = None
                    if self._items:
                        wait = max(0.05, min(30.0, min(a.due for a in self._items.values()) - now))
                    self._cv.wait(timeout=wait)
            for a in fired:
                try:
                    self._on_fire(a)
                except Exception:
                    log.exception("alarm callback failed")


class AlarmSound:
    def __init__(self) -> None:
        self._stop = threading.Event()

    def start(self, max_seconds: int = 60) -> None:
        self.stop()
        ev = self._stop = threading.Event()

        def run() -> None:
            end = time.time() + max_seconds
            while not ev.is_set() and time.time() < end:
                try:
                    if winsound:
                        winsound.Beep(1000, 250)
                        winsound.Beep(1400, 250)
                    else:
                        print("\a", end="", flush=True)
                except Exception:
                    pass
                ev.wait(0.6)

        threading.Thread(target=run, name="mavi-alarm-sound", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def ringing(self) -> bool:
        return not self._stop.is_set()


