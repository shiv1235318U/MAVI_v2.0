# -*- coding: utf-8 -*-
"""Flexible intent engine: English / Hindi / Hinglish text -> a structured plan of registered tools.

Steps (see the project README for the full pipeline):
  normalise -> tokenise -> merge multi-word names -> classify words (verb / noun / platform / app / particle ...)
  -> split into clauses -> build a *frame* per clause (verbs, platform, target, text, flags)
  -> apply domain rules to turn the frame into tool actions -> resolve "it / this / usko / is account" from the
  conversation context -> return a Plan.

Nothing here executes anything, and nothing is a shell command: a Plan is a list of ``Action(tool, args)``
that the ToolExecutor validates against the tool registry before running.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..textutil import words_to_digits
from ..tools import A, Action
from .context import ConversationContext
from .lexicon import (DEICTICS, LATEST_WORDS, PARTICLES, PHRASES, PRONOUNS_STANDALONE, SURPRISE_WORDS, classify,
                      devanagari_to_roman, has_devanagari)

# --------------------------------------------------------------------------
# Plan + tokens
# --------------------------------------------------------------------------
@dataclass
class Plan:
    goal: str
    steps: list = field(default_factory=list)      # list[Action]
    confidence: float = 0.0
    source: str = "rules"                           # rules | legacy | llm
    clarify: Optional[str] = None
    expected: str = ""
    reply: Optional[str] = None                     # direct chat answer (LLM planner only)


@dataclass
class Tok:
    raw: str
    norm: str
    cls: str = "free"       # verb noun platform app particle deictic pron free num quoted url email phone handle punct
    key: str = ""
    poss: bool = False
    start: int = 0
    end: int = 0


TOKEN_RE = re.compile(r"""
    (?P<quoted>"[^"\n]+"|\u201c[^\u201d\n]+\u201d|\u2018[^\u2019\n]+\u2019|(?<![\w])'[^'\n]{2,}'(?![\w]))
  | (?P<url>https?://\S+|www\.\S+|\b[\w-]+\.(?:com|in|org|net|io|co|tv|app|dev|ai)\b(?:/\S*)?)
  | (?P<email>[\w.+-]+@[\w-]+\.[\w.-]+)
  | (?P<phone>\+?\d[\d\s\-()]{6,}\d)
  | (?P<handle>@[\w.]+)
  | (?P<word>[\w\u0900-\u097F]+(?:[._'\u2019\-][\w\u0900-\u097F]+)*)
  | (?P<punct>[.!?;\u0964]+|,)
""", re.X | re.U)

CONJ = {"and", "aur", "phir", "fir", "then", "tab", "baad"}
AUX_AFTER_KAR = {"do", "de", "dena", "diya", "lo", "le", "sakte", "sakta", "sakti", "raha", "rahi", "rahe", "na",
                 "dijiye", "dijie", "denge", "den", "dein", "diye", "lena"}
MSG_MARKERS = {"saying", "says", "say", "ki", "ke-liye-ki", "bolo", "bolna"}
QUESTION_WORDS = {"kya", "what", "kaun", "kyun", "kyon", "why", "how", "kaise", "kitna", "which", "kaunsa", "whats"}
TOPIC_NOUNS = {"tutorial", "tutorials", "trailer", "song", "songs", "gaana", "gana", "gaane", "music", "movie",
               "episode", "lesson", "course", "vlog", "vlogs", "podcast"}
LANGS = {"python": "python", "py": "python", "javascript": "javascript", "js": "javascript", "node": "javascript",
         "html": "html", "web": "html", "website": "html", "java": "java", "cpp": "cpp"}
GAME_TYPES = {"snake": "snake", "pong": "pong", "tictactoe": "tictactoe", "xo": "tictactoe", "flappy": "snake",
              "pacman": "snake", "memory": "memory"}
LOCATIONS = {"desktop": "desktop", "documents": "documents", "document": "documents", "downloads": "downloads"}


def _digits_ok(s: str) -> bool:
    d = re.sub(r"\D", "", s)
    return 8 <= len(d) <= 15


def tokenize(text: str) -> list[Tok]:
    toks: list[Tok] = []
    for m in TOKEN_RE.finditer(text):
        kind, s = m.lastgroup, m.group()
        st, en = m.start(), m.end()
        if kind == "quoted":
            inner = s[1:-1].strip()
            toks.append(Tok(inner, inner.lower(), "quoted", start=st, end=en))
        elif kind == "url":
            toks.append(Tok(s.rstrip(".,)"), s.lower().rstrip(".,)"), "url", start=st, end=en))
        elif kind == "email":
            toks.append(Tok(s, s.lower(), "email", start=st, end=en))
        elif kind == "phone":
            if _digits_ok(s):
                toks.append(Tok(s.strip(), re.sub(r"[^\d+]", "", s), "phone", start=st, end=en))
            else:
                for dm in re.finditer(r"\d+", s):
                    toks.append(Tok(dm.group(), dm.group(), "num", start=st + dm.start(), end=st + dm.end()))
        elif kind == "handle":
            toks.append(Tok(s, s[1:].lower(), "handle", start=st, end=en))
        elif kind == "punct":
            toks.append(Tok(s, "." if s[0] in ".!?;\u0964" else ",", "punct", start=st, end=en))
        else:
            raw, poss = s, False
            if re.search(r"['\u2019]s$", raw, re.I):
                raw, poss = raw[:-2], True
            norm = raw.lower()
            dev = has_devanagari(norm)
            if dev:
                norm = devanagari_to_roman(norm)
            t = Tok(raw, norm, "free", poss=poss, start=st, end=en)
            if norm.isdigit():
                t.cls = "num"
            else:
                c = classify(norm, dev)
                if c:
                    t.cls, t.key = c
                elif norm in PRONOUNS_STANDALONE:
                    t.cls = "pron"
                elif norm in DEICTICS:
                    t.cls = "deictic"
                elif norm in PARTICLES:
                    t.cls = "particle"
            if t.norm in PARTICLES and t.cls == "free":
                t.cls = "particle"
            toks.append(t)
    return _merge_phrases(toks)


_PHRASES_SORTED = sorted(((a.split(), b) for a, b in PHRASES), key=lambda x: -len(x[0]))


def _merge_phrases(toks: list[Tok]) -> list[Tok]:
    out: list[Tok] = []
    i = 0
    while i < len(toks):
        hit = None
        for parts, repl in _PHRASES_SORTED:
            n = len(parts)
            if i + n <= len(toks) and all(toks[i + k].cls not in ("quoted", "punct") and toks[i + k].norm == parts[k]
                                          for k in range(n)):
                hit = (n, repl)
                break
        if hit:
            n, repl = hit
            first, last = toks[i], toks[i + n - 1]
            t = Tok(" ".join(x.raw for x in toks[i:i + n]), repl, "free", start=first.start, end=last.end)
            c = classify(repl)
            if c:
                t.cls, t.key = c
            elif repl == "naamka":
                t.cls = "particle"
            out.append(t)
            i += n
        else:
            out.append(toks[i])
            i += 1
    return out


# --------------------------------------------------------------------------
# Clauses and frames
# --------------------------------------------------------------------------
def collapse_message_text(toks: list[Tok], text: str) -> list[Tok]:
    """After 'saying' / 'ki' / ':' following a message verb, the rest of the sentence is the message text."""
    seen_verb = False
    for i, t in enumerate(toks):
        if t.cls == "verb" and t.key in ("message", "reply"):
            seen_verb = True
        elif seen_verb and t.cls != "quoted" and (t.norm in MSG_MARKERS or t.raw == ":") and i + 1 < len(toks):
            body = text[t.end:].strip(" :,.-")
            if body:
                return toks[:i + 1] + [Tok(body, body.lower(), "quoted", start=toks[i + 1].start, end=len(text))]
    if seen_verb and ":" in text:                      # "message Rahul: see you at 5"
        pos = text.index(":")
        body = text[pos + 1:].strip()
        if body:
            keep = [t for t in toks if t.end <= pos]
            return keep + [Tok(body, body.lower(), "quoted", start=pos + 1, end=len(text))]
    return toks


def split_clauses(toks: list[Tok]) -> list[list[Tok]]:
    clauses: list[list[Tok]] = []
    cur: list[Tok] = []

    def flush() -> None:
        nonlocal cur
        if cur:
            clauses.append(cur)
        cur = []

    for i, t in enumerate(toks):
        nxt = toks[i + 1].norm if i + 1 < len(toks) else ""
        if t.cls == "punct":
            if t.norm == ".":
                flush()
            continue
        if t.norm in CONJ and t.cls != "quoted" and cur:
            flush()
            continue
        if t.norm in ("ke", "karke", "krke") and cur and any(x.cls == "verb" for x in cur[-2:]) and t.cls != "quoted":
            cur.append(t)
            flush()
            continue
        if t.norm == "kar" and cur and cur[-1].cls == "verb" and nxt not in AUX_AFTER_KAR and nxt:
            cur.append(t)
            flush()
            continue
        cur.append(t)
    flush()
    return clauses


@dataclass
class Frame:
    toks: list
    verbs: list = field(default_factory=list)
    platform: Optional[str] = None
    app: Optional[str] = None
    nouns: set = field(default_factory=set)
    deictic: bool = False
    handle: Optional[str] = None
    quoted: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    url: Optional[str] = None
    free: list = field(default_factory=list)       # content words in order (Tok)
    latest: bool = False
    surprise: bool = False
    question: bool = False
    nums: list = field(default_factory=list)

    def has(self, *verbs: str) -> bool:
        return any(v in self.verbs for v in verbs)

    def text(self, toks: Optional[list] = None) -> str:
        return " ".join(t.raw for t in (self.free if toks is None else toks)).strip()


def build_frame(clause: list[Tok]) -> Frame:
    f = Frame(clause)
    for i, t in enumerate(clause):
        if t.cls == "verb":
            f.verbs.append(t.key)
        elif t.cls == "platform" and not f.platform:
            f.platform = t.key
        elif t.cls == "app" and not f.app:
            f.app = t.key
        elif t.cls == "noun":
            f.nouns.add(t.key)
            if t.norm in TOPIC_NOUNS:
                f.free.append(t)
        elif t.cls in ("deictic", "pron"):
            nxt = clause[i + 1] if i + 1 < len(clause) else None
            if t.cls == "pron" or (nxt is not None and nxt.cls in ("noun", "free", "platform")) or t.norm in (
                    "ye", "yeh", "wo", "woh", "vo", "wahi", "yahi", "same", "that", "this"):
                f.deictic = True
        elif t.cls == "handle":
            f.handle = t.norm
        elif t.cls == "quoted":
            f.quoted = t.raw
        elif t.cls == "phone":
            f.phone = t.norm
        elif t.cls == "email":
            f.email = t.norm
        elif t.cls == "url":
            f.url = t.raw
        elif t.cls == "num":
            f.nums.append(t.norm)
            f.free.append(t)
        elif t.cls == "free":
            if t.norm in SURPRISE_WORDS:
                f.surprise = True
            elif t.norm in LATEST_WORDS:
                f.latest = True
            elif t.norm in QUESTION_WORDS:
                f.question = True
            else:
                f.free.append(t)
        elif t.cls == "particle" and t.norm in QUESTION_WORDS:
            f.question = True
        elif t.cls == "particle" and t.norm in SURPRISE_WORDS:
            f.surprise = True
    if any(x.norm in QUESTION_WORDS for x in clause):
        f.question = True
    return f


def _clean_name(toks: list[Tok]) -> str:
    words = [t.raw for t in toks if t.norm not in ("naamka",)]
    return " ".join(words).strip(" ,.:-")


# --------------------------------------------------------------------------
# The engine
# --------------------------------------------------------------------------
class IntentEngine:
    def __init__(self, known_apps: Optional[Callable[[], set]] = None) -> None:
        self._apps = known_apps or (lambda: set())

    # ---- public
    def parse(self, text: str, ctx: ConversationContext) -> Optional[Plan]:
        text = (text or "").strip()
        if not text:
            return None
        toks = tokenize(text)
        toks = collapse_message_text(toks, text)
        clauses = self._join_verbless(split_clauses(toks))
        steps: list[Action] = []
        inh: dict = {}
        unresolved = 0
        for cl in clauses:
            f = build_frame(cl)
            if not f.verbs and not (f.platform and inh.get("verb") == "open"):
                if f.nouns & {"screen", "error"} and f.question:
                    pass
                else:
                    unresolved += 1
                    continue
            acts = self._interpret(f, ctx, inh, text)
            if acts:
                steps.extend(acts)
            else:
                unresolved += 1
        steps = self._post(steps)
        if not steps:
            return None
        conf = 0.9 if unresolved == 0 else 0.6
        weak = any(a.name == "open_app" and a.args.get("name") and not self._is_known_app(a.args["name"]) for a in steps)
        if weak:
            conf = min(conf, 0.5)
        return Plan(goal=text[:120], steps=steps, confidence=conf, source="rules")

    # ---- helpers
    def _is_known_app(self, name: str) -> bool:
        return name.lower() in {a.lower() for a in self._apps()}

    @staticmethod
    def _join_verbless(clauses: list[list[Tok]]) -> list[list[Tok]]:
        out: list[list[Tok]] = []
        for cl in clauses:
            has_verb = any(t.cls == "verb" for t in cl)
            has_entity = any(t.cls in ("platform", "app") for t in cl)
            prev_open = bool(out) and any(t.cls == "verb" and t.key == "open" for t in out[-1])
            place = any(t.norm in LOCATIONS or (t.cls == "noun" and t.key == "project") for t in cl)
            save_here = (any(t.cls == "verb" and t.key == "save" for t in cl) and place
                         and not any(t.cls in ("phone", "email") or (t.cls == "noun" and t.key == "contact") for t in cl)
                         and bool(out) and any(t.cls == "verb" and t.key == "create" for t in out[-1]))
            if save_here:                                   # "...game and save it on my Desktop in a folder X"
                out[-1] = out[-1] + [Tok("and", "and", "particle")] + cl
            elif out and not has_verb and not (has_entity and prev_open) and not any(
                    t.norm in QUESTION_WORDS for t in cl):
                out[-1] = out[-1] + [Tok("and", "and", "free")] + cl      # "tom and jerry"
            else:
                out.append(cl)
        return out

    def _post(self, steps: list[Action]) -> list[Action]:
        """Merge/clean: VS Code + project creation, duplicated opens."""
        out: list[Action] = []
        for i, a in enumerate(steps):
            if (a.name == "open_app" and (a.args.get("name") or "").lower() in ("vs code", "vscode")
                    and any(b.name == "project_create" for b in steps[i + 1:])):
                for b in steps[i + 1:]:
                    if b.name == "project_create":
                        b.args["open_vscode"] = True
                continue
            if a.name in ("project_open_vscode", "project_run") and out and out[-1].name == "project_create":
                out[-1].args["open_vscode" if a.name == "project_open_vscode" else "run"] = True
                continue
            if out and out[-1].name == a.name and out[-1].args == a.args:
                continue
            out.append(a)
        return out

    # ---- clause interpretation -------------------------------------------------------------
    def _interpret(self, f: Frame, ctx: ConversationContext, inh: dict, raw: str) -> list[Action]:
        platform = f.platform or inh.get("platform")
        for rule in (self._r_follow, self._r_message, self._r_contact, self._r_project, self._r_media_control,
                     self._r_play, self._r_screen, self._r_search, self._r_open):
            acts = rule(f, ctx, platform, inh, raw)
            if acts:
                inh["verb"] = f.verbs[0] if f.verbs else inh.get("verb")
                if f.platform:
                    inh["platform"] = f.platform
                return acts
        return []

    # -- helpers to resolve targets
    def _target(self, f: Frame, ctx: ConversationContext, skip: tuple = ()) -> Optional[str]:
        if f.handle:
            return f.handle
        if f.quoted and "message" not in f.verbs:
            return f.quoted
        name = _clean_name([t for t in f.free if t.cls != "num" or len(f.free) == 1])
        if name:
            return name
        if f.deictic or f.nouns & {"account", "person"}:
            e = ctx.latest("profile", "recipient", "contact")
            if e:
                return e.value.get("username") or e.value.get("recipient") or e.value.get("name")
        return None

    # -- rules
    def _r_follow(self, f, ctx, platform, inh, raw):
        if not f.has("follow", "unfollow"):
            return None
        plat = platform or ctx.last_platform or "instagram"
        target = self._target(f, ctx)
        if f.has("unfollow"):
            tool = "social_unfollow"
        elif f.has("check", "show"):
            tool = "social_follow_status"
        else:
            tool = "social_follow"
        args = {"platform": plat, "account": target}
        if tool == "social_follow_status":
            args = {"platform": plat, "account": target}
        return [A(tool, **args)]

    def _r_message(self, f, ctx, platform, inh, raw):
        if f.has("create", "save", "read", "debug") or f.nouns & {"contact", "screen", "error"}:
            return None
        if "conversation" in f.nouns and f.has("open", "show") and not f.has("message"):
            return [A("social_open_messages", platform=platform or ctx.last_platform or "instagram")]
        if not f.has("message", "reply"):
            return None
        if "conversation" in f.nouns and f.nouns <= {"conversation"} and f.has("open", "show") and not f.free:
            return [A("social_open_messages", platform=platform or ctx.last_platform or "instagram")]
        text = f.quoted
        toks_wo_text = [t for t in f.free if t.cls != "quoted"]
        recipient = f.handle or _clean_name(toks_wo_text) or f.phone
        if not recipient and (f.deictic or f.nouns & {"person", "account", "conversation"} or f.has("reply")):
            e = ctx.latest("recipient", "profile", "contact")
            if e:
                recipient = e.value.get("recipient") or e.value.get("username") or e.value.get("name")
                platform = platform or e.value.get("platform")
        if f.platform == "sms" or (f.phone and not platform):
            return [A("sms_send", recipient=recipient, text=text)]
        plat = platform or ctx.last_platform
        return [A("social_message", platform=plat, recipient=recipient, text=text)]

    def _r_contact(self, f, ctx, platform, inh, raw):
        if not (f.nouns & {"contact"} or (f.has("save") and (f.phone or f.email))):
            return None
        name = _clean_name([t for t in f.free if t.cls == "free"])
        if f.has("save", "create"):
            args: dict = {"name": name or None}
            if f.phone:
                args["phone"] = f.phone
            if f.email:
                args["email"] = f.email
            if not name and (f.deictic or f.nouns & {"person", "account"}):
                e = ctx.latest("profile", "recipient")
                if e:
                    args["name"] = e.value.get("display") or e.value.get("username") or e.value.get("recipient")
                    if e.value.get("username"):
                        args["social_platform"] = e.value.get("platform") or "instagram"
                        args["social_username"] = e.value["username"]
            return [A("contact_save", **args)]
        if f.has("update"):
            args = {"name": name or ctx.get("contact", "name")}
            if f.phone:
                args["phone"] = f.phone
            if f.email:
                args["email"] = f.email
            return [A("contact_update", **args)]
        if f.has("delete"):
            return [A("contact_delete", name=name or ctx.get("contact", "name"))]
        if f.has("search", "show", "check") and (name or f.deictic):
            return [A("contact_find", name=name or ctx.get("contact", "name"))]
        if f.has("show", "open", "search", "check") or not f.verbs:
            return [A("contact_list")]
        return None

    def _r_project(self, f, ctx, platform, inh, raw):
        langs = {LANGS[t.norm] for t in f.toks if t.norm in LANGS and t.cls != "quoted"}
        game = next((GAME_TYPES[t.norm] for t in f.toks if t.norm in GAME_TYPES), None)
        pnoun = f.nouns & {"project"}
        proj_ctx = ctx.latest("project")
        if f.has("create") and (pnoun or langs or game):
            kind = "game" if ("game" in {t.norm for t in f.toks} or "games" in {t.norm for t in f.toks}
                              or "gem" in {t.norm for t in f.toks} or game) else None
            for t in f.toks:
                if t.norm in ("calculator", "website", "webpage", "script", "app", "application", "bot", "tool"):
                    kind = {"webpage": "website", "application": "app", "bot": "script", "tool": "script",
                            "app": "app"}.get(t.norm, t.norm)
            lang = next(iter(langs), None)
            if kind == "website" or lang == "html":
                kind, lang = "website", "html"
            m = re.search(r"(?:folder|directory)\s+(?:named|called|name)\s+[\"'\u201c]?([\w.\- ]{1,40}?)[\"'\u201d]?(?:\s+(?:on|in|and|inside)\b|[.,!?]|$)",
                          raw, re.I)
            m2 = re.search(r"[\"']?([\w.\-]{2,40})[\"']?\s+naam\s*(?:ka|ke|se)?\s*(?:ka\s+|ke\s+)?(?:folder|directory)", raw, re.I)
            m3 = re.search(r"(?:folder|directory)\s+([\w.\-]{2,40})\b", raw, re.I)
            name = (m.group(1).strip() if m else (m2.group(1) if m2 else None))
            if not name and m3 and m3.group(1).lower() not in ("named", "called", "on", "in", "and", "inside", "of", "for", "me", "mein",
                                                                  "par", "pe", "ke", "ka", "ko", "banao", "bana"):
                name = m3.group(1)
            loc = next((LOCATIONS[t.norm] for t in f.toks if t.norm in LOCATIONS), None)
            args = {"kind": kind or "script", "language": lang, "game_type": game, "name": name, "location": loc,
                    "idea": raw[:200]}
            return [A("project_create", **{k: v for k, v in args.items() if v is not None})]
        if f.has("run", "play") and (f.deictic or pnoun) and (proj_ctx or f.has("run")) and not f.platform:
            if proj_ctx or f.has("run"):
                return [A("project_run")]
        if f.has("play") and pnoun and proj_ctx and not f.free:
            return [A("project_run")]
        if f.has("open") and f.app == "vs code" and (f.deictic or ("project" in f.nouns)) :
            return [A("project_open_vscode")]
        if f.has("debug", "check", "explain", "show") and (pnoun or "error" in f.nouns) and "screen" not in f.nouns \
                and (proj_ctx or pnoun):
            return [A("project_debug")]
        return None

    def _r_media_control(self, f, ctx, platform, inh, raw):
        if f.has("stop") and (f.nouns & {"video"} or f.platform == "youtube" or (f.deictic and ctx.latest("media"))):
            action = "pause" if any(t.norm == "pause" for t in f.toks) else "stop"
            return [A("media_control", action=action)]
        if f.has("another") and (f.nouns & {"video", "person"} or f.deictic):
            media = ctx.latest("media")
            return [A("youtube_play", creator=(media.value.get("channel") if media else None), another=True)]
        return None

    def _r_play(self, f, ctx, platform, inh, raw):
        if not f.has("play"):
            return None
        if f.platform and f.platform not in ("youtube",):
            return None
        if f.nouns & {"project"} and ctx.latest("project") and not f.free:
            return None
        free = list(f.free)
        creator, topic = "", free
        for i, t in enumerate(free):
            ahead = i + 1 < len(free)
            if t.poss and ahead:
                creator, topic = _clean_name(free[:i + 1]), free[i + 1:]
                break
        if not creator:
            for i, t in enumerate(f.toks):          # "Techno Gamerz ki latest Resident Evil video"
                if t.norm in ("ki", "ka", "ke") and t.cls == "particle":
                    before = [x for x in f.free if x.start < t.start]
                    after = [x for x in f.free if x.start > t.start]
                    if before and after:
                        creator, topic = _clean_name(before), after
                    break
        query = _clean_name(topic)
        args: dict = {}
        if creator:
            args["creator"] = creator
        if query:
            args["query"] = query
        if f.latest:
            args["latest"] = True
        if not creator and not query and not f.deictic:
            if not (f.surprise or f.nouns & {"video"} or f.platform == "youtube"):
                return None
        return [A("youtube_play", **args)]

    def _r_screen(self, f, ctx, platform, inh, raw):
        if not (f.nouns & {"screen", "error"}):
            return None
        if "screen" in f.nouns and f.has("read") or (f.has("read") and "error" in f.nouns):
            return [A("read_screen", scope="screen")]
        if f.has("show", "explain", "check", "debug", "read", "open") or f.question or "error" in f.nouns:
            question = raw if len(raw.split()) > 3 else (
                "Explain this error and how to fix it." if "error" in f.nouns else
                "Describe what is on my screen and point out anything important.")
            scope = "region" if re.search(r"\b(?:region|selection|area)\b", raw, re.I) else "screen"
            return [A("analyze_screen", question=question, scope=scope)]
        return None

    def _r_search(self, f, ctx, platform, inh, raw):
        if not f.has("search"):
            return None
        plat = f.platform or inh.get("platform")
        name = _clean_name(f.free)
        if f.handle:
            name = f.handle
        if not name and (f.deictic or f.nouns & {"person", "account"}):
            e = ctx.latest("profile", "media")
            if e:
                name = e.value.get("username") or e.value.get("channel") or e.value.get("display") or ""
                plat = plat or e.value.get("platform")
        plat = plat or (ctx.last_platform if (f.deictic and not f.free) else None)
        if plat in ("instagram",):
            if f.nouns & {"account"} and f.deictic and ctx.latest("profile") and not f.free:
                return [A("social_open_profile", platform=plat, account=name or None)]
            return [A("social_search", platform=plat, query=name or None)]
        if plat == "youtube" or f.nouns & {"video"} and not plat:
            q = name
            return [A("youtube_search", query=q or None)]
        if plat in (None, "google"):
            return [A("web_search", query=name or None)]
        return [A("web_search", query=(f"{plat} {name}").strip())]

    def _r_open(self, f, ctx, platform, inh, raw):
        if not f.has("open", "show"):
            if not (f.platform and not f.verbs):
                return None
        if f.has("show") and not f.has("open"):
            if f.nouns & {"account"} and (f.deictic or f.handle):
                plat = platform or ctx.last_platform or "instagram"
                return [A("social_open_profile", platform=plat, account=self._target(f, ctx))]
            return None
        if f.url:
            return [A("open_url", url=f.url)]
        if f.nouns & {"conversation"}:
            return [A("social_open_messages", platform=platform or ctx.last_platform or "instagram")]
        if f.nouns & {"account"} and (f.handle or f.deictic) and (f.platform or ctx.last_platform):
            return [A("social_open_profile", platform=platform or ctx.last_platform, account=self._target(f, ctx))]
        if f.platform in ("instagram", "whatsapp"):
            return [A("social_open", platform=f.platform)]
        if f.platform:
            site = {"gmail": "gmail", "youtube": "youtube", "google": "google", "facebook": "facebook",
                    "twitter": "twitter", "linkedin": "linkedin", "reddit": "reddit", "github": "github",
                    "netflix": "netflix", "telegram": "telegram", "amazon": "amazon"}.get(f.platform)
            if site:
                return [A("open_site", site=site)]
        if f.app:
            return [A("open_app", name=f.app)]
        if f.deictic and ctx.latest("project") and not f.free:
            return [A("project_open_vscode")]
        name = _clean_name([t for t in f.free if t.cls == "free"])
        for t in f.toks:
            if t.norm == "code" and not name:
                return [A("open_app", name="vs code")]
        nouns = f.nouns & {"project"}
        if nouns and not name:
            name = next((t.raw for t in f.toks if t.cls == "noun"), "")
        if name:
            return [A("open_app", name=name)]
        return None
