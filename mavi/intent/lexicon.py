# -*- coding: utf-8 -*-
"""Vocabulary and token canonicalisation for English / Hindi (Devanagari) / Hinglish (Roman Hindi).

MAVI does not match whole phrases. Each word is mapped to a *concept* (OPEN, SEARCH, PLAY ...) or an *entity
class* (platform, app, noun, pronoun, particle) using, in order:

  1. exact lookup in the vocabulary below (a few hundred word forms, not phrases),
  2. an alias/phrase table for spelling variants and multi-word names ("you tube", "vs code"),
  3. fuzzy matching (difflib ratio) to absorb typos and speech-recognition errors,
  4. a consonant "skeleton" match, which absorbs Roman-Hindi spelling variation
     (dhoondo / dhundo / dhundho) and Devanagari that was transliterated to Roman.

Word order, fillers, particles ("ko", "par", "please") and politeness forms do not matter downstream.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from functools import lru_cache
from typing import Optional

# --------------------------------------------------------------------------
# Devanagari -> Roman
# --------------------------------------------------------------------------
_VOW = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai",
        "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e"}
_MATRA = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o",
          "ौ": "au", "ॉ": "o", "ॅ": "e"}
_CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
         "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d",
         "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r",
         "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h"}
_NUKTA = {"क": "k", "ख": "kh", "ग": "g", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f"}
_DIGITS = {ord(c): str(i) for i, c in enumerate("०१२३४५६७८९")}
_VIRAMA, _NUKTA_CH = "\u094d", "\u093c"


def has_devanagari(text: str) -> bool:
    return any("\u0900" <= c <= "\u097f" for c in text)


def devanagari_to_roman(text: str) -> str:
    """Approximate Roman transliteration good enough for fuzzy word matching (not for display)."""
    text = unicodedata.normalize("NFD", text).translate(_DIGITS)
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c in _CONS:
            nxt = text[i + 1] if i + 1 < n else ""
            roman = _CONS[c]
            if nxt == _NUKTA_CH:
                roman = _NUKTA.get(c, roman)
                i += 1
                nxt = text[i + 1] if i + 1 < n else ""
            if nxt in _MATRA:
                out.append(roman + _MATRA[nxt])
                i += 2
                continue
            if nxt == _VIRAMA:
                out.append(roman)
                i += 2
                continue
            at_word_end = (i + 1 >= n) or not ("\u0900" <= nxt <= "\u097f")
            out.append(roman if at_word_end else roman + "a")      # schwa deletion at word end
            i += 1
            continue
        if c in _VOW:
            out.append(_VOW[c])
        elif c in ("ं", "ँ"):
            out.append("n")
        elif c == "ः":
            out.append("h")
        elif c == "।":
            out.append(".")
        elif c in (_VIRAMA, _NUKTA_CH):
            pass
        else:
            out.append(c)
        i += 1
    return "".join(out)


# --------------------------------------------------------------------------
# Phonetic skeleton
# --------------------------------------------------------------------------
_DIGRAPHS = (("chh", "C"), ("ch", "C"), ("kh", "K"), ("gh", "G"), ("sh", "S"), ("th", "T"), ("dh", "D"),
             ("bh", "B"), ("jh", "J"), ("ph", "f"), ("ck", "k"), ("qu", "k"))


@lru_cache(maxsize=4096)
def skeleton(token: str) -> str:
    t = re.sub(r"[^a-z]", "", token.lower())
    for a, b in _DIGRAPHS:
        t = t.replace(a, b)
    t = t.replace("w", "v").replace("z", "j").replace("q", "k").replace("x", "ks").replace("c", "k")
    t = re.sub(r"[aeiouy]", "", t)
    return re.sub(r"(.)\1+", r"\1", t)


# --------------------------------------------------------------------------
# Vocabulary: concept -> word forms (single tokens only)
# --------------------------------------------------------------------------
def _w(s: str) -> list[str]:
    return s.split()


VERBS: dict[str, list[str]] = {
    "open":     _w("open launch kholo khol kholna kholiye kholein khole khulao chalu shuru start show-up"),
    "close":    _w("close quit exit band bandh"),
    "search":   _w("search serch serach seach find lookup dhoondo dhundo dhoondh dhundho dhoond dhund dhoondna "
                   "khojo khoj khojna talash ढूंढो"),
    "play":     _w("play plya chala chalao chalado chalade chalana chalaye chalaiye laga lagao lagado lagade "
                   "lagana lagaiye bajao baja bajana watch stream khelo khel khelna"),
    "stop":     _w("stop pause ruko ruk roko rok thehro thahro bandh-karo"),
    "follow":   _w("follow folow follo fallow folo fallo phalo faloo"),
    "unfollow": _w("unfollow unfolow unfollo unfolo anfollow unfalo"),
    "message":  _w("message msg mesage messege massage maisej mesej messej text dm dms sandesh bhejo bhej "
                   "bhejna bhejiye bhejdo bhejde send"),
    "reply":    _w("reply jawab"),
    "save":     _w("save store add jodo jod jodna sev"),
    "delete":   _w("delete remove hatao hata mitao mita"),
    "update":   _w("update change edit badlo badal badalna"),
    "show":     _w("show display list dikhao dikha dikhana dikhaiye batao bata dekho dekh dekhna dikhaao"),
    "create":   _w("create make build generate develop write banao bana banana banado banade banaye banaiye "
                   "likho likh likhna program"),
    "run":      _w("run execute"),
    "check":    _w("check verify jaanch"),
    "debug":    _w("debug fix theek thik sudhar sudharo"),
    "explain":  _w("explain samjhao samjha samjhana"),
    "read":     _w("read padho padh parho"),
    "another":  _w("another next different doosra dusra doosri dusri"),
}

NOUNS: dict[str, list[str]] = {
    "video":        _w("video videos vid vids vlog vlogs tutorial tutorials trailer song songs gaana gana gaane "
                       "music clip clips movie episode reel reels"),
    "contact":      _w("contact contacts number numbers num phonebook"),
    "account":      _w("account acct profile profiles id handle page user username"),
    "person":       _w("person insaan banda bande ladka ladki friend dost creator youtuber channel streamer influencer"),
    "project":      _w("game games gem geem project folder directory script program website webpage app application "
                       "calculator tool bot code"),
    "screen":       _w("screen display monitor window desktop-screen"),
    "error":        _w("error errors exception traceback bug problem issue"),
    "conversation": _w("conversation chat chats inbox messages dms"),
    "tutorial":     _w("tutorial tutorials course lesson"),
}

# platforms / sites -> canonical key ; multi-word forms are merged by PHRASES first
PLATFORM_FORMS: dict[str, list[str]] = {
    "instagram": _w("instagram insta ig instagramm instagraam instgram intagram instagrm instagarm"),
    "youtube":   _w("youtube yt utube youtub yutub yootube youtub"),
    "whatsapp":  _w("whatsapp whatsap watsapp whatapp wa"),
    "google":    _w("google gogle googel"),
    "facebook":  _w("facebook fb"),
    "twitter":   _w("twitter"),
    "linkedin":  _w("linkedin"),
    "reddit":    _w("reddit"),
    "github":    _w("github"),
    "gmail":     _w("gmail email-site"),
    "netflix":   _w("netflix"),
    "telegram":  _w("telegram"),
    "amazon":    _w("amazon"),
    "sms":       _w("sms"),
}

APP_FORMS: dict[str, list[str]] = {
    "vs code":    _w("vscode vs-code vscode visualstudiocode"),
    "chrome":     _w("chrome crome"),
    "edge":       _w("edge"),
    "firefox":    _w("firefox"),
    "notepad":    _w("notepad"),
    "calculator": _w("calc"),
    "paint":      _w("paint"),
    "word":       _w("word"),
    "excel":      _w("excel"),
    "powerpoint": _w("powerpoint"),
    "file explorer": _w("explorer"),
    "task manager": _w("taskmgr"),
}

PRONOUNS_STANDALONE = set(_w("it its him her them usko isko unko inko uska iska unka inka uski iski unki inki usse isse"))
DEICTICS = set(_w("this that these those is iss uss us ye yeh yah wo woh vo wahi yahi same"))

PARTICLES = set(_w(
    "ko ka ki ke se par pe mein me mai ne hai hain ho hoga hogi do de dena diya lo le karo kro kar karna "
    "kijiye kijie karein kare krdo kardo kardena krna zara jara please plz pls na toh to bhi bas abhi ab "
    "mujhe mujhko mere meri mera hume humein apne apni mavi hey hi ok okay bhai yaar ji can could would will "
    "you me my i want need wanna the a an for on in at of with just now some any koi kuch ek si sa wala wali "
    "wale chahiye chahta chahti hun hu h aap tum tu sakte sakta sakti raha rahi rahe karne karna padega "
    "lagta thoda thodi bata-do tak and aur phir fir then also uske baad mein-se dijiye dijie denge please "
    "whether already saved saving existing all whom whose if is are am was"))

SURPRISE_WORDS = set(_w("mast badiya badhiya achha achhi accha acchi acchha best good nice cool funny mazedar "
                        "interesting popular trending kuch koi something anything random entertaining great awesome"))
LATEST_WORDS = set(_w("latest newest new recent naya nayi naye latest-wala newly"))

# canonical spelling / multi-word phrase merging, applied on the Roman token stream
PHRASES: list[tuple[str, str]] = [
    ("you tube", "youtube"), ("u tube", "youtube"), ("whats app", "whatsapp"), ("whats up", "whatsapp"),
    ("visual studio code", "vscode"), ("vs code", "vscode"), ("v s code", "vscode"), ("vs kod", "vscode"),
    ("vs cod", "vscode"), ("code editor", "vscode"), ("un follow", "unfollow"), ("un-follow", "unfollow"),
    ("look up", "lookup"), ("tic tac toe", "tictactoe"), ("tik tak toe", "tictactoe"), ("tic-tac-toe", "tictactoe"),
    ("file explorer", "explorer"), ("task manager", "taskmgr"), ("google chrome", "chrome"),
    ("microsoft edge", "edge"), ("pata kar", "find"), ("pata karo", "find"), ("yaad rakho", "save"),
    ("naam ka", "naamka"), ("naam se", "naamka"), ("naam", "naamka"),
]

_ALL_CONCEPT_FORMS: dict[str, tuple[str, str]] = {}      # form -> (class, key)
for _k, _forms in VERBS.items():
    for _f in _forms:
        _ALL_CONCEPT_FORMS.setdefault(_f, ("verb", _k))
for _k, _forms in NOUNS.items():
    for _f in _forms:
        _ALL_CONCEPT_FORMS.setdefault(_f, ("noun", _k))
for _k, _forms in PLATFORM_FORMS.items():
    for _f in _forms:
        _ALL_CONCEPT_FORMS[_f] = ("platform", _k)
    _ALL_CONCEPT_FORMS.setdefault(_k, ("platform", _k))
for _k, _forms in APP_FORMS.items():
    for _f in _forms:
        _ALL_CONCEPT_FORMS[_f] = ("app", _k)

# forms where fuzzy/skeleton matching is unsafe (too short or too common)
_NO_FUZZY = set(_w("ig yt fb wa dm dms msg id sms add run ho do de me to is it us ye wo vo i a an at in on of the you "
                   "chala laga baja khol ruk rok jod hata mita bana bata dekh kar kro ke ki ka ko se par pe mein"))
_FUZZ_POOL = [f for f in _ALL_CONCEPT_FORMS if len(f) >= 4 and f not in _NO_FUZZY]
_SKEL_INDEX: dict[str, list[str]] = {}
for _f in _ALL_CONCEPT_FORMS:
    if _f in _NO_FUZZY or len(_f) < 4:
        continue
    _SKEL_INDEX.setdefault(skeleton(_f), []).append(_f)


@lru_cache(maxsize=8192)
def classify(token: str, from_devanagari: bool = False) -> Optional[tuple[str, str]]:
    """token -> ('verb'|'noun'|'platform'|'app', key) or None."""
    if token in _ALL_CONCEPT_FORMS:
        return _ALL_CONCEPT_FORMS[token]
    if token in _NO_FUZZY or len(token) < 4 or token.isdigit():
        return None
    if token in PARTICLES or token in PRONOUNS_STANDALONE or token in DEICTICS:
        return None
    best = difflib.get_close_matches(token, _FUZZ_POOL, n=1, cutoff=0.84)
    if best:
        return _ALL_CONCEPT_FORMS[best[0]]
    sk = skeleton(token)
    if len(sk) >= 2:
        for cand in _SKEL_INDEX.get(sk, []):
            if cand[0] == token[0] or from_devanagari:       # same first letter guards against collisions
                return _ALL_CONCEPT_FORMS[cand]
    return None


def apply_phrases(text: str) -> str:
    t = " " + text.lower() + " "
    for a, b in PHRASES:
        t = re.sub(r"(?<![\w-])" + re.escape(a) + r"(?![\w-])", b, t)
    return t.strip()
