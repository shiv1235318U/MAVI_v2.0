# -*- coding: utf-8 -*-
"""Own-browser mode: Instagram / WhatsApp Web open in the user's normal browser and MAVI's automation browser is never started.

MAVI cannot click or read buttons in the user's own browser, so follow / unfollow / status / send are HAND-OFFS: the page is
opened and the result says plainly that the action was NOT done. These tests pin that honesty.
"""
import os
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault("MAVI_DATA_DIR", tempfile.mkdtemp())

from mavi.common import Config, MaviError  # noqa: E402
from mavi.intent.context import ConversationContext  # noqa: E402
from mavi.social import SocialService  # noqa: E402


class ForbiddenWorker:
    """Any use of the automation browser fails the test."""
    def available(self):
        raise AssertionError("the automation browser must not be consulted in own-browser mode")

    def run(self, *a, **k):
        raise AssertionError("the automation browser must not be used in own-browser mode")


class Contacts:
    def __init__(self, hits):
        self.hits = hits

    def find(self, name):
        return self.hits


def make(own=True, hits=None):
    opened = []
    cfg = Config(load=False)
    cfg.own_browser_only = own
    confirms = []
    svc = SocialService(cfg, ForbiddenWorker() if own else types.SimpleNamespace(available=lambda: False), ConversationContext(),
                        lambda t, m: confirms.append(t) or True, contacts=Contacts(hits or []),
                        opener=lambda url: opened.append(url) or f"Opened {url}")
    return svc, opened, confirms


class OpenAndSearch(unittest.TestCase):
    def test_open_instagram_whatsapp_and_inboxes(self):
        svc, opened, _ = make()
        self.assertTrue(svc.open("instagram").ok)
        self.assertTrue(svc.open("whatsapp").ok)
        self.assertTrue(svc.open_messages("instagram").ok)
        self.assertTrue(svc.open_messages("whatsapp").ok)
        self.assertEqual(opened, ["https://www.instagram.com/", "https://web.whatsapp.com/",
                                  "https://www.instagram.com/direct/inbox/", "https://web.whatsapp.com/"])

    def test_profile_by_exact_username(self):
        svc, opened, _ = make()
        r = svc.open_profile("instagram", "@some.user_1")
        self.assertTrue(r.ok)
        self.assertEqual(opened, ["https://www.instagram.com/some.user_1/"])
        self.assertEqual(svc.ctx.latest("profile").value["username"], "some.user_1")

    def test_display_name_cannot_be_resolved_so_a_site_search_is_opened_for_the_user_to_choose(self):
        svc, opened, _ = make()
        r = svc.open_profile("instagram", "Virat Kohli")
        self.assertTrue(r.ok)
        self.assertTrue(opened[0].startswith("https://www.google.com/search?q=Virat+Kohli+site%3Ainstagram.com"))
        self.assertIn("pick the right account", r.message)
        svc, opened, _ = make()
        svc.search("instagram", "some.user")                         # an exact-looking username goes straight to the profile
        self.assertEqual(opened, ["https://www.instagram.com/some.user/"])
        svc, opened, _ = make()
        svc.search("instagram", "dog photos")
        self.assertIn("site%3Ainstagram.com", opened[0])


