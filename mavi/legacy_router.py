# -*- coding: utf-8 -*-
"""The original MAVI regex command rules and system-control handlers (volume, brightness, alarms,
typing, mouse, scrolling, windows, power, screen), preserved and now registered as validated tools.

The old CommandRouter's run/handle/chat logic moved to ``mavi.core`` / ``mavi.tools``; this module keeps what
worked: the precise English command grammar for system controls and the handlers behind it."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional

from .alarms import TimeParser
from .common import MaviError, pyautogui
from .textutil import fmt_duration, fmt_when, normalize, speakable, strip_wake, words_to_digits
from .tools import (A, Action, ActionSpec, Result, v_choice, v_int, v_opt, v_text)
from .winctl import SETTINGS_PAGES, WindowsController
from .sites import KNOWN_SITES
from .vision import DEFAULT_SCREEN_QUESTION, WINDOW_HINT_RE


def rx(pattern: str, builder: Callable, use_raw: bool = False) -> Callable:
    comp = re.compile(pattern, re.I | re.S)

    def rule(raw: str, n: str, source: str):
        m = comp.match(raw if use_raw else n)
        return builder(m, raw, n, source) if m else None
    return rule


HELP_TEXT = """Here's what I can do (say or type; hold F8 to talk). English, Hindi and Hinglish all work:
- Apps/windows: "open calculator", "VS Code kholo", "switch to Chrome", "minimize this window", "close Notepad"
- Projects: "create a Python game in a folder named py_game on my Desktop, open it in VS Code and run it", "run it", "debug my project"
- Web: "open YouTube", "play Techno Gamerz Resident Evil", "YT pe kuch mast laga", "find a Python tutorial", "stop the video", "search chrome for python tutorials"
- Social: "open Instagram and search Techno Gamerz", "Instagram par <name> ko dhoondo", "follow this account", "unfollow this account", "message <name> on Instagram"
- Contacts/SMS: "save Rahul's number 9876543210", "show my contacts", "find Rahul", "send SMS to Rahul" (needs an SMS service)
- Screen: "what's on my screen", "meri screen pe kya hai", "explain this error", "read the text on my screen", "select a region and explain it"
- Typing/mouse: "type: Hello", "press enter", "select all", "click", "click at 800 400", "scroll down slower"
- System: "set volume to 40 percent", "mute", "set brightness to 60", "lock the computer", "open wifi settings"
- Power (always asks first): "shut down", "restart", "sleep", "sign out", "cancel shutdown"
- Alarms: "set an alarm for 7 AM", "set a timer for 10 minutes", "remind me in 30 minutes to study", "list my alarms", "stop the alarm"
- Voice: "stop listening", "repeat that", "speak faster", "mute yourself"
Anything else is treated as a question for the AI."""


class LegacyRouter:
    IMMEDIATE = {"stop_all", "alarm_stop", "listen_stop"}

    def __init__(self, app: Any) -> None:
        self.app = app
        self.pending_dictation: Optional[tuple[Optional[str], float]] = None
        self.registry: dict[str, ActionSpec] = {}
        self.rules: list[Callable] = []
        self._register()
        self._build_rules()

    # ------------------------------------------------------------------ registry
    def _register(self) -> None:
        R = self.registry

        def reg(name: str, handler: Callable, params: Optional[dict] = None, describe: str = "",
                sensitive: bool = False, desktop: bool = False) -> None:
            R[name] = ActionSpec(handler, params or {}, describe or name, sensitive, desktop)

        reg("help", self._h_help)
        reg("listen_start", self._h_listen_start)
        reg("listen_stop", self._h_listen_stop)
        reg("repeat", self._h_repeat)
        reg("speech_rate", self._h_speech_rate, {"direction": v_choice("faster", "slower")})
        reg("speech_mute", self._h_speech_mute, {"muted": v_choice("yes", "no")})
        reg("stop_all", self._h_stop_all, describe="Stop everything MAVI is doing")
        reg("alarm_stop", self._h_alarm_stop)
        reg("await_dictation", self._h_await_dictation, {"target": v_opt(v_text(60))})
        # power / system
        for key, label in (("shutdown", "SHUT DOWN the computer"), ("restart", "RESTART the computer"),
                           ("sleep", "put the computer to SLEEP"), ("signout", "SIGN OUT of Windows")):
            reg(key, (lambda k=key: self._h_power(k)), {}, label, sensitive=True, desktop=True)
        reg("power_cancel", self._h_power_cancel, desktop=True)
        reg("lock", self._h_lock, desktop=True, describe="Lock the PC")
        reg("volume_set", self._h_volume_set, {"percent": v_int(0, 100)}, desktop=True)
        reg("volume_change", self._h_volume_change, {"delta": v_int(-100, 100)}, desktop=True)
        reg("volume_mute", self._h_volume_mute, {"state": v_choice("yes", "no")}, desktop=True)
        reg("volume_show", self._h_volume_show, desktop=True)
        reg("browser_volume", self._h_browser_volume, {"value": v_int(-100, 100), "relative": v_choice("yes", "no")}, desktop=True)
        reg("brightness", self._h_brightness, {"mode": v_choice("set", "change", "show"), "value": v_int(-100, 100)}, desktop=True)
        reg("open_settings", self._h_open_settings, {"page": v_choice(*SETTINGS_PAGES)}, desktop=True)
        # apps / windows
        reg("open_app", self._h_open_app, {"name": v_text(80)}, "Open an application", desktop=True)
        reg("switch_window", self._h_switch_window, {"name": v_text(80)}, desktop=True)
        reg("window_op", self._h_window_op, {"op": v_choice("minimize", "maximize", "close"), "name": v_opt(v_text(80))}, desktop=True)
        # keyboard / mouse
        reg("type_text", self._h_type_text, {"text": v_text(5000, True), "target": v_opt(v_text(60))}, "Type text", desktop=True)
        reg("press_keys", self._h_press_keys, {"keys": v_text(60), "times": v_int(1, 50)}, desktop=True)
        reg("shortcut", self._h_shortcut, {"name": v_choice(*WindowsController.SHORTCUTS)}, desktop=True)
        reg("click", self._h_click, {"kind": v_choice("left", "double", "right")}, desktop=True)
        reg("click_at", self._h_click_at, {"x": v_int(0, 20000), "y": v_int(0, 20000), "kind": v_choice("left", "double", "right")}, desktop=True)
        reg("move_to", self._h_move_to, {"x": v_int(0, 20000), "y": v_int(0, 20000)}, desktop=True)
        reg("move_by", self._h_move_by, {"direction": v_choice("left", "right", "up", "down"), "pixels": v_int(1, 3000)}, desktop=True)
        reg("scroll", self._h_scroll, {"direction": v_choice("up", "down", "reverse", "keep"),
                                       "speed": v_opt(v_choice("very slow", "slow", "normal", "fast", "very fast", "faster", "slower"))}, desktop=True)
        reg("scroll_step", self._h_scroll_step, {"direction": v_choice("up", "down")}, desktop=True)
        # browser
        reg("open_url", self._h_open_url, {"url": v_text(2000)}, desktop=True)
        reg("open_site", self._h_open_site, {"site": v_choice(*KNOWN_SITES)}, desktop=True)
        reg("web_search", self._h_web_search, {"query": v_text(300)}, desktop=True)
        reg("youtube_search", self._h_youtube_search, {"query": v_text(300)}, desktop=True)
        reg("youtube_play", self._h_youtube_play, {"query": v_text(300)}, desktop=True)
        reg("media_toggle", self._h_media_toggle, desktop=True)
        reg("browser_keys", self._h_browser_keys, {"op": v_choice("next_tab", "prev_tab", "new_tab", "close_tab", "back", "forward",
                                                                    "refresh", "reopen_tab", "tab_n"), "n": v_opt(v_int(1, 8))}, desktop=True)
        reg("page_summarize", self._h_page_summarize, desktop=True)
        reg("page_read", self._h_page_read, desktop=True)
        # alarms
        reg("set_timer", self._h_set_timer, {"text": v_text(300)})
        reg("set_alarm", self._h_set_alarm, {"text": v_text(300)})
        reg("set_reminder", self._h_set_reminder, {"text": v_text(500)})
        reg("alarm_list", self._h_alarm_list)
        reg("alarm_cancel", self._h_alarm_cancel, {"text": v_text(300)})
        # screen
        scope_p = {"scope": v_choice("screen", "window", "region"), "window": v_opt(v_text(60))}
        reg("analyze_screen", self._h_analyze, {"question": v_text(1500), **scope_p}, "Capture and analyse the screen", desktop=True)
        reg("read_screen", self._h_read_screen, scope_p, desktop=True)
        reg("take_screenshot", self._h_take_screenshot, desktop=True)
        reg("refresh_screen", self._h_refresh_screen, desktop=True)

    # ------------------------------------------------------------------ rules
    def _build_rules(self) -> None:
        W = self.rules.append
        pct = r"(\d{1,3})\s*(?:%|percent)?"
        # --- meta / voice
        W(rx(r"^(?:help|what can you do|show commands|commands|what are your commands)$", lambda m, r, n, s: A("help")))
        W(rx(r"^(?:stop|dismiss|silence)(?: the| my)? (?:alarm|timer|ringing|alarm sound|beeping|reminder)$", lambda m, r, n, s: A("alarm_stop")))
        W(rx(r"^(?:stop|quit|end|pause) listening$|^(?:stop|turn off|disable) (?:the )?(?:mic|microphone|voice input)$|^go to sleep mavi$", lambda m, r, n, s: A("listen_stop")))
        W(rx(r"^(?:start |begin )?listen(?:ing)?(?: to me)?$|^(?:turn on|start|enable) (?:the )?(?:mic|microphone|voice input|listening)$", lambda m, r, n, s: A("listen_start")))
        W(rx(r"^(?:repeat that|repeat|say that again|say it again|what did you say)$", lambda m, r, n, s: A("repeat")))
        W(rx(r"^(?:speak|talk) (faster|slower|quicker)$|^(?:speak|talk) more (quickly|slowly)$",
             lambda m, r, n, s: A("speech_rate", direction="slower" if (m.group(1) or m.group(2)).startswith("slow") else "faster")))
        W(rx(r"^(?:mute yourself|mute mavi|be silent|silence yourself|stop speaking out loud)$", lambda m, r, n, s: A("speech_mute", muted="yes")))
        W(rx(r"^(?:unmute yourself|unmute mavi|speak again|you can talk again)$", lambda m, r, n, s: A("speech_mute", muted="no")))
        W(rx(r"^(?:stop|cancel|halt|abort|enough|that's enough|stop it|stop that|stop everything|stop all|stop now|stop talking|stop speaking"
             r"|stop (?:the )?(?:scrolling|scroll|typing|automation|action|task))$", lambda m, r, n, s: A("stop_all")))
        # --- power (always confirmed in _run) and lock
        W(rx(r"^(?:cancel|abort) (?:the )?(?:shutdown|restart|reboot|shut down)$", lambda m, r, n, s: A("power_cancel")))
        W(rx(r"^(?:shut ?down|power off)(?: the)?(?: computer| pc| laptop| system| windows)?(?: now)?$|^turn off (?:the )?(?:computer|pc|laptop|system)$", lambda m, r, n, s: A("shutdown")))
        W(rx(r"^(?:restart|reboot)(?: the)?(?: computer| pc| laptop| system| windows)?(?: now)?$", lambda m, r, n, s: A("restart")))
        W(rx(r"^(?:put (?:the |my )?(?:computer|pc|laptop|system) (?:to|in) sleep|sleep(?: mode)?|sleep (?:the )?(?:computer|pc|laptop)|go to sleep)$", lambda m, r, n, s: A("sleep")))
        W(rx(r"^(?:sign|log) ?(?:out|off)(?: of)?(?: windows| the computer| my account| my pc| the pc)?$", lambda m, r, n, s: A("signout")))
        W(rx(r"^lock(?: the| my)?(?: screen| computer| pc| laptop| session| windows)?$", lambda m, r, n, s: A("lock")))
        # --- settings pages
        def settings(m, r, n, s):
            page = re.sub(r"^windows ", "", m.group(1))
            return A("open_settings", page=page) if page in SETTINGS_PAGES else None
        W(rx(r"^(?:open|show|go to) (?:the )?(.+?) settings$", settings))
        # --- volume / brightness
        W(rx(rf"^(?:set |turn |make )?(?:the )?(browser|chrome|youtube|video) volume (?:to |at )?{pct}$", lambda m, r, n, s: A("browser_volume", value=int(m.group(2)), relative="no")))
        W(rx(rf"^(increase|raise|turn up|lower|decrease|reduce|turn down) (?:the )?(?:browser|chrome|youtube|video) volume(?: by {pct})?$",
             lambda m, r, n, s: A("browser_volume", value=(int(m.group(2) or 10)) * (1 if m.group(1) in ("increase", "raise", "turn up") else -1), relative="yes")))
        W(rx(rf"^(?:(?:set|change|make|put|turn|adjust) )?(?:the )?(?:(?:system|master|computer|pc) )?volume(?: level)?(?: to| at)? {pct}$|^volume {pct}$",
             lambda m, r, n, s: A("volume_set", percent=int(m.group(1) or m.group(2)))))
        W(rx(rf"^(?:(?:increase|raise|turn up|boost) (?:the )?(?:system )?volume|volume up|louder|turn it up)(?: by {pct})?$",
             lambda m, r, n, s: A("volume_change", delta=int(m.group(1) or 10))))
        W(rx(rf"^(?:(?:decrease|lower|reduce|turn down) (?:the )?(?:system )?volume|volume down|quieter|softer|turn it down)(?: by {pct})?$",
             lambda m, r, n, s: A("volume_change", delta=-int(m.group(1) or 10))))
        W(rx(r"^mute(?: the)?(?: volume| sound| audio| speakers| computer| pc| system)?$", lambda m, r, n, s: A("volume_mute", state="yes")))
        W(rx(r"^unmute(?: the)?(?: volume| sound| audio| speakers| computer| pc| system)?$", lambda m, r, n, s: A("volume_mute", state="no")))
        W(rx(r"^(?:what(?:'s| is) (?:the )?(?:current )?volume(?: level)?|(?:show|tell me|get) (?:me )?(?:the )?(?:current )?volume(?: level)?|how loud is it|volume level)$", lambda m, r, n, s: A("volume_show")))
        W(rx(rf"^(?:(?:set|change|make|put|adjust) )?(?:the )?(?:screen )?brightness(?: level)?(?: to| at)? {pct}$", lambda m, r, n, s: A("brightness", mode="set", value=int(m.group(1)))))
        W(rx(rf"^(?:(?:increase|raise|turn up|brighten)(?: the)?(?: screen)?(?: brightness)?|brightness up)(?: by {pct})?$", lambda m, r, n, s: A("brightness", mode="change", value=int(m.group(1) or 10))))
        W(rx(rf"^(?:(?:decrease|lower|reduce|turn down|dim)(?: the)?(?: screen)?(?: brightness)?|brightness down)(?: by {pct})?$", lambda m, r, n, s: A("brightness", mode="change", value=-int(m.group(1) or 10))))
        W(rx(r"^(?:what(?:'s| is) (?:the )?(?:current )?(?:screen )?brightness|(?:show|get) (?:the )?brightness)$", lambda m, r, n, s: A("brightness", mode="show", value=0)))
        # --- alarms / timers / reminders
        W(rx(r"^(?:list|show|check|tell me|what are|what(?:'s| is))\b.*\b(?:alarms?|timers?|reminders?)\b.*$", lambda m, r, n, s: A("alarm_list")))
        W(rx(r"^(?:cancel|delete|remove|clear|turn off)\b.*\b(?:alarms?|timers?|reminders?)\b.*$", lambda m, r, n, s: A("alarm_cancel", text=n)))
        W(rx(r"^remind me\b.+$", lambda m, r, n, s: A("set_reminder", text=words_to_digits(r)), use_raw=True))
        W(rx(r"^(?:set|start|create|begin|make|run|add|put)\b.*\btimer\b.*$|^timer\b.*$", lambda m, r, n, s: A("set_timer", text=n)))
        W(rx(r"^(?:set|create|add|make|schedule)\b.*\balarm\b.*$|^wake me(?: up)?\b.*$", lambda m, r, n, s: A("set_alarm", text=n)))
        # --- screen understanding (before generic "open/search" rules)
        W(self._screen_rule)
        # --- browser / web
        yt_q = lambda m, r, n, s: A("youtube_search", query=m.group(1).strip())
        W(rx(r"^(?:open )?youtube(?: and| then)? (?:search|find|look up|look for)(?: for)? (.+)$", yt_q))
        W(rx(r"^(?:search|find|look up|look for)(?: for)? (.+?) (?:on|in) youtube$", yt_q))
        W(rx(r"^(?:search|find|look up|look for) youtube for (.+)$|^youtube search (?:for )?(.+)$",
             lambda m, r, n, s: A("youtube_search", query=(m.group(1) or m.group(2)).strip())))
        W(rx(r"^(?:pause|resume|play|continue|unpause)(?: the)?(?: video| music| song| media| youtube| playback| it)?$|^play/pause$|^toggle (?:play|playback)$", lambda m, r, n, s: A("media_toggle")))

        def play(m, r, n, s):
            q = m.group(1).strip()
            return None if q in ("video", "the video", "it", "music", "song", "media", "this") else A("youtube_play", query=q)
        W(rx(r"^(?:play|watch)(?: me)?(?: a| an| some| the)?(?: video| videos| song| songs| music| tutorial| tutorials)?(?: about| on| of| for| by)? (.+?)(?: on youtube)?$", play))
        W(rx(r"^(?:open|go to|launch|start|visit)(?: the)? (youtube|google|gmail|github|maps|google maps|wikipedia|stack overflow|stackoverflow|netflix|reddit|twitter|whatsapp web)(?: website| site| in chrome)?$",
             lambda m, r, n, s: A("open_site", site=m.group(1))))

        def url_rule(m, r, n, s):
            cand = m.group(1)
            if re.match(r"^(?:https?://)?[\w\-]+(?:\.[\w\-]+)+(?::\d+)?(?:[/?#]\S*)?$", cand, re.I):
                return A("open_url", url=cand)
            return None
        W(rx(r"^(?:open|go to|visit|navigate to|browse to|load)\s+(\S+)$", url_rule, use_raw=True))
        W(rx(r"^(?:search|google|look up)(?: on)?(?: (?:chrome|google|the web|the internet|online|web))?(?: for)? (.+)$",
             lambda m, r, n, s: None if m.group(1).startswith("youtube") else A("web_search", query=m.group(1).strip())))
        tab = lambda op: (lambda m, r, n, s: A("browser_keys", op=op))
        W(rx(r"^(?:switch to |go to |show )?(?:the )?next tab$", tab("next_tab")))
        W(rx(r"^(?:switch to |go to |show )?(?:the )?(?:previous|last|prior) tab$", tab("prev_tab")))
        W(rx(r"^(?:open |create |make )?(?:a )?new tab$", tab("new_tab")))
        W(rx(r"^close (?:this |the |current )?tab$", tab("close_tab")))
        W(rx(r"^reopen (?:the )?(?:last )?closed tab$", tab("reopen_tab")))
        W(rx(r"^(?:go |navigate )?back$|^go back(?: a page)?$|^previous page$", tab("back")))
        W(rx(r"^(?:go |navigate )?forward$|^go forward$|^next page$", tab("forward")))
        W(rx(r"^(?:refresh|reload)(?: the| this)?(?: page| tab| website)?$", tab("refresh")))
        W(rx(r"^(?:go to|switch to|open) tab (\d)$", lambda m, r, n, s: A("browser_keys", op="tab_n", n=int(m.group(1)))))
        W(rx(r"^(?:summari[sz]e|sum up|give me a summary of|tl;?dr)(?: of)?(?: the| this)?(?: web)?(?: page| website| article| tab| site| blog post)?(?: i(?:'m| am) (?:viewing|on|looking at|reading))?(?: in (?:chrome|the browser))?$", lambda m, r, n, s: A("page_summarize")))
        W(rx(r"^read(?: out)?(?: the)?(?: (?:visible|current|this))? (?:page|web ?page|website|article)(?: content| text)?(?: aloud| out loud)?$", lambda m, r, n, s: A("page_read")))
        # --- typing
        placeholder = re.compile(r"^(?:this|that|the|a|my|some)\s+(?:paragraph|text|message|sentence|content|essay|email|letter|note)s?$", re.I)

        def type_into(m, r, n, s):
            text, target = m.group(1).strip(), m.group(2).strip()
            if placeholder.match(text):
                return A("await_dictation", target=target)
            return A("type_text", text=text, target=target)
        W(rx(r"^type\s*:\s*(.+)$", lambda m, r, n, s: A("type_text", text=m.group(1).strip()), use_raw=True))
        W(rx(r"^type\s+[\"\u201c](.+?)[\"\u201d]\s*(?:(?:into|in|on)\s+(?:the\s+)?([\w .+\-]{2,40}))?$",
             lambda m, r, n, s: A("type_text", text=m.group(1), target=(m.group(2) or "").strip() or None), use_raw=True))
        W(rx(r"^type\s+(.+?)\s+(?:into|in|on)\s+(?:the\s+)?([\w .+\-]{2,40})$", type_into, use_raw=True))
        W(rx(r"^type\s+(?:this|a|the|my)\s+(?:paragraph|text|message|sentence|content|essay|email|letter|note)$", lambda m, r, n, s: A("await_dictation", target=None), use_raw=True))
        W(rx(r"^type\s+(.+)$", lambda m, r, n, s: A("type_text", text=m.group(1).strip()) if s == "voice" else None, use_raw=True))
        # --- keyboard / mouse
        W(rx(r"^(select all|copy|cut|paste|undo|redo|save)(?: this| that| it| the selection| the file| the document| here)?$", lambda m, r, n, s: A("shortcut", name=m.group(1))))
        W(rx(r"^press (.+?)(?: (\d{1,2}) times?)?$", lambda m, r, n, s: A("press_keys", keys=m.group(1), times=int(m.group(2) or 1))))
        W(rx(r"^(?:left[- ]?)?click$", lambda m, r, n, s: A("click", kind="left")))
        W(rx(r"^double[- ]?click$", lambda m, r, n, s: A("click", kind="double")))
        W(rx(r"^right[- ]?click$", lambda m, r, n, s: A("click", kind="right")))
        W(rx(r"^(?:(double|right)[- ]?)?click (?:at|on) (\d+)(?: |x|,)\s*(\d+)$", lambda m, r, n, s: A("click_at", x=int(m.group(2)), y=int(m.group(3)), kind={"double": "double", "right": "right"}.get(m.group(1), "left"))))
        W(rx(r"^move (?:the )?(?:mouse|cursor|pointer) to (\d+)(?: |x|,)\s*(\d+)$", lambda m, r, n, s: A("move_to", x=int(m.group(1)), y=int(m.group(2)))))
        W(rx(r"^move (?:the )?(?:mouse|cursor|pointer) (left|right|up|down)(?: by (\d+)(?: pixels?| px)?)?$", lambda m, r, n, s: A("move_by", direction=m.group(1), pixels=int(m.group(2) or 100))))
        W(rx(r"^scroll (up|down) (?:a bit|a little|slightly|once|one page|a page)$|^page (up|down)$", lambda m, r, n, s: A("scroll_step", direction=m.group(1) or m.group(2))))
        W(rx(r"^scroll to (?:the )?(top|bottom)(?: of the page)?$", lambda m, r, n, s: A("press_keys", keys="ctrl+home" if m.group(1) == "top" else "ctrl+end", times=1)))
        W(self._scroll_rule)
        # --- windows & apps
        W(rx(r"^(?:switch|go|alt tab) to (?:the )?(.+?)(?: window| app)?$", lambda m, r, n, s: A("switch_window", name=m.group(1))))
        W(rx(r"^(minimi[sz]e|maximi[sz]e)(?: (?:this|the current|the active|current|active))?(?: window)?$", lambda m, r, n, s: A("window_op", op=m.group(1)[:3].replace("min", "minimize").replace("max", "maximize"))))
        W(rx(r"^(minimi[sz]e|maximi[sz]e) (?:the )?(.+?)(?: window| app)?$", lambda m, r, n, s: A("window_op", op="minimize" if m.group(1).startswith("min") else "maximize", name=m.group(2))))
        W(rx(r"^close (?:this|the current|the active|current|active|the)?\s?(?:window|app|application|program)$", lambda m, r, n, s: A("window_op", op="close")))
        W(rx(r"^close (?:the )?(.+?)(?: window| app| application| program)?$", lambda m, r, n, s: A("window_op", op="close", name=m.group(1))))
        W(rx(r"^(?:open|launch|start|fire up)(?: up)? (?:the )?(.+?)(?: app| application| program)?$", lambda m, r, n, s: A("open_app", name=m.group(1))))

    def _screen_rule(self, raw: str, n: str, source: str):
        if len(raw) > 240 or "\n" in raw:
            return None
        region = re.search(r"\b(?:region|selection|part of (?:my |the )?screen|select an area|an area)\b", n)
        hint = WINDOW_HINT_RE.search(n)
        if region:
            scope, window = "region", None
        elif hint:
            scope, window = "window", hint.group(1).replace("vscode", "vs code")
        elif re.search(r"\b(?:this|the|active|current) window\b", n):
            scope, window = "window", None
        else:
            scope, window = "screen", None
        if re.match(r"^(?:take|capture|grab) (?:a )?screenshot$", n):
            return A("take_screenshot")
        if re.match(r"^(?:refresh|retake|update|redo)(?: the)? (?:screenshot|screen capture|capture|screen)$|^look again$", n):
            return A("refresh_screen")
        if re.match(r"^(?:read|ocr|extract)(?: me)?(?: all)?(?: the)?(?: visible)?(?: text| words)? (?:on|from|in|of)(?: my| the| this)? (?:screen|window|display|region)$|^read (?:my|the) screen$", n) \
                or re.match(r"^read (?:the )?(?:text|words)(?: in| from| of)? (?:a |the )?(?:region|selection)$", n):
            return A("read_screen", scope=scope, window=window)
        screen_words = (r"\b(?:my|the|this|current) (?:screen|display)\b|\bon screen\b|\bscreenshot\b|\bwhat(?:'s| is) (?:displayed|shown|showing|visible)\b"
                        r"|\bwhat(?:'s| is) on (?:my|the) screen\b")
        thing = (r"\b(?:explain|what does|what is|why is|why does|why am i|how do i fix|fix|debug|help me with|what's wrong with|whats wrong with|summari[sz]e|translate) "
                 r"(?:this|the|that|these|those|my) (?:error|errors|dialog(?: box)?|message|warning|exception|traceback|stack trace|popup|pop-up|code|line|function|program|script|window|output|problem|issue)\b")
        failing = r"\bwhy (?:is|does|won't|isn't|doesn't) (?:this|my) (?:python |java |c\+\+ |javascript )?(?:program|code|script|app|project)\b.*\b(?:fail|failing|crash|crashing|work|working|run|running|error)"
        click = r"\bwhat (?:should|do) i (?:click|press|do|select|choose)(?: next)?\b|\btell me what i should (?:click|do|press)\b"
        read_err = r"^(?:read|show me|find) (?:the )?(?:error|errors|exception|message|warning)\b"
        if re.search(screen_words, n) or re.search(thing, n) or re.search(failing, n) or re.search(click, n) \
                or re.search(read_err, n) or re.match(r"^(?:look at|analy[sz]e|check|inspect|describe)\b.*\b(?:screen|window|region|display)\b", n):
            question = raw if len(raw.split()) > 3 else DEFAULT_SCREEN_QUESTION
            if re.match(r"^(?:look at|analy[sz]e|check|inspect|describe)\b.*\b(?:screen|window|region|display)$", n):
                question = DEFAULT_SCREEN_QUESTION
            return A("analyze_screen", question=question, scope=scope, window=window)
        return None

    def _scroll_rule(self, raw: str, n: str, source: str):
        if not n.startswith("scroll") and not re.match(r"^(?:reverse|flip) scrolling$", n):
            return None
        if re.search(r"\b(?:the other way|reverse|opposite|flip)\b", n):
            return A("scroll", direction="reverse", speed=None)
        speed = None
        for pat, val in ((r"\bvery (?:slow|slowly)\b", "very slow"), (r"\bvery (?:fast|quickly)\b", "very fast"),
                         (r"\b(?:faster|quicker|speed up)\b", "faster"), (r"\bslower\b", "slower"),
                         (r"\b(?:slow|slowly)\b", "slow"), (r"\b(?:fast|quickly|quick)\b", "fast"), (r"\bnormal\b", "normal")):
            if re.search(pat, n):
                speed = val
                break
        d = "up" if re.search(r"\bup\b", n) else "down" if re.search(r"\bdown\b", n) else "keep"
        if d == "keep" and speed is None and n != "scroll":
            return None
        if d == "keep" and not self.app_scrolling():
            d = "down"
        return A("scroll", direction=d, speed=speed)

    def app_scrolling(self) -> bool:
        return bool(self.app and self.app.win and self.app.win.scroller.running)

    # ------------------------------------------------------------------ parse / run
    def parse(self, raw: str, source: str = "text") -> Optional[list[Action]]:
        raw = raw.strip()
        n = normalize(raw)
        for rule in self.rules:
            res = rule(raw, n, source)
            if res:
                return res if isinstance(res, list) else [res]
        return None

    def parse_immediate(self, raw: str) -> Optional[list[Action]]:
        acts = self.parse(raw, "text")
        return acts if acts and all(a.name in self.IMMEDIATE for a in acts) else None

    # ------------------------------------------------------------------ handlers
    def _win(self) -> WindowsController:
        if not self.app or not self.app.win:
            raise MaviError("Desktop control only works on Windows 10/11.")
        return self.app.win

    def _h_help(self) -> Result:
        return Result(True, HELP_TEXT, speak="I can control apps, the browser, volume, alarms, and your screen. The list is in the chat.")

    def _h_listen_start(self) -> Result:
        self.app.start_voice(continuous=True)
        w = " Say 'MAVI, ...' before each command." if self.app.cfg.wake_enabled else ""
        return Result(True, "Listening is on (continuous)." + w + " Say 'MAVI, stop listening' or press Stop to end it.", speak="Listening.")

    def _h_listen_stop(self) -> Result:
        was = self.app.speech.stop_listening()
        return Result(True, "Stopped listening." if was else "I wasn't listening.")

    def _h_repeat(self) -> Result:
        last = self.app.speech.last_spoken
        if not last:
            return Result(False, "I haven't said anything yet.")
        self.app.speech.say(last)
        return Result(True, f"I said: {last}", speak="")

    def _h_speech_rate(self, direction: str) -> Result:
        rate = self.app.speech.change_rate(25 if direction == "faster" else -25)
        return Result(True, f"Speaking {direction} (rate {rate}).", speak=f"Speaking {direction}.")

    def _h_speech_mute(self, muted: str) -> Result:
        self.app.speech.set_muted(muted == "yes")
        return Result(True, "My voice is muted (I'll still answer in text)." if muted == "yes" else "My voice is back on.",
                      speak=None if muted == "no" else "")

    def _h_stop_all(self) -> Result:
        self.app.stop_all()
        return Result(True, "Stopped: scrolling, typing, speech and alarm sound are cancelled.", speak="")

    def _h_alarm_stop(self) -> Result:
        ringing = self.app.alarm_sound.ringing
        self.app.dismiss_alarm_popups()
        return Result(True, "Alarm stopped." if ringing else "No alarm is ringing.", speak="")

    def _h_await_dictation(self, target: Optional[str]) -> Result:
        self.pending_dictation = (target, time.time())
        where = f" into {target}" if target else " into the focused window"
        return Result(True, f"Okay - tell me (or paste) the text and I'll type it{where}. Say 'cancel' to abort.")

    def _h_power(self, kind: str) -> Result:
        return Result(True, self._win().power(kind))

    def _h_power_cancel(self) -> Result:
        return Result(True, self._win().cancel_power())

    def _h_lock(self) -> Result:
        return Result(True, self._win().lock(), speak="")

    def _h_volume_set(self, percent: int) -> Result:
        got = self._win().audio.set(percent)
        self.app.update_volume_bar(got)
        return Result(True, f"Volume set to {got}%.")

    def _h_volume_change(self, delta: int) -> Result:
        got = self._win().audio.change(delta)
        self.app.update_volume_bar(got)
        return Result(True, f"Volume {'increased' if delta > 0 else 'decreased'}" + (f" to {got}%." if got >= 0 else "."))

    def _h_volume_mute(self, state: str) -> Result:
        self._win().audio.mute(state == "yes")
        return Result(True, "Muted." if state == "yes" else "Unmuted.")

    def _h_volume_show(self) -> Result:
        a = self._win().audio
        v, muted = a.get(), a.is_muted()
        if v is None:
            raise MaviError("I can't read the volume level (install pycaw and comtypes: pip install pycaw comtypes).")
        self.app.update_volume_bar(v)
        return Result(True, f"The volume is {v}%" + (" (muted)." if muted else "."))

    def _h_browser_volume(self, value: int, relative: str) -> Result:
        return Result(True, self.app.browser.page_volume(value, relative == "yes"))

    def _h_brightness(self, mode: str, value: int) -> Result:
        return Result(True, self._win().brightness(mode, value))

    def _h_open_settings(self, page: str) -> Result:
        return Result(True, self._win().open_settings(page))

    def _h_open_app(self, name: str) -> Result:
        return Result(True, self._win().open_app(name))

    def _h_switch_window(self, name: str) -> Result:
        return Result(True, self._win().switch_window(name))

    def _h_window_op(self, op: str, name: Optional[str] = None) -> Result:
        return Result(True, self._win().window_op(op, name))

    def _h_type_text(self, text: str, target: Optional[str] = None) -> Result:
        return Result(True, self._win().type_text(text, target))

    def _h_press_keys(self, keys: str, times: int = 1) -> Result:
        return Result(True, self._win().press_keys(keys, times))

    def _h_shortcut(self, name: str) -> Result:
        return Result(True, self._win().shortcut(name))

    def _h_click(self, kind: str) -> Result:
        return Result(True, self._win().click(kind))

    def _h_click_at(self, x: int, y: int, kind: str) -> Result:
        return Result(True, self._win().click_at(x, y, kind))

    def _h_move_to(self, x: int, y: int) -> Result:
        return Result(True, self._win().move_to(x, y))

    def _h_move_by(self, direction: str, pixels: int) -> Result:
        return Result(True, self._win().move_by(direction, pixels))

    def _h_scroll(self, direction: str, speed: Optional[str] = None) -> Result:
        return Result(True, self._win().scroll(direction, speed))

    def _h_scroll_step(self, direction: str) -> Result:
        return Result(True, self._win().scroll_step(direction))

    def _h_open_url(self, url: str) -> Result:
        try:
            return Result(True, self.app.browser.open_url(url))
        except ValueError as exc:
            return Result(False, str(exc))

    def _h_open_site(self, site: str) -> Result:
        return Result(True, self.app.browser.open_url(KNOWN_SITES[site]))

    def _h_web_search(self, query: str) -> Result:
        return Result(True, self.app.browser.google(query))

    def _h_youtube_search(self, query: str) -> Result:
        return Result(True, self.app.browser.youtube_search(query))

    def _h_youtube_play(self, query: str) -> Result:
        return Result(True, self.app.browser.youtube_search(query))      # (BrowserController has no youtube_play) - the user's own browser

    def _h_media_toggle(self) -> Result:
        return Result(True, self.app.browser.media_toggle())

    def _h_browser_keys(self, op: str, n: Optional[int] = None) -> Result:
        table = {"next_tab": (("ctrl", "tab"), "Switched to the next tab"),
                 "prev_tab": (("ctrl", "shift", "tab"), "Switched to the previous tab"),
                 "new_tab": (("ctrl", "t"), "Opened a new tab"), "close_tab": (("ctrl", "w"), "Closed the tab"),
                 "back": (("alt", "left"), "Went back"), "forward": (("alt", "right"), "Went forward"),
                 "refresh": (("f5",), "Refreshed the page"), "reopen_tab": (("ctrl", "shift", "t"), "Reopened the closed tab")}
        if op == "tab_n":
            if not n:
                raise MaviError("Which tab number?")
            return Result(True, self.app.browser.keys("ctrl", str(n), label=f"Switched to tab {n}"))
        keys, label = table[op]
        return Result(True, self.app.browser.keys(*keys, label=label))

    def _h_page_summarize(self) -> Result:
        text = self.app.browser.summarize()
        return Result(True, text, speak=speakable(text))

    def _h_page_read(self) -> Result:
        title, text = self.app.browser.read_page()
        excerpt = re.sub(r"\n{3,}", "\n\n", text.strip())
        return Result(True, f"Visible text of '{title[:60]}' ({len(text)} characters; first part shown):\n\n{excerpt[:1800]}",
                      speak=speakable(excerpt[:500]))

    # --- alarms
    def _h_set_timer(self, text: str) -> Result:
        secs = TimeParser.parse_duration(text)
        if not secs or secs <= 0:
            raise MaviError("I couldn't tell how long. Try: 'set a timer for 10 minutes'.")
        if secs > 30 * 86400:
            raise MaviError("Timers are limited to 30 days.")
        a = self.app.alarms.add("timer", time.time() + secs, "Timer")
        return Result(True, f"Timer #{a.id} set for {fmt_duration(secs)} (rings at {fmt_when(a.due)}). MAVI must stay running for it to ring.",
                      speak=f"Timer set for {fmt_duration(secs)}.")

    def _h_set_alarm(self, text: str) -> Result:
        secs = TimeParser.parse_duration(text)
        try:
            due = time.time() + secs if secs else TimeParser.parse_clock(text).timestamp()
        except ValueError as exc:
            raise MaviError(str(exc))
        if due - time.time() > 30 * 86400:
            raise MaviError("Alarms are limited to 30 days ahead.")
        a = self.app.alarms.add("alarm", due, "Alarm")
        return Result(True, f"Alarm #{a.id} set for {fmt_when(a.due)}. MAVI must stay running for it to ring "
                            "(for wake-up alarms use the Windows Alarms & Clock app or Task Scheduler).",
                      speak=f"Alarm set for {fmt_when(a.due)}.")

    def _h_set_reminder(self, text: str) -> Result:
        t = text.strip()
        m = re.match(r"^remind me\s+((?:in|at|on|tomorrow)\b.*?)\s+to\s+(.+)$", t, re.I)
        if m:
            when, what = m.group(1), m.group(2)
        else:
            m = re.match(r"^remind me to\s+(.+?)\s+((?:in|at|on|tomorrow)\b.*)$", t, re.I)
            if not m:
                raise MaviError("Try: 'remind me in 30 minutes to study' or 'remind me to call mom at 5 PM'.")
            what, when = m.group(1), m.group(2)
        secs = TimeParser.parse_duration(when)
        try:
            due = time.time() + secs if secs else TimeParser.parse_clock(when).timestamp()
        except ValueError as exc:
            raise MaviError(str(exc))
        a = self.app.alarms.add("reminder", due, what.strip()[:120])
        return Result(True, f"Reminder #{a.id} set for {fmt_when(a.due)}: {a.label}. MAVI must stay running for it to fire.",
                      speak=f"Reminder set for {fmt_when(a.due)}.")

    def _h_alarm_list(self) -> Result:
        items = self.app.alarms.list()
        if not items:
            return Result(True, "You have no active alarms, timers or reminders.")
        lines = [f"#{a.id} {a.kind.title()}: {a.label} - {fmt_when(a.due)} (in {fmt_duration(int(a.due - time.time()))})" for a in items]
        return Result(True, "Active:\n" + "\n".join(lines), speak=f"You have {len(items)} active.")

    def _h_alarm_cancel(self, text: str) -> Result:
        n = TimeParser.prep(text)
        kind = next((k for k in ("alarm", "timer", "reminder") if re.search(rf"\b{k}s?\b", n)), None)
        items = [a for a in self.app.alarms.list() if kind is None or a.kind == kind]
        if not items:
            raise MaviError(f"There's no active {kind or 'alarm, timer or reminder'} to cancel.")
        ids: list[int] = []
        if re.search(r"\b(?:all|every|everything)\b", n):
            ids = [a.id for a in items]
        elif (m := re.search(r"#\s*(\d+)\b|\b(?:number|id)\s+(\d+)\b|\b(?:alarm|timer|reminder)\s+(\d+)\s*$", n)):
            want = int(next(g for g in m.groups() if g))
            ids = [a.id for a in items if a.id == want]
        elif (m := re.search(r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|(?<![\d:])(\d{1,2}):(\d{2})\b", n)):
            h = int(m.group(1) or m.group(4))
            mi = int(m.group(2) or m.group(5) or 0)
            ap = m.group(3)
            for a in items:
                dt = datetime.fromtimestamp(a.due)
                hour_ok = (dt.hour == (h % 12 + (12 if ap == "pm" else 0))) if ap else (dt.hour == h or dt.hour % 12 == h % 12)
                if hour_ok and dt.minute == mi:
                    ids.append(a.id)
        elif len(items) == 1:
            ids = [items[0].id]
        else:
            lines = [f"#{a.id} {a.kind}: {a.label} at {fmt_when(a.due)}" for a in items]
            return Result(False, "Which one should I cancel? Say e.g. 'cancel alarm 2'.\n" + "\n".join(lines))
        if not ids:
            raise MaviError("I couldn't find an active item matching that.")
        count = self.app.alarms.cancel(ids)
        self.app.refresh_alarms()
        return Result(True, f"Cancelled {count} item{'s' if count != 1 else ''}.")

    # --- screen
    def _h_analyze(self, question: str, scope: str = "screen", window: Optional[str] = None) -> Result:
        ans = self.app.vision.analyze(question, scope, window)
        return Result(True, ans, speak=speakable(ans))

    def _h_read_screen(self, scope: str = "screen", window: Optional[str] = None) -> Result:
        text = self.app.vision.read(scope, window)
        return Result(True, f"Text I read ({len(text)} characters, OCR may contain mistakes):\n\n{text[:3500]}",
                      speak=speakable(text[:350]))

    def _h_take_screenshot(self) -> Result:
        return Result(True, f"Screenshot saved to {self.app.vision.save_screenshot()}", speak="Screenshot saved.")

    def _h_refresh_screen(self) -> Result:
        v = self.app.vision
        scope, window = v.last_scope
        ans = v.analyze(v.last_question or DEFAULT_SCREEN_QUESTION, scope, window)
        return Result(True, ans, speak=speakable(ans))


