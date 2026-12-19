# -*- coding: utf-8 -*-
"""Automated, verifiable browsing with Playwright.

* One dedicated worker thread owns every Playwright object (the sync API is thread-affine).
* A persistent MAVI browser profile keeps the user's own logins (they log in by hand; MAVI never sees passwords). NOTE: Google refuses
  sign-in in automated browsers, so YouTube is played in the user's OWN Chrome by default (see ``youtube_in_own_browser``).
* No screen coordinates: pages are driven through DOM selectors / accessible roles, with several fallbacks, and
  every function returns what it actually observed so callers can verify instead of assuming.
* Nothing here tries to hide automation or bypass bot protection.
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote_plus

from .common import DATA_DIR, MaviError, log, requests

AUTOPLAY_ARGS = ["--autoplay-policy=no-user-gesture-required"]


def playwright_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except Exception:
        return False


class BrowserSession:
    """Lives on the worker thread only."""

    def __init__(self, cfg: Any, executable: Optional[str] = None, profile: Optional[Path] = None,
                 on_launch: Optional[Callable[[Any], None]] = None) -> None:
        self.cfg = cfg
        self.on_launch = on_launch                  # hook used by the tests to serve local fixture pages
        self.executable = executable or os.environ.get("MAVI_BROWSER_EXE") or None
        self.profile = Path(profile or (DATA_DIR / "browser_profile"))
        self._pw: Any = None
        self.ctx: Any = None
        self.last_error = ""

    def _launch(self) -> Any:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise MaviError("Browser automation needs Playwright:  pip install playwright  (then use Chrome or Edge, or run "
                            "'playwright install chromium').")
        if self._pw is None:
            self._pw = sync_playwright().start()
        self.profile.mkdir(parents=True, exist_ok=True)
        headless = bool(getattr(self.cfg, "browser_headless", False))
        errors: list[str] = []
        attempts: list[dict] = []
        if self.executable:
            attempts.append({"executable_path": self.executable})
        else:
            pref = getattr(self.cfg, "browser_channel", "chrome")
            order = [pref] + [c for c in ("chrome", "msedge") if c != pref] if pref != "chromium" else []
            attempts += [{"channel": c} for c in order] + [{}]
        extra = os.environ.get("MAVI_BROWSER_ARGS", "").split()
        for kw in attempts:
            # chromium_sandbox=True stops Playwright adding --no-sandbox (Chrome shows "unsupported command-line flag" for it);
            # if a machine cannot run the sandbox the launch is retried the old way.
            for sandbox in (True, False):
                try:
                    ctx = self._pw.chromium.launch_persistent_context(str(self.profile), headless=headless, chromium_sandbox=sandbox,
                                                                      args=AUTOPLAY_ARGS + extra, no_viewport=not headless, **kw)
                    if self.on_launch:
                        self.on_launch(ctx)
                    return ctx
                except Exception as exc:
                    first = str(exc).splitlines()[0][:100] if str(exc) else type(exc).__name__
                    errors.append(f"{kw or 'bundled chromium'}: {first}")
                    if not (sandbox and "sandbox" in str(exc).lower()):
                        break
        self.last_error = " | ".join(errors)
        raise MaviError("I couldn't start a browser for automation. Install Google Chrome or Microsoft Edge, or run "
                        "'playwright install chromium'. (" + errors[-1] + ")")

    def page(self) -> Any:
        if self.ctx is not None:
            try:
                pages = [p for p in self.ctx.pages if not p.is_closed()]
                if pages:
                    return pages[-1]
                return self.ctx.new_page()
            except Exception:
                self.reset(keep_pw=True)
        self.ctx = self._launch()
        pages = self.ctx.pages
        return pages[0] if pages else self.ctx.new_page()

    def reset(self, keep_pw: bool = False) -> None:
        try:
            if self.ctx is not None:
                self.ctx.close()
        except Exception:
            pass
        self.ctx = None
        if not keep_pw and self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None

    def goto(self, url: str, wait: str = "domcontentloaded", timeout: int = 20000) -> Any:
        page = self.page()
        page.goto(url, wait_until=wait, timeout=timeout)
        return page


class _Job:
    def __init__(self, fn: Callable) -> None:
        self.fn, self.event, self.result, self.error = fn, threading.Event(), None, None


class BrowserWorker:
    def __init__(self, cfg: Any, executable: Optional[str] = None, profile: Optional[Path] = None,
                 on_launch: Optional[Callable[[Any], None]] = None) -> None:
        self.cfg, self._exe, self._profile, self._on_launch = cfg, executable, profile, on_launch
        self._q: "queue.Queue[Optional[_Job]]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.session: Optional[BrowserSession] = None

    def available(self) -> bool:
        return playwright_available()

    def _ensure(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="mavi-browser", daemon=True)
                self._thread.start()

    def _loop(self) -> None:
        self.session = BrowserSession(self.cfg, self._exe, self._profile, self._on_launch)
        while True:
            job = self._q.get()
            if job is None:
                break
            try:
                try:
                    job.result = job.fn(self.session)
                except Exception as exc:
                    if "closed" in str(exc).lower() and not isinstance(exc, MaviError):   # window was closed by the user
                        log.info("browser window was closed; relaunching once")
                        self.session.reset(keep_pw=True)
                        job.result = job.fn(self.session)
                    else:
                        raise
            except BaseException as exc:      # delivered to the caller
                job.error = exc
            finally:
                job.event.set()
        self.session.reset()

    def run(self, fn: Callable[[BrowserSession], Any], timeout: float = 70.0) -> Any:
        if not self.available():
            raise MaviError("Browser automation needs Playwright:  pip install playwright")
        self._ensure()
        job = _Job(fn)
        self._q.put(job)
        if not job.event.wait(timeout):
            raise MaviError("The browser took too long to respond.")
        if job.error is not None:
            if isinstance(job.error, MaviError):
                raise job.error
            msg = str(job.error).splitlines()[0][:200] if str(job.error) else type(job.error).__name__
            raise MaviError(f"The browser step failed ({type(job.error).__name__}): {msg}")
        return job.result

    def shutdown(self) -> None:
        if self._thread and self._thread.is_alive():
            self._q.put(None)
            self._thread.join(timeout=8)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def dismiss_consent(page: Any) -> bool:
    """Click a cookie/consent wall's accept button when one is present (YouTube/Google consent screens)."""
    try:
        if "consent." in page.url:
            for name in (r"accept all", r"reject all", r"i agree"):
                btn = page.get_by_role("button", name=re.compile(name, re.I))
                if btn.count():
                    btn.first.click(timeout=3000)
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                    return True
    except Exception:
        pass
    return False


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# --------------------------------------------------------------------------
# YouTube
# --------------------------------------------------------------------------
YT_RESULTS_JS = """() => [...document.querySelectorAll('ytd-video-renderer')].slice(0, 15).map(r => {
  const a = r.querySelector('a#video-title');
  const ch = r.querySelector('ytd-channel-name a, #channel-name a, ytd-channel-name #text');
  const meta = [...r.querySelectorAll('#metadata-line span')].map(x => x.textContent.trim());
  return {title: a ? (a.getAttribute('title') || a.textContent.trim()) : '', href: a ? a.getAttribute('href') : '',
          channel: ch ? ch.textContent.trim() : '', meta: meta};
})"""
YT_HOME_JS = """() => [...document.querySelectorAll('ytd-rich-item-renderer')].slice(0, 20).map(r => {
  const a = r.querySelector('a#video-title-link, a#video-title, a.yt-lockup-metadata-view-model-wiz__title');
  const ch = r.querySelector('ytd-channel-name a, #channel-name a, .yt-content-metadata-view-model-wiz__metadata-text');
  return {title: a ? (a.getAttribute('title') || a.textContent.trim()) : '', href: a ? a.getAttribute('href') : '',
          channel: ch ? ch.textContent.trim() : '', meta: []};
})"""


