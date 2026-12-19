# -*- coding: utf-8 -*-
"""Short-term conversation context and task tracking.

Lets MAVI understand "open it", "message that person", "isko unfollow kar do", "run the project" without
the user repeating who or what, and remembers what is still pending in the current task."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Entity:
    kind: str                     # app | site | profile | contact | project | media | recipient | query
    value: dict
    ts: float = field(default_factory=time.time)


@dataclass
class StepState:
    tool: str
    args: dict
    status: str = "pending"       # pending | done | failed | skipped
    message: str = ""
    verified: Optional[bool] = None


@dataclass
class TaskState:
    goal: str
    steps: list = field(default_factory=list)
    expected: str = ""
    needs: list = field(default_factory=list)      # required inputs still missing
    created: float = field(default_factory=time.time)

    def completed(self) -> list:
        return [s for s in self.steps if s.status == "done"]

    def failed(self) -> list:
        return [s for s in self.steps if s.status == "failed"]

    def pending(self) -> list:
        return [s for s in self.steps if s.status == "pending"]


class ConversationContext:
    MAX_RECENT = 16
    PENDING_TTL = 180.0

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.recent: list[Entity] = []
        self.last_platform: Optional[str] = None
        self.pending: Optional[dict] = None      # {"tool","args","slot","question","ts"}
        self.task: Optional[TaskState] = None
        self.done_keys: dict[str, float] = {}    # avoids repeating a successful action

    # ---- entities
    def remember(self, kind: str, **value: Any) -> None:
        with self._lock:
            self.recent = [e for e in self.recent if not (e.kind == kind and e.value == value)]
            self.recent.append(Entity(kind, value))
            del self.recent[:-self.MAX_RECENT]
            if value.get("platform"):
                self.last_platform = value["platform"]

    def latest(self, *kinds: str) -> Optional[Entity]:
        with self._lock:
            for e in reversed(self.recent):
                if e.kind in kinds:
                    return e
        return None

    def get(self, kind: str, key: str, default: Any = None) -> Any:
        e = self.latest(kind)
        return e.value.get(key, default) if e else default

    def forget(self) -> None:
        with self._lock:
            self.recent.clear()
            self.pending = None
            self.task = None
            self.last_platform = None

    # ---- pending question (slot filling)
    def ask(self, tool: str, args: dict, slot: str, question: str) -> None:
        with self._lock:
            self.pending = {"tool": tool, "args": dict(args), "slot": slot, "question": question, "ts": time.time()}

    def take_pending(self) -> Optional[dict]:
        with self._lock:
            p, self.pending = self.pending, None
        if p and time.time() - p["ts"] <= self.PENDING_TTL:
            return p
        return None

    # ---- task tracking
    def start_task(self, goal: str, steps: list, expected: str = "") -> TaskState:
        with self._lock:
            self.task = TaskState(goal, [StepState(s.name, dict(s.args)) for s in steps], expected)
            return self.task

    def mark(self, index: int, status: str, message: str = "", verified: Optional[bool] = None) -> None:
        with self._lock:
            if self.task and 0 <= index < len(self.task.steps):
                st = self.task.steps[index]
                st.status, st.message, st.verified = status, message[:200], verified

    def already_done(self, key: str, within: float = 8.0) -> bool:
        with self._lock:
            return time.time() - self.done_keys.get(key, 0.0) < within

    def mark_done(self, key: str) -> None:
        with self._lock:
            self.done_keys[key] = time.time()
            for k in [k for k, t in self.done_keys.items() if time.time() - t > 120]:
                del self.done_keys[k]

    def summary(self) -> str:
        """Compact text for the LLM planner (no secrets, no message bodies)."""
        with self._lock:
            parts = [f"{e.kind}: " + ", ".join(f"{k}={str(v)[:40]}" for k, v in e.value.items()
                                               if k in ("name", "platform", "username", "display", "title", "channel",
                                                        "path", "site", "recipient"))
                     for e in self.recent[-6:]]
        return "; ".join(parts) or "(nothing yet)"
