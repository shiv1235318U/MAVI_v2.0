# -*- coding: utf-8 -*-
"""Tool registration. Every capability MAVI can use is declared here with typed, validated parameters."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from .common import MaviError
from .contacts import ContactBook
from .intent.mathq import calculate
from .security import PathPolicy
from .tools import (ActionSpec, ToolRegistry, ToolResult, v_bool, v_choice, v_int, v_opt, v_text)
from .web import pick_video, yt_control, yt_home, yt_search, yt_search_http, yt_watch

PLATFORM_CHOICES = ("instagram", "whatsapp")


class Tools:
    def __init__(self, core: Any) -> None:
        self.c = core

    # ------------------------------------------------------------------ web / youtube
    def _yt_fallback(self, url_query: Optional[str]) -> ToolResult:
        b = self.c.browser
        msg = b.youtube_search(url_query) if url_query else b.open_url("https://www.youtube.com")
        return ToolResult(True, f"{msg} (Browser automation isn't installed, so I can't pick a video or confirm playback - "
                          "pip install playwright.)", verified=None)

    def _own_browser(self) -> bool:
        """True = YouTube opens in the user's own signed-in Chrome (default). The automation browser is a separate profile in
        which Google refuses sign-in, so it is only used when the user switches ``youtube_in_own_browser`` off."""
        cfg = getattr(self.c, "cfg", None)
        return bool(getattr(cfg, "own_browser_only", False) or getattr(cfg, "youtube_in_own_browser", False))

    def _yt_lookup(self, term: str, latest: bool = False) -> list:
        try:
            return yt_search_http(term, latest=latest)
        except MaviError:
            return []

    def youtube_search(self, query: str) -> ToolResult:
        if self._own_browser():
            vids = self._yt_lookup(query)
            msg = self.c.browser.youtube_search(query)              # the results page, in the user's own browser
            if not vids:
                return ToolResult(True, msg, verified=None)
            top = vids[0]
            self.c.ctx.remember("media", video_id=top["id"], title=top["title"], channel=top["channel"], platform="youtube", query=query)
            lines = "\n".join(f"{i}. {v['title']} - {v['channel']}" + (f" ({v['age']})" if v["age"] else "") for i, v in enumerate(vids[:4], 1))
            return ToolResult(True, f"YouTube results for '{query}' are open in your browser. Top results:\n{lines}",
                              speak=f"Here are the YouTube results for {query}.", data={"videos": vids[:6]}, verified=None)
        if not self.c.worker.available():
            return self._yt_fallback(query)
        vids = self.c.worker.run(lambda s: yt_search(s, query))
        if not vids:
            return ToolResult(False, f"YouTube showed no video results for '{query}'.", verified=True)
        top = vids[0]
        self.c.ctx.remember("media", video_id=top["id"], title=top["title"], channel=top["channel"], platform="youtube", query=query)
        lines = "\n".join(f"{i}. {v['title']} - {v['channel']}" + (f" ({v['age']})" if v["age"] else "") for i, v in enumerate(vids[:4], 1))
        return ToolResult(True, f"YouTube results for '{query}' are open. Top results:\n{lines}",
                          speak=f"Here are the YouTube results for {query}.", data={"videos": vids[:6]}, verified=True)

    def youtube_play(self, query: Optional[str] = None, creator: Optional[str] = None, latest: bool = False,
                     another: bool = False) -> ToolResult:
        ctx = self.c.ctx
        media = ctx.latest("media")
        exclude = media.value.get("video_id", "") if (another and media) else ""
        if another and not creator and media:
            creator = media.value.get("channel")
        if self._own_browser():
            return self._youtube_play_own(query, creator, latest, exclude)
        if not self.c.worker.available():
            return self._yt_fallback(" ".join(x for x in (creator, query) if x) or None)
        recommended = not (query or creator)
        term = " ".join(x for x in (creator, query) if x)
        if recommended:
            vids = self.c.worker.run(lambda s: yt_home(s))
            video = pick_video(vids)
            if not video:
                return ToolResult(False, "YouTube's home page showed no videos I could read (maybe a consent or login screen). "
                                  "Tell me what to play instead.", verified=False)
        else:
            vids = self.c.worker.run(lambda s: yt_search(s, term, latest=latest))
            video = pick_video(vids, creator or "", exclude)
            if not video:
                what = f"a video by {creator}" if creator else f"'{term}'"
                return ToolResult(False, f"I couldn't find {what} in the YouTube results" + (" (other than the one already playing)" if exclude else "") +
                                  ". I didn't play anything.", verified=True)
        res = self.c.worker.run(lambda s: yt_watch(s, video))
        ctx.remember("media", video_id=video["id"], title=res["title"], channel=res["channel"], platform="youtube", url=video["url"])
        ctx.remember("site", site="youtube", platform="youtube")
        age = f" ({video['age']})" if video.get("age") and latest else ""
        src = "from your YouTube recommendations" if recommended else ("- the newest upload I found for that search" if latest else "")
        if res["on_watch_page"] and res["playing"]:
            ad = " An ad is playing first." if res["ad"] else ""
            return ToolResult(True, f"Playing '{res['title']}' by {res['channel'] or 'unknown channel'}{age} {src}.{ad}".replace(" .", "."),
                              speak=f"Playing {res['title']}."[:140], data=res, verified=True)
        if res["on_watch_page"]:
            return ToolResult(True, f"Opened '{res['title']}', but I couldn't confirm it is playing - press play if it's paused.",
                              data=res, verified=False)
        return ToolResult(False, "I tried to open the video but the page didn't load as a YouTube video.", data=res, verified=False)

    def _youtube_play_own(self, query: Optional[str], creator: Optional[str], latest: bool, exclude: str) -> ToolResult:
        """Find the video over plain HTTP, then open it in the user's own Chrome (signed in as them)."""
        b = self.c.browser
        term = " ".join(x for x in (creator, query) if x)
        if not term:                                               # "play something": the user's own home page has THEIR recommendations
            msg = b.open_url("https://www.youtube.com")
            return ToolResult(True, f"{msg} I can't read your recommendations from here, so pick something or tell me what to play.",
                              speak="I opened YouTube. Tell me what you want to play.", verified=None)
        vids = self._yt_lookup(term, latest=latest)
        video = pick_video(vids, creator or "", exclude)
        if not video:
            if not vids:                                           # could not read the results: still get the user to them
                msg = b.youtube_search(term)
                return ToolResult(True, f"{msg} I couldn't read the results to pick a video myself, so click the one you want.",
                                  speak="I opened the YouTube results for you to choose.", verified=None)
            what = f"a video by {creator}" if creator else f"'{term}'"
            return ToolResult(False, f"I couldn't find {what} in the YouTube results" + (" (other than the one already playing)" if exclude else "") +
                              ". I didn't play anything.", verified=True)
        msg = b.open_url(video["url"])
        self.c.ctx.remember("media", video_id=video["id"], title=video["title"], channel=video["channel"], platform="youtube", url=video["url"])
        self.c.ctx.remember("site", site="youtube", platform="youtube")
        age = f" ({video['age']})" if video.get("age") and latest else ""
        return ToolResult(True, f"Opened '{video['title']}' by {video['channel'] or 'unknown channel'}{age} on YouTube in your own browser - "
                          "it should start by itself (I can't confirm playback from here).",
                          speak=f"Opening {video['title']}."[:140], data={"video": video, "opened": msg}, verified=None)

    def media_control(self, action: str) -> ToolResult:
        if self.c.worker.available() and self.c.worker.session is not None:
            r = self.c.worker.run(lambda s: yt_control(s, action))
            if r["found"]:
                if r["ok"]:
                    return ToolResult(True, "Paused the video." if action != "resume" else "Resumed the video.", verified=True)
                return ToolResult(False, "I sent the command but the video didn't change state.", verified=False)
        msg = self.c.browser.media_toggle()
        return ToolResult(True, f"{msg} (I can't confirm it - no MAVI-controlled video was open.)", verified=None)

    # ------------------------------------------------------------------ social
    def _social(self, name: str):
        return getattr(self.c.social, name)

    # ------------------------------------------------------------------ contacts
    def contact_save(self, name: str, phone: Optional[str] = None, email: Optional[str] = None,
                     social_platform: Optional[str] = None, social_username: Optional[str] = None,
                     note: Optional[str] = None, overwrite: bool = False) -> ToolResult:
        book: ContactBook = self.c.contacts
        social = {social_platform or "instagram": social_username} if social_username else None
        if not (phone or email or social):
            return ToolResult(False, f"What's {name}'s phone number or email?",
                              need={"slot": "phone", "tool": "contact_save", "args": {"name": name}, "question": f"What's {name}'s phone number?"})
        status, c = book.add(name, phone or "", email or "", social, note or "", overwrite=overwrite)
        if status == "duplicate":
            if self.c.confirm("Contact already exists",
                              f"{ContactBook.describe(c)}\n\nUpdate this contact with the new details?"):
                status, c = book.add(name, phone or "", email or "", social, note or "", overwrite=True)
            else:
                return ToolResult(False, f"'{c['name']}' already exists; I left it unchanged.", data={"noop": True})
        saved = book.find(c["name"])
        ok = bool(saved)
        self.c.ctx.remember("contact", name=c["name"], phone=c.get("phone", ""))
        return ToolResult(ok, f"{'Saved' if status == 'created' else 'Updated'} contact: {ContactBook.describe(c)}.",
                          speak=f"{'Saved' if status == 'created' else 'Updated'} {c['name']}.", verified=ok, data={"contact": c})

    def contact_find(self, name: str) -> ToolResult:
        hits = self.c.contacts.find(name)
        if not hits:
            return ToolResult(False, f"No contact matches '{name}'.", verified=True)
        self.c.ctx.remember("contact", name=hits[0]["name"], phone=hits[0].get("phone", ""))
        return ToolResult(True, "\n".join(ContactBook.describe(h) for h in hits), speak=ContactBook.describe(hits[0]).split(" - ")[0] +
                          (f", {hits[0]['phone']}" if hits[0].get("phone") else ""), data={"contacts": hits}, verified=True)

    def contact_list(self) -> ToolResult:
        items = self.c.contacts.list()
        if not items:
            return ToolResult(True, "You have no saved contacts yet.", verified=True)
        return ToolResult(True, f"{len(items)} saved contact(s):\n" + "\n".join(ContactBook.describe(c) for c in items[:40]),
                          speak=f"You have {len(items)} saved contacts. They're on screen.", verified=True)

    def contact_update(self, name: str, phone: Optional[str] = None, email: Optional[str] = None) -> ToolResult:
        if not (phone or email):
            return ToolResult(False, f"What should I change for {name}?",
                              need={"slot": "phone", "tool": "contact_update", "args": {"name": name}, "question": "What's the new phone number?"})
        cur = (self.c.contacts.find(name) or [None])[0]
        if cur and ((phone and cur.get("phone")) or (email and cur.get("email"))):
            if not self.c.confirm("Overwrite contact details?", f"{ContactBook.describe(cur)}\n\nReplace the existing details with "
                                  f"{phone or ''} {email or ''}?"):
                return ToolResult(False, "Left the contact unchanged.", data={"cancelled": True})
        c = self.c.contacts.update(name, phone=phone or "", email=email or "")
        return ToolResult(True, f"Updated: {ContactBook.describe(c)}.", verified=True)

    def contact_delete(self, name: str) -> ToolResult:
        c = self.c.contacts.delete(name)
        return ToolResult(True, f"Deleted contact {c['name']}.", verified=not self.c.contacts.find(c["name"]))

    def sms_precheck(self, args: dict) -> Optional[str]:
        ok, why = self.c.sms.configured()
        return None if ok else why

    def sms_confirm_text(self, args: dict) -> str:
        try:
            name, number = self.c.sms.resolve(args["recipient"])
        except MaviError as exc:
            return f"{exc}"
        return f"Send this SMS to {name} ({number})?\n\n\"{args['text']}\""

    # ------------------------------------------------------------------ projects
    def _project_path(self, path: Optional[str]) -> Path:
        if path:
            return self.c.projects.policy.check(path)
        e = self.c.ctx.latest("project")
        if e and e.value.get("path"):
            return Path(e.value["path"])
        last = self.c.projects.last_project()
        if last:
            return Path(last["path"])
        raise MaviError("Which project? I haven't created or opened one yet - tell me the folder.")

    def project_create(self, kind: str = "script", language: Optional[str] = None, name: Optional[str] = None,
                       location: Optional[str] = None, game_type: Optional[str] = None, idea: Optional[str] = None,
                       open_vscode: bool = False, run: bool = False) -> ToolResult:
        res = self.c.projects.create(kind, language, name, location, game_type, idea or "", open_vscode, run)
        if res.data.get("path"):
            self.c.ctx.remember("project", path=res.data["path"], name=res.data.get("name", ""), entry=res.data.get("entry", ""))
            if open_vscode:
                self.c.ctx.remember("app", name="vs code")
        return res

    def project_run(self, path: Optional[str] = None) -> ToolResult:
        return self.c.projects.run(self._project_path(path))

    def project_open_vscode(self, path: Optional[str] = None) -> ToolResult:
        return self.c.projects.open_vscode(self._project_path(path))

    def project_debug(self, path: Optional[str] = None) -> ToolResult:
        return self.c.projects.debug(self._project_path(path))

    # ------------------------------------------------------------------ screen / misc
    def screen_diagnostics(self) -> ToolResult:
        txt = self.c.vision.diagnose_text()
        bad = txt.count("[FAIL]")
        return ToolResult(not bad, txt, speak="Screen diagnostics are on screen." + (f" {bad} check failed." if bad else " Everything passed."),
                          verified=True)

    def ocr_setup(self, path: str) -> ToolResult:
        from .vision import probe_tesseract
        info = probe_tesseract(path)
        if not info.found:
            return ToolResult(False, f"That doesn't work as Tesseract: {info.problem}.")
        self.c.cfg.tesseract_cmd = path
        self.c.cfg.save()
        self.c.vision.tesseract(force=True)
        return ToolResult(True, f"Tesseract v{info.version} is set (languages: {', '.join(info.langs)}).", verified=True)

    def calc(self, expression: str) -> ToolResult:
        ans = calculate(expression)
        return ToolResult(ans is not None, f"{ans}." if ans is not None else "That isn't a calculation I can do.", speak=ans or None)


