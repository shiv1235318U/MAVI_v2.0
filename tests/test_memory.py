# -*- coding: utf-8 -*-
"""Conversation memory: MAVI remembers the dialogue (across questions and across restarts) so 'what is his age?' works.

The user's real scenario:   who is the PM of India -> Narendra Modi / how old is he -> 76 / what is his age -> (used to ask "whom?")
Only the network call to the AI model is faked; MaviCore, AIClient, ConversationMemory and the routing are the real ones.
"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import FakeAI, make_core, TMP
from mavi.common import Config
from mavi.core import FORGET_RE, MaviCore
from mavi.memory import ConversationMemory, tokens
from mavi.tools import ToolResult


def fresh_memory(**kw):
    return ConversationMemory(Path(tempfile.mkdtemp(prefix="mavi_mem_")) / "memory.db", **kw)


class StoreBasics(unittest.TestCase):
    def test_add_recent_order_count_and_roles(self):
        m = fresh_memory()
        m.add("user", "hello there")
        m.add("assistant", "Hi!")
        self.assertEqual([(t.role, t.text) for t in m.recent(5)], [("user", "hello there"), ("assistant", "Hi!")])
        self.assertEqual(m.count(), 2)
        self.assertIsNone(m.add("system", "nope"))
        self.assertIsNone(m.add("user", "   "))

    def test_recent_messages_start_with_a_user_turn(self):
        m = fresh_memory()
        for r, t in (("user", "q1"), ("assistant", "a1"), ("user", "q2"), ("assistant", "a2")):
            m.add(r, t)
        msgs = m.recent_messages(1)                                   # last 2 turns
        self.assertEqual([x["role"] for x in msgs], ["user", "assistant"])
        self.assertEqual(msgs[0]["content"], "q2")

    def test_secrets_are_redacted_before_storage(self):
        m = fresh_memory()
        m.add("user", "my key is sk-abcdef1234567890xyz and password: hunter2hunter2")
        text = m.recent(1)[0].text
        self.assertNotIn("sk-abcdef", text)
        self.assertNotIn("hunter2", text)

    def test_disabled_memory_stores_and_returns_nothing(self):
        m = fresh_memory(enabled=False)
        self.assertIsNone(m.add("user", "hello"))
        self.assertEqual(m.recent(), [])
        self.assertEqual(m.context_block("hello"), "")

    def test_persists_across_restart(self):
        path = Path(tempfile.mkdtemp()) / "m.db"
        a = ConversationMemory(path)
        a.add("user", "who is the PM of India")
        a.add("assistant", "Narendra Modi.")
        a.close()
        b = ConversationMemory(path)
        self.assertEqual([t.text for t in b.recent(5)], ["who is the PM of India", "Narendra Modi."])

    def test_retention_prunes_old_turns(self):
        now = [1_000_000.0]
        path = Path(tempfile.mkdtemp()) / "m.db"
        m = ConversationMemory(path, retention_days=30, clock=lambda: now[0])
        m.add("user", "ancient")
        now[0] += 31 * 86400
        m.add("user", "fresh")
        self.assertEqual(m.prune(), 1)
        self.assertEqual([t.text for t in m.recent(5)], ["fresh"])

    def test_forget_erases_turns_search_index_and_summary(self):
        m = fresh_memory()
        m.add("user", "remember the pineapple password-free note")
        m.apply_summary("The user likes pineapples.", 1)
        self.assertEqual(m.forget(), 1)
        self.assertEqual((m.count(), m.summary(), m.search("pineapple")), (0, "", []))

    def test_corrupt_or_unwritable_location_never_raises(self):
        bad = Path(tempfile.mkdtemp()) / "a_file"
        bad.write_text("x")
        m = ConversationMemory(bad / "sub" / "m.db")                  # parent is a file -> cannot be created
        self.assertFalse(m.available)
        self.assertIsNone(m.add("user", "hi"))
        self.assertEqual((m.recent(), m.count(), m.context_block("hi")), ([], 0, ""))


class Recall(unittest.TestCase):
    def test_search_finds_older_exchanges_by_meaning_words(self):
        m = fresh_memory()
        m.add("user", "my sister Priya lives in Jaipur")
        m.add("assistant", "Nice, Jaipur is lovely.")
        for i in range(30):
            m.add("user", f"unrelated chatter number {i}")
        hits = m.search("where does my sister live")
        self.assertTrue(any("Priya" in h.text for h in hits))

    def test_search_without_fts_falls_back_to_like(self):
        m = fresh_memory()
        m.fts = False
        m.add("user", "my favourite colour is turquoise")
        self.assertTrue(m.search("what is my favourite colour"))

    def test_search_ignores_stopword_only_and_hostile_queries(self):
        m = fresh_memory()
        m.add("user", "something")
        self.assertEqual(m.search("what is the"), [])
        self.assertEqual(m.search('"; DROP TABLE turns; -- NEAR( * )'), [])
        self.assertEqual(m.count(), 1)

    def test_topics_are_clean_and_most_recent_first(self):
        m = fresh_memory()
        for r, t in (("user", "who is the PM of India"), ("assistant", "Narendra Modi is the Prime Minister of India."),
                     ("user", "and who was before him"),
                     ("assistant", "Before Narendra Modi, Manmohan Singh served as Prime Minister from 2004 to 2014.")):
            m.add(r, t)
        self.assertEqual(m.topics(), ["Narendra Modi", "Manmohan Singh", "India"])
        m.add("user", "play Believer on YouTube")
        self.assertEqual(m.topics()[:2], ["Believer", "YouTube"])

    def test_context_block_has_summary_relevant_history_and_topics_but_stays_bounded(self):
        m = fresh_memory()
        m.apply_summary("The user is Ravi, a student in Jaipur who likes cricket.", 0)
        m.add("user", "my exam is on Friday")
        for i in range(40):
            m.add("assistant", f"filler {i}")
        m.add("user", "who is Virat Kohli")
        m.add("assistant", "Virat Kohli is an Indian cricketer.")
        block = m.context_block("when is my exam", recent_n=4)
        self.assertIn("Ravi", block)
        self.assertIn("exam is on Friday", block)
        self.assertIn("Virat Kohli", block)
        self.assertLessEqual(len(block), 1800)

    def test_tokens_drop_stopwords(self):
        self.assertEqual(tokens("What is his age"), ["age"])


class RollingSummary(unittest.TestCase):
    def test_summary_batches_only_old_turns_and_advances(self):
        m = fresh_memory()
        for i in range(60):
            m.add("user" if i % 2 == 0 else "assistant", f"turn {i}")
        batch = m.pending_for_summary(keep_recent=24, min_batch=24, max_batch=60)
        self.assertEqual(len(batch), 36)
        self.assertEqual(batch[-1].text, "turn 35")                   # the last 24 turns stay verbatim
        m.apply_summary("summary text", batch[-1].id)
        self.assertEqual(m.pending_for_summary(keep_recent=24, min_batch=24), [])
        self.assertEqual(m.summary(), "summary text")

    def test_too_few_old_turns_means_no_summary_yet(self):
        m = fresh_memory()
        for i in range(30):
            m.add("user", f"t{i}")
        self.assertEqual(m.pending_for_summary(), [])

    def test_core_summarises_in_the_background_with_the_ai_and_stores_it(self):
        core, ui = make_core(memory_summarize=True)
        core.ai = FakeAI(reply="Ravi likes cricket.")
        core.memory._summarizing = False
        core.planner.available = lambda: True
        for i in range(60):
            core.memory.add("user" if i % 2 == 0 else "assistant", f"turn {i}")
        core._maybe_summarize()
        deadline = time.time() + 3
        while time.time() < deadline and not core.memory.summary():
            time.sleep(0.02)
        self.assertEqual(core.memory.summary(), "Ravi likes cricket.")
        self.assertFalse(core._summarizing)
        self.assertFalse(core.ai.calls[0].get("remember", True), "summarising must not itself be remembered as a turn")


class PronounScenario(unittest.TestCase):
    """The exact bug: 'what is his age' made MAVI ask 'whom are you talking about?'"""

    def setUp(self):
        self.answers = {"who is the pm of india": "Narendra Modi.", "how old is he": "He's 75.", "what is his age": "He's 75 years old.",
                        "when was he born": "He was born on 17 September 1950."}
        self.sent = []

    def make(self, memory=None):
        cfg = Config(load=False)
        cfg.api_key = "test-key"
        cfg.planner_use_llm = True
        cfg.memory_summarize = False
        core = MaviCore(cfg, __import__("tests.helpers", fromlist=["FakeUI"]).FakeUI(), memory=memory or fresh_memory())
        def fake_openrouter(msgs, has_images):
            self.sent.append(msgs)
            q = msgs[-1]["content"].lower().strip()
            return self.answers.get(q, "I'm not sure.")
        core.ai._openrouter = fake_openrouter
        self.planner_calls = []
        core.planner.available = lambda: True
        core.planner.plan = lambda *a, **k: self.planner_calls.append(a) or None
        return core

    def ask(self, core, text):
        core._process(text, "voice")
        return [m for k, m in core.ui.log if k == "mavi"][-1]

    def test_follow_ups_resolve_he_and_his_from_the_conversation(self):
        core = self.make()
        self.assertEqual(self.ask(core, "who is the pm of india"), "Narendra Modi.")
        self.assertEqual(self.ask(core, "how old is he"), "He's 75.")
        reply = self.ask(core, "what is his age")
        self.assertEqual(reply, "He's 75 years old.")
        self.assertNotIn("whom", reply.lower())
        # the model really was given the earlier dialogue, and a hint about who was mentioned
        msgs = self.sent[-1]
        roles_text = [(m["role"], m["content"]) for m in msgs[1:]]
        self.assertIn(("user", "who is the pm of india"), roles_text)
        self.assertIn(("assistant", "Narendra Modi."), roles_text)
        self.assertIn(("user", "how old is he"), roles_text)
        self.assertIn("Narendra Modi", msgs[0]["content"])
        self.assertIn("Today is", msgs[0]["content"])
        self.assertEqual(self.planner_calls, [], "a follow-up question must not go to the history-less planner")

    def test_memory_survives_a_restart(self):
        path = Path(tempfile.mkdtemp()) / "memory.db"
        core = self.make(ConversationMemory(path))
        self.ask(core, "who is the pm of india")
        self.ask(core, "how old is he")
        core.memory.close()
        core2 = self.make(ConversationMemory(path))                   # a brand-new MaviCore = a restart
        self.assertEqual(self.ask(core2, "when was he born"), "He was born on 17 September 1950.")
        texts = [m["content"] for m in self.sent[-1][1:]]
        self.assertIn("who is the pm of india", texts)
        self.assertIn("Narendra Modi.", texts)

    def test_the_interface_goes_idle_before_the_turn_is_written_to_disk(self):
        core = self.make()
        seen = []
        orig = core._remember_turn
        core._remember_turn = lambda *a: (seen.append(core.ui.states[-1]), orig(*a))[1]
        core._process("who is the pm of india", "voice")
        self.assertEqual(seen, ["idle"], "a database write must never delay the orbit/UI going idle")
        self.assertEqual(core.memory.count(), 2)

    def test_a_cancelled_request_is_not_remembered(self):
        core = self.make()
        orig = core.handle
        core.handle = lambda text, source="text": (setattr(core, "cancel_gen", core.cancel_gen + 1), orig(text, source))[1]
        core._process("who is the pm of india", "voice")
        self.assertEqual(core.memory.count(), 0)

    def test_memory_can_be_switched_off(self):
        core = self.make(fresh_memory(enabled=False))
        self.ask(core, "who is the pm of india")
        self.ask(core, "how old is he")
        self.assertEqual(core.memory.count(), 0)
        self.assertEqual(len(self.sent[-1]), 2, "only system + the question when memory is off and no session history exists")

    def test_failed_requests_are_not_remembered(self):
        core = self.make()
        core.ai._openrouter = lambda msgs, vision: (_ for _ in ()).throw(__import__("mavi.ai", fromlist=["AIError"]).AIError("boom"))
        core._process("who is the pm of india", "voice")
        self.assertEqual(core.memory.count(), 0)

    def test_command_turns_are_remembered_too_so_it_can_be_referred_to(self):
        core = self.make()
        core.handle = lambda text, source="text": [ToolResult(True, "Opened 'Believer' by Imagine Dragons.")]
        core._process("play believer", "voice")
        self.assertEqual([t.text for t in core.memory.recent(5)], ["play believer", "Opened 'Believer' by Imagine Dragons."])


class FollowUpRouting(unittest.TestCase):
    def setUp(self):
        self.core, _ = make_core()
        self.core.memory.add("user", "who is the pm of india")

    def test_detects_pronoun_questions(self):
        for q in ("what is his age", "How old is she?", "where does he live", "tell me about him", "uski umar kya hai", "kya woh married hai",
                  "who are they", "what did she say"):
            self.assertTrue(self.core._is_followup_question(q), q)

    def test_does_not_hijack_commands_or_plain_questions(self):
        for q in ("open youtube", "call him", "who is the pm of india", "what time is it", "message her hello", "play that song",
                  "how is it going", "what is this"):
            self.assertFalse(self.core._is_followup_question(q), q)

    def test_needs_some_history_to_be_a_follow_up(self):
        core, _ = make_core()
        self.assertFalse(core._is_followup_question("what is his age"))

    def test_follow_ups_that_mention_an_app_still_skip_the_historyless_planner(self):
        """'what is his instagram' contains a platform word, so it WOULD reach the planner; the chat has the conversation, so it goes there."""
        core, _ = make_core(planner_use_llm=True)
        core.memory.add("user", "who is the pm of india")
        calls = []
        core.planner.available = lambda: True
        core.planner.plan = lambda raw, ctx, dialogue="": calls.append(raw) or None
        for q in ("what is his instagram", "does he have a youtube channel", "when did he join twitter", "how many followers does he have on instagram"):
            self.assertTrue(core._has_hint(q), "premise: this sentence reaches the planner gate")
            self.assertIsNone(core.make_plan(q), q)                    # None -> handle() answers it in chat, with the conversation
        self.assertEqual(calls, [])

    def test_planner_is_given_the_dialogue(self):
        core, _ = make_core(planner_use_llm=True)
        core.memory.add("user", "who is the pm of india")
        core.memory.add("assistant", "Narendra Modi.")
        seen = {}
        core.planner.available = lambda: True
        core.planner.plan = lambda raw, ctx, dialogue="": seen.update(dialogue=dialogue) or None
        core.engine.parse = lambda raw, ctx: None                     # force the "engine did not understand it" path
        core.legacy.parse = lambda raw, source="text": []
        core._has_hint = lambda raw: True
        core.make_plan("sort out my downloads somehow")
        self.assertIn("You: who is the pm of india", seen.get("dialogue", ""))
        self.assertIn("MAVI: Narendra Modi.", seen.get("dialogue", ""))


class ForgetCommand(unittest.TestCase):
    def test_pattern(self):
        for t in ("forget everything", "Forget our conversation", "please clear the memory", "delete my chat history", "wipe all", "erase our talks"):
            self.assertTrue(FORGET_RE.match(t), t)
        for t in ("forget it", "delete the file", "clear the screen", "don't forget to call mom"):
            self.assertFalse(FORGET_RE.match(t), t)

    def test_forgets_only_after_confirmation_and_never_remembers_the_command(self):
        core, ui = make_core()
        core.memory.add("user", "secret plan")
        ui.answers = [False]
        core._process("forget our conversation", "voice")
        self.assertEqual(core.memory.count(), 1)
        ui.answers = [True]
        core._process("forget our conversation", "voice")
        self.assertEqual(core.memory.count(), 0)
        self.assertEqual(ui.prompts[0][0], "Forget our conversations?")

    def test_nothing_to_forget(self):
        core, ui = make_core()
        core._process("forget everything", "text")
        self.assertIn("nothing to forget", [m for k, m in ui.log if k == "mavi"][-1].lower())


if __name__ == "__main__":
    unittest.main()
