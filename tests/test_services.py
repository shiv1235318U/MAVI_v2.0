import os
import sys
import types
import unittest
from unittest import mock

from tests.helpers import FakeAI, TMP, make_core
from mavi.common import Config, MaviError
from mavi.contacts import ContactBook, normalize_phone
from mavi.projects import ProjectBuilder, third_party_imports
from mavi.security import PathPolicy, safe_folder_name
from mavi.sms import SmsService


def _w(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class Security(unittest.TestCase):
    def test_folder_names(self):
        self.assertEqual(safe_folder_name("py_game"), "py_game")
        self.assertEqual(safe_folder_name("con"), "mavi_project")
        self.assertEqual(safe_folder_name("../../Windows"), "Windows")
        self.assertEqual(safe_folder_name("a<b>c:d"), "abcd")

    def test_path_policy_blocks_traversal_and_outside(self):
        cfg = Config(load=False); cfg.projects_root = os.path.join(TMP, "Desktop"); os.makedirs(cfg.projects_root, exist_ok=True)
        pol = PathPolicy(cfg)
        self.assertTrue(str(pol.check(os.path.join(cfg.projects_root, "ok"))).startswith(os.path.realpath(cfg.projects_root)))
        for bad in (os.path.join(cfg.projects_root, "..", "..", "etc"), "/etc/passwd", "C:\\Windows\\System32"):
            with self.assertRaises(MaviError):
                pol.check(bad)

    def test_symlink_escape_blocked(self):
        cfg = Config(load=False); cfg.projects_root = os.path.join(TMP, "Desktop2"); os.makedirs(cfg.projects_root, exist_ok=True)
        link = os.path.join(cfg.projects_root, "link")
        try:
            os.symlink("/etc", link)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(MaviError):
            PathPolicy(cfg).check(os.path.join(link, "passwd"))


class Projects(unittest.TestCase):
    def setUp(self):
        self.root = os.path.join(TMP, f"proj_{self._testMethodName}")
        os.makedirs(self.root)
        self.cfg = Config(load=False); self.cfg.projects_root = self.root
        self.answers = []
        self.pb = ProjectBuilder(self.cfg, None, lambda t, m: self.answers.pop(0) if self.answers else False, launch_wait=2.0)

    def test_creates_folder_main_py_and_verifies(self):
        r = self.pb.create(kind="script", name="py_game")
        self.assertTrue(r.ok, r.message)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "py_game", "main.py")))
        self.assertIn("Syntax check", r.data["report"])
        self.assertTrue(r.verified)

    def test_game_template_is_complete_and_named_main_py(self):
        r = self.pb.create(kind="game", language="python", name="py_game", game_type="snake")
        src = open(os.path.join(self.root, "py_game", "main.py"), encoding="utf-8").read()
        self.assertIn("class SnakeGame", src)
        compile(src, "main.py", "exec")
        self.assertTrue(r.data["path"].endswith("py_game"))

    def test_existing_files_need_confirmation_and_are_backed_up(self):
        self.pb.create(kind="script", name="demo")
        main = os.path.join(self.root, "demo", "main.py")
        _w(main, "print('important work')\n")
        r = self.pb.create(kind="script", name="demo")                      # confirm() answers False
        self.assertFalse(r.ok)
        self.assertEqual(open(main).read(), "print('important work')\n")    # untouched
        self.answers.append(True)
        r = self.pb.create(kind="script", name="demo")
        self.assertTrue(r.ok)
        self.assertEqual(open(main + ".bak").read(), "print('important work')\n")

    def test_run_captures_a_crash(self):
        d = os.path.join(self.root, "crash"); os.makedirs(d)
        _w(os.path.join(d, "main.py"), "raise ValueError('boom from project')\n")
        res = self.pb.run(__import__("pathlib").Path(d))
        self.assertFalse(res.ok)
        self.assertIn("boom from project", res.message)
        self.assertEqual(res.verified, False)

    def test_run_reports_success_with_output(self):
        r = self.pb.create(kind="script", name="hello", run=True)
        self.assertTrue(r.ok, r.message)
        self.assertIn("Launched", r.data["report"])

    def test_syntax_error_is_found_before_running(self):
        d = os.path.join(self.root, "bad"); os.makedirs(d)
        _w(os.path.join(d, "main.py"), "def x(:\n")
        res = self.pb.debug(__import__("pathlib").Path(d))
        self.assertFalse(res.ok)
        self.assertIn("line 1", res.message)

    def test_missing_dependency_is_explained(self):
        from mavi.projects import Report
        d = os.path.join(self.root, "dep"); os.makedirs(d)
        p = os.path.join(d, "main.py"); _w(p, "import definitely_not_installed_pkg\n")
        rep = Report()
        self.assertFalse(self.pb._check_python(__import__("pathlib").Path(p), rep))
        self.assertIn("pip install definitely_not_installed_pkg", rep.text())
        self.assertEqual(third_party_imports("import os, requests\nfrom numpy import x"), ["numpy", "requests"])

    def test_vscode_missing_is_reported_honestly(self):
        with mock.patch("mavi.projects.find_code", return_value=None):
            r = self.pb.create(kind="script", name="vs", open_vscode=True)
        self.assertFalse(r.ok)
        self.assertIn("VS Code", r.message)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "vs", "main.py")))     # files still created

    def test_vscode_launch_and_window_verification(self):
        launched = []
        pb = ProjectBuilder(self.cfg, None, None, window_check=lambda frag, t: True)
        with mock.patch("mavi.projects.find_code", return_value="/fake/code"), mock.patch("subprocess.Popen", side_effect=lambda *a, **k: launched.append(a[0])):
            r = pb.create(kind="script", name="vs2", open_vscode=True)
        self.assertTrue(r.ok, r.message)
        self.assertEqual(launched[0][0], "/fake/code")
        pb2 = ProjectBuilder(self.cfg, None, None, window_check=lambda frag, t: False)
        with mock.patch("mavi.projects.find_code", return_value="/fake/code"), mock.patch("subprocess.Popen"):
            r = pb2.create(kind="script", name="vs3", open_vscode=True)
        self.assertFalse(r.ok)
        self.assertIn("no VS Code window", r.message)

    def test_other_project_kinds(self):
        for kind, lang, expect in (("website", "html", "index.html"), ("calculator", "javascript", "script.js"),
                                   ("script", "javascript", "index.js"), ("calculator", "python", "main.py")):
            r = self.pb.create(kind=kind, language=lang, name=f"{kind}_{lang}")
            self.assertTrue(os.path.isfile(os.path.join(self.root, f"{kind}_{lang}", expect)), (kind, lang))

    def test_template_games_run_logic_with_a_fake_tkinter(self):
        """Executes Snake/Pong/Tic-tac-toe code paths with a stand-in tkinter (the sandbox has no Tk)."""
        from mavi import templates
        class W:
            def __init__(s, *a, **k): s.cmds = []
            def __getattr__(s, n): return lambda *a, **k: None
        class Root(W):
            def after(s, ms, fn): s.pending = fn
            def bind(s, *a): pass
        fake = types.SimpleNamespace(Tk=Root, Canvas=W, Label=W, Button=W, StringVar=W, Entry=W)
        for name, src, cls in (("snake", templates.SNAKE, "SnakeGame"), ("pong", templates.PONG, "Pong"), ("ttt", templates.TICTACTOE, "Game")):
            ns = {"__name__": "not_main"}
            with mock.patch.dict(sys.modules, {"tkinter": fake}):
                exec(compile(src, name, "exec"), ns)
                root = Root()
                obj = ns[cls](root)
                for _ in range(40):
                    root.pending()
                if name == "ttt":
                    obj.play(4)
                    obj.play(obj.board.index(""))
                    self.assertEqual(obj.board.count("X"), 2)
        ns = {"__name__": "x"}
        with mock.patch.dict(sys.modules, {"tkinter": fake}):
            exec(compile(templates.CALCULATOR_PY, "calc", "exec"), ns)
        self.assertEqual(ns["calculate"]("2+3*4"), "14")
        self.assertEqual(ns["calculate"]("__import__('os')"), "Error")


