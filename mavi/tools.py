# -*- coding: utf-8 -*-
"""Registered tools: one validated, predictable interface for everything MAVI can do.

Why this module exists
----------------------
The original router built actions with ``A(name, **args)``. Any action that has an argument called
``name`` (open_app, switch_window, window_op, shortcut) raised
``TypeError: A() got multiple values for argument 'name'`` - the recurring "Something unexpected went wrong
(TypeError)". Here the tool name is positional-only, every tool is described by an ``ActionSpec`` with typed
validators, and every handler result - whatever it returns - is normalised into a ``ToolResult``.
"""
from __future__ import annotations

import inspect
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .common import MaviError, friendly_error, log, pyautogui


# --------------------------------------------------------------------------
# Actions and results
# --------------------------------------------------------------------------
@dataclass
class Action:
    name: str
    args: dict = field(default_factory=dict)


def A(action_name: str, /, **args: Any) -> Action:
    """Build an Action. ``action_name`` is POSITIONAL-ONLY so tools that take an argument called ``name``
    (``A("open_app", name="calculator")``) no longer collide with it."""
    return Action(action_name, args)


@dataclass
class ToolResult:
    """What every tool returns, after normalisation."""
    ok: bool
    message: str
    speak: Optional[str] = None        # None -> speak a short form of `message`; "" -> stay silent
    data: dict = field(default_factory=dict)
    verified: Optional[bool] = None    # True / False / None (= could not be checked)
    need: Optional[dict] = None        # {"slot": "...", "question": "..."} -> MAVI asks the user

    def with_note(self, note: str) -> "ToolResult":
        self.message = f"{self.message} {note}".strip()
        return self


Result = ToolResult   # name used by the original handlers


def normalize_result(raw: Any, tool: str = "tool") -> ToolResult:
    """Accept any plausible handler return value and produce a ToolResult. Never raises."""
    try:
        if isinstance(raw, ToolResult):
            if not isinstance(raw.message, str):
                raw.message = str(raw.message)
            return raw
        if raw is None:
            return ToolResult(True, "Done.")
        if isinstance(raw, bool):
            return ToolResult(raw, "Done." if raw else f"{tool} did not succeed.")
        if isinstance(raw, str):
            return ToolResult(True, raw)
        if isinstance(raw, tuple) and raw and isinstance(raw[0], bool):
            return ToolResult(raw[0], str(raw[1]) if len(raw) > 1 else ("Done." if raw[0] else "Failed."))
        if isinstance(raw, dict):
            ok = bool(raw.get("ok", True))
            msg = str(raw.get("message") or raw.get("msg") or ("Done." if ok else "Failed."))
            return ToolResult(ok, msg, raw.get("speak"), {k: v for k, v in raw.items()
                              if k not in ("ok", "message", "msg", "speak")}, raw.get("verified"))
        # duck-typed legacy Result objects
        if hasattr(raw, "ok") and hasattr(raw, "message"):
            return ToolResult(bool(raw.ok), str(raw.message), getattr(raw, "speak", None))
    except Exception:       # pragma: no cover - defensive
        log.exception("normalize_result failed for %s", tool)
    log.warning("tool %s returned unsupported type %s", tool, type(raw).__name__)
    return ToolResult(False, f"{tool} returned an unexpected result type ({type(raw).__name__}).")


# --------------------------------------------------------------------------
# Argument validators (each carries a JSON-schema-like description for the LLM planner)
# --------------------------------------------------------------------------
class MissingArg(ValueError):
    def __init__(self, slot: str) -> None:
        super().__init__(f"missing '{slot}'")
        self.slot = slot


def v_text(maxlen: int = 300, multiline: bool = False) -> Callable[[Any], str]:
    def check(v: Any) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("text is empty")
        s = v.rstrip() if multiline else v.strip()
        if len(s) > maxlen:
            raise ValueError(f"text is too long (max {maxlen} characters)")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]" if multiline else r"[\x00-\x1f]", s):
            raise ValueError("text contains control characters")
        return s
    check.schema = {"type": "string", "maxLength": maxlen}      # type: ignore[attr-defined]
    return check


