import importlib.util
import os
import unittest
from unittest import mock

from tests.helpers import FakeAI, FakeUI, TMP, make_core
from mavi.tools import (A, Action, ActionSpec, MissingArg, RateLimiter, ToolExecutor, ToolRegistry, ToolResult, normalize_result,
                        v_choice, v_int, v_opt, v_text)
from mavi.common import MaviError


class TypeErrorRegression(unittest.TestCase):
    """The recurring 'Something unexpected went wrong (TypeError)'."""

    def test_root_cause_reproduced_in_original_code(self):
        path = os.path.join(os.path.dirname(__file__), "..", "backup_original", "MAVI_claude.py.orig")
        from importlib.machinery import SourceFileLoader
        loader = SourceFileLoader("mavi_original", path)
        spec = importlib.util.spec_from_loader("mavi_original", loader)
        mod = importlib.util.module_from_spec(spec)
        import sys
        sys.modules["mavi_original"] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception as exc:                       # pragma: no cover
            self.skipTest(f"original does not import here: {exc}")
        with self.assertRaises(TypeError) as cm:
            mod.A("open_app", name="instagram")
        self.assertIn("multiple values for argument 'name'", str(cm.exception))

    def test_fixed_signature_accepts_name_argument(self):
        a = A("open_app", name="instagram")
        self.assertEqual((a.name, a.args), ("open_app", {"name": "instagram"}))
        for tool in ("switch_window", "window_op", "shortcut"):
            self.assertEqual(A(tool, name="x").args["name"], "x")

    def test_every_legacy_command_parses_and_validates(self):
        core, _ = make_core()
        samples = ["open notepad", "open instagram", "launch the calculator app", "switch to chrome", "close notepad",
                   "minimize this window", "maximize chrome", "set volume to 40 percent", "mute", "volume up",
                   "set brightness to 60", "type: hello world", "press enter", "select all", "click", "scroll down",
                   "set an alarm for 7 am", "set a timer for 10 minutes", "list my alarms", "stop the alarm",
                   "open youtube", "search chrome for python tutorials", "google python tutorials", "lock the computer",
                   "what's on my screen", "read the text on my screen", "open wifi settings", "speak faster", "help",
                   "play techno gamerz resident evil", "youtube search lofi", "go to github.com", "new tab", "close tab"]
        for s in samples:
            plan = core.make_plan(s)
            self.assertIsNotNone(plan, s)
            for a in plan.steps:
                spec = core.registry.get(a.name)
                self.assertIsNotNone(spec, f"{s} -> unknown tool {a.name}")
                try:
                    spec.clean(a.args)
                except MissingArg:
                    pass
                except ValueError as exc:
                    self.fail(f"{s!r} -> {a.name}{a.args}: {exc}")

    def test_open_instagram_no_longer_raises(self):
        core, _ = make_core()
        res = core.handle("open instagram")          # used to end in a TypeError
        self.assertTrue(res and all(isinstance(r, ToolResult) for r in res))
        self.assertNotIn("TypeError", " ".join(r.message for r in res))

    def test_result_normalisation_never_raises(self):
        self.assertTrue(normalize_result("hi").ok)
        self.assertTrue(normalize_result(None).ok)
        self.assertFalse(normalize_result(False, "x").ok)
        self.assertEqual(normalize_result((True, "yes")).message, "yes")
        self.assertEqual(normalize_result({"ok": False, "message": "no", "extra": 1}).data, {"extra": 1})
        self.assertFalse(normalize_result(object(), "weird").ok)
        self.assertFalse(normalize_result(12345, "weird").ok)

    def test_handler_exception_becomes_short_message_and_logged_traceback(self):
        reg = ToolRegistry()
        reg.add("boom", lambda: (_ for _ in ()).throw(TypeError("bad arg")), {}, "explode")
        ex = ToolExecutor(reg, None, mock.Mock())
        with self.assertLogs("mavi", level="ERROR") as logs:
            res = ex.run_one(Action("boom", {}))
        self.assertFalse(res.ok)
        self.assertIn("TypeError", res.message)
        self.assertIn("Log id", res.message)
        self.assertNotIn("Traceback", res.message)
        self.assertIn("Traceback", logs.output[0])           # full traceback only in the log

    def test_unknown_and_extra_arguments_are_rejected(self):
        reg = ToolRegistry()
        reg.add("t", lambda x: ToolResult(True, str(x)), {"x": v_int(1, 5)}, "t")
        ex = ToolExecutor(reg, None, mock.Mock())
        self.assertFalse(ex.run_one(Action("nope", {})).ok)
        self.assertFalse(ex.run_one(Action("t", {"x": 3, "evil": "rm -rf"})).ok)
        self.assertFalse(ex.run_one(Action("t", {"x": 99})).ok)
        self.assertEqual(ex.run_one(Action("t", {"x": "3"})).message, "3")
        self.assertIsNotNone(ex.run_one(Action("t", {})).need)