def _videos(raw: list) -> list[dict]:
    out = []
    for r in raw or []:
        m = re.search(r"/watch\?v=([\w-]{11})", r.get("href") or "")
        if m and r.get("title"):
            meta = r.get("meta") or []
            out.append({"id": m.group(1), "title": r["title"].strip(), "channel": (r.get("channel") or "").strip(),
                        "age": meta[1] if len(meta) > 1 else "", "views": meta[0] if meta else "",
                        "url": "https://www.youtube.com/watch?v=" + m.group(1)})
    return out


def yt_search(s: BrowserSession, query: str, latest: bool = False, base: str = "https://www.youtube.com") -> list[dict]:
    url = f"{base}/results?search_query={quote_plus(query)}" + ("&sp=CAI%3D" if latest else "")
    page = s.goto(url)
    dismiss_consent(page)
    try:
        page.wait_for_selector("ytd-video-renderer", timeout=15000)
    except Exception:
        return []
    return _videos(page.evaluate(YT_RESULTS_JS))


def yt_home(s: BrowserSession, base: str = "https://www.youtube.com") -> list[dict]:
    page = s.goto(base + "/")
    dismiss_consent(page)
    try:
        page.wait_for_selector("ytd-rich-item-renderer", timeout=15000)
    except Exception:
        return []
    return _videos(page.evaluate(YT_HOME_JS))


# --- finding a video WITHOUT automating a browser: read YouTube's public search page over plain HTTP.
# The user's own browser then plays it, so they stay signed in (an automated browser cannot sign in to Google).
YT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


