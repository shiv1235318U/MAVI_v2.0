# -*- coding: utf-8 -*-
"""MaviCore: everything except the windows. It is deliberately free of any GUI toolkit so that the whole
request pipeline can be tested headlessly.

Pipeline for every request (typed or spoken):
  1 receive text -> 2 normalise -> 3 intent/entities/constraints -> 4 resolve "it/this/usko" from context
  -> 5 structured plan -> 6 map to registered, validated tools -> 7 execute (with confirmations)
  -> 8 verify -> 9 recover from safe failures -> 10 report the actual result concisely.
"""
from __future__ import annotations

import concurrent.futures
import re
import threading
import time
from typing import Any, Callable, Optional

from .memory import ConversationMemory
from .ai import AIClient
from .alarms import AlarmManager, AlarmSound
from .browser import BrowserController
from .common import (IS_WINDOWS, Config, MaviError, friendly_error, log, log_failure, setup_logging)
from .contacts import ContactBook
from .intent.context import ConversationContext
from .intent.engine import IntentEngine, Plan, tokenize
from .intent.mathq import calculate
from .intent.planner import LLMPlanner
from .legacy_router import LegacyRouter
from .projects import ProjectBuilder
from .security import PathPolicy
from .sites import KNOWN_SITES
from .sms import SmsService
from .social import SocialService
from .textutil import normalize, speakable, strip_wake
from .toolset import register_new
from . import automation
from .tools import Action, RateLimiter, ToolExecutor, ToolRegistry, ToolResult
from .vision import ScreenVision
from .web import BrowserWorker
from .winctl import APP_ALIASES, WindowsController

CANCEL_WORDS = {"cancel", "never mind", "nevermind", "stop", "forget it", "rehne do", "chhodo", "chhod do", "mat karo"}


# ---- conversation-memory helpers
# person pronouns only: "it / that / this" are too ambiguous ("what time is it", "how is it going") to be routed on
FOLLOWUP_PRONOUNS = frozenset("he she his her hers him they them their theirs usne usko uska uski uske unka unki unke woh wo vo".split())
HINDI_QUESTION_WORDS = frozenset("kya kaun kitna kitni kitne kab kahan kaise kyun kaha konsa".split())
QUESTION_STARTS = frozenset("what who whom whose which when where why how is are was were does did do can could will would".split())
FORGET_RE = re.compile(r"^\s*(?:please\s+)?(?:forget|clear|erase|delete|wipe)\s+(?:everything|all\b|(?:our|the|my)?\s*(?:chat|conversations?|talks?|memory|history))", re.I)

class UIBridge:
    """What the core needs from a GUI. The Qt layer implements it; tests use fakes. All methods may be called
    from worker threads and must be thread-safe."""

    def confirm(self, title: str, message: str) -> bool:
        return False

    def show(self, kind: str, text: str) -> None:        # kind: user | mavi | error | system | muted
        pass

    def set_state(self, state: str) -> None:             # idle | listening | thinking | speaking
        pass

    def set_status(self, text: str) -> None:
        pass

    def pick_region(self, image: Any) -> Optional[tuple]:
        return None

    def hide_main(self) -> None:
        pass

    def show_main(self) -> None:
        pass

    def alarm_fired(self, alarm: Any) -> None:
        pass

    def dismiss_alarms(self) -> None:
        pass

    def volume_changed(self, percent: Optional[int]) -> None:
        pass

    def capture_state(self, state: Optional[str]) -> None:
        pass

    def notify(self, title: str, text: str) -> None:
        pass


class SpeechFacade:
    """Gives the preserved handlers the old `app.speech` API on top of TTS + push-to-talk."""

    def __init__(self, core: "MaviCore") -> None:
        self.core = core

    def say(self, text: str) -> None:
        self.core.speak(text)

    @property
    def last_spoken(self) -> str:
        return self.core.tts.last_spoken if self.core.tts else ""

    def stop_speaking(self) -> None:
        if self.core.tts:
            self.core.tts.stop()

    def stop_listening(self) -> None:
        self.core.cancel_recording()

    def set_muted(self, muted: bool) -> None:
        if self.core.tts:
            self.core.tts.set_muted(muted)

    def change_rate(self, delta: int) -> int:
        return self.core.tts.change_rate(delta) if self.core.tts else 0