class Contacts(unittest.TestCase):
    def setUp(self):
        self.book = ContactBook(os.path.join(TMP, f"c_{self._testMethodName}.json"))

    def test_add_find_update_delete(self):
        st, c = self.book.add("Rahul Sharma", "98765 43210", "RAHUL@x.com")
        self.assertEqual((st, c["phone"], c["email"]), ("created", "+919876543210", "rahul@x.com"))
        self.assertEqual(self.book.find("rahul")[0]["name"], "Rahul Sharma")
        self.assertEqual(self.book.find("9876543210")[0]["name"], "Rahul Sharma")
        self.assertEqual(self.book.update("Rahul Sharma", phone="9999988888")["phone"], "+919999988888")
        self.book.delete("Rahul Sharma")
        self.assertEqual(self.book.list(), [])

    def test_duplicates_not_created_silently(self):
        self.book.add("Rahul", "9876543210")
        self.assertEqual(self.book.add("rahul", "1111111111")[0], "duplicate")
        self.assertEqual(self.book.add("Other", "9876543210")[0], "duplicate")          # same number
        self.assertEqual(len(self.book.list()), 1)

    def test_validation(self):
        for bad in ("12", "abcdefg"):
            with self.assertRaises(MaviError):
                normalize_phone(bad)
        with self.assertRaises(MaviError):
            self.book.add("NoDetails")

    def test_social_link_is_explicit_and_separate(self):
        _, c = self.book.add("Techno Gamerz", social={"instagram": "@technogamerz"})
        self.assertEqual(c["phone"], "")
        self.assertEqual(c["social"], {"instagram": "technogamerz"})

    def test_tools_confirm_before_overwrite_and_delete(self):
        core, ui = make_core()
        core.contacts = ContactBook(os.path.join(TMP, "tools_contacts.json"))
        core.contacts.add("Rahul", "9876543210")
        r = core.handle("Save Rahul's number 9123456780")[0]
        self.assertFalse(r.ok)
        self.assertIn("unchanged", r.message)
        self.assertEqual(core.contacts.find("Rahul")[0]["phone"], "+919876543210")
        ui.answers.append(False)
        self.assertFalse(core.executor.run_one(__import__("mavi.tools", fromlist=["Action"]).Action("contact_delete", {"name": "Rahul"})).ok)
        self.assertEqual(len(core.contacts.list()), 1)

    def test_missing_phone_is_asked_for(self):
        core, _ = make_core()
        core.contacts = ContactBook(os.path.join(TMP, "ask_contacts.json"))
        r = core.handle("save Priya as a contact")[0]
        self.assertIsNotNone(r.need)
        out = core.handle("my number is 98 7654 3211")[0]
        self.assertTrue(out.ok, out.message)
        self.assertEqual(core.contacts.find("Priya")[0]["phone"], "+919876543211")


