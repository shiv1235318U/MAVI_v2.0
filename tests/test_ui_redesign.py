# -*- coding: utf-8 -*-
"""The redesigned interface (real PySide6, offscreen): chat bubbles, quick actions, remembered history, captions under the orbit,
voice ripples, the Memory window and Settings. What offscreen cannot tell: how it looks on your real display (see docs/ui_preview_*.png)."""
import os
import tempfile
import time
import types
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false;qt.core.qobject.connect=false")

from tests.helpers import make_core  # noqa: E402  (sets MAVI_DATA_DIR)
from mavi.memory import ConversationMemory  # noqa: E402

try:
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication
    from mavi.ui.chat_view import Bubble, ChatView, MAX_BUBBLES
    from mavi.ui.main_window import MainWindow, QUICK_ACTIONS
    from mavi.ui.memory_dialog import MemoryDialog
    from mavi.ui.overlay import CAPTION_CHARS, OrbitOverlay, caption_text
    from mavi.ui.scene import GlobeScene
    HAVE_QT = True
except Exception:                                                  # pragma: no cover
    HAVE_QT = False

qapp = None


def setUpModule():
    global qapp
    if HAVE_QT:
        qapp = QApplication.instance() or QApplication([])


def pump(ms=50):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.004)


def Turn(role, text, ts=None):
    return types.SimpleNamespace(role=role, text=text, ts=ts or time.time(), id=0)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class ChatViewTests(unittest.TestCase):
    def setUp(self):
        self.v = ChatView()
        self.v.resize(480, 360)
        self.v.show()
        pump()

    def tearDown(self):
        self.v.deleteLater()

    def test_user_bubbles_sit_right_and_mavi_bubbles_left_with_timestamps(self):
        a = self.v.add_message("user", "how old is he")
        b = self.v.add_message("mavi", "He's 75.")
        pump()
        self.assertEqual((a.kind, b.kind), ("user", "mavi"))
        self.assertGreater(a.geometry().right(), b.geometry().right(), "your bubble hugs the right edge")
        self.assertLess(b.geometry().left(), a.geometry().left())
        self.assertRegex(a.findChild(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel, "stamp").text(), r"^\d\d:\d\d$")

    def test_short_text_hugs_and_long_text_wraps_inside_the_view(self):
        short = self.v.add_message("user", "hi")
        long_ = self.v.add_message("mavi", "word " * 200)
        pump()
        self.assertLess(short.width(), 120)
        self.assertLessEqual(long_.width(), self.v.viewport().width())
        self.assertGreater(long_.text.height(), 4 * short.text.height(), "long text wraps over many lines instead of overflowing sideways")

    def test_markdown_and_code_blocks_render(self):
        b = self.v.add_message("mavi", "Here:\n\n```python\nprint('hi')\n```\n\n**bold** text")
        text = b.text.toPlainText()
        self.assertIn("print('hi')", text)
        self.assertNotIn("```", text)
        self.assertNotIn("**", text)
        from PySide6.QtGui import QTextFormat
        fenced = [blk for blk in self._blocks(b.text.document()) if blk.blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence)]
        self.assertEqual(len(fenced), 1)
        self.assertEqual(fenced[0].blockFormat().background().color().name(), "#1d1208", "code gets its own dark box")

    @staticmethod
    def _blocks(doc):
        b = doc.begin()
        while b.isValid():
            yield b
            b = b.next()

    def test_copy_button_copies_the_raw_reply(self):
        b = self.v.add_message("mavi", "Copy **me**")
        self.assertIsNotNone(b.copy_btn)
        b.copy_btn.click()
        self.assertEqual(QGuiApplication.clipboard().text(), "Copy **me**")
        self.assertEqual(b.copy_btn.text(), "Copied")
        self.assertIsNone(self.v.add_message("user", "x").copy_btn, "no copy button on your own messages")

    def test_notes_and_dividers_and_plain_text_export(self):
        self.v.add_divider("EARLIER")
        self.v.add_message("muted", "No AI provider yet.")
        self.v.add_message("user", "hello")
        self.v.add_message("mavi", "Hi there!")
        self.assertEqual(self.v.toPlainText().splitlines(), ["EARLIER", "No AI provider yet.", "You: hello", "Hi there!"])
        self.assertEqual(self.v.count(), 4)

    def test_it_follows_new_messages_but_not_when_the_user_scrolled_up(self):
        for i in range(30):
            self.v.add_message("mavi", f"message {i} " + "x " * 30)
        pump(120)
        bar = self.v.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertGreaterEqual(bar.value(), bar.maximum() - 6, "newest message in view")
        bar.setValue(0)
        pump()
        self.v.add_message("mavi", "a new reply")
        pump(120)
        self.assertLess(bar.value(), bar.maximum() - 50, "reading old messages must not be yanked to the bottom")

    def test_old_bubbles_are_dropped_and_clear_resets(self):
        for i in range(MAX_BUBBLES + 20):
            self.v.add_message("user", f"m{i}")
        self.assertEqual(self.v.count(), MAX_BUBBLES)
        self.assertTrue(self.v.toPlainText().endswith(f"m{MAX_BUBBLES + 19}"))
        self.v.clear_messages()
        self.assertEqual((self.v.count(), self.v.toPlainText()), (0, ""))


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class MainWindowRedesign(unittest.TestCase):
    def setUp(self):
        self.w = MainWindow(lambda: 0.0, 30)
        self.sent = []
        self.w.sig_text.connect(self.sent.append)
        self.w.show()
        pump()

    def tearDown(self):
        self.w.hide()
        self.w.deleteLater()

    def test_layout_parts_and_controls_exist(self):
        for name in ("brand", "mic", "state", "status", "globe", "chips", "response", "input", "btn_send", "btn_type", "btn_settings",
                     "btn_memory", "btn_clear", "btn_hide", "btn_exit"):
            self.assertTrue(hasattr(self.w, name), name)
        self.assertEqual(self.w.brand.text(), "MAVI")
        self.assertTrue(self.w.response.isHidden())
        self.assertFalse(self.w.chips.isHidden())

    def test_quick_actions_send_their_text(self):
        buttons = [b for b in self.w.chips.findChildren(__import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton)]
        self.assertEqual([b.text() for b in buttons], list(QUICK_ACTIONS[:3]))
        buttons[1].click()
        self.assertEqual(self.sent, ["Open YouTube"])

    def test_first_message_reveals_the_chat_and_hides_the_chips_and_new_chat_restores_them(self):
        self.w.show_message("user", "hello")
        self.assertFalse(self.w.response.isHidden())
        self.assertTrue(self.w.chips.isHidden())
        self.w.btn_clear.click()
        self.assertTrue(self.w.response.isHidden())
        self.assertFalse(self.w.chips.isHidden())
        self.assertEqual(self.w.response.count(), 0)

    def test_empty_messages_are_ignored(self):
        self.w.show_message("mavi", "   ")
        self.assertTrue(self.w.response.isHidden())

    def test_remembered_history_is_loaded_hidden_and_appears_above_the_first_new_message(self):
        now = time.time()
        self.w.load_history([Turn("user", "who is the pm of india", now - 90000), Turn("assistant", "Narendra Modi.", now - 89990)])
        self.assertTrue(self.w.response.isHidden(), "nothing is shown at start-up")
        self.w.show_message("user", "how old is he")
        lines = self.w.response.toPlainText().splitlines()
        self.assertEqual(lines, ["EARLIER CONVERSATION", "You: who is the pm of india", "Narendra Modi.", "NOW", "You: how old is he"])
        self.w.load_history([])                                       # nothing remembered -> no divider noise

    def test_send_button_and_enter_both_submit(self):
        self.w.toggle_input()
        self.assertTrue(self.w.btn_send.isVisible())
        self.w.input.setText("open notepad")
        self.w.btn_send.click()
        self.w.input.setText("what time is it")
        self.w.input.returnPressed.emit()
        self.assertEqual(self.sent, ["open notepad", "what time is it"])
        self.w.toggle_input()
        self.assertTrue(self.w.btn_send.isHidden())

    def test_state_chip_and_listening_dot(self):
        self.w.set_state("listening")
        self.assertEqual(self.w.state.text(), "LISTENING")
        self.assertIn("#ff3b30", self.w.mic.styleSheet())
        self.w.set_state("idle")
        self.assertNotIn("#ff3b30", self.w.mic.styleSheet())

    def test_default_size_and_minimum_are_unchanged(self):
        self.assertEqual((self.w.width(), self.w.height(), self.w.minimumWidth(), self.w.minimumHeight()), (520, 680, 460, 560))

    def test_globe_gives_way_to_the_conversation_but_never_vanishes(self):
        before = self.w.globe.height()
        for i in range(6):
            self.w.show_message("user", f"message {i}")
        pump(100)
        self.assertLess(self.w.globe.height(), before)
        self.assertGreaterEqual(self.w.globe.height(), 150)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class OrbitCaptions(unittest.TestCase):
    def setUp(self):
        self.o = OrbitOverlay(fps=24)
        self.o.show_state("speaking")
        pump()

    def tearDown(self):
        self.o.hide()
        self.o.deleteLater()

    def test_caption_text_is_plain_short_and_cut_at_a_word(self):
        self.assertEqual(caption_text("**Bold** and `code` # heading"), "Bold and code heading")
        self.assertEqual(caption_text("see:\n```python\nprint(1)\n```\ndone"), "see: (code) done")
        long = ("alpha beta gamma " * 30).strip()
        out = caption_text(long)
        self.assertLessEqual(len(out), CAPTION_CHARS + 3)
        self.assertTrue(out.endswith("..."))
        self.assertFalse(out[:-3].endswith(("alp", "alph", "bet", "gam")), "never cut in the middle of a word")
        self.assertEqual(caption_text(""), "")

    def test_caption_appears_under_the_orbit_and_the_window_stays_centred(self):
        geo = QGuiApplication.primaryScreen().availableGeometry()
        narrow = self.o.width()
        self.o.set_caption("He's 75, born on 17 September 1950.")
        pump()
        self.assertTrue(self.o.caption.isVisible())
        self.assertEqual(self.o.caption.text(), "He's 75, born on 17 September 1950.")
        self.assertGreater(self.o.width(), narrow)
        self.assertLessEqual(abs((self.o.x() + self.o.width() / 2.0) - (geo.x() + geo.width() / 2.0)), 1.0)
        self.assertEqual(self.o.y(), geo.y() + 10)
        self.assertGreater(self.o.caption.geometry().top(), self.o.globe.geometry().bottom(), "caption sits beneath the orbit")
        self.assertEqual(self.o.globe.width(), 132, "the orbit itself keeps its size")

    def test_clearing_shrinks_back_and_hiding_clears_the_text(self):
        self.o.set_caption("hello there")
        self.o.set_caption("")
        pump()
        self.assertFalse(self.o.caption.isVisible())
        self.assertEqual(self.o.width(), 132)
        self.o.set_caption("another one")
        self.o.fade_out()
        end = time.time() + 3
        while self.o.isVisible() and time.time() < end:
            pump(20)
        self.assertFalse(self.o.isVisible())
        self.assertEqual(self.o.caption.text(), "", "a new interaction must not start with the old caption")

    def test_captions_can_be_switched_off(self):
        self.o.set_captions_enabled(False)
        self.o.set_caption("should not show")
        self.assertFalse(self.o.caption.isVisible())
        self.o.set_captions_enabled(True)
        self.o.set_caption("now it shows")
        self.assertTrue(self.o.caption.isVisible())

    def test_errors_use_a_red_border(self):
        self.o.set_caption("I couldn't do that", error=True)
        self.assertIn("#8a3026", self.o.caption.styleSheet())
        self.o.set_caption("fine")
        self.assertNotIn("#8a3026", self.o.caption.styleSheet())

    def test_the_caption_is_click_through_like_the_rest_of_the_overlay(self):
        from PySide6.QtCore import Qt
        self.assertTrue(self.o.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertTrue(self.o.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class VoiceRipples(unittest.TestCase):
    def run_scene(self, state, level, seconds=2.0):
        sc = GlobeScene()
        sc.set_state(state)
        for _ in range(int(seconds * 30)):
            sc.step(1 / 30, level)
        return sc

    def test_loud_speech_sends_rings_outward(self):
        sc = GlobeScene()
        sc.set_state("speaking")
        seen = 0
        for _ in range(90):
            sc.step(1 / 30, 0.8)
            seen = max(seen, len(sc.ripples))
        self.assertGreaterEqual(seen, 2)
        self.assertLessEqual(seen, 4, "bounded")
        f = sc.frame()
        for r, a in f.ripples:
            self.assertTrue(0.5 <= r <= 0.96 and 0 < a <= 0.6)

    def test_silence_and_other_states_make_no_ripples(self):
        self.assertEqual(self.run_scene("speaking", 0.0).ripples, [])
        for st in ("idle", "listening", "thinking"):
            self.assertEqual(self.run_scene(st, 0.9).ripples, [], st)

    def test_ripples_fade_away_after_the_voice_stops(self):
        sc = self.run_scene("speaking", 0.9, 1.0)
        self.assertTrue(sc.ripples)
        sc.set_state("idle")
        for _ in range(90):
            sc.step(1 / 30, 0.0)
        self.assertEqual(sc.ripples, [])

    def test_ripples_visibly_add_light_to_the_picture(self):
        from PySide6.QtGui import QColor, QImage
        from mavi.ui.globe_widget import GlobeWidget
        g = GlobeWidget(transparent=True, fps=24)
        g.resize(200, 200)
        g.set_state("speaking")
        for _ in range(150):
            g.scene.step(1 / 24, 0.8)
        g._timer.stop()
        g._frame = g.scene.frame()
        g._frame.ripples = [(0.62, 0.55)]

        import math
        R = min(100 * 0.86 * g._frame.scale, 96.0)

        def ring_brightness(frame_ripples):                          # mean brightness along the circle where the ripple is
            g._frame.ripples = frame_ripples
            img = QImage(200, 200, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(QColor(0, 0, 0, 0))
            g.render(img)
            tot = 0
            for k in range(120):
                a = k * math.tau / 120
                c = img.pixelColor(int(round(100 + 0.62 * R * math.cos(a))), int(round(100 + 0.62 * R * math.sin(a))))
                tot += c.red() + c.green() + c.blue()
            return tot / 120.0
        with_ring, without = ring_brightness([(0.62, 0.55)]), ring_brightness([])
        self.assertGreater(with_ring, without * 1.10, "a ripple must visibly add light (not be lost behind the rings)")

    def test_ripples_are_drawn_without_touching_the_widget_edge(self):
        from PySide6.QtGui import QColor, QImage
        from mavi.ui.globe_widget import GlobeWidget
        g = GlobeWidget(transparent=True, fps=24)
        g.resize(132, 132)
        g.set_state("speaking")
        for _ in range(120):
            g.scene.step(1 / 24, 1.0)
        g.scene.sparks.clear()
        g._frame = g.scene.frame()
        self.assertTrue(g._frame.ripples)
        g._frame.particles = [q for q in g._frame.particles if (q[0] ** 2 + q[1] ** 2) ** 0.5 <= 1.0]
        g._frame.sparks = []
        img = QImage(132, 132, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor(0, 0, 0, 0))
        g.render(img)
        edge = max([img.pixelColor(x, y).alpha() for x in (0, 131) for y in range(132)] + [img.pixelColor(x, y).alpha() for y in (0, 131) for x in range(132)])
        self.assertLess(edge, 30)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class MemoryWindow(unittest.TestCase):
    def make(self):
        core, _ = make_core()
        core.memory.add("user", "who is the pm of india")
        core.memory.add("assistant", "Narendra Modi.")
        core.memory.add("user", "my sister lives in Jaipur")
        core.memory.apply_summary("The user is Ravi.", 0)
        win = MainWindow(lambda: 0.0, 30)
        win.show_message("user", "something on screen")
        return core, MemoryDialog(core, win), win

    def test_shows_count_location_summary_and_turns(self):
        core, d, win = self.make()
        self.assertIn("remembers 3 messages", d.info.text())
        self.assertIn(str(core.memory.path), d.info.text())
        self.assertIn("The user is Ravi.", d.summary.text())
        text = d.view.toPlainText()
        self.assertIn("who is the pm of india", text)
        self.assertIn("Narendra Modi.", text)
        d.deleteLater(); win.deleteLater()

    def test_search_filters_the_view(self):
        core, d, win = self.make()
        d.search.setText("sister Jaipur")
        text = d.view.toPlainText()
        self.assertIn("my sister lives in Jaipur", text)
        self.assertNotIn("Narendra", text)
        d.search.setText("zzzqqq")
        self.assertIn("Nothing matches", d.view.toPlainText())
        d.deleteLater(); win.deleteLater()

    def test_forget_erases_memory_the_session_history_and_the_screen(self):
        core, d, win = self.make()
        core.ai.history.append({"role": "user", "content": "old"})
        self.assertEqual(d.forget(confirm=False), 3)
        self.assertEqual((core.memory.count(), core.memory.summary(), core.ai.history), (0, "", []))
        self.assertTrue(win.response.isHidden())
        self.assertIn("Nothing is stored yet", d.view.toPlainText())
        self.assertEqual(d.forget(confirm=False), 0)
        d.deleteLater(); win.deleteLater()

    def test_export_writes_the_conversation_to_a_text_file(self):
        core, d, win = self.make()
        path = os.path.join(tempfile.mkdtemp(), "chat.txt")
        n = d.export_to(path)
        body = Path(path).read_text(encoding="utf-8")
        self.assertEqual(n, 3)
        self.assertIn("You: who is the pm of india", body)
        self.assertIn("MAVI: Narendra Modi.", body)
        d.deleteLater(); win.deleteLater()

    def test_switching_memory_off_stops_remembering_and_is_saved(self):
        core, d, win = self.make()
        saved = []
        core.cfg.save = lambda: saved.append(core.cfg.memory_enabled)
        d.enabled.setChecked(False)
        self.assertFalse(core.memory.enabled)
        self.assertIsNone(core.memory.add("user", "not stored"))
        self.assertEqual(saved, [False])
        d.deleteLater(); win.deleteLater()


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class SettingsMemoryAndVoice(unittest.TestCase):
    def test_new_options_are_shown_and_saved(self):
        from mavi.common import Config
        from mavi.ui.settings_dialog import SettingsDialog
        cfg = Config(load=False)
        mem = ConversationMemory(Path(tempfile.mkdtemp()) / "m.db")
        core = types.SimpleNamespace(cfg=cfg, tts=None, memory=mem, limiter=types.SimpleNamespace(cap=0),
                                     vision=types.SimpleNamespace(tesseract=lambda force=False: None))
        d = SettingsDialog(core)
        self.assertEqual((d.engine.currentData(), d.voice_name.currentData(), d.rate.value()), ("auto", "en-IN-NeerjaNeural", 172))
        self.assertTrue(d.mem_on.isChecked() and d.captions.isChecked() and d.mem_sum.isChecked())
        d.engine.setCurrentIndex(d.engine.findData("natural"))
        d.voice_name.setCurrentIndex(d.voice_name.findData("en-US-AriaNeural"))
        d.mem_on.setChecked(False)
        d.mem_days.setValue(90)
        d.captions.setChecked(False)
        d._save()
        self.assertEqual((cfg.voice_engine, cfg.voice_name, cfg.online_voice_consent), ("natural", "en-US-AriaNeural", True))
        self.assertEqual((cfg.memory_enabled, cfg.memory_days, cfg.overlay_captions), (False, 90, False))
        self.assertEqual((mem.enabled, mem.retention_days), (False, 90))
        d.deleteLater()

    def test_choosing_the_offline_voice_records_that_no_text_may_leave_the_pc(self):
        from mavi.common import Config
        from mavi.ui.settings_dialog import SettingsDialog
        cfg = Config(load=False)
        core = types.SimpleNamespace(cfg=cfg, tts=None, memory=None, limiter=types.SimpleNamespace(cap=0),
                                     vision=types.SimpleNamespace(tesseract=lambda force=False: None))
        d = SettingsDialog(core)
        d.engine.setCurrentIndex(d.engine.findData("offline"))
        d._save()
        self.assertEqual((cfg.voice_engine, cfg.online_voice_consent), ("offline", False))
        d.deleteLater()

    def test_test_voice_speaks_a_sample_and_cancelling_restores_the_old_voice(self):
        from mavi.common import Config
        from mavi.ui.settings_dialog import SettingsDialog
        cfg = Config(load=False)
        said = []
        tts = types.SimpleNamespace(rate=0, muted=True, stop=lambda: None, say=said.append)
        core = types.SimpleNamespace(cfg=cfg, tts=tts, memory=None, limiter=types.SimpleNamespace(cap=0),
                                     vision=types.SimpleNamespace(tesseract=lambda force=False: None))
        d = SettingsDialog(core)
        d.engine.setCurrentIndex(d.engine.findData("natural"))
        d.test_voice.click()
        self.assertEqual(len(said), 1)
        self.assertIn("I'm Mavi", said[0])
        self.assertEqual(cfg.voice_engine, "natural")
        d.reject()
        self.assertEqual((cfg.voice_engine, cfg.online_voice_consent), ("auto", None), "cancel undoes the test's temporary choice")
        d.deleteLater()


if __name__ == "__main__":
    unittest.main()
