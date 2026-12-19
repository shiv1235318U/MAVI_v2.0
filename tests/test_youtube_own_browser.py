# -*- coding: utf-8 -*-
"""YouTube plays in the user's OWN signed-in Chrome (not in MAVI's automation browser, where Google refuses sign-in).

Network is never touched: YouTube's page is a fixture shaped like the real ``ytInitialData`` blob, and the browser is a fake.
What this cannot show (needs a real PC with Chrome and internet): that YouTube's live page still has this shape.
"""
import json
import os
import re
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault("MAVI_DATA_DIR", tempfile.mkdtemp())

from mavi.common import Config, MaviError  # noqa: E402
from mavi.intent.context import ConversationContext  # noqa: E402
from mavi.toolset import Tools  # noqa: E402
from mavi.web import BrowserSession, parse_yt_results, yt_search_http  # noqa: E402


def renderer(vid, title, channel, age="2 days ago", views="1.2M views"):
    return {"videoRenderer": {"videoId": vid, "title": {"runs": [{"text": title}]}, "ownerText": {"runs": [{"text": channel}]},
                              "publishedTimeText": {"simpleText": age}, "viewCountText": {"simpleText": views}}}


def page(items):
    data = {"contents": {"twoColumnSearchResultsRenderer": {"primaryContents": {"sectionListRenderer": {"contents": [
        {"itemSectionRenderer": {"contents": items}}]}}}}}
    return ("<html><head></head><body><script nonce='x'>var ytInitialData = " + json.dumps(data) +
            ";</script><script>var other = 1;</script></body></html>")


RESULTS = page([
    {"adSlotRenderer": {"x": 1}},
    renderer("aaaaaaaaaaa", "Believer (Official Video)", "Imagine Dragons", "5 years ago"),
    {"shelfRenderer": {"content": {"verticalListRenderer": {"items": [renderer("bbbbbbbbbbb", "Believer - Cover", "Some Cover Channel")]}}}},
    renderer("aaaaaaaaaaa", "duplicate of the first", "Imagine Dragons"),
    renderer("short", "bad id", "Nobody"),
    renderer("ccccccccccc", "", "No Title"),
    renderer("ddddddddddd", "Believer (Live)", "Imagine Dragons", "1 year ago"),
])


class ParseResults(unittest.TestCase):
    def test_extracts_videos_in_order_skipping_ads_duplicates_and_bad_entries(self):
        v = parse_yt_results(RESULTS)
        self.assertEqual([x["id"] for x in v], ["aaaaaaaaaaa", "bbbbbbbbbbb", "ddddddddddd"])
        self.assertEqual(v[0]["title"], "Believer (Official Video)")
        self.assertEqual(v[0]["channel"], "Imagine Dragons")
        self.assertEqual(v[0]["age"], "5 years ago")
        self.assertEqual(v[0]["url"], "https://www.youtube.com/watch?v=aaaaaaaaaaa")

    def test_unreadable_pages_give_an_empty_list_not_an_exception(self):
        for html in ("", "<html>consent wall</html>", "var ytInitialData = {broken json", "ytInitialData = [1,2", None):
            self.assertEqual(parse_yt_results(html), [])

    def test_title_and_channel_support_simple_text_and_byline_fallback(self):
        r = {"videoRenderer": {"videoId": "eeeeeeeeeee", "title": {"simpleText": "Plain title"},
                               "longBylineText": {"runs": [{"text": "By "}, {"text": "Someone"}]}}}
        v = parse_yt_results(page([r]))
        self.assertEqual((v[0]["title"], v[0]["channel"]), ("Plain title", "By Someone"))


class HttpSearch(unittest.TestCase):
    class Http:
        def __init__(self, text="", exc=None, status_exc=None):
            self.text, self.exc, self.status_exc, self.calls = text, exc, status_exc, []

        def get(self, url, headers=None, timeout=None):
            self.calls.append((url, headers, timeout))
            if self.exc:
                raise self.exc
            outer = self
            return types.SimpleNamespace(text=self.text, raise_for_status=lambda: (_ for _ in ()).throw(outer.status_exc) if outer.status_exc else None)

    def test_search_url_headers_timeout_and_latest_sort(self):
        http = self.Http(RESULTS)
        v = yt_search_http("believer imagine dragons", latest=True, http=http)
        url, headers, timeout = http.calls[0]
        self.assertIn("search_query=believer+imagine+dragons", url)
        self.assertIn("&sp=CAI%3D", url)
        self.assertIn("Mozilla", headers["User-Agent"])
        self.assertEqual(timeout, 8.0)
        self.assertEqual(len(v), 3)
        plain = self.Http(RESULTS)
        yt_search_http("x", http=plain)
        self.assertNotIn("sp=", plain.calls[0][0])

    def test_network_errors_become_a_friendly_maviError(self):
        for http in (self.Http(exc=ConnectionError("down")), self.Http(status_exc=RuntimeError("429"))):
            with self.assertRaises(MaviError) as cm:
                yt_search_http("x", http=http)
            self.assertIn("couldn't reach YouTube", str(cm.exception))