def register_new(core: Any, reg: ToolRegistry) -> None:
    t = Tools(core)
    S = core.social
    plat = v_choice(*PLATFORM_CHOICES)
    acct = v_text(60)
    reg.add("calculate", t.calc, {"expression": v_text(120)}, "do arithmetic", domain="util")
    reg.add("youtube_search", t.youtube_search, {"query": v_text(150)}, "search YouTube", domain="web")
    reg.add("youtube_play", t.youtube_play, {"query": v_opt(v_text(150)), "creator": v_opt(v_text(80)), "latest": v_opt(v_bool()),
            "another": v_opt(v_bool())}, "find and play a YouTube video (no query = recommended)", domain="web")
    reg.add("media_control", t.media_control, {"action": v_choice("pause", "resume", "stop")}, "pause/resume the playing video", domain="web")
    # social: confirmation happens inside the handlers (after the exact account/message is known)
    reg.add("social_open", S.open, {"platform": plat}, "open Instagram/WhatsApp Web and detect login", domain="social")
    reg.add("social_search", S.search, {"platform": plat, "query": v_text(80)}, "search for a profile", domain="social")
    reg.add("social_open_profile", S.open_profile, {"platform": plat, "account": acct}, "open a profile", domain="social")
    reg.add("social_follow_status", S.follow_status, {"platform": plat, "account": acct}, "check whether the user follows an account", domain="social")
    reg.add("social_follow", S.follow, {"platform": plat, "account": acct}, "follow an account (asks first)", domain="social")
    reg.add("social_unfollow", S.unfollow, {"platform": plat, "account": acct}, "unfollow an account (asks first)", domain="social")
    reg.add("social_open_messages", S.open_messages, {"platform": plat}, "open the message inbox", domain="social")
    reg.add("social_message", S.message, {"platform": plat, "recipient": v_text(80), "text": v_text(1000, True)},
            "prepare and send a direct message (shows it and asks first)", domain="social")
    reg.add("contact_save", t.contact_save, {"name": v_text(60), "phone": v_opt(v_text(30)), "email": v_opt(v_text(80)),
            "social_platform": v_opt(plat), "social_username": v_opt(v_text(40)), "note": v_opt(v_text(120)), "overwrite": v_opt(v_bool())},
            "save a contact", domain="contacts")
    reg.add("contact_find", t.contact_find, {"name": v_text(60)}, "find a contact", domain="contacts")
    reg.add("contact_list", t.contact_list, {}, "list saved contacts", domain="contacts")
    reg.add("contact_update", t.contact_update, {"name": v_text(60), "phone": v_opt(v_text(30)), "email": v_opt(v_text(80))},
            "update a contact", domain="contacts")
    reg.add("contact_delete", t.contact_delete, {"name": v_text(60)}, "delete a contact", domain="contacts", risk="danger",
            confirm_text=lambda a: f"Delete the contact '{a['name']}'? This cannot be undone.")
    reg.add("sms_send", core.sms.send, {"recipient": v_text(60), "text": v_text(600)}, "send an SMS via a connected service",
            domain="contacts", risk="confirm", precheck=t.sms_precheck, confirm_text=t.sms_confirm_text, rate_key="sms")
    kinds = v_choice("game", "calculator", "website", "script", "app")
    langs = v_choice("python", "javascript", "html", "java", "cpp")
    reg.add("project_create", t.project_create, {"kind": kinds, "language": v_opt(langs), "name": v_opt(v_text(60)),
            "location": v_opt(v_choice("desktop", "documents", "downloads")), "game_type": v_opt(v_choice("snake", "pong", "tictactoe", "memory")),
            "idea": v_opt(v_text(400)), "open_vscode": v_opt(v_bool()), "run": v_opt(v_bool())},
            "create a project folder with real files, check it, optionally open in VS Code and run it", domain="code", desktop=True)
    reg.add("project_run", t.project_run, {"path": v_opt(v_text(260))}, "run a project and capture errors", domain="code")
    reg.add("project_open_vscode", t.project_open_vscode, {"path": v_opt(v_text(260))}, "open a project in VS Code", domain="code")
    reg.add("project_debug", t.project_debug, {"path": v_opt(v_text(260))}, "run a project and explain its errors", domain="code")
    reg.add("screen_diagnostics", t.screen_diagnostics, {}, "check OCR/vision/screenshot setup", domain="screen")
    reg.add("ocr_setup", t.ocr_setup, {"path": v_text(260)}, "set the Tesseract path", domain="screen")