def v_int(lo: int, hi: int) -> Callable[[Any], int]:
    def check(v: Any) -> int:
        if isinstance(v, bool):
            raise ValueError("a number is required")
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise ValueError("a number is required")
        if not lo <= n <= hi:
            raise ValueError(f"the number must be between {lo} and {hi}")
        return n
    check.schema = {"type": "integer", "minimum": lo, "maximum": hi}   # type: ignore[attr-defined]
    return check


def v_choice(*opts: str) -> Callable[[Any], str]:
    def check(v: Any) -> str:
        if v not in opts:
            raise ValueError(f"must be one of: {', '.join(opts)}")
        return v
    check.schema = {"enum": list(opts)}      # type: ignore[attr-defined]
    return check


def v_bool() -> Callable[[Any], bool]:
    def check(v: Any) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str) and v.lower() in ("true", "yes", "1", "on"):
            return True
        if isinstance(v, str) and v.lower() in ("false", "no", "0", "off"):
            return False
        raise ValueError("true or false is required")
    check.schema = {"type": "boolean"}       # type: ignore[attr-defined]
    return check


def v_opt(inner: Callable[[Any], Any]) -> Callable[[Any], Any]:
    def check(v: Any) -> Any:
        return None if v is None else inner(v)
    check.schema = dict(getattr(inner, "schema", {}), nullable=True)    # type: ignore[attr-defined]
    check.optional = True                                                # type: ignore[attr-defined]
    return check


# --------------------------------------------------------------------------
# Tool specification
# --------------------------------------------------------------------------
@dataclass
class ActionSpec:
    handler: Callable[..., Any]
    params: dict
    describe: str
    sensitive: bool = False            # True = always confirm (kept for the original handlers)
    desktop: bool = True               # serialise on the desktop lock (keyboard/mouse/focus)
    risk: str = "safe"                 # "safe" | "confirm" | "danger"
    domain: str = "system"
    confirm_text: Optional[Callable[[dict], str]] = None     # builds the confirmation prompt from the args
    trusted: Optional[Callable[[dict, Any], bool]] = None    # (args, cfg) -> may skip the prompt
    rate_key: str = ""                 # social rate-limiter bucket, e.g. "follow", "message"
    precheck: Optional[Callable[[dict], Optional[str]]] = None   # returns an error text to abort BEFORE any prompt
    required: tuple = ()

    def __post_init__(self) -> None:
        if self.sensitive and self.risk == "safe":
            self.risk = "danger"
        if not self.required:
            try:
                sig = inspect.signature(self.handler)
                self.required = tuple(p.name for p in sig.parameters.values()
                                      if p.default is p.empty and p.name in self.params
                                      and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
                                      and not getattr(self.params[p.name], "optional", False))
            except (TypeError, ValueError):
                self.required = ()

    def clean(self, args: Any) -> dict:
        if not isinstance(args, dict):
            raise ValueError("arguments must be an object")
        out = {}
        for k, v in args.items():
            if k not in self.params:
                raise ValueError(f"unexpected argument '{k}'")
            if v is None and getattr(self.params[k], "optional", False):
                continue
            if v is None:
                raise MissingArg(k)
            try:
                out[k] = self.params[k](v)
            except ValueError as exc:
                raise ValueError(f"{k}: {exc}")
        for k in self.required:
            if k not in out:
                raise MissingArg(k)
        return out

    def schema(self) -> dict:
        props = {k: getattr(v, "schema", {}) for k, v in self.params.items()}
        return {"description": self.describe, "params": props, "required": list(self.required), "risk": self.risk}


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ActionSpec] = {}

    def register(self, name: str, spec: ActionSpec) -> None:
        self._tools[name] = spec

    def add(self, name: str, handler: Callable, params: Optional[dict] = None, describe: str = "", **kw: Any) -> None:
        self.register(name, ActionSpec(handler, params or {}, describe or name, desktop=kw.pop("desktop", False), **kw))

    def update(self, other: dict) -> None:
        for k, v in other.items():
            self.register(k, v)

    def get(self, name: str) -> Optional[ActionSpec]:
        return self._tools.get(name)

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def names(self) -> list[str]:
        return sorted(self._tools)

    def catalogue(self, domains: Optional[set] = None) -> dict:
        """Compact description given to the LLM planner. Only registered tools can ever be planned."""
        return {n: s.schema() for n, s in self._tools.items() if (domains is None or s.domain in domains)
                and n not in ("shutdown", "restart", "sleep", "signout")}

    def validate_plan(self, steps: Any) -> tuple[list[Action], list[str]]:
        """Validate a model- or parser-generated plan. Returns (valid actions, problems)."""
        problems: list[str] = []
        actions: list[Action] = []
        if not isinstance(steps, list) or not steps:
            return [], ["the plan is empty or not a list"]
        if len(steps) > 8:
            return [], ["the plan has too many steps"]
        for i, st in enumerate(steps, 1):
            if not isinstance(st, dict):
                problems.append(f"step {i} is not an object")
                continue
            name = st.get("tool") or st.get("action") or st.get("name")
            args = st.get("args") or st.get("arguments") or {}
            if not isinstance(name, str) or name not in self._tools:
                problems.append(f"step {i}: unknown tool {name!r}")
                continue
            try:
                self._tools[name].clean(args)
            except MissingArg:
                pass                      # allowed: the executor will ask the user for it
            except ValueError as exc:
                problems.append(f"step {i} ({name}): {exc}")
                continue
            actions.append(Action(name, dict(args)))
        return actions, problems