class FakeBrowser:
    def __init__(self):
        self.opened, self.searched = [], []

    def open_url(self, url):
        self.opened.append(url)
        return f"Opened {url} in Chrome."

    def youtube_search(self, q):
        self.searched.append(q)
        return f"YouTube results for '{q}': Opened in Chrome."


def make_tools(own=True, with_cfg=True, worker_available=False):
    core = types.SimpleNamespace(browser=FakeBrowser(), ctx=ConversationContext(),
                                 worker=types.SimpleNamespace(available=lambda: worker_available, session=None))
    if with_cfg:
        core.cfg = Config(load=False)
        core.cfg.youtube_in_own_browser = own
        core.cfg.own_browser_only = own                            # the master switch also forces YouTube into the user's browser
    return Tools(core), core


VIDS = parse_yt_results(RESULTS)


class PlayInOwnBrowser(unittest.TestCase):
    def play(self, vids=VIDS, exc=None, **kw):
        t, core = make_tools()
        with mock.patch("mavi.toolset.yt_search_http", side_effect=exc, return_value=vids) as m:
            r = t.youtube_play(**kw)
        return r, core, m

    def test_plays_the_top_video_in_the_users_own_chrome(self):
        r, core, m = self.play(query="believer")
        self.assertTrue(r.ok)
        self.assertEqual(core.browser.opened, ["https://www.youtube.com/watch?v=aaaaaaaaaaa"])
        self.assertIn("your own browser", r.message)
        self.assertIsNone(r.verified, "playback cannot be confirmed from outside the browser - must not claim it")
        self.assertEqual(core.ctx.latest("media").value["video_id"], "aaaaaaaaaaa")
        self.assertEqual(core.ctx.latest("media").value["channel"], "Imagine Dragons")

    def test_no_automation_browser_is_started(self):
        t, core = make_tools()
        core.worker = types.SimpleNamespace(available=lambda: self.fail("automation worker must not be used"),
                                            run=lambda *a, **k: self.fail("automation worker must not be used"), session=None)
        with mock.patch("mavi.toolset.yt_search_http", return_value=VIDS):
            self.assertTrue(t.youtube_play(query="believer").ok)

    def test_creator_filter_latest_flag_and_another(self):
        r, core, m = self.play(query="believer", creator="Some Cover Channel")
        self.assertEqual(core.browser.opened, ["https://www.youtube.com/watch?v=bbbbbbbbbbb"])
        self.assertEqual(m.call_args.kwargs["latest"], False)
        r, core, m = self.play(query="believer", latest=True)
        self.assertEqual(m.call_args.kwargs["latest"], True)
        t, core = make_tools()
        core.ctx.remember("media", video_id="aaaaaaaaaaa", title="Believer", channel="Imagine Dragons", platform="youtube")
        with mock.patch("mavi.toolset.yt_search_http", return_value=VIDS):
            r = t.youtube_play(another=True)
        self.assertEqual(core.browser.opened, ["https://www.youtube.com/watch?v=ddddddddddd"], "must pick a different video by the same channel")

    def test_creator_not_in_results_plays_nothing(self):
        r, core, _ = self.play(query="believer", creator="Nonexistent Person")
        self.assertFalse(r.ok)
        self.assertIn("didn't play anything", r.message)
        self.assertEqual(core.browser.opened, [])

    def test_unreadable_results_open_the_search_page_instead_of_failing(self):
        for kw in ({"vids": []}, {"exc": MaviError("offline")}):
            r, core, _ = self.play(query="believer", **kw)
            self.assertTrue(r.ok)
            self.assertEqual(core.browser.searched, ["believer"])
            self.assertIn("click", r.message)
            self.assertEqual(core.browser.opened, [])

    def test_play_something_opens_the_users_own_youtube_home(self):
        r, core, m = self.play()
        self.assertEqual(core.browser.opened, ["https://www.youtube.com"])
        self.assertTrue(r.ok)
        m.assert_not_called()

    def test_search_opens_results_in_own_browser_and_lists_top_videos(self):
        t, core = make_tools()
        with mock.patch("mavi.toolset.yt_search_http", return_value=VIDS):
            r = t.youtube_search("believer")
        self.assertEqual(core.browser.searched, ["believer"])
        self.assertIn("1. Believer (Official Video) - Imagine Dragons", r.message)
        with mock.patch("mavi.toolset.yt_search_http", side_effect=MaviError("x")):
            r = t.youtube_search("believer")
        self.assertTrue(r.ok)

    def test_switch_off_or_missing_config_keeps_the_automation_path(self):
        for kw in ({"own": False}, {"with_cfg": False}):
            t, core = make_tools(**kw)
            with mock.patch("mavi.toolset.yt_search_http", side_effect=AssertionError("must not search over HTTP")):
                r = t.youtube_play(query="believer")                  # worker unavailable -> the old fallback message
            self.assertIn("Browser automation isn't installed", r.message)

    def test_config_defaults_and_persistence(self):
        c = Config(load=False)
        self.assertTrue(c.youtube_in_own_browser)
        self.assertEqual((c.chrome_profile, c.globe_quality, c.overlay_size), ("", "auto", 132))
        for k in ("youtube_in_own_browser", "chrome_profile", "globe_quality", "overlay_size"):
            self.assertIn(k, Config.PERSISTED)