class MaviCore:
    def __init__(self, cfg: Optional[Config] = None, ui: Optional[UIBridge] = None, tts: Any = None, recorder: Any = None,
                 transcriber: Any = None, worker: Optional[BrowserWorker] = None, contacts: Optional[ContactBook] = None,
                 start_windows: bool = True, memory: Optional[ConversationMemory] = None) -> None:
        self.cfg = cfg or Config()
        setup_logging(lambda: self.cfg.api_key)
        self.ui = ui or UIBridge()
        self.ctx = ConversationContext()
        self.cancel_gen = 0
        self.ai = AIClient(self.cfg)
        self.memory = memory or ConversationMemory(enabled=self.cfg.memory_enabled, retention_days=self.cfg.memory_days)
        self.ai.memory = self.memory
        self._summarizing = False
        self.tts, self.recorder, self.transcriber = tts, recorder, transcriber
        self.speech = SpeechFacade(self)
        self.alarm_sound = AlarmSound()
        self.alarms = AlarmManager(self._on_alarm)
        self.win = WindowsController(self) if (IS_WINDOWS and start_windows) else None
        self.browser = BrowserController(self)
        self.vision = ScreenVision(self)
        self.worker = worker or BrowserWorker(self.cfg)
        self.contacts = contacts or ContactBook(default_cc=getattr(self.cfg, "default_country_code", "+91"))
        self.sms = SmsService(self.cfg, self.contacts)
        self.limiter = RateLimiter(self.cfg.social_min_gap_s, self.cfg.social_daily_limit)
        self.social = SocialService(self.cfg, self.worker, self.ctx, self.confirm, self.limiter, self.contacts,
                                    opener=lambda url: self.browser.open_url(url))
        self.projects = ProjectBuilder(self.cfg, self.ai, self.confirm, self._window_check)
        self.registry = ToolRegistry()
        self.legacy = LegacyRouter(self)
        self.registry.update(self.legacy.registry)
        register_new(self, self.registry)
        automation.register(self, self.registry)
        self.executor = ToolExecutor(self.registry, self, self.cfg, self.limiter)
        self.engine = IntentEngine(lambda: set(APP_ALIASES))
        self.planner = LLMPlanner(self.ai, self.registry)
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="mavi-task")
        self._busy = 0
        self._busy_lock = threading.Lock()
        self._rec_lock = threading.Lock()
        self._recording = False
        self.alarms.start() if hasattr(self.alarms, "start") else None

    # ------------------------------------------------------------------ interface expected by preserved code
    def confirm(self, title: str, message: str) -> bool:
        return bool(self.ui.confirm(title, message))

    def post_chat(self, sender: str, text: str, tag: str = "mavi") -> None:
        self.ui.show({"you": "user"}.get(sender, tag if tag in ("error", "muted", "system") else "mavi"), text)

    def set_activity(self, text: str) -> None:
        self.ui.set_status(text)

    def set_capture_state(self, state: Optional[str]) -> None:
        self.ui.capture_state(state)

    def hide_main_window(self) -> None:
        self.ui.hide_main()

    def show_main_window(self) -> None:
        self.ui.show_main()

    def pick_region(self, image: Any) -> Optional[tuple]:
        return self.ui.pick_region(image)

    def update_volume_bar(self, percent: Optional[int] = None) -> None:
        self.ui.volume_changed(percent)

    def run_on_ui(self, fn: Callable, *a: Any) -> None:
        fn(*a)

    def refresh_alarms(self) -> None:
        pass

    def dismiss_alarm_popups(self) -> None:
        self.ui.dismiss_alarms()

    def start_voice(self) -> str:
        return "Hold F8 to talk to me."

    def _on_alarm(self, alarm: Any) -> None:
        self.alarm_sound.start()
        self.ui.alarm_fired(alarm)
        self.speak(f"{alarm.label or 'Alarm'}.")

    def _window_check(self, fragment: str, timeout: float) -> Optional[bool]:
        """Is there a VS Code window mentioning the project folder? None when window listing isn't available."""
        if not self.win:
            return None
        end = time.time() + timeout
        while time.time() < end:
            try:
                for w in self.win.w32.list_windows():
                    if fragment.lower() in w.title.lower() and "visual studio code" in w.title.lower():
                        return True
            except Exception:
                return None
            time.sleep(0.5)
        return False

    # ------------------------------------------------------------------ speaking
    def speak(self, text: str) -> None:
        if not self.tts or not text:
            return
        if self._recording:              # the user is talking: speech now would leak into the recording (text stays on screen)
            return
        self.tts.say(text)

    @property
    def recording(self) -> bool:
        return self._recording

    @property
    def idle(self) -> bool:
        """The single source of truth for "nothing is happening": not recording, no request/transcription in flight
        and no speech playing. UI layers use it to discard stale 'idle' notifications."""
        return not (self._recording or self._busy or (self.tts is not None and self.tts.speaking))

    def stop_all(self) -> None:
        self.cancel_gen += 1
        if self.win:
            try:
                self.win.scroller.stop()
            except Exception:
                pass
        if self.tts:
            self.tts.stop()
        self.alarm_sound.stop()
        self.ui.dismiss_alarms()

    # ------------------------------------------------------------------ push-to-talk (called from the hotkey thread)
    def begin_recording(self) -> None:
        with self._rec_lock:
            if self._recording or self.recorder is None:
                return
            self._recording = True
        self.ui.set_state("listening")                        # instant feedback: the orbit must not wait for the device to open
        self.ui.set_status("Listening...")
        if self.tts:
            self.tts.stop()                                   # barge-in: pressing F8 interrupts speech
        try:
            self.recorder.start()
        except Exception as exc:                              # ANY failure must clear the flag or F8 would stay dead
            self._recording = False
            self.ui.show("error", str(exc) if isinstance(exc, MaviError) else friendly_error("opening the microphone", exc))
            self.ui.set_state("idle")
            return

    def end_recording(self) -> None:
        with self._rec_lock:
            if not self._recording:
                return
            self._recording = False
        try:
            pcm, secs = self.recorder.stop()
        except Exception as exc:
            self.ui.show("error", friendly_error("stopping the microphone", exc))
            self.ui.set_state("idle")
            return
        with self._busy_lock:
            self._busy += 1                                   # transcription is work in flight: nobody may report 'idle' yet
        self.ui.set_state("thinking")
        self.ui.set_status("Transcribing...")
        try:
            self._pool.submit(self._transcribe_and_run, pcm, secs)
        except RuntimeError:                                  # pool already shut down (exiting)
            self._release_busy()

    def cancel_recording(self) -> None:
        with self._rec_lock:
            was, self._recording = self._recording, False
        if was and self.recorder:
            try:
                self.recorder.stop()
            except Exception:
                pass
        self.ui.set_state("idle")

    def _release_busy(self) -> None:
        with self._busy_lock:
            self._busy = max(0, self._busy - 1)

    def _transcribe_and_run(self, pcm: bytes, secs: float) -> None:
        try:
            text = self.transcriber.transcribe(pcm, secs)
        except MaviError as exc:
            self.ui.show("error", str(exc))
            self._release_busy()
            self._finish()
            return
        except Exception as exc:
            self.ui.show("error", friendly_error("transcribing speech", exc))
            self._release_busy()
            self._finish()
            return
        self._process(text, "voice", counted=True)            # the busy count taken in end_recording carries over

    # ------------------------------------------------------------------ submitting work
    def submit(self, text: str, source: str = "text") -> None:
        text = (text or "").strip()
        if not text:
            return
        immediate = self.legacy.parse_immediate(strip_wake(text))
        self.ui.show("user", text)
        if immediate:                                         # "stop" must work even while another task runs
            self._run_actions(immediate, text)
            return
        self.ui.set_state("thinking")
        self._pool.submit(self._process, text, source, False)

    def _process(self, text: str, source: str, echo: bool = True, counted: bool = False) -> None:
        if echo:
            self.ui.show("user", text)
        if not counted:
            with self._busy_lock:
                self._busy += 1
        gen = self.cancel_gen
        results: Optional[list[ToolResult]] = None
        try:
            self.ui.set_state("thinking")
            results = self.handle(text, source)
            if gen != self.cancel_gen:
                results = None
                return
            self.present(results)
        except Exception as exc:                              # last-resort net: logs the REAL traceback, shows a short message
            self.ui.show("error", friendly_error("handling your request", exc))
        finally:
            with self._busy_lock:
                self._busy -= 1
            self._finish()
            if results is not None:                           # after going idle: a database write never delays the interface
                try:
                    self._remember_turn(text, source, results)
                except Exception as exc:
                    log.info("could not remember this turn (%s)", type(exc).__name__)

    def _finish(self) -> None:
        if self.idle:                                         # not while the user is recording / another task or speech runs
            self.ui.set_state("idle")                         # (the window derives the 'Ready - hold F8 to talk' text from it)

    # ------------------------------------------------------------------ the pipeline
    def handle(self, text: str, source: str = "text") -> list[ToolResult]:
        raw = strip_wake(text).strip()
        if not raw:
            return [ToolResult(True, "Yes?")]
        # legacy dictation ("type: ..." follow-up)
        if self.legacy.pending_dictation:
            target, ts = self.legacy.pending_dictation
            self.legacy.pending_dictation = None
            if time.time() - ts < 180:
                if normalize(raw) in CANCEL_WORDS:
                    return [ToolResult(True, "Okay, cancelled.")]
                return self._run_actions([Action("type_text", {"text": raw, "target": target})], raw)
        # answer to a question MAVI just asked
        pend = self.ctx.take_pending()
        if pend:
            if normalize(raw) in CANCEL_WORDS:
                return [ToolResult(True, "Okay, cancelled.", speak="Cancelled.")]
            if pend["slot"] in ("text", "message") or not self._is_new_command(raw):
                return self._fill_slot(pend, raw)
        ans = calculate(raw)
        if ans is not None:
            return [ToolResult(True, f"{ans}.", speak=ans, verified=True)]
        if FORGET_RE.match(raw):
            return self._forget_memory()
        plan = self.make_plan(raw, source)
        if plan is None:
            return self._chat(raw)
        if plan.reply and not plan.steps:
            return [ToolResult(True, plan.reply)]
        if plan.clarify and not plan.steps:
            return [ToolResult(True, plan.clarify, speak=plan.clarify)]
        return self.run_plan(plan, raw)

    # ------------------------------------------------------------------ conversation memory
    def _remember_turn(self, user_text: str, source: str, results: list[ToolResult]) -> None:
        """Store what the user said and MAVI's answer, so later questions ('what is his age?') and later sessions can use them."""
        mem = self.memory
        if mem is None or not mem.enabled or FORGET_RE.match(user_text or ""):
            return
        replies = [r.message for r in results if r.ok and r.message]
        if not replies:
            return                                             # a failed request is not something MAVI "said" - nothing to remember
        mem.add("user", strip_wake(user_text).strip(), source)
        mem.add("assistant", replies[-1] if len(replies) == 1 else " ".join(replies[-2:]), "mavi")
        self._maybe_summarize()

    def dialogue_lines(self, n: int = 8) -> str:
        mem = self.memory
        if mem is None or not mem.enabled:
            return ""
        return "\n".join(f"{t.label()}: {t.text[:200]}" for t in mem.recent(n))

    def _is_followup_question(self, raw: str) -> bool:
        """'what is his age', 'where does she live', 'uski umar kya hai' - a question about someone/something just discussed.
        These go to the chat (which has the conversation), never to the planner, which would only ask 'who do you mean?'."""
        if self.memory is None or not self.memory.enabled or self.memory.count() == 0:
            return False
        words = set(re.findall(r"[\w']+", raw.lower()))
        if not (words & FOLLOWUP_PRONOUNS):
            return False
        first = next(iter(re.findall(r"[\w']+", raw.lower())), "")
        return (first in QUESTION_STARTS or bool(words & HINDI_QUESTION_WORDS) or raw.strip().endswith("?")
                or raw.lower().startswith(("tell me", "bata", "batao")))

    def _forget_memory(self) -> list[ToolResult]:
        mem = self.memory
        n = mem.count() if mem else 0
        if not n:
            return [ToolResult(True, "There's nothing to forget - I haven't stored any conversation.", speak="There's nothing to forget.")]
        if not self.confirm("Forget our conversations?", f"This permanently erases the {n} messages MAVI remembers (on this PC). Continue?"):
            return [ToolResult(True, "Okay, I'll keep remembering.", speak="Okay, I'll keep remembering.")]
        mem.forget()
        self.ai.clear()
        return [ToolResult(True, "Done - I've forgotten our previous conversations.", speak="Done. I've forgotten our conversations.", verified=True)]

    def _maybe_summarize(self) -> None:
        """Fold old turns into the rolling summary in the background (uses the user's AI provider; one batch at a time)."""
        mem = self.memory
        if (mem is None or not mem.enabled or not self.cfg.memory_summarize or self._summarizing or not self.planner.available()):
            return
        batch = mem.pending_for_summary()
        if not batch:
            return
        self._summarizing = True
        self._pool.submit(self._summarize, batch)

    def _summarize(self, batch: list) -> None:
        try:
            excerpt = "\n".join(f"{t.label()}: {t.text[:300]}" for t in batch)
            prompt = ("Existing summary:\n" + (self.memory.summary() or "(none)") + "\n\nNew conversation excerpt:\n" + excerpt +
                      "\n\nWrite the UPDATED summary in at most 150 words: who the user is, their preferences and plans, people and topics "
                      "discussed, and anything left open. Facts only, no secrets, no commentary.")
            text, _ = self.ai.ask(prompt, system="You maintain a compact long-term memory of a conversation. Output only the summary.",
                                  remember=False, use_history=False, max_tokens=320)
            if text.strip():
                self.memory.apply_summary(text, batch[-1].id)
        except Exception as exc:
            log.info("memory summary skipped (%s)", type(exc).__name__)
        finally:
            self._summarizing = False

    def _is_new_command(self, raw: str) -> bool:
        p = self.engine.parse(raw, self.ctx)
        return bool(p and p.confidence >= 0.8)

    def make_plan(self, raw: str, source: str = "text") -> Optional[Plan]:
        direct = automation.parse(raw)
        if direct:
            return Plan(raw, direct, 0.95, "rules")
        try:
            p = self.engine.parse(raw, self.ctx)
        except Exception as exc:                              # a parser bug must never take the whole request down
            log_failure("understanding the request", exc)
            p = None
        if p and p.confidence >= 0.7:
            return p
        try:
            acts = self.legacy.parse(raw, source)
        except ValueError as exc:
            return Plan(raw, [], 0.9, "legacy", clarify=f"I couldn't use that: {exc}")
        if acts:
            return Plan(raw, acts, 0.9, "legacy")
        for m in __import__("re").finditer(r"\s+(?:and then|then|and)\s+", raw, __import__("re").I):    # "open X and Y"
            head, tail = raw[:m.start()].strip(), raw[m.end():].strip()
            try:
                hacts = self.legacy.parse(head, source) if head else None
            except ValueError:
                hacts = None
            tp = self.make_plan(tail, source) if (hacts and tail) else None
            if hacts and tp and tp.steps:
                return Plan(raw, hacts + tp.steps, 0.8, "legacy")
        if p and p.confidence >= 0.4:
            return p
        if self.cfg.planner_use_llm and self._has_hint(raw) and not self._is_followup_question(raw) and self.planner.available():
            try:
                lp = self.planner.plan(raw, self.ctx, self.dialogue_lines())
                if lp:
                    return lp
            except MaviError as exc:
                log.info("planner unavailable: %s", exc)
        return None

    @staticmethod
    def _has_hint(raw: str) -> bool:
        return (any(t.cls in ("verb", "platform", "app") for t in tokenize(raw))
                or bool(re.match(r"\s*(?:go|move|switch|play|click|close|skip|scroll|make|take|put)\b", raw, re.I)))

    def run_plan(self, plan: Plan, raw: str) -> list[ToolResult]:
        return self._run_actions(plan.steps, raw, plan.goal)

    def _run_actions(self, actions: list[Action], raw: str, goal: str = "") -> list[ToolResult]:
        task = self.ctx.start_task(goal or raw, actions)
        if len(actions) > 1:
            self.ui.show("muted", "Plan: " + "  ".join(f"{i}) {self.executor.describe([a])}" for i, a in enumerate(actions, 1)))
        results: list[ToolResult] = []
        for i, a in enumerate(actions):
            key = a.name + ":" + repr(sorted(a.args.items()))
            if self.ctx.already_done(key) and a.name.startswith(("social_open", "open_")):
                self.ctx.mark(i, "skipped", "already done")
                continue
            self.ui.set_status(self.executor.describe([a])[:60] + "...")
            res = self.executor.run_one(a, raw)
            if not res.ok and not res.need and not res.data.get("cancelled"):
                res = self._recover(a, res, raw)
            results.append(res)
            self.ctx.mark(i, "done" if res.ok else "failed", res.message, res.verified)
            if res.ok and not res.data.get("noop"):
                self.ctx.mark_done(key)
                self._learn(a, res)
            if res.need:
                task.needs.append(res.need["slot"])
                self.ctx.ask(res.need.get("tool", a.name), res.need.get("args", a.args), res.need["slot"], res.need["question"])
                break
            if not res.ok:
                rest = len(actions) - i - 1
                if rest > 0:
                    results.append(ToolResult(False, f"I stopped there, so I didn't do the remaining {rest} step(s)."))
                break
        return results

    def _fill_slot(self, pend: dict, raw: str) -> list[ToolResult]:
        args = dict(pend["args"])
        slot = pend["slot"]
        value: Any = raw.strip()
        if slot in ("phone",):
            import re
            m = __import__("re").search(r"\+?\d[\d\s\-()]{6,}\d", raw)
            value = m.group().strip() if m else raw.strip()
        args[slot] = value.strip(" \"'")
        return self._run_actions([Action(pend["tool"], args)], raw)

    def _learn(self, a: Action, res: ToolResult) -> None:
        n = a.args
        if a.name == "open_app" and n.get("name"):
            self.ctx.remember("app", name=n["name"])
        elif a.name == "open_site" and n.get("site"):
            self.ctx.remember("site", site=n["site"], platform=n["site"] if n["site"] in ("instagram", "youtube", "whatsapp") else None)
        elif a.name == "open_url" and n.get("url"):
            self.ctx.remember("site", url=n["url"])

    def _recover(self, a: Action, res: ToolResult, raw: str) -> ToolResult:
        """One safe fallback per failure type; never retries anything that touches other people."""
        try:
            if a.name == "open_app":
                nm = str(a.args.get("name", "")).lower()
                if nm in KNOWN_SITES:                         # "open spotify/netflix" when it is a website, not an app
                    alt = self.executor.run_one(Action("open_site", {"site": nm}), raw)
                    if alt.ok:
                        return alt.with_note("(It isn't an installed app, so I opened the website.)")
        except Exception:
            pass
        return res

    # ------------------------------------------------------------------ chat + presentation
    def _chat(self, raw: str) -> list[ToolResult]:
        try:
            text, note = self.ai.ask(raw)
        except MaviError as exc:
            return [ToolResult(False, str(exc))]
        return [ToolResult(True, text + note, speak=speakable(text))]

    def present(self, results: list[ToolResult]) -> None:
        """Full details on screen, a short natural line by voice."""
        spoken = ""
        for r in results:
            self.ui.show("mavi" if r.ok else "error", r.message)
            if r.speak is not None:
                spoken = r.speak
            elif r.message:
                spoken = speakable(r.message)
            if r.verified is False and r.ok:
                spoken = spoken or "Done, but I couldn't verify it."
        if results and not results[-1].ok and results[-1].speak is None:
            spoken = speakable(results[-1].message, 160)
        if spoken:
            self.speak(spoken)

    def shutdown(self) -> None:
        try:
            self.alarms.stop() if hasattr(self.alarms, "stop") else None
        except Exception:
            pass
        self.alarm_sound.stop()
        self.cancel_recording()
        if self.tts:
            self.tts.close()
        self.projects.stop()
        self.worker.shutdown()
        if self.memory is not None:
            self.memory.close()
        self._pool.shutdown(wait=False, cancel_futures=True)