# --------------------------------------------------------------------------
# Executor
# --------------------------------------------------------------------------
class Gate:
    """What the executor needs from the UI. Implemented by the Qt bridge, and by fakes in tests."""

    def confirm(self, title: str, message: str) -> bool:      # pragma: no cover - interface
        raise NotImplementedError


class RateLimiter:
    """Per-bucket minimum gap and daily cap for actions that touch other people (follow, message...)."""

    def __init__(self, min_gap_s: float, daily_cap: int, clock: Callable[[], float] = time.time) -> None:
        self.min_gap, self.cap, self.clock = float(min_gap_s), int(daily_cap), clock
        self._last: dict[str, float] = {}
        self._day: dict[str, tuple[str, int]] = {}
        self._lock = threading.Lock()

    def check(self, bucket: str) -> None:
        now = self.clock()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        with self._lock:
            gap = now - self._last.get(bucket, 0.0)
            if gap < self.min_gap:
                raise MaviError(f"Slow down - I wait {int(self.min_gap)} seconds between {bucket} actions to respect "
                                f"platform limits. Try again in {int(self.min_gap - gap) + 1}s.")
            d, n = self._day.get(bucket, (day, 0))
            if d != day:
                n = 0
            if n >= self.cap:
                raise MaviError(f"I've reached the daily limit of {self.cap} {bucket} actions that I allow myself. "
                                "This protects your account from being flagged.")

    def commit(self, bucket: str) -> None:
        now = self.clock()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        with self._lock:
            d, n = self._day.get(bucket, (day, 0))
            self._last[bucket] = now
            self._day[bucket] = (day, (n if d == day else 0) + 1)