class ToolsAndPlans(unittest.TestCase):
    def test_validate_plan_blocks_hallucinated_or_dangerous_steps(self):
        core, _ = make_core()
        steps, problems = core.registry.validate_plan([{"tool": "run_shell", "args": {"cmd": "del /s *"}}])
        self.assertEqual(steps, [])
        self.assertTrue(problems)
        steps, problems = core.registry.validate_plan([{"tool": "set_volume", "args": {"percent": "loud"}}])
        self.assertTrue(problems)
        steps, problems = core.registry.validate_plan([{"tool": "open_app", "args": {"name": "notepad"}}] * 9)
        self.assertTrue(problems)
        steps, problems = core.registry.validate_plan([{"tool": "open_app", "args": {"name": "notepad"}}])
        self.assertEqual((len(steps), problems), (1, []))

    def test_catalogue_hides_power_tools_from_the_llm(self):
        core, _ = make_core()
        cat = core.registry.catalogue()
        for t in ("shutdown", "restart", "sleep", "signout"):
            self.assertNotIn(t, cat)

    def test_confirmation_gate_for_danger_and_precheck(self):
        calls = []
        reg = ToolRegistry()
        reg.add("del", lambda name: calls.append(name) or ToolResult(True, "deleted"), {"name": v_text(20)}, "delete", risk="danger")
        reg.add("sms", lambda: ToolResult(True, "sent"), {}, "sms", risk="confirm", precheck=lambda a: "no provider")
        ui = FakeUI()

        class Gate:
            def confirm(self, t, m): return ui.confirm(t, m)
        ex = ToolExecutor(reg, Gate(), mock.Mock(trust_follow=True))
        self.assertFalse(ex.run_one(Action("del", {"name": "x"})).ok)          # declined
        self.assertEqual(calls, [])
        ui.answers.append(True)
        self.assertTrue(ex.run_one(Action("del", {"name": "x"})).ok)
        self.assertEqual(len(ui.prompts), 2)
        n = len(ui.prompts)
        r = ex.run_one(Action("sms", {}))
        self.assertEqual(r.message, "no provider")
        self.assertEqual(len(ui.prompts), n)                                    # failed precheck -> no prompt at all

    def test_rate_limiter(self):
        t = [1000.0]
        lim = RateLimiter(5, 2, clock=lambda: t[0])
        lim.check("follow"); lim.commit("follow")
        with self.assertRaises(MaviError):
            lim.check("follow")
        t[0] += 6
        lim.check("follow"); lim.commit("follow")
        t[0] += 6
        with self.assertRaises(MaviError):
            lim.check("follow")                                                  # daily cap of 2 reached

    def test_power_actions_still_ask_first(self):
        core, ui = make_core()
        res = core.handle("shut down")
        self.assertTrue(any("Cancelled" in r.message or not r.ok for r in res))
        self.assertTrue(ui.prompts)