class Sms(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(load=False)
        self.book = ContactBook(os.path.join(TMP, f"s_{self._testMethodName}.json"))
        self.book.add("Rahul", "9876543210")
        self.sms = SmsService(self.cfg, self.book)

    def test_without_provider_it_says_so_and_never_pretends(self):
        ok, why = self.sms.configured()
        self.assertFalse(ok)
        self.assertIn("no SMS service is connected", why)
        self.assertFalse(self.sms.send("Rahul", "hi").ok)

    def test_twilio_success_and_failure_are_reported_literally(self):
        self.cfg.sms_provider = "twilio"
        env = {"TWILIO_ACCOUNT_SID": "ACx", "TWILIO_AUTH_TOKEN": "tok", "TWILIO_FROM": "+15550001111"}
        resp = mock.Mock(status_code=201, json=lambda: {"status": "queued"})
        with mock.patch.dict(os.environ, env), mock.patch("mavi.sms.requests") as rq:
            rq.post.return_value = resp
            rq.exceptions.RequestException = Exception
            r = self.sms.send("Rahul", "hello")
            self.assertTrue(r.ok)
            self.assertIn("not proof of delivery", r.message)
            self.assertEqual(rq.post.call_args.kwargs["data"]["To"], "+919876543210")
            rq.post.return_value = mock.Mock(status_code=400, json=lambda: {"message": "bad number"})
            r = self.sms.send("Rahul", "hello")
            self.assertFalse(r.ok)
            self.assertIn("400", r.message)

    def test_tool_level_precheck_and_confirmation(self):
        core, ui = make_core()
        r = core.handle("Send SMS to Rahul saying hi")[0]
        self.assertFalse(r.ok)
        self.assertIn("SMS", r.message)
        self.assertEqual(ui.prompts, [])                                   # no pointless prompt when nothing could be sent

    def test_ambiguous_or_unknown_recipient(self):
        self.book.add("Priya Shah", "9000000001"); self.book.add("Priya Rao", "9000000002")
        with self.assertRaises(MaviError) as cm:
            self.sms.resolve("Priya")
        self.assertIn("Which one", str(cm.exception))
        with self.assertRaises(MaviError):
            self.sms.resolve("Nobody")


if __name__ == "__main__":
    unittest.main()
