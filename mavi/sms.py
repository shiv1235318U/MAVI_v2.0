# -*- coding: utf-8 -*-
"""Ordinary SMS through an authorised service. MAVI has no modem: without a configured provider it says so.

Supported: Twilio (your own account; credentials only from environment variables - never stored by MAVI):
    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM (your Twilio number, E.164)."""
from __future__ import annotations

import os
import re
from typing import Any, Optional

from .common import MaviError, log, requests
from .contacts import ContactBook, normalize_phone
from .tools import ToolResult

NOT_CONFIGURED = ("I can't send SMS yet: no SMS service is connected. MAVI has no phone or modem of its own. Options: "
                  "(1) use your own Twilio account - set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_FROM as "
                  "environment variables and choose 'twilio' under Settings > Messaging; (2) send it through WhatsApp "
                  "('message <name> on WhatsApp'); (3) use Windows Phone Link manually.")


class SmsService:
    def __init__(self, cfg: Any, contacts: ContactBook) -> None:
        self.cfg, self.contacts = cfg, contacts

    def configured(self) -> tuple[bool, str]:
        if (self.cfg.sms_provider or "").lower() != "twilio":
            return False, NOT_CONFIGURED
        missing = [k for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM") if not os.environ.get(k)]
        if missing:
            return False, "SMS provider is 'twilio' but these environment variables are missing: " + ", ".join(missing) + "."
        if requests is None:
            return False, "SMS needs the 'requests' package: pip install requests"
        return True, ""

    def resolve(self, recipient: str) -> tuple[str, str]:
        """-> (display name, E.164 number). Raises if ambiguous or unknown."""
        r = (recipient or "").strip()
        if re.fullmatch(r"\+?[\d\s\-()]{7,}", r):
            num = normalize_phone(r, self.cfg_cc())
            return num, num
        hits = self.contacts.find(r)
        if not hits:
            raise MaviError(f"I don't have a contact called '{r}'. Say the phone number, or save the contact first.")
        if len(hits) > 1:
            raise MaviError("Which one? " + ", ".join(h["name"] for h in hits[:4]))
        if not hits[0].get("phone"):
            raise MaviError(f"{hits[0]['name']} has no phone number saved.")
        return hits[0]["name"], hits[0]["phone"]

    def cfg_cc(self) -> str:
        return getattr(self.cfg, "default_country_code", "+91")

    def send(self, recipient: str, text: str) -> ToolResult:
        ok, why = self.configured()
        if not ok:
            return ToolResult(False, why)
        text = (text or "").strip()
        if not text or len(text) > 600:
            raise MaviError("The SMS text must be 1-600 characters.")
        name, number = self.resolve(recipient)
        sid, token, sender = os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"], os.environ["TWILIO_FROM"]
        try:
            r = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", auth=(sid, token),
                              data={"To": number, "From": sender, "Body": text}, timeout=(8, 20))
        except requests.exceptions.RequestException as exc:
            return ToolResult(False, f"I couldn't reach the SMS service ({type(exc).__name__}). Nothing was sent.")
        if r.status_code in (200, 201):
            st = r.json().get("status", "accepted")
            log.info("sms accepted by provider")
            return ToolResult(True, f"SMS to {name} was accepted by Twilio (status: {st}). That is not proof of delivery.",
                              speak="SMS sent to the provider.", verified=True)
        try:
            detail = r.json().get("message", "")[:150]
        except Exception:
            detail = ""
        return ToolResult(False, f"The SMS service refused it (HTTP {r.status_code}). {detail}", verified=True)