class Pipeline(unittest.TestCase):
    def test_math_answer_is_just_the_number(self):
        core, _ = make_core()
        r = core.handle("What is 25 × 4?")[0]
        self.assertEqual((r.message, r.speak), ("100.", "100"))

    def test_missing_recipient_and_text_are_asked_then_filled(self):
        core, ui = make_core()
        r = core.handle("Message Rahul on instagram")[0]
        self.assertIsNotNone(r.need)
        self.assertEqual(r.need["slot"], "text")
        self.assertEqual(r.need["question"], "What should I send?")
        with mock.patch.object(core.social, "message", return_value=ToolResult(True, "Sent to @rahul.")) as m:
            core.registry.get("social_message").handler = m
            out = core.handle("hello, see you at five")
        self.assertTrue(out[0].ok)
        kwargs = m.call_args.kwargs
        self.assertEqual((kwargs["recipient"], kwargs["text"]), ("Rahul", "hello, see you at five"))

    def test_cancel_clears_the_pending_question(self):
        core, _ = make_core()
        core.handle("Message Rahul on instagram")
        self.assertIn("cancel", core.handle("cancel")[0].message.lower())
        self.assertIsNone(core.ctx.pending)

    def test_followups_use_context(self):
        core, _ = make_core()
        core.ctx.remember("profile", platform="instagram", username="technogamerz", display="Techno Gamerz")
        for text, tool in (("Is account ko unfollow karna hai.", "social_unfollow"), ("Isko unfollow kar do", "social_unfollow"),
                           ("Follow this account.", "social_follow"), ("Check whether I already follow this profile.", "social_follow_status")):
            plan = core.make_plan(text)
            self.assertEqual(plan.steps[0].name, tool, text)
            self.assertEqual(plan.steps[0].args["account"], "technogamerz", text)

    def test_run_it_after_creating_a_project(self):
        core, _ = make_core()
        core.ctx.remember("project", path="/x/py_game", name="py_game")
        self.assertEqual(core.make_plan("run it").steps[0].name, "project_run")
        self.assertEqual(core.make_plan("Open it in VS Code").steps[0].name, "project_open_vscode")

    def test_failure_stops_the_plan_and_reports_it(self):
        core, ui = make_core()
        core.registry.get("social_open").handler = lambda platform: ToolResult(False, "not logged in")
        res = core.handle("Open Instagram and search Techno Gamerz")
        self.assertFalse(res[0].ok)
        self.assertIn("stopped", res[-1].message)
        self.assertEqual(core.ctx.task.steps[1].status, "pending")

    def test_successful_action_is_not_repeated_immediately(self):
        core, _ = make_core()
        n = []
        core.registry.get("social_open").handler = lambda platform: n.append(1) or ToolResult(True, "opened")
        core.handle("open instagram")
        core.handle("open instagram")
        self.assertEqual(len(n), 1)

    def test_open_unknown_app_falls_back_to_website(self):
        core, _ = make_core()
        core.registry.get("open_site").handler = lambda site: ToolResult(True, f"Opened {site}")
        failed = ToolResult(False, "I couldn't find an installed application called netflix.")
        res = core._recover(Action("open_app", {"name": "netflix"}), failed, "open netflix")
        self.assertTrue(res.ok)
        self.assertIn("website", res.message)

    def test_chat_fallback_is_concise_and_code_is_not_spoken(self):
        core, ui = make_core()
        core.ai = FakeAI("Use a loop.\n```python\nfor i in range(3):\n    print(i)\n```\nThat prints 0 1 2.")
        spoken = []
        core.speak = spoken.append
        core.present(core.handle("how do I print three numbers in python"))
        self.assertTrue(spoken)
        self.assertNotIn("range(", spoken[0])
        self.assertNotIn("for i", spoken[0])
        self.assertNotIn("```", spoken[0])
        self.assertTrue(any("```python" in t for k, t in ui.log))                # full code stays on screen

    def test_llm_plan_with_bad_tool_is_ignored(self):
        core, _ = make_core(planner_use_llm=True)
        core.ai = FakeAI('{"goal":"x","steps":[{"tool":"format_disk","args":{}}],"clarify":null,"reply":null}')
        core.planner.ai = core.ai
        self.assertIsNone(core.planner.plan("do the thing please", core.ctx))

    def test_llm_plan_valid_is_accepted(self):
        core, _ = make_core(planner_use_llm=True)
        core.ai = FakeAI('```json\n{"goal":"g","steps":[{"tool":"youtube_search","args":{"query":"lofi"}}]}\n```')
        core.planner.ai = core.ai
        p = core.planner.plan("kuch relaxing sunao", core.ctx)
        self.assertEqual(p.steps[0].name, "youtube_search")
        self.assertIn("<user_request>", core.ai.calls[0]["text"])                # user text is wrapped as data


if __name__ == "__main__":
    unittest.main()