class ToolExecutor:
    def __init__(self, registry: ToolRegistry, gate: Optional[Gate], cfg: Any, limiter: Optional[RateLimiter] = None) -> None:
        self.registry, self.gate, self.cfg = registry, gate, cfg
        self.limiter = limiter
        self.desktop_lock = threading.RLock()

    def describe(self, actions: list[Action]) -> str:
        def one(a: Action) -> str:
            spec = self.registry.get(a.name)
            extra = ", ".join(f"{k}={str(v)[:40]!r}" for k, v in a.args.items() if v is not None)
            return (spec.describe if spec else a.name) + (f" ({extra})" if extra else "")
        return "; ".join(one(a) for a in actions)

    def run(self, actions: list[Action], raw: str = "") -> list[ToolResult]:
        results: list[ToolResult] = []
        for a in actions:
            res = self.run_one(a, raw)
            results.append(res)
            if not res.ok or res.need:
                break
        return results

    def run_one(self, a: Action, raw: str = "") -> ToolResult:
        spec = self.registry.get(a.name)
        if spec is None:
            return ToolResult(False, "That action isn't allowed.")
        try:
            args = spec.clean(a.args)
        except MissingArg as exc:
            return ToolResult(False, f"I need the {exc.slot.replace('_', ' ')}.", need={"slot": exc.slot, "tool": a.name,
                              "args": dict(a.args), "question": self._ask_for(a.name, exc.slot)})
        except ValueError as exc:
            return ToolResult(False, f"I can't do that: {exc}.")
        if spec.precheck is not None:
            try:
                problem = spec.precheck(args)
            except Exception as exc:
                problem = friendly_error(f"checking '{a.name}'", exc)
            if problem:
                return ToolResult(False, problem)
        # confirmation gate -------------------------------------------------
        if spec.risk in ("confirm", "danger") and self.gate is not None:
            trusted = False
            if spec.trusted is not None and spec.risk != "danger":
                try:
                    trusted = bool(spec.trusted(args, self.cfg))
                except Exception:
                    trusted = False
            if not trusted:
                text = spec.confirm_text(args) if spec.confirm_text else (
                    f"MAVI is about to: {spec.describe}.\n\nRequest: \"{raw[:120]}\"\n\nDo you really want to proceed?")
                if not self.gate.confirm("MAVI - confirm action", text):
                    return ToolResult(False, "Cancelled - nothing was changed.", data={"cancelled": True})
        # rate limiting -----------------------------------------------------
        if spec.rate_key and self.limiter is not None:
            try:
                self.limiter.check(spec.rate_key)
            except MaviError as exc:
                return ToolResult(False, str(exc))
        # run ---------------------------------------------------------------
        try:
            if spec.desktop:
                if not self.desktop_lock.acquire(timeout=25):
                    return ToolResult(False, "MAVI is still busy with a previous action. Wait or say stop.")
                try:
                    out = spec.handler(**args)
                finally:
                    self.desktop_lock.release()
            else:
                out = spec.handler(**args)
        except MaviError as exc:
            out = ToolResult(False, str(exc))
        except Exception as exc:
            fail = pyautogui is not None and isinstance(exc, getattr(pyautogui, "FailSafeException", ()))
            out = ToolResult(False, "Automation aborted: the mouse hit a screen corner (failsafe)." if fail
                             else friendly_error(f"running '{a.name}'", exc))
        res = normalize_result(out, a.name)
        if res.ok and spec.rate_key and self.limiter is not None and not res.data.get("noop"):
            self.limiter.commit(spec.rate_key)
        log.info("action %s -> %s%s", a.name, "ok" if res.ok else "failed",
                 {True: " (verified)", False: " (NOT verified)", None: ""}[res.verified])
        return res

    @staticmethod
    def _ask_for(tool: str, slot: str) -> str:
        specific = {("contact_save", "name"): "What's the contact's name?", ("contact_save", "phone"): "What's their phone number?",
                    ("contact_update", "name"): "Which contact?", ("contact_find", "name"): "Which contact?",
                    ("social_search", "query"): "Who or what should I search for?", ("youtube_search", "query"): "What should I search for?",
                    ("web_search", "query"): "What should I search for?", ("social_message", "recipient"): "Who should I message?",
                    ("sms_send", "recipient"): "Who should I text?", ("social_follow", "account"): "Which account?",
                    ("social_unfollow", "account"): "Which account?", ("social_open_profile", "account"): "Which account?"}
        if (tool, slot) in specific:
            return specific[(tool, slot)]
        table = {"recipient": "Who should I message?", "text": "What should I send?", "message": "What should I send?",
                 "query": "What should I search for?", "name": "Which one?", "username": "Which account?",
                 "phone": "What's the phone number?", "site": "Which site?", "platform": "Which platform - Instagram or WhatsApp?"}
        return table.get(slot, f"What is the {slot.replace('_', ' ')}?")
