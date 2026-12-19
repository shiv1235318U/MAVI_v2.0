import unittest

from tests.helpers import make_core
from mavi.intent.context import ConversationContext
from mavi.intent.engine import IntentEngine
from mavi.intent.lexicon import classify, devanagari_to_roman
from mavi.intent.mathq import calculate


def plan(text, ctx=None):
    p = IntentEngine(lambda: {"calculator", "notepad", "vs code", "chrome"}).parse(text, ctx or ConversationContext())
    return p


def steps(text, ctx=None):
    p = plan(text, ctx)
    return [(a.name, a.args) for a in p.steps] if p else None


class Multilingual(unittest.TestCase):
    def test_same_intent_in_different_languages(self):
        want = [("social_open", {"platform": "instagram"}), ("social_search", {"platform": "instagram", "query": "Techno Gamerz"})]
        for text in ("Open Instagram and search Techno Gamerz.", "Instagram kholo aur Techno Gamerz ko search karo.",
                     "Instagram kholo aur Techno Gamerz ko dhoondo", "open insta and look up Techno Gamerz",
                     "instagram khol ke Techno Gamerz search kar do", "Instagram open karo phir Techno Gamerz search karo"):
            self.assertEqual(steps(text), want, text)

    def test_single_clause_sov_order(self):
        self.assertEqual(steps("Instagram par Techno Gamerz ko dhoondo."), [("social_search", {"platform": "instagram", "query": "Techno Gamerz"})])

    def test_devanagari(self):
        self.assertEqual(steps("इंस्टाग्राम खोलो"), [("social_open", {"platform": "instagram"})])
        self.assertEqual(steps("यूट्यूब खोलो")[0][0], "open_site")

    def test_spelling_and_asr_errors(self):
        for text in ("instgram kholo", "intagram open karo", "Instagram serch Techno Gamerz", "you tube khol do", "utube kholo"):
            self.assertIsNotNone(plan(text), text)
        self.assertEqual(steps("instagram serch Rahul")[0], ("social_search", {"platform": "instagram", "query": "Rahul"}))

    def test_youtube_slang(self):
        for text in ("YT pe kuch mast laga.", "Koi badiya si video chala do.", "Koi achhi video chala do.", "youtube par kuch badhiya chalao"):
            self.assertEqual(steps(text), [("youtube_play", {})], text)

    def test_play_creator_latest_topic(self):
        s = steps("Play Techno Gamerz's latest Resident Evil video.")
        self.assertEqual(s, [("youtube_play", {"creator": "Techno Gamerz", "query": "Resident Evil", "latest": True})])
        s = steps("Techno Gamerz ki latest Resident Evil video chalao")
        self.assertEqual(s[0][1].get("creator"), "Techno Gamerz")
        self.assertTrue(s[0][1].get("latest"))

    def test_tom_and_jerry_is_one_title(self):
        self.assertEqual(steps("play tom and jerry"), [("youtube_play", {"query": "tom and jerry"})])

    def test_python_tutorial_goes_to_youtube(self):
        self.assertEqual(steps("Find a Python tutorial."), [("youtube_search", {"query": "Python tutorial"})])

    def test_vscode_then_create_merges(self):
        s = steps("VS Code khol ke Python game bana.")
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0][0], "project_create")
        self.assertTrue(s[0][1]["open_vscode"])
        self.assertEqual((s[0][1]["kind"], s[0][1]["language"]), ("game", "python"))

    def test_the_desktop_py_game_request(self):
        s = steps("Create a Python game and save it on my Desktop inside a folder named py_game. Open it in VS Code and run it.")
        self.assertEqual(len(s), 1)
        a = s[0][1]
        self.assertEqual((s[0][0], a["kind"], a["language"], a["name"], a["location"]), ("project_create", "game", "python", "py_game", "desktop"))
        self.assertTrue(a["open_vscode"] and a["run"])

    def test_hinglish_project_request(self):
        a = steps("Python game banao py_game naam ke folder me")[0][1]
        self.assertEqual((a["kind"], a["name"]), ("game", "py_game"))

    def test_contacts(self):
        self.assertEqual(steps("Save Rahul's number 9876543210"), [("contact_save", {"name": "Rahul", "phone": "9876543210"})])
        self.assertEqual(steps("Show my saved contacts."), [("contact_list", {})])
        self.assertEqual(steps("Find contact Rahul")[0][0], "contact_find")

    def test_screen_requests(self):
        self.assertEqual(steps("Meri screen pe kya hai?")[0][0], "analyze_screen")
        self.assertEqual(steps("Explain what's on my screen")[0][0], "analyze_screen")
        self.assertEqual(steps("What is this error?")[0][0], "analyze_screen")
        self.assertEqual(steps("Read the text on my screen")[0][0], "read_screen")

    def test_message_text_extraction(self):
        s = steps("Message Techno Gamerz on Instagram saying hello bhai, kaise ho")
        self.assertEqual(s[0][0], "social_message")
        self.assertEqual(s[0][1]["recipient"], "Techno Gamerz")
        self.assertEqual(s[0][1]["text"], "hello bhai, kaise ho")
        s = steps('Rahul ko whatsapp pe "kal milte hain" bhej do')
        self.assertEqual((s[0][1]["platform"], s[0][1]["recipient"], s[0][1]["text"]), ("whatsapp", "Rahul", "kal milte hain"))

    def test_sms_routing(self):
        self.assertEqual(steps("Send SMS to Rahul saying hi")[0][0], "sms_send")

    def test_media_control(self):
        self.assertEqual(steps("Stop the video."), [("media_control", {"action": "stop"})])
        self.assertEqual(steps("video pause karo")[0], ("media_control", {"action": "pause"}))

    def test_open_messages(self):
        self.assertEqual(steps("Open my messages."), [("social_open_messages", {"platform": "instagram"})])

    def test_unrelated_text_is_not_a_command(self):
        for text in ("what is the capital of France", "tell me a joke", "I am hungry"):
            p = plan(text)
            self.assertTrue(p is None or p.confidence < 0.7, text)

    def test_context_resolution(self):
        ctx = ConversationContext()
        ctx.remember("profile", platform="instagram", username="technogamerz", display="Techno Gamerz")
        self.assertEqual(steps("Usko message bhej do.", ctx)[0][1]["recipient"], "technogamerz")
        self.assertEqual(steps("Search for this creator", ctx), [("social_search", {"platform": "instagram", "query": "technogamerz"})])
        self.assertEqual(steps("Is contact ko save kar do", ctx)[0][1].get("social_username"), "technogamerz")
        ctx2 = ConversationContext()
        ctx2.remember("media", video_id="x", title="t", channel="Techno Gamerz", platform="youtube")
        self.assertEqual(steps("Open another video by this creator.", ctx2)[0][1], {"creator": "Techno Gamerz", "another": True})

    def test_lexicon(self):
        self.assertEqual(classify("dhundo"), ("verb", "search"))
        self.assertEqual(classify("dhoondo"), ("verb", "search"))
        self.assertEqual(classify("kholo"), ("verb", "open"))
        self.assertIsNone(classify("techno"))
        self.assertEqual(devanagari_to_roman("खोलो"), "kholo")

    def test_math(self):
        self.assertEqual(calculate("What is 25 × 4?"), "100")
        self.assertEqual(calculate("25 guna 4"), "100")
        self.assertEqual(calculate("twenty five plus ten"), "35")
        self.assertIsNone(calculate("open instagram"))
        self.assertIsNone(calculate("__import__('os').system('x')"))
        self.assertIsNone(calculate("1/0"))


if __name__ == "__main__":
    unittest.main()