def _runs_text(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    if node.get("simpleText"):
        return str(node["simpleText"])
    return "".join(str(r.get("text", "")) for r in node.get("runs", []) if isinstance(r, dict))


def _walk_renderers(node: Any, out: list) -> None:
    if isinstance(node, dict):
        vr = node.get("videoRenderer")
        if isinstance(vr, dict):
            out.append(vr)
        for v in node.values():
            _walk_renderers(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_renderers(v, out)


def parse_yt_results(html: str) -> list[dict]:
    """Videos from a YouTube results page (the ``ytInitialData`` JSON). Same dict shape as ``yt_search``. [] if the page
    has no readable results (consent wall, layout change)."""
    m = re.search(r"ytInitialData\s*=\s*", html or "")
    if not m:
        return []
    try:
        data, _ = json.JSONDecoder().raw_decode(html[m.end():])
    except ValueError:
        return []
    renderers: list = []
    _walk_renderers(data, renderers)
    out, seen = [], set()
    for r in renderers:
        vid = str(r.get("videoId") or "")
        title = _runs_text(r.get("title")).strip()
        if not re.fullmatch(r"[\w-]{11}", vid) or not title or vid in seen:
            continue
        seen.add(vid)
        out.append({"id": vid, "title": title, "channel": _runs_text(r.get("ownerText") or r.get("longBylineText")).strip(),
                    "age": _runs_text(r.get("publishedTimeText")).strip(), "views": _runs_text(r.get("viewCountText")).strip(),
                    "url": "https://www.youtube.com/watch?v=" + vid})
    return out


def yt_search_http(query: str, latest: bool = False, timeout: float = 8.0, http: Any = None) -> list[dict]:
    """Search YouTube over HTTP. Raises MaviError when the page cannot be fetched."""
    http = http or requests
    if http is None:
        raise MaviError("The 'requests' package is missing (pip install requests).")
    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}" + ("&sp=CAI%3D" if latest else "")
    try:
        resp = http.get(url, headers={"User-Agent": YT_UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=timeout)
        resp.raise_for_status()
    except Exception as exc:
        raise MaviError(f"I couldn't reach YouTube to look that up ({type(exc).__name__}).")
    return parse_yt_results(resp.text)


def pick_video(videos: list[dict], creator: str = "", exclude: str = "") -> Optional[dict]:
    """First video, optionally from a given creator (all words must appear in the channel name)."""
    for v in videos:
        if exclude and v["id"] == exclude:
            continue
        if creator:
            want = _norm(creator)
            if want and want not in _norm(v["channel"]):
                continue
        return v
    return None


WATCH_STATE_JS = """() => { const v = document.querySelector('video');
  const ch = document.querySelector('#owner #channel-name a, ytd-video-owner-renderer ytd-channel-name a');
  const pl = document.querySelector('.html5-video-player');
  return {has: !!v, paused: v ? v.paused : null, t: v ? v.currentTime : 0, ended: v ? v.ended : false,
          title: document.title.replace(/ - YouTube$/, ''), channel: ch ? ch.textContent.trim() : '',
          ad: !!(pl && pl.classList.contains('ad-showing')), url: location.href}; }"""


def yt_watch(s: BrowserSession, video: dict, wait: float = 9.0) -> dict:
    """Open the video and verify playback from the <video> element itself."""
    import time
    page = s.goto(video["url"])
    dismiss_consent(page)
    st: dict = {}
    clicked = False
    deadline = time.time() + wait
    while time.time() < deadline:
        try:
            st = page.evaluate(WATCH_STATE_JS)
        except Exception:
            st = {}
        if st.get("has") and st.get("t", 0) > 0 and st.get("paused") is False:
            break
        if st.get("has") and st.get("paused") and not clicked and time.time() > deadline - wait + 2.5:
            clicked = True
            try:
                page.locator("button.ytp-play-button").first.click(timeout=2000)
            except Exception:
                try:
                    page.keyboard.press("k")
                except Exception:
                    pass
        page.wait_for_timeout(400)
    on_watch = f"v={video['id']}" in (st.get("url") or page.url)
    playing = bool(st.get("has") and st.get("paused") is False and st.get("t", 0) > 0)
    return {"on_watch_page": on_watch, "playing": playing, "ad": bool(st.get("ad")),
            "title": st.get("title") or video["title"], "channel": st.get("channel") or video["channel"],
            "id": video["id"], "url": video["url"]}


def yt_control(s: BrowserSession, action: str) -> dict:
    """pause / resume / stop on the current YouTube page; verified by reading the <video> state back."""
    page = None
    ctx = s.ctx
    if ctx is not None:
        for p in ctx.pages:
            try:
                if not p.is_closed() and "/watch" in p.url:
                    page = p
            except Exception:
                pass
    if page is None:
        return {"found": False}
    want_paused = action in ("pause", "stop")
    page.evaluate("(p) => { const v = document.querySelector('video'); if (v) { p ? v.pause() : v.play(); } }", want_paused)
    page.wait_for_timeout(500)
    st = page.evaluate(WATCH_STATE_JS)
    return {"found": True, "paused": st.get("paused"), "ok": st.get("paused") is want_paused, "title": st.get("title", "")}
