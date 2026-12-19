# -*- coding: utf-8 -*-
"""Local contact book (JSON file in the MAVI data folder).

Social profiles are NOT phone contacts: a social handle is stored only when the user explicitly asks to save a
profile as a contact. Nothing here is sent to any AI provider or scraped from social sites."""
from __future__ import annotations

import difflib
import json
import os
import re
import threading
import time
import uuid
from typing import Any, Optional

from .common import DATA_DIR, MaviError, log


def normalize_phone(raw: str, default_cc: str = "") -> str:
    s = re.sub(r"[^\d+]", "", raw or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    digits = re.sub(r"\D", "", s)
    if not 7 <= len(digits) <= 15:
        raise MaviError("That doesn't look like a valid phone number (7-15 digits).")
    if not s.startswith("+") and default_cc and len(digits) == 10:
        return default_cc + digits
    return s


def valid_email(e: str) -> str:
    e = (e or "").strip().lower()
    if not re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", e):
        raise MaviError("That doesn't look like a valid email address.")
    return e


class ContactBook:
    def __init__(self, path: Optional[str] = None, default_cc: str = "+91") -> None:
        self.path = path or str(DATA_DIR / "contacts.json")
        self.default_cc = default_cc
        self._lock = threading.RLock()

    # ---- storage
    def _load(self) -> list[dict]:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, items: list[dict]) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(items, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    # ---- queries
    def list(self) -> list[dict]:
        with self._lock:
            return sorted(self._load(), key=lambda c: c["name"].lower())

    def find(self, query: str, limit: int = 5) -> list[dict]:
        q = (query or "").strip().lower()
        if not q:
            return []
        with self._lock:
            items = self._load()
        digits = re.sub(r"\D", "", q)
        exact = [c for c in items if c["name"].lower() == q or (digits and digits == re.sub(r"\D", "", c.get("phone", ""))[-len(digits):])]
        if exact:
            return exact[:limit]
        sub = [c for c in items if q in c["name"].lower() or any(q == v.lower() for v in c.get("social", {}).values())]
        if sub:
            return sub[:limit]
        names = {c["name"].lower(): c for c in items}
        close = difflib.get_close_matches(q, list(names), n=limit, cutoff=0.75)
        return [names[n] for n in close]

    def _dup(self, items: list[dict], name: str, phone: str = "", exclude: str = "") -> Optional[dict]:
        for c in items:
            if c["id"] == exclude:
                continue
            if c["name"].lower() == name.lower():
                return c
            if phone and c.get("phone") and re.sub(r"\D", "", c["phone"])[-10:] == re.sub(r"\D", "", phone)[-10:]:
                return c
        return None

    # ---- changes
    def add(self, name: str, phone: str = "", email: str = "", social: Optional[dict] = None, note: str = "",
            overwrite: bool = False) -> tuple[str, dict]:
        """Returns (status, contact) where status is 'created' | 'updated' | 'duplicate'."""
        name = (name or "").strip()
        if not name:
            raise MaviError("A contact needs a name.")
        phone = normalize_phone(phone, self.default_cc) if phone else ""
        email = valid_email(email) if email else ""
        social = {k: v.lstrip("@") for k, v in (social or {}).items() if v}
        if not (phone or email or social):
            raise MaviError("A contact needs at least a phone number, an email, or a linked profile.")
        with self._lock:
            items = self._load()
            dup = self._dup(items, name, phone)
            if dup and not overwrite:
                return "duplicate", dup
            now = time.time()
            if dup:
                dup.update({"name": name, "phone": phone or dup.get("phone", ""), "email": email or dup.get("email", ""),
                            "note": note or dup.get("note", ""), "updated": now})
                dup.setdefault("social", {}).update(social)
                self._save(items)
                return "updated", dup
            c = {"id": uuid.uuid4().hex[:8], "name": name, "phone": phone, "email": email, "social": social,
                 "note": note, "created": now, "updated": now}
            items.append(c)
            self._save(items)
            log.info("contact created")
            return "created", c

    def update(self, name: str, **fields: str) -> dict:
        with self._lock:
            items = self._load()
            hits = [c for c in items if c["name"].lower() == name.lower()] or \
                   [c for c in items if name.lower() in c["name"].lower()]
            if not hits:
                raise MaviError(f"I couldn't find a contact called '{name}'.")
            if len(hits) > 1:
                raise MaviError("More than one contact matches: " + ", ".join(c["name"] for c in hits[:4]) + ".")
            c = hits[0]
            if fields.get("phone"):
                c["phone"] = normalize_phone(fields["phone"], self.default_cc)
            if fields.get("email"):
                c["email"] = valid_email(fields["email"])
            if fields.get("note"):
                c["note"] = fields["note"]
            c["updated"] = time.time()
            self._save(items)
            return c

    def delete(self, name: str) -> dict:
        with self._lock:
            items = self._load()
            hits = [c for c in items if c["name"].lower() == name.lower()]
            if len(hits) != 1:
                raise MaviError(f"I couldn't find exactly one contact called '{name}'.")
            items.remove(hits[0])
            self._save(items)
            return hits[0]

    @staticmethod
    def describe(c: dict) -> str:
        bits = [c["name"]]
        if c.get("phone"):
            bits.append(c["phone"])
        if c.get("email"):
            bits.append(c["email"])
        for k, v in c.get("social", {}).items():
            bits.append(f"{k}:@{v}")
        return " - ".join(bits)
