import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
CHROME = "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"
os.environ.setdefault("MAVI_DATA_DIR", tempfile.mkdtemp())

from mavi.common import Config                       # noqa: E402
from mavi.intent.context import ConversationContext   # noqa: E402
from mavi.social import SocialService                 # noqa: E402
from mavi.tools import RateLimiter                    # noqa: E402
from mavi.web import BrowserWorker, playwright_available  # noqa: E402
from tests.fake_sites import FakeWeb                  # noqa: E402


@unittest.skipUnless(playwright_available() and os.path.exists(CHROME), "Playwright + Chromium not available here")
class BrowserIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["MAVI_BROWSER_ARGS"] = "--no-sandbox --disable-gpu"
        cls.cfg = Config(load=False)
        cls.cfg.browser_headless = True
        cls.web = FakeWeb()
        hook = lambda ctx: ctx.route(re.compile(r"https://([\w.-]*\.)?(youtube|instagram|whatsapp)\.com/.*"), cls.web.handler)
        cls.worker = BrowserWorker(cls.cfg, executable=CHROME, profile=tempfile.mkdtemp(), on_launch=hook)

    @classmethod
    def tearDownClass(cls):
        cls.worker.shutdown()

    def setUp(self):
        self.web.logged_in = True
        self.web.following.clear(); self.web.sent.clear(); self.web.wa_sent.clear(); self.web.wa_logged_in = True
        self.web.follow_clicks = 0
        self.ctx = ConversationContext()
        self.prompts = []
        self.answer = True
        self.svc = SocialService(self.cfg, self.worker, self.ctx, self._confirm, RateLimiter(0, 100))

    def _confirm(self, title, msg):
        self.prompts.append((title, msg))
        return self.answer

    # ---------------- YouTube
    def test_youtube_play_creator_latest_verified(self):
        from mavi.toolset import Tools

        class C: pass
        c = C(); c.worker, c.ctx = self.worker, self.ctx
        r = Tools(c).youtube_play(query="Resident Evil", creator="Techno Gamerz", latest=True)
        self.assertTrue(r.ok, r.message)
        self.assertTrue(r.verified)
        self.assertIn("Resident Evil 4 Gameplay Part 9", r.message)       # newest by upload date from that creator
        self.assertEqual(self.ctx.latest("media").value["channel"], "Techno Gamerz")

    def test_youtube_creator_not_found_plays_nothing(self):
        from mavi.toolset import Tools

        class C: pass
        c = C(); c.worker, c.ctx = self.worker, self.ctx
        r = Tools(c).youtube_play(query="Resident Evil", creator="Nonexistent Person")
        self.assertFalse(r.ok)
        self.assertIn("didn't play anything", r.message)

    def test_youtube_pause_verified(self):
        from mavi.toolset import Tools

        class C: pass
        c = C(); c.worker, c.ctx = self.worker, self.ctx
        t = Tools(c)
        self.assertTrue(t.youtube_play(query="Python Tutorial").ok)
        r = t.media_control("pause")
        self.assertTrue(r.ok and r.verified, r.message)

    # ---------------- Instagram
    def test_login_required_is_reported(self):
        self.web.logged_in = False
        r = self.svc.follow("instagram", "technogamerz")
        self.assertFalse(r.ok)
        self.assertIn("not logged in", r.message)

    def test_search_exact_username_opens_profile(self):
        r = self.svc.search("instagram", "technogamerz")
        self.assertTrue(r.ok, r.message)
        self.assertEqual(self.ctx.latest("profile").value["username"], "technogamerz")

    def test_search_display_name_lists_candidates_without_opening(self):
        r = self.svc.search("instagram", "Techno")
        self.assertTrue(r.ok, r.message)
        self.assertIn("technogamerz", r.message)
        self.assertIn("techno.gamerz.fan", r.message)
        self.assertTrue(r.data.get("need_choice"))            # several candidates -> nothing opened, user must choose

    def test_search_display_name_with_username_match_mentions_lookalikes(self):
        r = self.svc.search("instagram", "Techno Gamerz")
        self.assertTrue(r.ok, r.message)
        self.assertIn("@technogamerz", r.message)
        self.assertIn("Similar accounts", r.message)

    def test_follow_confirmed_and_verified(self):
        r = self.svc.follow("instagram", "technogamerz")
        self.assertTrue(r.ok and r.verified, r.message)
        self.assertIn("technogamerz", self.web.following)
        self.assertEqual(len(self.prompts), 1)
        self.assertIn("@technogamerz", self.prompts[0][1])

    def test_follow_declined_changes_nothing(self):
        self.answer = False
        r = self.svc.follow("instagram", "technogamerz")
        self.assertFalse(r.ok)
        self.assertEqual(self.web.follow_clicks, 0)
        self.assertNotIn("technogamerz", self.web.following)

    def test_follow_when_already_following_does_not_click(self):
        self.web.following.add("technogamerz")
        r = self.svc.follow("instagram", "technogamerz")
        self.assertTrue(r.ok)
        self.assertTrue(r.data.get("noop"))
        self.assertEqual(self.web.follow_clicks, 0)
        self.assertEqual(self.prompts, [])

    def test_unfollow_not_followed_is_noop(self):
        r = self.svc.unfollow("instagram", "technogamerz")
        self.assertTrue(r.data.get("noop"))
        self.assertEqual(self.web.follow_clicks, 0)

    def test_unfollow_confirmed_and_verified(self):
        self.web.following.add("rahul")
        r = self.svc.unfollow("instagram", "rahul")
        self.assertTrue(r.ok and r.verified, r.message)
        self.assertNotIn("rahul", self.web.following)

    def test_display_name_requires_candidate_confirmation_then_action_confirmation(self):
        r = self.svc.follow("instagram", "Rahul Sharma")
        self.assertTrue(r.ok, r.message)
        self.assertEqual(len(self.prompts), 2)             # which account? + follow @rahul?
        self.assertIn("rahul", self.web.following)

    def test_display_name_candidate_declined(self):
        self.answer = False
        r = self.svc.follow("instagram", "Techno Gamer")
        self.assertFalse(r.ok)
        self.assertEqual(self.web.follow_clicks, 0)

    def test_follow_status_reads_state(self):
        self.web.following.add("rahul")
        self.assertIn("you follow them", self.svc.follow_status("instagram", "rahul").message)
        self.assertIn("don't follow", self.svc.follow_status("instagram", "technogamerz").message)

    def test_unknown_profile(self):
        r = self.svc.follow("instagram", "does_not_exist_x")
        self.assertFalse(r.ok)
        self.assertIn("doesn't exist", r.message)

    def test_message_sent_after_confirmation(self):
        r = self.svc.message("instagram", "rahul", "hello bhai")
        self.assertTrue(r.ok and r.verified, r.message)
        self.assertEqual(self.web.sent, ["hello bhai|rahul"])
        self.assertIn("hello bhai", self.prompts[-1][1])
        self.assertIn("@rahul", self.prompts[-1][1])
        self.assertNotIn("delivered", r.message.lower().replace("delivery", ""))

    def test_message_declined_sends_nothing(self):
        self.answer = False
        r = self.svc.message("instagram", "rahul", "secret draft")
        self.assertFalse(r.ok)
        self.assertEqual(self.web.sent, [])

    def test_message_unavailable_profile(self):
        r = self.svc.message("instagram", "locked.dm", "hi")
        self.assertFalse(r.ok)
        self.assertIn("can't be messaged", r.message)
        self.assertEqual(self.web.sent, [])

    def test_trusted_recipient_skips_prompt_only_for_that_person(self):
        self.cfg.trusted_recipients = ["rahul"]
        try:
            r = self.svc.message("instagram", "rahul", "trusted hi")
            self.assertTrue(r.ok)
            self.assertEqual(self.prompts, [])
            self.svc.message("instagram", "technogamerz", "not trusted")
            self.assertEqual(len(self.prompts), 1)
        finally:
            self.cfg.trusted_recipients = []

    # ---------------- WhatsApp
    def test_whatsapp_send_confirmed(self):
        r = self.svc.message("whatsapp", "+919876543210", "see you at 5")
        self.assertTrue(r.ok and r.verified, r.message)
        self.assertEqual(self.web.wa_sent, ["see you at 5"])

    def test_whatsapp_login_required(self):
        self.web.wa_logged_in = False
        r = self.svc.message("whatsapp", "+919876543210", "hi")
        self.assertFalse(r.ok)
        self.assertEqual(self.web.wa_sent, [])

    def test_whatsapp_invalid_number(self):
        r = self.svc.message("whatsapp", "00000000000", "hi")
        self.assertEqual(self.web.wa_sent, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
