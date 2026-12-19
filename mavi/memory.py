# -*- coding: utf-8 -*-
"""Long-term conversation memory.

MAVI remembers what you and she said - across questions, across restarts, for as long as you keep it (default one year):

    you:  who is the PM of India?      mavi: Narendra Modi.
    you:  how old is he?               mavi: He's 75.
    (later, even after a restart)
    you:  what is his age?             -> MAVI knows who "he" is.

How it works
* Every turn (what you said, what MAVI answered) is stored in a small SQLite file on THIS PC (``memory.db`` in MAVI's data folder).
  Nothing is uploaded by the memory itself; what reaches the AI model is only the context block built below, for the request at hand.
* ``context_block(query)`` = a rolling summary of old conversations + the few older exchanges most relevant to the question
  (full-text search) + the people/places mentioned recently (to resolve "he / she / it / that").
* ``recent_messages(n)`` = the last turns as chat messages.
* Secrets (API keys, passwords, tokens) are redacted before anything is stored. ``forget()`` wipes everything; old turns are pruned
  after ``retention_days``.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .common import DATA_DIR, log, redact

STOPWORDS = frozenset("""a an the and or but if then of to in on at by for with from about into over after before is are was were be been being am do does did
doing have has had having i me my mine you your yours he him his she her hers it its we us our they them their this that these those there here
what which who whom whose when where why how can could would should will shall may might must not no yes ok okay please tell give say said
just also very more most some any all each other another again still now so as than too out up down off""".split())

# Capitalised words that are NOT names (sentence openers, MAVI's own vocabulary)
_NOT_NAMES = frozenset("""The This That These Those There Here What Which Who Whom Whose When Where Why How Yes No Okay Ok Sure Sorry Thanks Thank
Please Hello Hi Hey Good Great Nice Well Also And But Or If So Then Now Today Tomorrow Yesterday Monday Tuesday Wednesday Thursday Friday Saturday
Sunday January February March April May June July August September October November December You Your I It He She They We My Mavi MAVI Done
Opened Opening Playing Sent Cancelled Tell Let Can Could Would Should Will Do Does Did Is Are Was Were Has Have Had One Two Three""".split())
_TITLES = frozenset({"PM", "CM", "Prime Minister", "Chief Minister", "President", "Minister", "Vice President", "Prime", "Chief", "Mr", "Mrs", "Ms", "Dr"})
_NAME_RE = re.compile(r"\b[A-Z][\w'’.-]{1,}(?:\s+[A-Z][\w'’.-]{1,}){0,3}")
_TOPIC_STRIP = re.compile(r"[.,;:!?'’\"]+$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, role TEXT NOT NULL,
                                  text TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'text');
CREATE INDEX IF NOT EXISTS turns_ts ON turns(ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(text, content='turns', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS turns_ai AFTER INSERT ON turns BEGIN INSERT INTO turns_fts(rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS turns_ad AFTER DELETE ON turns BEGIN INSERT INTO turns_fts(turns_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
"""


