# -*- coding: utf-8 -*-
"""Social-media and messaging actions (Instagram, WhatsApp Web) behind one extensible interface.

Rules baked in (see README, "Social media and messaging"):
* Only the user's own logged-in browser session is used. Passwords are never read or stored; 2FA is the user's job.
* Follow / unfollow / send are single, user-requested actions: confirmed first (unless the user narrowly trusted
  them in Settings), rate limited, and never repeated in bulk.
* The target is the exact account: an exact username is used directly; a display name only ever *proposes* a
  candidate that the user confirms.
* Current state is read first (already following? DM available?) and the result is read back afterwards.
* Delivery or "read" status is never claimed - only that the message appears in the conversation.
* No selector fallbacks use screen coordinates. If a page layout changed, MAVI says so instead of guessing.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Optional
from urllib.parse import quote, quote_plus

from .common import MaviError, log
from .sites import PLATFORMS
from .tools import RateLimiter, ToolResult
from .web import BrowserSession, BrowserWorker, _norm, dismiss_consent

USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{1,30}$")

# ---------------------------------------------------------------------------
# Instagram page logic (runs on the browser worker thread)
# ---------------------------------------------------------------------------
IG_LOGIN_JS = """() => { const t = document.body ? document.body.innerText : '';
  return {login_form: !!document.querySelector('input[name="username"], input[name="password"]') || location.pathname.startsWith('/accounts/login'),
          inbox_link: !!document.querySelector('a[href="/direct/inbox/"], a[href^="/direct/"]'),
          home_icon: !!document.querySelector('svg[aria-label="Home"]')}; }"""
IG_PROFILE_JS = """() => { const body = document.body ? document.body.innerText : '';
  const header = document.querySelector('header') || document;
  const labels = ['Follow', 'Following', 'Requested', 'Follow Back'];
  let state = '', message = false;
  for (const el of header.querySelectorAll('button, div[role="button"]')) {
    const t = (el.innerText || '').trim();
    if (!state && labels.includes(t)) state = t;
    if (t === 'Message') message = true;
  }
  const h = header.querySelector('h2, h1');
  const title = document.title || '';
  const m = title.match(/\\(@([\\w.]+)\\)/);
  return {not_found: /Sorry, this page isn't available|Page Not Found/i.test(body + title),
          login_wall: !!document.querySelector('input[name="username"]') && !state,
          username: m ? m[1] : (h ? h.innerText.trim() : ''), display: title.split('(@')[0].trim(),
          state: state, can_message: message, private: /This account is private|This Account is Private/i.test(body)}; }"""
IG_RESULTS_JS = """() => { const out = []; const seen = new Set();
  for (const a of document.querySelectorAll('a[role="link"][href^="/"], a[href^="/"]')) {
    const m = (a.getAttribute('href') || '').match(/^\\/([A-Za-z0-9._]{1,30})\\/$/);
    if (!m) continue;
    const u = m[1];
    if (['explore', 'reels', 'direct', 'accounts', 'stories', 'p', 'about'].includes(u) || seen.has(u)) continue;
    const txt = (a.innerText || '').split('\\n').map(x => x.trim()).filter(Boolean);
    if (!txt.length) continue;
    seen.add(u); out.push({username: u, text: txt.slice(0, 3).join(' | ')});
  } return out.slice(0, 8); }"""


def ig_logged_in(s: BrowserSession) -> Optional[bool]:
    page = s.goto(PLATFORMS["instagram"]["home"])      # always reload: a stale login page must never be trusted
    dismiss_consent(page)
    page.wait_for_timeout(1200)
    st = page.evaluate(IG_LOGIN_JS)
    if st["login_form"]:
        return False
    if st["inbox_link"] or st["home_icon"]:
        return True
    return None


def ig_profile(s: BrowserSession, username: str) -> dict:
    if not USERNAME_RE.match(username):
        raise MaviError(f"'{username}' isn't a valid Instagram username.")
    page = s.goto(PLATFORMS["instagram"]["profile"].format(u=username))
    page.wait_for_timeout(1500)
    info = page.evaluate(IG_PROFILE_JS)
    info["requested"] = username
    info["url"] = page.url
    if info["not_found"]:
        info["status"] = "not_found"
    elif info["login_wall"]:
        info["status"] = "login_required"
    elif not info["state"] and not info["can_message"] and not info["private"]:
        info["status"] = "unreadable"
    else:
        info["status"] = "ok"
    return info


def ig_search(s: BrowserSession, query: str) -> list[dict]:
    page = s.goto(PLATFORMS["instagram"]["home"])
    dismiss_consent(page)
    page.wait_for_timeout(1000)
    opened = False
    for sel in ('a:has(svg[aria-label="Search"])', 'svg[aria-label="Search"]', 'a[href="#"]:has-text("Search")'):
        loc = page.locator(sel)
        if loc.count():
            try:
                loc.first.click(timeout=3000)
                opened = True
                break
            except Exception:
                continue
    if not opened:
        raise MaviError("I couldn't find Instagram's search button - the page layout may have changed, or you're not logged in.")
    box = None
    for sel in ('input[aria-label="Search input"]', 'input[placeholder="Search"]', 'input[type="text"]'):
        loc = page.locator(sel)
        if loc.count():
            box = loc.first
            break
    if box is None:
        raise MaviError("I couldn't find Instagram's search box.")
    box.fill(query)
    page.wait_for_timeout(2500)
    return page.evaluate(IG_RESULTS_JS)


def ig_click_follow(s: BrowserSession, label: str) -> None:
    page = s.page()
    btn = page.locator("header").get_by_role("button", name=re.compile(rf"^{re.escape(label)}$", re.I))
    if not btn.count():
        raise MaviError(f"I couldn't find the '{label}' button on this profile.")
    btn.first.click(timeout=5000)


def ig_confirm_unfollow_dialog(s: BrowserSession) -> bool:
    page = s.page()
    dlg = page.get_by_role("dialog").get_by_role("button", name=re.compile(r"^Unfollow$", re.I))
    try:
        dlg.first.wait_for(timeout=4000)
        dlg.first.click(timeout=3000)
        return True
    except Exception:
        return False


IG_TEXTBOX = ('div[role="textbox"][aria-label^="Message"], div[contenteditable="true"][aria-label^="Message"], '
              'div[role="textbox"], textarea[placeholder^="Message"]')


def ig_open_conversation(s: BrowserSession, username: str) -> dict:
    info = ig_profile(s, username)
    if info["status"] != "ok":
        return info
    if not info["can_message"]:
        info["status"] = "no_message_button"
        return info
    page = s.page()
    page.get_by_role("button", name=re.compile(r"^Message$", re.I)).first.click(timeout=5000)
    try:
        page.wait_for_selector(IG_TEXTBOX, timeout=10000)
    except Exception:
        info["status"] = "no_textbox"
    return info


def type_in_box(page: Any, selector: str, text: str) -> None:
    box = page.locator(selector).first
    box.click(timeout=4000)
    page.keyboard.type(text, delay=12)


def clear_box(page: Any) -> None:
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")


def text_appears(page: Any, text: str, timeout: float = 7.0) -> bool:
    import time
    needle = text.strip()[:60]
    end = time.time() + timeout
    while time.time() < end:
        try:
            if page.evaluate("(n) => document.body.innerText.includes(n)", needle):
                return True
        except Exception:
            pass
        page.wait_for_timeout(400)
    return False


# ---------------------------------------------------------------------------
# WhatsApp Web (click-to-chat link prefilled; the user confirms before Enter)
# ---------------------------------------------------------------------------
WA_COMPOSER = 'footer div[contenteditable="true"], div[contenteditable="true"][data-tab="10"]'


def wa_open_chat(s: BrowserSession, phone_digits: str, text: str) -> str:
    """-> 'ready' | 'login_required' | 'invalid_number' | 'unreadable'"""
    url = f"https://web.whatsapp.com/send?phone={phone_digits}&text={quote(text)}"
    page = s.goto(url, timeout=30000)
    for _ in range(40):                                  # up to ~20 s while WhatsApp Web loads
        if page.locator(WA_COMPOSER).count():
            return "ready"
        body = ""
        try:
            body = page.evaluate("() => document.body.innerText")
        except Exception:
            pass
        if re.search(r"phone number shared via url is invalid", body, re.I):
            return "invalid_number"
        if page.locator('canvas[aria-label*="Scan"], div[data-ref]').count() or re.search(r"Use WhatsApp on your phone|Scan the QR", body, re.I):
            return "login_required"
        page.wait_for_timeout(500)
    return "unreadable"


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------
class SocialService:
    def __init__(self, cfg: Any, worker: BrowserWorker, ctx: Any, confirm: Callable[[str, str], bool],
                 limiter: Optional[RateLimiter] = None, contacts: Any = None,
                 opener: Optional[Callable[[str], str]] = None) -> None:
        self.cfg, self.worker, self.ctx, self.confirm = cfg, worker, ctx, confirm
        self.limiter, self.contacts = limiter, contacts
        self.opener = opener                      # opens a URL in the user's OWN browser (BrowserController.open_url)

    # ---- "own browser" mode: nothing is automated; pages open in the user's normal, signed-in browser -------------------
    def _own(self) -> bool:
        return bool(getattr(self.cfg, "own_browser_only", False)) and self.opener is not None

    def _open(self, url: str) -> str:
        return self.opener(url)

    def _own_username(self, account: str) -> Optional[str]:
        acct = (account or "").strip().lstrip("@")
        return acct if USERNAME_RE.match(acct) and " " not in acct else None

    def _own_find_person(self, query: str) -> ToolResult:
        """No search box can be used in the user's own browser, so a Google search limited to Instagram is opened instead."""
        self._open("https://www.google.com/search?q=" + quote_plus(f"{query} site:instagram.com"))
        return ToolResult(True, f"I opened a search for '{query}' on Instagram in your browser - pick the right account there. "
                          "(I can't use Instagram's own search box in your browser; give me the exact username and I'll open it directly.)",
                          data={"own_browser": True}, verified=None)

    def _own_handoff(self, done: str, not_done: str, data: Optional[dict] = None) -> ToolResult:
        """Something was opened for the user, but the requested ACTION was not performed - never reported as done."""
        return ToolResult(False, f"{done} {not_done}", data={"own_browser": True, "handoff": True, **(data or {})}, verified=True)

    def _own_social(self, action: str, platform: str, account: str = "", text: str = "") -> ToolResult:
        spec = self._platform(platform, action)
        label = spec["label"]
        if action in ("open", "open_messages"):
            where = spec["home"] if action == "open" else spec["inbox"]
            self._open(where)
            self.ctx.remember("site", site=platform, platform=platform)
            return ToolResult(True, f"Opened {label}{' messages' if action == 'open_messages' else ''} in your own browser.",
                              data={"own_browser": True}, verified=None)
        if platform == "whatsapp":                                       # only "message" is left
            return self._own_whatsapp(account, text)
        if action == "search":
            user = self._own_username(account)
            if user:
                self._open(spec["profile"].format(u=user))
                self.ctx.remember("profile", platform=platform, username=user, display="")
                return ToolResult(True, f"Opened @{user}'s profile in your own browser.", data={"own_browser": True}, verified=None)
            return self._own_find_person(account)
        user = self._own_username(account)
        if not user:
            if action == "open_profile":
                return self._own_find_person(account)
            raise MaviError("In your own browser I need the exact Instagram username (display names can match several people).")
        url = spec["profile"].format(u=user)
        self.ctx.remember("profile", platform=platform, username=user, display="")
        if action == "open_profile":
            self._open(url)
            return ToolResult(True, f"Opened @{user}'s profile in your own browser.", data={"own_browser": True}, verified=None)
        if action == "follow_status":
            self._open(url)
            return self._own_handoff(f"I opened @{user}'s profile in your own browser,", "but I can't read the Follow button there - "
                                     "it shows whether you follow them.")
        if action in ("follow", "unfollow"):
            self._open(url)
            return self._own_handoff(f"I opened @{user}'s profile in your own browser,",
                                     f"but I did NOT {action} - I can't click buttons in your own browser. Press the button yourself.")
        # message (Instagram)
        copied = self._copy(text)
        self._open(f"https://ig.me/m/{user}")
        return self._own_handoff(f"I opened your Instagram chat with @{user} in your own browser,",
                                 "but I did NOT send anything. " + ("Your message is on the clipboard: press Ctrl+V, then Enter."
                                                                     if copied else f"Type or paste: \"{text}\""), {"copied": copied})

    def _own_whatsapp(self, recipient: str, text: str) -> ToolResult:
        digits, who, err = self._wa_target(recipient)
        if err:
            return err
        self._open(f"https://web.whatsapp.com/send?phone={digits}&text={quote(text)}")
        return self._own_handoff(f"I opened your WhatsApp chat with {who} in your own browser with your message typed in,",
                                 "but I did NOT send it - press Send yourself (I can't press buttons in your own browser).")

    @staticmethod
    def _copy(text: str) -> bool:
        try:
            import pyperclip
            pyperclip.copy(text)
            return True
        except Exception:
            return False

    # ---- helpers
    def _platform(self, platform: str, action: str) -> dict:
        spec = PLATFORMS.get(platform)
        if not spec:
            raise MaviError(f"I don't support '{platform}' yet. Supported: " + ", ".join(PLATFORMS) + ".")
        if action not in spec["actions"]:
            raise MaviError(f"{spec['label']} doesn't support '{action.replace('_', ' ')}' through MAVI. {spec['limits']}")
        return spec

    def _need_browser(self) -> None:
        if not self.worker.available():
            raise MaviError("This needs browser automation: pip install playwright (MAVI uses your installed Chrome or Edge). "
                            "Without it I can only open the website for you.")

    def _login_msg(self, platform: str) -> ToolResult:
        spec = PLATFORMS[platform]
        return ToolResult(False, f"You're not logged in to {spec['label']} in the MAVI browser window. {spec['login']} "
                          "Then ask me again.", data={"login_required": True}, verified=True)

    def _limit(self, bucket: str) -> None:
        if self.limiter is not None:
            self.limiter.check(bucket)

    def _commit(self, bucket: str) -> None:
        if self.limiter is not None:
            self.limiter.commit(bucket)

    def _resolve_username(self, platform: str, account: str, purpose: str) -> tuple[Optional[str], Optional[ToolResult]]:
        """Return the exact username to act on. Exact usernames are used directly; display names must be confirmed."""
        acct = (account or "").strip().lstrip("@")
        if not acct:
            raise MaviError("Which account?")
        if USERNAME_RE.match(acct) and (" " not in acct):
            return acct, None
        if platform != "instagram":
            raise MaviError("Please give me the exact username.")
        results = self.worker.run(lambda s: ig_search(s, acct))
        if not results:
            return None, ToolResult(False, f"I found no Instagram accounts for '{account}'. Give me the exact username if you know it.")
        want = _norm(acct)
        exact = [r for r in results if _norm(r["username"]) == want]
        cand = exact[0] if exact else results[0]
        if not exact:
            others = ", ".join("@" + r["username"] for r in results[1:4])
            ok = self.confirm("Is this the right account?",
                              f"You asked for '{account}' to {purpose}.\n\nBest match: @{cand['username']}  ({cand['text']})"
                              + (f"\nOther results: {others}" if others else "") +
                              "\n\nDisplay names can match several people. Use this account?")
            if not ok:
                return None, ToolResult(False, "Okay - I won't use that account. Tell me the exact username.", data={"cancelled": True})
        return cand["username"], None

    # ---- tools ------------------------------------------------------------------------------
    def open(self, platform: str) -> ToolResult:
        if self._own():
            return self._own_social("open", platform)
        spec = self._platform(platform, "open")
        if not self.worker.available():
            from .browser import BrowserController  # fall back to the user's normal browser
            return ToolResult(True, f"Opened {spec['label']} in your browser. (Install Playwright for login detection and automation.)",
                              data={"system_browser": True}, verified=None)
        state = self.worker.run(lambda s: (s.goto(spec["home"]), ig_logged_in(s) if platform == "instagram" else None)[1])
        self.ctx.remember("site", site=platform, platform=platform)
        if state is False:
            return ToolResult(True, f"Opened {spec['label']}, but you need to log in. {spec['login']}", data={"login_required": True},
                              verified=True)
        return ToolResult(True, f"Opened {spec['label']}" + (" - you're logged in." if state else "."), verified=True,
                          data={"logged_in": state})

    def search(self, platform: str, query: str) -> ToolResult:
        if self._own():
            if not (query or "").strip():
                raise MaviError("What should I search for?")
            return self._own_social("search", platform, query)
        spec = self._platform(platform, "search")
        self._need_browser()
        q = (query or "").strip()
        if not q:
            raise MaviError("What should I search for?")
        if self.worker.run(lambda s: ig_logged_in(s)) is False:
            return self._login_msg(platform)
        if USERNAME_RE.match(q.lstrip("@")) and " " not in q:
            prof = self.worker.run(lambda s: ig_profile(s, q.lstrip("@")))
            if prof["status"] == "ok":
                self.ctx.remember("profile", platform=platform, username=prof["username"] or q.lstrip("@"), display=prof["display"])
                return ToolResult(True, f"Opened @{prof['username'] or q.lstrip('@')}'s profile ({prof['display']}).",
                                  data=prof, verified=True)
        results = self.worker.run(lambda s: ig_search(s, q))
        if not results:
            return ToolResult(False, f"Instagram showed no results for '{q}'.", verified=True)
        top = results[0]
        self.ctx.remember("profile", platform=platform, username=top["username"], display=top["text"].split(" | ")[0],
                          candidates=[r["username"] for r in results[:4]])
        lines = [f"@{r['username']} - {r['text']}" for r in results[:4]]
        exact = [r for r in results if _norm(r["username"]) == _norm(q)]
        if exact:
            prof = self.worker.run(lambda s: ig_profile(s, exact[0]["username"]))
            self.ctx.remember("profile", platform=platform, username=exact[0]["username"], display=prof.get("display", ""))
            others = [f"@{r['username']}" for r in results if r is not exact[0]][:3]
            return ToolResult(True, f"Found @{exact[0]['username']} and opened the profile."
                              + (f" Similar accounts: {', '.join(others)}." if others else ""), data={"results": results}, verified=True)
        return ToolResult(True, f"I found {len(results)} result(s) for '{q}'. Top matches:\n" + "\n".join(lines) +
                          "\nI haven't opened any of them - say the exact username (or 'open the first one') to continue.",
                          speak=f"I found {len(results)} results. The top one is {top['username']}.",
                          data={"results": results, "need_choice": True}, verified=True)

    def open_profile(self, platform: str, account: str) -> ToolResult:
        if self._own():
            return self._own_social("open_profile", platform, account)
        self._platform(platform, "open_profile")
        self._need_browser()
        if self.worker.run(lambda s: ig_logged_in(s)) is False:
            return self._login_msg(platform)
        user, early = self._resolve_username(platform, account, "open the profile")
        if early:
            return early
        prof = self.worker.run(lambda s: ig_profile(s, user))
        return self._profile_result(platform, user, prof)

    def _profile_result(self, platform: str, user: str, prof: dict) -> ToolResult:
        if prof["status"] == "not_found":
            return ToolResult(False, f"Instagram says @{user} doesn't exist (or the page isn't available).", verified=True)
        if prof["status"] == "login_required":
            return self._login_msg(platform)
        if prof["status"] == "unreadable":
            return ToolResult(False, f"I opened @{user} but couldn't read the page (Instagram may have changed its layout).",
                              verified=False)
        self.ctx.remember("profile", platform=platform, username=prof["username"] or user, display=prof["display"])
        bits = [f"@{prof['username'] or user}", prof["display"] or ""]
        state = {"Follow": "you don't follow them", "Follow Back": "they follow you; you don't follow back",
                 "Following": "you follow them", "Requested": "your follow request is pending", "": "follow status unknown"}[prof["state"]]
        extra = " Private account." if prof["private"] else ""
        return ToolResult(True, f"Opened {' '.join(b for b in bits if b)} - {state}.{extra}", data=prof, verified=True)

    def follow_status(self, platform: str, account: str) -> ToolResult:
        if self._own():
            return self._own_social("follow_status", platform, account)
        self._platform(platform, "follow_status")
        self._need_browser()
        if self.worker.run(lambda s: ig_logged_in(s)) is False:
            return self._login_msg(platform)
        user, early = self._resolve_username(platform, account, "check the follow status")
        if early:
            return early
        return self._profile_result(platform, user, self.worker.run(lambda s: ig_profile(s, user)))

    def _change_follow(self, platform: str, account: str, want_follow: bool) -> ToolResult:
        verb = "follow" if want_follow else "unfollow"
        if self._own():
            return self._own_social(verb, platform, account)
        self._platform(platform, verb)
        self._need_browser()
        if self.worker.run(lambda s: ig_logged_in(s)) is False:
            return self._login_msg(platform)
        user, early = self._resolve_username(platform, account, verb)
        if early:
            return early
        self._limit("follow")                       # follow + unfollow share one budget
        prof = self.worker.run(lambda s: ig_profile(s, user))
        if prof["status"] != "ok":
            return self._profile_result(platform, user, prof)
        state = prof["state"]
        if want_follow and state in ("Following", "Requested"):
            return ToolResult(True, f"You already {'follow' if state == 'Following' else 'have a pending request to'} @{user}. I changed nothing.",
                              data={"noop": True}, verified=True)
        if not want_follow and state in ("Follow", "Follow Back"):
            return ToolResult(True, f"You don't follow @{user}, so there's nothing to unfollow.", data={"noop": True}, verified=True)
        if not state:
            return ToolResult(False, f"I couldn't read the follow button on @{user}'s profile, so I did nothing.", verified=False)
        trusted = bool(getattr(self.cfg, "trust_follow", False))
        if not trusted and not self.confirm(f"{verb.title()} @{user}?",
                                            f"{verb.title()} @{user} ({prof['display']}) on Instagram?\n\nCurrent state: {state}."):
            return ToolResult(False, "Cancelled - nothing was changed.", data={"cancelled": True})
        label = state if not want_follow else ("Follow Back" if state == "Follow Back" else "Follow")
        self.worker.run(lambda s: ig_click_follow(s, label if want_follow else "Following"))
        if not want_follow:
            if not self.worker.run(lambda s: ig_confirm_unfollow_dialog(s)):
                return ToolResult(False, "Instagram didn't show the unfollow confirmation, so I stopped.", verified=False)
        after = self.worker.run(lambda s: self._poll_state(s, user, want_follow))
        self._commit("follow")
        ok = after in (("Following", "Requested") if want_follow else ("Follow", "Follow Back"))
        if ok:
            self.ctx.remember("profile", platform=platform, username=user, display=prof["display"])
            what = "Now following" if after == "Following" else "Follow request sent to" if want_follow else "Unfollowed"
            return ToolResult(True, f"{what} @{user}.", verified=True, data={"state": after})
        return ToolResult(False, f"I clicked {verb} on @{user}, but the page still shows '{after or 'unknown'}', so I can't confirm it worked.",
                          verified=False, data={"state": after})

    @staticmethod
    def _poll_state(s: BrowserSession, user: str, want_follow: bool) -> str:
        page = s.page()
        state = ""
        for _ in range(12):
            page.wait_for_timeout(500)
            state = page.evaluate(IG_PROFILE_JS)["state"]
            if (want_follow and state in ("Following", "Requested")) or (not want_follow and state in ("Follow", "Follow Back")):
                break
        return state

    def follow(self, platform: str, account: str) -> ToolResult:
        return self._change_follow(platform, account, True)

    def unfollow(self, platform: str, account: str) -> ToolResult:
        return self._change_follow(platform, account, False)

    def open_messages(self, platform: str) -> ToolResult:
        if self._own():
            return self._own_social("open_messages", platform)
        spec = self._platform(platform, "open_messages")
        if not self.worker.available():
            return ToolResult(False, "I need browser automation (pip install playwright) to open your messages.")
        self.worker.run(lambda s: s.goto(spec["inbox"]))
        return ToolResult(True, f"Opened your {spec['label']} messages.", verified=True)

    def message(self, platform: str, recipient: str, text: str) -> ToolResult:
        spec = self._platform(platform, "message")
        text = (text or "").strip()
        if not text:
            raise MaviError("What should I send?")
        if len(text) > 1000:
            raise MaviError("That message is too long (limit 1000 characters).")
        if self._own():
            return self._own_social("message", platform, recipient, text)
        self._need_browser()
        self._limit("message")
        if platform == "whatsapp":
            return self._wa_message(recipient, text)
        if self.worker.run(lambda s: ig_logged_in(s)) is False:
            return self._login_msg(platform)
        user, early = self._resolve_username(platform, recipient, "message")
        if early:
            return early
        info = self.worker.run(lambda s: ig_open_conversation(s, user))
        if info["status"] == "no_message_button":
            return ToolResult(False, f"@{user} can't be messaged from their profile (Instagram doesn't offer a Message button - "
                              "they may restrict DMs). I can open the profile instead.", data=info, verified=True)
        if info["status"] != "ok":
            return self._profile_result(platform, user, info) if info["status"] in ("not_found", "login_required", "unreadable") \
                else ToolResult(False, "I opened the conversation but couldn't find the message box.", verified=False)
        self.worker.run(lambda s: type_in_box(s.page(), IG_TEXTBOX, text))        # prepared, NOT sent
        trusted = recipient.lstrip("@").lower() in {str(x).lower() for x in (getattr(self.cfg, "trusted_recipients", []) or [])} \
            or user.lower() in {str(x).lower() for x in (getattr(self.cfg, "trusted_recipients", []) or [])}
        if not trusted and not self.confirm("Send this message?", f"To: @{user} on Instagram\n\n\"{text}\"\n\nSend it?"):
            self.worker.run(lambda s: clear_box(s.page()))
            return ToolResult(False, "Cancelled - I cleared the draft and sent nothing.", data={"cancelled": True})
        self.worker.run(lambda s: s.page().keyboard.press("Enter"))
        seen = self.worker.run(lambda s: text_appears(s.page(), text))
        self._commit("message")
        self.ctx.remember("recipient", platform=platform, recipient=user)
        if seen:
            return ToolResult(True, f"Sent to @{user}. It appears in the conversation (I can't see delivery or read status).",
                              speak=f"Sent to {user}.", verified=True)
        return ToolResult(False, f"I pressed send for @{user}, but the message didn't appear in the conversation, so I can't confirm it was sent.",
                          verified=False)

    def _wa_target(self, recipient: str) -> tuple[str, str, Optional[ToolResult]]:
        """-> (phone digits, display name, error result or None)"""
        digits = re.sub(r"\D", "", recipient)
        who = recipient
        if len(digits) < 8 and self.contacts is not None:
            hits = self.contacts.find(recipient)
            if len(hits) != 1 or not hits[0].get("phone"):
                return "", who, ToolResult(False, f"I need a phone number for '{recipient}'. Save the contact with a number first, or say the number.")
            digits, who = re.sub(r"\D", "", hits[0]["phone"]), f"{hits[0]['name']} ({hits[0]['phone']})"
        if len(digits) < 8:
            return "", who, ToolResult(False, "WhatsApp needs a phone number with country code.")
        return digits, who, None

    def _wa_message(self, recipient: str, text: str) -> ToolResult:
        digits, who, err = self._wa_target(recipient)
        if err:
            return err
        state = self.worker.run(lambda s: wa_open_chat(s, digits, text), timeout=60)
        if state == "login_required":
            return self._login_msg("whatsapp")
        if state == "invalid_number":
            return ToolResult(False, "WhatsApp says that phone number isn't valid / isn't on WhatsApp.", verified=True)
        if state != "ready":
            return ToolResult(False, "WhatsApp Web didn't finish loading, so I sent nothing.", verified=False)
        trusted = recipient.lower() in {str(x).lower() for x in (getattr(self.cfg, "trusted_recipients", []) or [])}
        if not trusted and not self.confirm("Send this message?", f"To: {who} on WhatsApp\n\n\"{text}\"\n\nSend it?"):
            self.worker.run(lambda s: clear_box(s.page()))
            return ToolResult(False, "Cancelled - I cleared the draft and sent nothing.", data={"cancelled": True})
        self.worker.run(lambda s: (s.page().locator(WA_COMPOSER).first.click(timeout=4000), s.page().keyboard.press("Enter")))
        seen = self.worker.run(lambda s: text_appears(s.page(), text))
        self._commit("message")
        self.ctx.remember("recipient", platform="whatsapp", recipient=who)
        if seen:
            return ToolResult(True, f"Sent to {who} on WhatsApp. It appears in the chat (I can't confirm delivery or read status).",
                              speak="Sent.", verified=True)
        return ToolResult(False, "I pressed send, but the message didn't appear in the chat, so I can't confirm it was sent.", verified=False)
