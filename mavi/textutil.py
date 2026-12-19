# -*- coding: utf-8 -*-
"""Text helpers carried over from the original MAVI (numbers, normalising, formatting)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------
_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
          "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
          "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}


def _is_num_word(tok: str) -> bool:
    t = tok.lower()
    return t in _UNITS or t in _TENS or t == "hundred"


def _can_join(cur: int, tok: str) -> bool:
    t = tok.lower()
    if t == "hundred":
        return 0 < cur < 10
    if cur >= 100 and cur % 100 == 0 and (t in _TENS or _UNITS.get(t, 0) > 0):
        return True
    if cur % 100 >= 20 and cur % 10 == 0 and 0 < _UNITS.get(t, 0) < 10:
        return True
    return False


def words_to_digits(text: str) -> str:
    """'set volume to forty five percent' -> 'set volume to 45 percent'."""
    parts = re.split(r"(\W+)", text)
    out: list[str] = []
    i, n = 0, len(parts)
    while i < n:
        tok = parts[i]
        if tok and _is_num_word(tok):
            t = tok.lower()
            cur = 100 if t == "hundred" else _TENS.get(t, _UNITS.get(t, 0))
            j = i
            while j + 2 < n and parts[j + 1] in (" ", "-") and _is_num_word(parts[j + 2]) \
                    and _can_join(cur, parts[j + 2]):
                nxt = parts[j + 2].lower()
                cur = cur * 100 if nxt == "hundred" else cur + _TENS.get(nxt, _UNITS.get(nxt, 0))
                j += 2
            out.append(str(cur))
            i = j + 1
        else:
            out.append(tok)
            i += 1
    return "".join(out)


def normalize(text: str) -> str:
    t = words_to_digits(text.strip()).lower().replace("\u2019", "'")
    t = re.sub(r"[,;]+", " ", t)
    t = re.sub(r"[.!?]+$", "", t.strip())
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?"
               r"(?:i\s+(?:want|need)\s+you\s+to\s+)?", "", t)
    return re.sub(r"\s+please$", "", t)


WAKE_RE = re.compile(r"^\s*(?:(?:hey|hi|ok|okay)\s+)?(?:mavi|mavy|mavie|maavi)\b[\s,:.!\-]*", re.I)
WAKE_ANY_RE = re.compile(r"\b(?:(?:hey|hi|ok|okay)\s+)?(?:mavi|mavy|mavie|maavi)\b[\s,:.!\-]*", re.I)


def strip_wake(text: str) -> str:
    return WAKE_RE.sub("", text, count=1).strip()



def fmt_duration(secs: int) -> str:
    secs = max(0, int(secs))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    if s and not h:
        parts.append(f"{s} second{'s' if s != 1 else ''}")
    return " ".join(parts) or "0 seconds"


def fmt_when(ts: float) -> str:
    dt, now = datetime.fromtimestamp(ts), datetime.now()
    if dt.date() == now.date():
        day = "today"
    elif dt.date() == (now + timedelta(days=1)).date():
        day = "tomorrow"
    else:
        day = dt.strftime("%a %d %b")
    return f"{dt.strftime('%I:%M %p').lstrip('0')} {day}"




# --------------------------------------------------------------------------
# Speech-friendly text (new): never read code, URLs or Markdown aloud
# --------------------------------------------------------------------------
_CODE_FENCE = re.compile(r"```.*?```", re.S)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0000FE0F\U0001F000-\U0001F2FF]+")


def contains_code(text: str) -> bool:
    return bool(_CODE_FENCE.search(text)) or text.count("\n    ") >= 3


def speakable(text: str, limit: int = 220) -> str:
    """Short, natural text for the voice: no code blocks, Markdown symbols, URLs or emoji.
    Long answers are cut at a sentence boundary; the full text stays on screen."""
    had_code = bool(_CODE_FENCE.search(text))
    t = _CODE_FENCE.sub(" ", text)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"https?://\S+", "a link", t)
    t = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", "", t, flags=re.M)
    t = re.sub(r"^\s*#{1,6}\s*", "", t, flags=re.M)
    t = re.sub(r"[*_#>|~]+", "", t)
    t = _EMOJI.sub("", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return "The details are on screen." if had_code else ""
    sentences = re.split(r"(?<=[.!?\u0964])\s+", t)
    out = ""
    for s in sentences:
        if out and len(out) + len(s) + 1 > limit:
            break
        out = (out + " " + s).strip()
        if len(out) >= limit:
            break
    if len(out) > limit:
        cut = out[:limit].rsplit(" ", 1)[0].rstrip(",;:")
        out = cut + "."
    if len(out) < len(t) or had_code:
        out += " The rest is on screen."
    return out