@dataclass
class Turn:
    id: int
    ts: float
    role: str          # "user" | "assistant"
    text: str
    source: str = "text"

    def label(self) -> str:
        return "You" if self.role == "user" else "MAVI"


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[\w']+", (text or "").lower()) if len(t) > 2 and t not in STOPWORDS]


class ConversationMemory:
    MAX_TEXT = 4000

    def __init__(self, path: Optional[Path] = None, enabled: bool = True, retention_days: int = 365,
                 clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path) if path else DATA_DIR / "memory.db"
        self.enabled, self.retention_days, self.clock = enabled, retention_days, clock
        self._lock = threading.RLock()
        self._db: Optional[sqlite3.Connection] = None
        self.fts = False
        self._open()
        self.prune()

    # ------------------------------------------------------------------ storage
    def _open(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
            self._db.executescript(SCHEMA)
            try:
                self._db.executescript(FTS_SCHEMA)
                self.fts = True
            except sqlite3.Error:                                  # SQLite built without FTS5: plain LIKE search is used
                self.fts = False
            self._db.commit()
        except (sqlite3.Error, OSError) as exc:
            log.warning("conversation memory unavailable (%s)", type(exc).__name__)
            self._db = None

    @property
    def available(self) -> bool:
        return self._db is not None

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                finally:
                    self._db = None

    def add(self, role: str, text: str, source: str = "text") -> Optional[int]:
        """Store one turn (secrets redacted). Returns its id, or None when memory is off / the text is empty."""
        if not (self.enabled and self.available):
            return None
        text = redact((text or "").strip())[:self.MAX_TEXT]
        if not text or role not in ("user", "assistant"):
            return None
        with self._lock:
            try:
                cur = self._db.execute("INSERT INTO turns(ts, role, text, source) VALUES (?,?,?,?)", (self.clock(), role, text, source))
                self._db.commit()
                return int(cur.lastrowid)
            except sqlite3.Error as exc:
                log.warning("memory write failed (%s)", type(exc).__name__)
                return None

    def _rows(self, sql: str, args: tuple = ()) -> list[Turn]:
        if not self.available:
            return []
        with self._lock:
            try:
                return [Turn(*r) for r in self._db.execute(sql, args).fetchall()]
            except sqlite3.Error as exc:
                log.warning("memory read failed (%s)", type(exc).__name__)
                return []

    # ------------------------------------------------------------------ reading
    def recent(self, n: int = 20, max_age_s: Optional[float] = None) -> list[Turn]:
        """The last ``n`` turns, oldest first."""
        if not self.enabled:
            return []
        sql, args = "SELECT id, ts, role, text, source FROM turns", ()
        if max_age_s is not None:
            sql, args = sql + " WHERE ts >= ?", (self.clock() - max_age_s,)
        rows = self._rows(sql + " ORDER BY id DESC LIMIT ?", args + (int(n),))
        return rows[::-1]

    def recent_messages(self, n_turns: int = 12) -> list[dict]:
        """Last turns as chat messages for the model (a leading assistant message is dropped so the list starts with the user)."""
        msgs = [{"role": t.role, "content": t.text[:1200]} for t in self.recent(n_turns * 2)]
        while msgs and msgs[0]["role"] != "user":
            msgs.pop(0)
        return msgs

    def count(self) -> int:
        if not self.available:
            return 0
        with self._lock:
            try:
                return int(self._db.execute("SELECT COUNT(*) FROM turns").fetchone()[0])
            except sqlite3.Error:
                return 0

    def search(self, query: str, limit: int = 4, before_id: Optional[int] = None) -> list[Turn]:
        """Older turns relevant to ``query`` (full-text, best match first)."""
        toks = tokens(query)[:8]
        if not (self.enabled and self.available and toks):
            return []
        cond, extra = ("AND t.id < ?", (before_id,)) if before_id else ("", ())
        if self.fts:
            q = " OR ".join('"' + t.replace('"', "") + '"' for t in toks)
            return self._rows("SELECT t.id, t.ts, t.role, t.text, t.source FROM turns_fts f JOIN turns t ON t.id = f.rowid "
                              f"WHERE turns_fts MATCH ? {cond} ORDER BY bm25(turns_fts) LIMIT ?", (q,) + extra + (int(limit),))
        like = " OR ".join("t.text LIKE ?" for _ in toks)
        return self._rows(f"SELECT t.id, t.ts, t.role, t.text, t.source FROM turns t WHERE ({like}) {cond} ORDER BY t.id DESC LIMIT ?",
                          tuple(f"%{t}%" for t in toks) + extra + (int(limit),))

    # ------------------------------------------------------------------ who/what was mentioned
    def topics(self, n_turns: int = 8, limit: int = 6) -> list[str]:
        """People / places / things mentioned in the last turns, most recent first - lets 'he', 'she', 'it' be resolved."""
        found: dict[str, None] = {}
        for t in reversed(self.recent(n_turns)):               # newest turn first
            for m in _NAME_RE.finditer(t.text):
                raw = _TOPIC_STRIP.sub("", m.group(0).strip())
                words = raw.split()
                while words and (words[0] in _NOT_NAMES or words[0] in _TITLES or (len(words) > 1 and words[0].lower() in STOPWORDS)):
                    words.pop(0)
                while words and words[-1] in _NOT_NAMES:
                    words.pop()
                name = " ".join(words)
                single_ok = len(words) == 1 and len(name) > 2 and (m.start() > 0 or name.isupper())
                if (name and (len(words) > 1 or single_ok) and name not in _NOT_NAMES and name not in _TITLES
                        and name.lower() not in STOPWORDS):
                    found.setdefault(name, None)              # newest turn first: keep the most recent mention's position
        return list(found)[:limit]

    def context_block(self, query: str = "", recent_n: int = 12, max_chars: int = 1800) -> str:
        """Everything the model should know from earlier, as one block for the system prompt ('' when there is nothing)."""
        if not (self.enabled and self.available):
            return ""
        parts: list[str] = []
        summary = self.summary()
        if summary:
            parts.append("Summary of earlier conversations: " + summary)
        recent = self.recent(recent_n * 2)
        oldest_recent = recent[0].id if recent else None
        hits = self.search(query, limit=3, before_id=oldest_recent) if query else []
        if hits:
            lines = [f"[{time.strftime('%d %b %Y', time.localtime(h.ts))}] {h.label()}: {h.text[:240]}" for h in sorted(hits, key=lambda x: x.id)]
            parts.append("Possibly relevant earlier exchanges:\n" + "\n".join(lines))
        topics = self.topics()
        if topics:
            parts.append("Recently mentioned in the conversation: " + ", ".join(topics))
        if not parts:
            return ""
        block = ("Conversation memory (use it silently to resolve words like he/she/it/that and to recall things the user said; "
                 "never quote or mention this block):\n" + "\n".join(parts))
        return block[:max_chars]

    # ------------------------------------------------------------------ rolling summary of old conversation
    def _meta(self, key: str, default: str = "") -> str:
        if not self.available:
            return default
        with self._lock:
            try:
                row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
                return row[0] if row else default
            except sqlite3.Error:
                return default

    def _set_meta(self, key: str, value: str) -> None:
        if not self.available:
            return
        with self._lock:
            try:
                self._db.execute("INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
                self._db.commit()
            except sqlite3.Error:
                pass

    def summary(self) -> str:
        return self._meta("summary")

    def pending_for_summary(self, keep_recent: int = 24, min_batch: int = 24, max_batch: int = 60) -> list[Turn]:
        """Old turns not yet folded into the summary (empty until there are at least ``min_batch`` of them)."""
        if not (self.enabled and self.available):
            return []
        done = int(self._meta("summarized_upto", "0") or 0)
        with self._lock:
            try:
                last = self._db.execute("SELECT MAX(id) FROM turns").fetchone()[0] or 0
            except sqlite3.Error:
                return []
        limit_id = last - keep_recent
        if limit_id <= done:
            return []
        rows = self._rows("SELECT id, ts, role, text, source FROM turns WHERE id > ? AND id <= ? ORDER BY id LIMIT ?", (done, limit_id, max_batch))
        return rows if len(rows) >= min_batch else []

    def apply_summary(self, text: str, upto_id: int) -> None:
        self._set_meta("summary", redact((text or "").strip())[:1500])
        self._set_meta("summarized_upto", str(int(upto_id)))

    # ------------------------------------------------------------------ housekeeping
    def prune(self) -> int:
        """Delete turns older than the retention period. Returns how many were removed."""
        if not self.available or self.retention_days <= 0:
            return 0
        cutoff = self.clock() - self.retention_days * 86400.0
        with self._lock:
            try:
                cur = self._db.execute("DELETE FROM turns WHERE ts < ?", (cutoff,))
                self._db.commit()
                return cur.rowcount or 0
            except sqlite3.Error:
                return 0

    def forget(self) -> int:
        """Erase the whole conversation memory (turns, search index and summary). Returns how many turns were removed."""
        n = self.count()
        if not self.available:
            return 0
        with self._lock:
            try:
                self._db.execute("DELETE FROM turns")
                self._db.execute("DELETE FROM meta")
                if self.fts:
                    self._db.execute("INSERT INTO turns_fts(turns_fts) VALUES ('rebuild')")
                self._db.commit()
                self._db.execute("VACUUM")
            except sqlite3.Error as exc:
                log.warning("memory forget failed (%s)", type(exc).__name__)
        return n

    def export_text(self, limit: int = 5000) -> str:
        return "\n".join(f"[{time.strftime('%Y-%m-%d %H:%M', time.localtime(t.ts))}] {t.label()}: {t.text}" for t in self.recent(limit))
