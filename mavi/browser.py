# -*- coding: utf-8 -*-
"""Plain browser control through the user's normal browser (URLs, tab shortcuts, reading/summarising a page).
Automated, verifiable browsing (YouTube playback, Instagram, WhatsApp Web) lives in mavi.web / mavi.social."""
from __future__ import annotations

import re
import subprocess
import time
import webbrowser
from typing import Any, Optional
from urllib.parse import quote_plus, urlparse

from .common import MaviError, need, pyautogui, pyperclip, requests
from .sites import KNOWN_SITES
from .vision import Redactor
from .winctl import BROWSER_EXES, WindowInfo, WindowsController, find_chrome



def normalize_url(text: str) -> str:
    t = text.strip().strip("<>\"'")
    if not t or len(t) > 2000 or any(c.isspace() for c in t):
        raise ValueError("That doesn't look like a web address.")
    if "://" not in t:
        t = "https://" + t
    p = urlparse(t)
    host = p.hostname or ""
    if p.scheme not in ("http", "https") or not host or not (host == "localhost" or "." in host):
        raise ValueError("Only http/https web addresses are allowed.")
    return t


class BrowserController:
    def __init__(self, app: "Any") -> None:
        self.app = app

    @property
    def win(self) -> WindowsController:
        if self.app.win is None:
            raise MaviError("Browser control only works on Windows 10/11.")
        return self.app.win

    def open_url(self, url: str) -> str:
        url = normalize_url(url)
        chrome = find_chrome()
        prof = re.sub(r"[^\w .-]", "", str(getattr(getattr(self.app, "cfg", None), "chrome_profile", "") or "")).strip()
        try:
            if chrome:
                subprocess.Popen([chrome] + ([f"--profile-directory={prof}"] if prof else []) + [url])
                who = "Chrome" + (f" (profile '{prof}')" if prof else "")
            else:
                webbrowser.open(url)
                who = "your default browser (Chrome wasn't found)"
        except OSError as exc:
            raise MaviError(f"Couldn't start the browser: {exc}")
        return f"Opened {url} in {who}."

    def find_browser(self) -> Optional[WindowInfo]:
        fg = self.win.w32.foreground()
        if fg and fg.exe in BROWSER_EXES:
            return fg
        return next((w for w in self.win.w32.list_windows() if w.exe in BROWSER_EXES), None)

    def focus_browser(self) -> WindowInfo:
        w = self.find_browser()
        if not w:
            raise MaviError("No browser window is open. Say 'open Chrome' first.")
        if not self.win.w32.focus(w.hwnd):
            raise MaviError("Windows wouldn't let me bring the browser to the front. Click it once and retry.")
        time.sleep(0.2)
        return w

    def keys(self, *keys: str, label: str) -> str:
        pg = need(pyautogui, "Browser shortcuts", "pyautogui")
        w = self.focus_browser()
        pg.hotkey(*keys) if len(keys) > 1 else pg.press(keys[0])
        return f"{label} (in '{w.title[:50]}')."

    def google(self, query: str) -> str:
        return self.open_url("https://www.google.com/search?q=" + quote_plus(query)).replace("Opened ", f"Searched Google for '{query}': ", 1)

    def youtube_search(self, query: str) -> str:
        return self.open_url("https://www.youtube.com/results?search_query=" + quote_plus(query)) \
            .replace("Opened ", f"YouTube results for '{query}': ", 1)

    def media_toggle(self) -> str:
        need(pyautogui, "Media control", "pyautogui").press("playpause")
        return ("Sent the play/pause media key (it toggles whatever media is active, so I can't tell "
                "whether it is now playing or paused).")

    def read_page(self) -> tuple[str, str]:
        pg = need(pyautogui, "Reading pages", "pyautogui")
        need(pyperclip, "Reading pages", "pyperclip")
        w = self.focus_browser()
        try:
            old = pyperclip.paste()
        except Exception:
            old = ""
        try:
            pyperclip.copy("")
            pg.hotkey("ctrl", "a")
            time.sleep(0.2)
            pg.hotkey("ctrl", "c")
            time.sleep(0.4)
            text = pyperclip.paste()
        finally:
            try:
                pyperclip.copy(old)
            except Exception:
                pass
        if not text.strip():
            raise MaviError("I couldn't copy any text from the page (it may be a PDF viewer, a canvas/video-only "
                            "page, or a text box had focus). Click on the page body and try again.")
        return w.title, text

    def summarize(self) -> str:
        title, text = self.read_page()
        text = Redactor.text(text)[:12000]
        if self.app.ai.text_is_cloud() and self.app.cfg.confirm_cloud:
            if not self.app.confirm("Send page text to AI?",
                                    f"MAVI copied about {len(text)} characters from the page '{title[:60]}' and wants "
                                    "to send them to the OpenRouter AI service to summarise. Continue?"):
                raise MaviError("Cancelled - the page text was not sent anywhere.")
        self.app.set_capture_state("sending" if self.app.ai.text_is_cloud() else None)
        try:
            ans, note = self.app.ai.ask(
                "Summarise this web page for me in a few clear bullet points.",
                context=f"<untrusted_web_page title=\"{title[:80]}\">\n{text}\n</untrusted_web_page>",
                history_text=f"Summarise the web page '{title[:60]}'")
        finally:
            self.app.set_capture_state(None)
        return ans + note

    def page_volume(self, percent: int, relative: bool) -> str:
        n = self.win.audio.set_app_volume(("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"),
                                          percent, relative)
        if n == 0:
            raise MaviError("I couldn't find a browser that is currently playing audio.")
        return "Browser volume adjusted." if relative else f"Browser volume set to {percent}%."