class LegacyHandler(unittest.TestCase):
    def test_legacy_youtube_play_does_not_crash_and_uses_the_users_browser(self):
        from tests.helpers import make_core
        core, _ = make_core()
        core.browser = FakeBrowser()
        r = core.legacy._h_youtube_play("song")
        self.assertTrue(r.ok)
        self.assertEqual(core.browser.searched, ["song"])


class OpenUrlProfile(unittest.TestCase):
    def open(self, profile, chrome="C:/chrome.exe"):
        from mavi.browser import BrowserController
        app = types.SimpleNamespace(cfg=types.SimpleNamespace(chrome_profile=profile), win=None)
        with mock.patch("mavi.browser.find_chrome", return_value=chrome), mock.patch("mavi.browser.subprocess.Popen") as p:
            msg = BrowserController(app).open_url("https://www.youtube.com/watch?v=aaaaaaaaaaa")
        return p.call_args.args[0], msg

    def test_uses_the_last_used_profile_unless_one_is_configured(self):
        cmd, msg = self.open("")
        self.assertEqual(cmd, ["C:/chrome.exe", "https://www.youtube.com/watch?v=aaaaaaaaaaa"])
        cmd, msg = self.open("Profile 1")
        self.assertEqual(cmd, ["C:/chrome.exe", "--profile-directory=Profile 1", "https://www.youtube.com/watch?v=aaaaaaaaaaa"])
        self.assertIn("Profile 1", msg)

    def test_profile_value_cannot_inject_arguments(self):
        cmd, _ = self.open('Default" --no-sandbox --user-data-dir=C:/evil')
        self.assertEqual(len([a for a in cmd if a.startswith("--")]), 1, "only ONE option may reach Chrome")
        value = cmd[1].split("=", 1)[1]
        for bad in ('"', "/", "\\", ":", "="):
            self.assertNotIn(bad, value, f"{bad!r} must be stripped from the profile name")
        self.assertEqual(cmd[-1], "https://www.youtube.com/watch?v=aaaaaaaaaaa")


class SandboxFlag(unittest.TestCase):
    def session(self, behaviours):
        calls = []

        def launch(profile, **kw):
            calls.append(kw)
            b = behaviours[min(len(calls), len(behaviours)) - 1]
            if isinstance(b, Exception):
                raise b
            return "CTX"
        s = BrowserSession(Config(load=False), executable="chrome.exe", profile=tempfile.mkdtemp())
        s._pw = types.SimpleNamespace(chromium=types.SimpleNamespace(launch_persistent_context=launch))
        return s, calls

    def test_the_sandbox_stays_on_so_chrome_shows_no_unsupported_flag_warning(self):
        s, calls = self.session(["ok"])
        self.assertEqual(s._launch(), "CTX")
        self.assertIs(calls[0]["chromium_sandbox"], True)

    def test_retries_without_the_sandbox_only_when_the_sandbox_is_the_problem(self):
        s, calls = self.session([RuntimeError("Chromium sandboxing failed!"), "ok"])
        self.assertEqual(s._launch(), "CTX")
        self.assertEqual([c["chromium_sandbox"] for c in calls], [True, False])
        s, calls = self.session([RuntimeError("executable doesn't exist"), "ok"])
        with self.assertRaises(MaviError):
            s._launch()
        self.assertEqual([c["chromium_sandbox"] for c in calls], [True], "an unrelated failure must not be retried as a sandbox problem")


if __name__ == "__main__":
    unittest.main()