class HandOffsAreNeverReportedAsDone(unittest.TestCase):
    def test_follow_and_unfollow_open_the_profile_but_do_not_claim_success(self):
        for verb in ("follow", "unfollow"):
            svc, opened, confirms = make()
            r = getattr(svc, verb)("instagram", "some.user")
            self.assertFalse(r.ok, "the action was not performed, so it must not be reported as successful")
            self.assertIn(f"did NOT {verb}", r.message)
            self.assertEqual(opened, ["https://www.instagram.com/some.user/"])
            self.assertTrue(r.data["handoff"])
            self.assertEqual(confirms, [], "nothing is done, so there is nothing to confirm")

    def test_follow_status_cannot_be_read(self):
        svc, opened, _ = make()
        r = svc.follow_status("instagram", "some.user")
        self.assertFalse(r.ok)
        self.assertIn("can't read the Follow button", r.message)
        self.assertEqual(opened, ["https://www.instagram.com/some.user/"])

    def test_follow_needs_an_exact_username(self):
        svc, opened, _ = make()
        with self.assertRaises(MaviError):
            svc.follow("instagram", "Some Person")
        self.assertEqual(opened, [])

    def test_instagram_dm_opens_the_chat_copies_the_text_and_sends_nothing(self):
        svc, opened, confirms = make()
        with mock.patch.dict("sys.modules", {"pyperclip": types.SimpleNamespace(copy=lambda t: copied.append(t))}):
            copied = []
            r = svc.message("instagram", "some.user", "hello there")
        self.assertFalse(r.ok)
        self.assertEqual(opened, ["https://ig.me/m/some.user"])
        self.assertEqual(copied, ["hello there"])
        self.assertIn("did NOT send anything", r.message)
        self.assertIn("Ctrl+V", r.message)
        self.assertEqual(confirms, [])

    def test_instagram_dm_without_a_clipboard_shows_the_text_instead(self):
        svc, opened, _ = make()
        with mock.patch.object(SocialService, "_copy", return_value=False):
            r = svc.message("instagram", "some.user", "hello there")
        self.assertIn("hello there", r.message)
        self.assertFalse(r.data["copied"])

    def test_whatsapp_opens_the_chat_with_the_text_typed_in_but_does_not_send(self):
        svc, opened, _ = make()
        r = svc.message("whatsapp", "+91 98765 43210", "see you at 5 & bring tea")
        self.assertFalse(r.ok)
        self.assertEqual(opened, ["https://web.whatsapp.com/send?phone=919876543210&text=see%20you%20at%205%20%26%20bring%20tea"])
        self.assertIn("did NOT send it", r.message)

    def test_whatsapp_uses_the_contact_book_and_asks_when_it_is_ambiguous(self):
        svc, opened, _ = make(hits=[{"name": "Mom", "phone": "+91 99999 11111"}])
        svc.message("whatsapp", "Mom", "hi")
        self.assertIn("phone=919999911111", opened[0])
        svc, opened, _ = make(hits=[{"name": "A", "phone": "1"}, {"name": "B", "phone": "2"}])
        r = svc.message("whatsapp", "Ann", "hi")
        self.assertFalse(r.ok)
        self.assertEqual(opened, [])

    def test_message_validation_still_applies(self):
        svc, opened, _ = make()
        with self.assertRaises(MaviError):
            svc.message("instagram", "some.user", "   ")
        with self.assertRaises(MaviError):
            svc.message("instagram", "some.user", "x" * 1001)
        self.assertEqual(opened, [])


class ModeSwitch(unittest.TestCase):
    def test_default_is_own_browser_only(self):
        self.assertTrue(Config(load=False).own_browser_only)
        self.assertIn("own_browser_only", Config.PERSISTED)

    def test_switching_it_off_uses_the_automation_service_again(self):
        svc, opened, _ = make(own=False)
        r = svc.open("instagram")                                    # worker unavailable -> the old "open the website" fallback
        self.assertEqual(opened, [])
        self.assertIn("Install Playwright", r.message)

    def test_without_an_opener_the_old_behaviour_is_kept(self):
        cfg = Config(load=False)
        svc = SocialService(cfg, types.SimpleNamespace(available=lambda: False), ConversationContext(), lambda *a: True)
        self.assertFalse(svc._own())

    def test_youtube_follows_the_master_switch_too(self):
        from mavi.toolset import Tools
        cfg = Config(load=False)
        cfg.youtube_in_own_browser = False
        cfg.own_browser_only = True
        self.assertTrue(Tools(types.SimpleNamespace(cfg=cfg))._own_browser())
        cfg.own_browser_only = False
        self.assertFalse(Tools(types.SimpleNamespace(cfg=cfg))._own_browser())

    def test_the_whole_app_is_wired_with_an_opener(self):
        from tests.helpers import make_core
        core, _ = make_core()
        self.assertIsNotNone(core.social.opener)
        calls = []
        core.browser = types.SimpleNamespace(open_url=lambda u: calls.append(u) or "ok")
        core.cfg.own_browser_only = True
        core.worker = ForbiddenWorker(); core.social.worker = core.worker
        self.assertTrue(core.social.open("instagram").ok)
        self.assertEqual(calls, ["https://www.instagram.com/"])


if __name__ == "__main__":
    unittest.main()
