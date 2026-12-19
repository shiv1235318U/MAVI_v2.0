# -*- coding: utf-8 -*-
"""Real PySide6 tests (Qt "offscreen" platform): floating orbit, main window and the whole F8 flow through MaviQtApp.

Only the hardware is faked (microphone, sound card, speech recogniser, the AI/handler). The project's own
TTSEngine, MaviCore, QtBridge, OrbitOverlay, GlobeWidget and MainWindow are the real ones.

Skipped automatically when PySide6 is missing. What the offscreen platform CANNOT tell us (real focus stealing,
click-through, always-on-top, translucency, the Windows keyboard hook) is listed in docs/F8_AUDIT.md.
"""
import os
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false;qt.core.qobject.connect=false")

from tests.helpers import TMP  # noqa: E402  (sets MAVI_DATA_DIR before mavi.common is imported)

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
    from PySide6.QtWidgets import QApplication
    from mavi.ui.main_window import MainWindow
    from mavi.ui.overlay import OrbitOverlay
    HAVE_QT = True
except Exception:                                                  # pragma: no cover
    HAVE_QT = False

from mavi.common import MaviError  # noqa: E402
from mavi.tools import ToolResult  # noqa: E402

qapp = None


def setUpModule():
    global qapp
    if HAVE_QT:
        qapp = QApplication.instance() or QApplication([])


def pump(ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.005)


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return cond()


# ----------------------------------------------------------------------------------------------- floating orbit
@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class OrbitOverlayTests(unittest.TestCase):
    def setUp(self):
        self.o = OrbitOverlay(fps=24)

    def tearDown(self):
        self.o.hide()
        self.o.deleteLater()

    def test_window_flags_and_attributes_for_a_non_intrusive_overlay(self):
        f = self.o.windowFlags()
        for flag in (Qt.WindowType.FramelessWindowHint, Qt.WindowType.WindowStaysOnTopHint, Qt.WindowType.Tool,
                     Qt.WindowType.WindowDoesNotAcceptFocus):
            self.assertTrue(f & flag, f"missing window flag {flag}")
        for attr in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                     Qt.WidgetAttribute.WA_TransparentForMouseEvents):
            self.assertTrue(self.o.testAttribute(attr), f"missing attribute {attr}")
        self.assertEqual(self.o.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_size_and_top_centre_position_on_the_primary_screen(self):
        self.o.show_state("listening")
        self.assertEqual(self.o.SIZE, 132)
        self.assertEqual(self.o.globe.width(), 132)
        self.assertEqual(self.o.globe.height(), 132)
        self.assertGreater(self.o.height(), 132, "the status label must sit beneath the globe")
        self.assertEqual(self.o.width(), 132)
        geo = QGuiApplication.primaryScreen().availableGeometry()
        centre_x = self.o.x() + self.o.width() / 2.0
        self.assertLessEqual(abs(centre_x - (geo.x() + geo.width() / 2.0)), 1.0)
        self.assertEqual(self.o.y(), geo.y() + 10)

    def test_labels_per_state(self):
        for state, label in (("listening", "LISTENING"), ("thinking", "THINKING"), ("speaking", "SPEAKING")):
            self.o.show_state(state)
            self.assertEqual(self.o.label.text(), label)
            self.assertEqual(self.o.globe.scene.state, state)

    def test_animation_timer_runs_only_while_visible(self):
        self.assertFalse(self.o.globe._timer.isActive())
        self.o.show_state("listening")
        self.assertTrue(self.o.globe._timer.isActive())
        self.o.fade_out()
        self.assertTrue(wait_for(lambda: not self.o.isVisible()))
        self.assertFalse(self.o.globe._timer.isActive(), "hidden overlay must not keep animating (CPU)")

    def test_new_interaction_cancels_a_pending_hide_without_a_second_window(self):
        before = [w for w in qapp.topLevelWidgets() if isinstance(w, OrbitOverlay)]
        self.o.show_state("speaking")
        self.o.schedule_hide(120)
        pump(40)
        self.o.show_state("listening")                           # new interaction before the delay expired
        pump(500)
        self.assertTrue(self.o.isVisible(), "the pending hide must have been cancelled")
        self.assertEqual(self.o.label.text(), "LISTENING")
        after = [w for w in qapp.topLevelWidgets() if isinstance(w, OrbitOverlay)]
        self.assertEqual(len(after), len(before))

    def test_scheduled_hide_fades_out_after_the_delay(self):
        self.o.show_state("speaking")
        self.o.schedule_hide(80)
        self.assertTrue(wait_for(lambda: not self.o.isVisible(), 3.0))

    def test_globe_is_not_clipped_by_the_overlay_edge_at_peak_volume(self):
        from PySide6.QtGui import QColor, QImage
        g = self.o.globe
        g.set_state("speaking")
        for _ in range(80):
            g.scene.step(1 / 24, 1.0)                                # full-scale speech, long enough to reach the peak
        g.scene.sparks.clear()                                       # sparks fly past the ring by design and fade; test the ring
        g._frame = g.scene.frame()
        g._frame.particles = [q for q in g._frame.particles if (q[0] ** 2 + q[1] ** 2) ** 0.5 <= 1.0]   # free dust lies outside the rings
        self.assertGreater(g._frame.scale, 1.1, "test must exercise the expanded globe")
        img = QImage(132, 132, QImage.Format.Format_ARGB32)
        img.fill(QColor(0, 0, 0, 0))
        g.render(img)
        edge = max(img.pixelColor(x, y).alpha() for x in (0, 131) for y in range(132))      # glow + ring must not touch the border
        edge = max(edge, max(img.pixelColor(x, y).alpha() for y in (0, 131) for x in range(132)))
        self.assertLess(edge, 80, f"the outer ring is cut off by the widget edge (edge alpha {edge})")

    def _render(self, widget_size, state="speaking", level=0.6, transparent=False):
        from PySide6.QtGui import QColor, QImage
        from mavi.ui.globe_widget import GlobeWidget
        g = GlobeWidget(transparent=transparent, fps=30)
        g.resize(widget_size, widget_size)
        g.set_state(state)
        for _ in range(150):
            g.scene.step(1 / 30, level)
        g._frame = g.scene.frame()
        img = QImage(widget_size, widget_size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor(0, 0, 0, 0))
        g.render(img)
        return g, img

    def test_globe_has_the_reference_look_warm_gold_white_hot_core_dark_surround(self):
        for size in (132, 490):                                      # the orbit (native) and the main window (reduced buffer)
            g, img = self._render(size)
            c = size // 2
            core = img.pixelColor(c, c)
            self.assertGreater(min(core.red(), core.green()), 215, f"{size}px: the flare core must be white-gold")
            lit = [img.pixelColor(x, y) for x in range(0, size, 3) for y in range(0, size, 3) if img.pixelColor(x, y).alpha() > 120]
            self.assertGreater(len(lit), size * size / 9 * 0.25)
            warm = sum(1 for q in lit if q.red() >= q.green() >= q.blue())
            self.assertGreater(warm / len(lit), 0.97, f"{size}px: palette must stay yellow-gold, not blue/green")
            self.assertGreater(sum(q.red() - q.blue() for q in lit) / len(lit), 40, "mean colour must be clearly golden")
            corner = img.pixelColor(2, 2)
            self.assertLess(corner.red(), 60, f"{size}px: the surround must stay dark")

    # ---- sharpness: the globe must never be stretched from a small render unless the PC cannot keep up
    def test_default_quality_paints_at_full_native_resolution_for_every_size(self):
        for size in (132, 490, 900):
            g, _ = self._render(size)
            self.assertEqual(g.quality, "auto")
            self.assertEqual(g.effective_resolution(), 1.0)
            self.assertIsNone(g._buf, f"{size}px globe was painted into a reduced buffer and scaled up (pixelated)")

    def test_a_hidpi_screen_gets_twice_the_detail_not_an_upscaled_picture(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage
        from mavi.ui.globe_widget import GlobeWidget
        g = GlobeWidget(fps=30)
        g.resize(200, 200)
        g.set_state("speaking")
        for _ in range(150):
            g.scene.step(1 / 30, 0.6)
        g._frame = g.scene.frame()
        lo = QImage(200, 200, QImage.Format.Format_ARGB32_Premultiplied); lo.fill(QColor(3, 2, 1)); g.render(lo)
        hi = QImage(400, 400, QImage.Format.Format_ARGB32_Premultiplied); hi.setDevicePixelRatio(2.0); hi.fill(QColor(3, 2, 1)); g.render(hi)
        hi.setDevicePixelRatio(1.0)
        stretched = lo.scaled(400, 400, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

        def sharpness(img):                                          # mean absolute difference between neighbouring pixels
            tot = n = 0
            for y in range(0, 400, 2):
                for x in range(0, 399, 2):
                    a, b = img.pixelColor(x, y), img.pixelColor(x + 1, y)
                    tot += abs(a.red() - b.red()) + abs(a.green() - b.green()); n += 1
            return tot / n
        self.assertGreater(sharpness(hi), 1.15 * sharpness(stretched), "a 2x display must get real extra detail")

    def test_performance_quality_uses_a_small_render_and_ultra_never_does(self):
        g, _ = self._render(490)
        g.set_quality("performance")
        self.assertLess(g.effective_resolution(), 0.8)
        g.grab()
        self.assertIsNotNone(g._buf)
        self.assertLessEqual(max(g._buf.width(), g._buf.height()), 400)
        g.set_quality("ultra")
        for _ in range(200):
            g._adapt(1000.0)                                          # even if painting is hopelessly slow
        self.assertEqual(g.effective_resolution(), 1.0)

    def test_auto_quality_lowers_resolution_only_when_painting_is_too_slow_and_recovers(self):
        from mavi.ui.globe_widget import GlobeWidget
        g = GlobeWidget(fps=30)
        budget = 1000.0 / 30
        for _ in range(GlobeWidget.ADAPT_EVERY * 3):
            g._adapt(0.2 * budget)                                    # fast: stay at full resolution
        self.assertEqual(g._res, 1.0)
        for _ in range(GlobeWidget.ADAPT_EVERY * 4):
            g._adapt(1.5 * budget)                                    # far too slow: step down...
        self.assertLess(g._res, 1.0)
        for _ in range(GlobeWidget.ADAPT_EVERY * 40):
            g._adapt(5 * budget)
        self.assertEqual(g._res, GlobeWidget.RES_FLOOR)               # ...but never below the floor
        for _ in range(GlobeWidget.ADAPT_EVERY * 40):
            g._adapt(0.1 * budget)                                    # headroom again: sharpness comes back
        self.assertEqual(g._res, 1.0)

    def test_reduced_resolution_buffer_keeps_logical_geometry(self):
        g, _ = self._render(300)
        g._res = 0.5
        from PySide6.QtGui import QColor, QImage
        img = QImage(300, 300, QImage.Format.Format_ARGB32_Premultiplied); img.fill(QColor(3, 2, 1)); g.render(img)
        self.assertIsNotNone(g._buf)
        self.assertEqual((g._buf.width(), g._buf.height()), (150, 150))
        c = img.pixelColor(150, 150)
        self.assertGreater(min(c.red(), c.green()), 200, "the core must still be centred and bright")

    def test_orbit_size_is_configurable_and_clamped(self):
        for want, got in ((132, 132), (200, 200), (30, 96), (9999, 480)):
            o = OrbitOverlay(fps=24, size=want)
            self.assertEqual(o.SIZE, got)
            self.assertEqual((o.globe.width(), o.globe.height()), (got, got))
            o.deleteLater()

    def test_glow_fades_out_before_the_widget_edge_so_no_box_is_visible(self):
        for state, lvl in (("idle", 0.0), ("listening", 1.0), ("thinking", 0.0), ("speaking", 1.0)):
            g, img = self._render(132, state, lvl, transparent=True)
            g._frame.particles = [q for q in g._frame.particles if (q[0] ** 2 + q[1] ** 2) ** 0.5 <= 1.0]   # free dust lies outside the rings
            g._frame.sparks = []                                     # sparks fly past the ring by design and fade
            from PySide6.QtGui import QColor, QImage
            img = QImage(132, 132, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(QColor(0, 0, 0, 0))
            g.render(img)
            edge = max([img.pixelColor(x, y).alpha() for x in (0, 131) for y in range(132)]
                       + [img.pixelColor(x, y).alpha() for y in (0, 131) for x in range(132)])
            self.assertLess(edge, 30, f"{state}: glow/ring reaches the border (alpha {edge})")

    def test_overlay_reacts_to_the_real_level_source(self):
        level = {"v": 0.0}
        self.o.set_level_source(lambda: level["v"])
        self.o.show_state("speaking")
        pump(300)
        quiet = self.o.globe.scene.level
        level["v"] = 0.9
        self.assertTrue(wait_for(lambda: self.o.globe.scene.level > quiet + 0.3, 2.0))
        self.assertGreater(self.o.globe._frame.scale, 1.02)       # the globe expands with the voice


# ----------------------------------------------------------------------------------------------- main window
@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class MainWindowTests(unittest.TestCase):
    def setUp(self):
        self.w = MainWindow(lambda: 0.0, 30)
        self.sent = []
        self.w.sig_text.connect(self.sent.append)

    def tearDown(self):
        self.w.hide()
        self.w.deleteLater()

    def test_default_and_minimum_size(self):
        self.assertEqual((self.w.width(), self.w.height()), (520, 680))
        self.assertEqual((self.w.minimumWidth(), self.w.minimumHeight()), (460, 560))

    def test_initial_state_is_minimal(self):
        self.assertTrue(self.w.response.isHidden())
        self.assertTrue(self.w.input.isHidden())
        self.assertEqual(self.w.state.text(), "IDLE")
        self.assertEqual(self.w.status.text(), "Ready - hold F8 to talk")
        for b in (self.w.btn_type, self.w.btn_settings, self.w.btn_hide, self.w.btn_exit):
            self.assertTrue(b.text())

    def test_state_label_status_and_mic_indicator_follow_the_state(self):
        expect = {"idle": ("IDLE", "Ready - hold F8 to talk"), "listening": ("LISTENING", "Listening..."),
                  "thinking": ("THINKING", "Processing request..."), "speaking": ("SPEAKING", "Speaking...")}
        for state, (label, status) in expect.items():
            self.w.set_state(state)
            self.assertEqual(self.w.state.text(), label)
            self.assertEqual(self.w.status.text(), status)
            self.assertEqual(self.w.globe.scene.state, state)
            red = "#ff3b30" in self.w.mic.styleSheet()
            self.assertEqual(red, state == "listening", f"mic indicator wrong for {state}")

    def test_status_text_uses_the_configured_hotkey(self):
        w = MainWindow(lambda: 0.0, 30, hotkey="f9")
        self.assertEqual(w.status.text(), "Ready - hold F9 to talk")
        w.deleteLater()

    def test_type_button_and_ctrl_k_toggle_the_input_and_enter_submits(self):
        self.w.show()
        pump(30)
        self.assertTrue(self.w.input.isHidden())
        self.w.btn_type.click()
        self.assertTrue(self.w.input.isVisible())
        self.w.btn_type.click()
        self.assertTrue(self.w.input.isHidden())
        shortcuts = [s for s in self.w.findChildren(QShortcut) if s.key() == QKeySequence("Ctrl+K")]
        self.assertEqual(len(shortcuts), 1, "the Ctrl+K shortcut must be preserved")
        shortcuts[0].activated.emit()
        self.assertTrue(self.w.input.isVisible())
        self.w.input.setText("  open notepad  ")
        self.w.input.returnPressed.emit()
        self.assertEqual(self.sent, ["open notepad"])
        self.assertEqual(self.w.input.text(), "")
        self.w.input.returnPressed.emit()                          # empty input is not submitted
        self.assertEqual(self.sent, ["open notepad"])

    def test_closing_hides_instead_of_quitting_and_hide_button_works(self):
        self.w.show(); pump(30)
        self.assertTrue(self.w.isVisible())
        self.w.close()
        self.assertFalse(self.w.isVisible())
        self.w.show(); pump(30)
        self.w.btn_hide.click()
        self.assertFalse(self.w.isVisible())

    def test_response_panel_shows_request_and_answer_with_markdown_and_code(self):
        self.w.show_message("user", "write hello world")
        self.assertFalse(self.w.response.isHidden())
        self.assertIn("write hello world", self.w.response.toPlainText())
        self.w.show_message("mavi", "Here you go:\n\n```python\nprint('hello')\n```\n\n**Done**")
        text = self.w.response.toPlainText()
        self.assertIn("write hello world", text, "the latest request must stay visible next to the answer")
        self.assertIn("print('hello')", text)
        self.assertIn("Done", text)
        self.assertNotIn("**", text, "markdown must be rendered, not shown raw")
        self.assertNotIn("```", text)

    def test_system_message_without_a_request_shows_only_the_message(self):
        self.w.show_message("system", "No AI provider yet.")
        self.assertEqual(self.w.response.toPlainText().strip(), "No AI provider yet.")

    def test_animation_timer_stops_when_the_window_is_hidden(self):
        self.w.show(); pump(50)
        self.assertTrue(self.w.globe._timer.isActive())
        self.w.hide(); pump(50)
        self.assertFalse(self.w.globe._timer.isActive())


# ----------------------------------------------------------------------------------------------- whole app, F8 flow
def fake_synth(text, path):
    with open(path, "wb") as fh:
        fh.write(b"x" * 200)


class FakePlayer:
    name = "fake"

    def __init__(self, seconds=0.8, level=0.35):
        self.seconds, self.level = seconds, level

    def play(self, path, meter, stop):
        t0 = time.time()
        while not stop.is_set() and time.time() - t0 < self.seconds:
            meter.push(self.level)
            time.sleep(0.02)
        meter.reset()


class FakeRecorder:
    def __init__(self, meter, start_delay=0.0, fail=None):
        self.meter, self.delay, self.fail = meter, start_delay, fail
        self.recording = False
        self.starts = self.stops = 0

    def start(self):
        self.starts += 1
        if self.fail:
            raise self.fail
        time.sleep(self.delay)                                  # opening a real device takes time
        self.recording = True
        threading.Thread(target=self._feed, daemon=True).start()

    def _feed(self):
        while self.recording:
            self.meter.push(0.4)
            time.sleep(0.02)

    def stop(self):
        self.stops += 1
        self.recording = False
        self.meter.reset()
        return b"\x01\x00" * 8000, 1.0


class FakeTranscriber:
    def __init__(self):
        self.gate = threading.Event()
        self.gate.set()
        self.calls, self.text, self.error = 0, "hello", None

    def transcribe(self, pcm, secs):
        self.calls += 1
        self.gate.wait(5)
        if self.error:
            raise self.error
        return self.text


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class FullAppF8Flow(unittest.TestCase):
    """MaviQtApp is built exactly as in production (hidden, no Windows hook); the F8 callbacks are the same two methods
    the keyboard hook calls (_ptt_down / _ptt_up)."""

    @classmethod
    def setUpClass(cls):
        from mavi.qt_app import MaviQtApp
        from mavi.voice.tts import TTSEngine
        cls.TTSEngine = TTSEngine
        cls.app = MaviQtApp(qapp, background=True, enable_hotkey=False)
        cls.cleaned = False

    @classmethod
    def tearDownClass(cls):
        if not cls.cleaned:
            cls.app.cleanup()

    def setUp(self):
        a = self.app
        a.tts.close()
        a.core.cancel_recording()
        self.player = FakePlayer()
        a.tts = self.TTSEngine(a.cfg, a.tts_meter, on_speaking=a._tts_speaking, synth=fake_synth, player=self.player)
        a.core.tts = a.tts
        self.rec = FakeRecorder(a.mic_meter)
        a.recorder = a.core.recorder = self.rec
        self.tr = FakeTranscriber()
        a.core.transcriber = self.tr
        a.core.handle = lambda text, source="text": [ToolResult(True, "Sure, done.")]
        a.overlay._hide_timer.stop()
        a.overlay.hide()
        a.overlay_session = False
        a.window.hide()
        a.bridge.set_state("idle")
        pump(50)
        self.states = []
        a.bridge.sig_state.connect(self.states.append)

    def tearDown(self):
        a = self.app
        a.bridge.sig_state.disconnect(self.states.append)
        if type(self).cleaned:
            return
        a.core.cancel_recording()
        a.tts.stop()
        wait_for(lambda: a.core.idle, 3.0)
        a._ptt_pool.submit(lambda: None).result(2)

    # helpers
    def overlay_label(self):
        return self.app.overlay.label.text() if self.app.overlay.isVisible() else None

    def finish_and_wait_hidden(self):
        self.assertTrue(wait_for(lambda: self.app.core.idle, 5.0), "core never became idle")
        self.assertTrue(wait_for(lambda: not self.app.overlay.isVisible(), 4.0), "orbit stayed visible after the interaction")

    # ---- the table from the brief, with the main window hidden the whole time
    def test_full_cycle_with_main_window_hidden(self):
        a = self.app
        self.assertFalse(a.window.isVisible(), "main window must be hidden for this test")
        self.assertFalse(a.overlay.isVisible())
        self.tr.gate.clear()                                       # hold recognition so THINKING can be observed

        a._ptt_down()                                               # F8 pressed (hook callback)
        self.assertTrue(wait_for(lambda: self.overlay_label() == "LISTENING"), f"states: {self.states}")
        self.assertEqual(a.window.state.text(), "LISTENING")
        self.assertEqual(a.window.status.text(), "Listening...")
        self.assertIn("#ff3b30", a.window.mic.styleSheet())
        self.assertFalse(a.window.isVisible(), "the orbit works independently of the hidden main window")
        # the orbit follows the REAL microphone level
        self.assertTrue(wait_for(lambda: a.overlay.globe.scene.level > 0.1, 2.0), "orbit ignored the microphone level")
        self.assertTrue(a.overlay.globe._timer.isActive())

        a._ptt_up()                                                 # F8 released
        self.assertTrue(wait_for(lambda: self.overlay_label() == "THINKING"), f"states: {self.states}")
        self.assertEqual(a.window.state.text(), "THINKING")
        self.assertEqual(self.rec.stops, 1)
        self.assertFalse(self.rec.recording, "the microphone must be released on key-up")

        self.tr.gate.set()                                          # recognition done -> handler -> answer spoken
        self.assertTrue(wait_for(lambda: self.overlay_label() == "SPEAKING"), f"states: {self.states}")
        self.assertEqual(a.window.state.text(), "SPEAKING")
        self.assertEqual(a.window.status.text(), "Speaking...")
        self.assertTrue(wait_for(lambda: a.overlay.globe.scene.level > 0.1, 2.0), "orbit ignored the TTS output level")

        self.finish_and_wait_hidden()
        self.assertEqual(a.window.state.text(), "IDLE")
        self.assertEqual(a.window.status.text(), "Ready - hold F8 to talk")
        self.assertFalse(a.overlay.globe._timer.isActive(), "animation timer must stop once the orbit is hidden")
        self.assertEqual(self.tr.calls, 1)
        self.assertEqual(self.rec.starts, 1)
        # order of states as seen by the GUI thread
        compact = [s for i, s in enumerate(self.states) if i == 0 or s != self.states[i - 1]]
        self.assertEqual(compact, ["listening", "thinking", "speaking", "idle"])

    def test_orbit_stays_while_speaking_and_fades_only_after_the_answer(self):
        a = self.app
        self.player.seconds = 1.2
        a._ptt_down(); self.assertTrue(wait_for(lambda: self.overlay_label() == "LISTENING"))
        a._ptt_up()
        self.assertTrue(wait_for(lambda: self.overlay_label() == "SPEAKING"))
        t0 = time.time()
        pump(700)
        self.assertEqual(self.overlay_label(), "SPEAKING", "orbit disappeared while MAVI was still speaking")
        self.finish_and_wait_hidden()
        self.assertGreater(time.time() - t0, 1.0)

    def test_new_f8_before_the_hide_delay_expires_reuses_the_same_orbit(self):
        a = self.app
        a._ptt_down(); a._ptt_up()
        self.assertTrue(wait_for(lambda: a.core.idle and a.overlay._hide_timer.isActive(), 6.0))
        before = [w for w in qapp.topLevelWidgets() if isinstance(w, OrbitOverlay)]
        a._ptt_down()                                               # within the 800 ms delay
        self.assertTrue(wait_for(lambda: self.overlay_label() == "LISTENING"))
        pump(1200)                                                  # well past the old hide deadline
        self.assertEqual(self.overlay_label(), "LISTENING", "pending hide was not cancelled")
        self.assertEqual(len([w for w in qapp.topLevelWidgets() if isinstance(w, OrbitOverlay)]), len(before))
        a._ptt_up()
        self.finish_and_wait_hidden()

    # ---- interrupting speech with F8 (the bug found in this audit)
    def _barge_in(self, mic_open_delay):
        a = self.app
        self.player.seconds = 5.0                                   # a long answer
        a._ptt_down(); a._ptt_up()
        self.assertTrue(wait_for(lambda: self.overlay_label() == "SPEAKING"), f"states: {self.states}")
        pump(150)
        self.rec.delay = mic_open_delay                             # a slow microphone makes the old race visible
        del self.states[:]
        a._ptt_down()                                               # F8 pressed while MAVI speaks
        self.assertTrue(wait_for(lambda: self.overlay_label() == "LISTENING"), f"states: {self.states}")
        pump(1500)                                                  # keep holding: the stale 'idle' used to hide the orbit
        self.assertEqual(self.overlay_label(), "LISTENING", f"orbit lost during barge-in; states: {self.states}")
        self.assertEqual(a.window.state.text(), "LISTENING", "main window and orbit out of sync")
        self.assertTrue(self.rec.recording)
        self.assertFalse(a.tts.speaking, "speech must be interrupted")
        self.player.seconds = 0.4                                   # the NEW answer is short
        a._ptt_up()
        self.finish_and_wait_hidden()
        self.assertEqual(self.rec.starts, 2)
        self.assertEqual(self.rec.stops, 2)

    def test_f8_interrupts_speech_fast_microphone(self):
        self._barge_in(0.0)

    def test_f8_interrupts_speech_slow_microphone(self):
        self._barge_in(0.2)

    def test_stale_idle_event_is_ignored_while_recording(self):
        a = self.app
        a._ptt_down()
        self.assertTrue(wait_for(lambda: self.overlay_label() == "LISTENING"))
        a.bridge.set_state("idle")                                  # e.g. a late 'finished' from the previous request
        pump(1200)
        self.assertEqual(a.window.state.text(), "LISTENING")
        self.assertEqual(self.overlay_label(), "LISTENING")
        a._ptt_up()
        self.finish_and_wait_hidden()

    # ---- robustness
    def test_quick_tap_shows_then_hides_the_orbit_and_reports_too_short(self):
        a = self.app
        from mavi.voice.stt import Transcriber
        a.core.transcriber = Transcriber(a.cfg)
        self.rec.stop = lambda: (setattr(self.rec, "recording", False), (b"", 0.0))[1]
        a._ptt_down(); a._ptt_up()
        self.assertTrue(wait_for(lambda: "too short" in a.window.response.toPlainText(), 3.0))
        self.finish_and_wait_hidden()
        self.assertEqual(a.window.state.text(), "IDLE")

    def test_microphone_failure_is_reported_orbit_hides_and_f8_works_again(self):
        a = self.app
        self.rec.fail = MaviError("I couldn't open the microphone.")
        a._ptt_down()
        self.assertTrue(wait_for(lambda: "couldn't open the microphone" in a.window.response.toPlainText()))
        self.finish_and_wait_hidden()
        self.assertFalse(a.core.recording)
        self.rec.fail = None
        a._ptt_up()
        a._ptt_down()
        self.assertTrue(wait_for(lambda: self.overlay_label() == "LISTENING"))
        a._ptt_up()
        self.finish_and_wait_hidden()

    def test_recognition_failure_is_reported_and_state_returns_to_idle(self):
        a = self.app
        self.tr.error = MaviError("I couldn't understand that. Please try again, or type it.")
        a._ptt_down(); a._ptt_up()
        self.assertTrue(wait_for(lambda: "couldn't understand" in a.window.response.toPlainText(), 3.0))
        self.finish_and_wait_hidden()
        self.assertEqual(a.window.state.text(), "IDLE")

    def test_repeated_keydown_and_keyup_callbacks_record_and_submit_once(self):
        a = self.app
        for _ in range(6):
            a._ptt_down()
        self.assertTrue(wait_for(lambda: self.overlay_label() == "LISTENING"))
        for _ in range(4):
            a._ptt_up()
        self.finish_and_wait_hidden()
        self.assertEqual((self.rec.starts, self.rec.stops, self.tr.calls), (1, 1, 1))

    def test_gui_thread_stays_responsive_during_slow_recognition(self):
        a = self.app
        self.tr.gate.clear()
        a._ptt_down(); a._ptt_up()
        self.assertTrue(wait_for(lambda: self.overlay_label() == "THINKING"))
        worst, last, end = 0.0, time.time(), time.time() + 0.8
        while time.time() < end:                                    # while the worker is blocked in "recognition"
            qapp.processEvents()
            now = time.time(); worst = max(worst, now - last); last = now
            time.sleep(0.005)
        self.assertLess(worst, 0.25, f"event loop stalled for {worst:.2f}s")
        self.tr.gate.set()
        self.finish_and_wait_hidden()

    def test_signals_from_worker_threads_run_slots_on_the_gui_thread(self):
        a = self.app
        threads = set()
        orig = a.window.set_state
        a.window.set_state = lambda s: (threads.add(threading.current_thread().name), orig(s))
        try:
            t = threading.Thread(target=lambda: a.bridge.set_state("thinking"), name="WORKER")
            t.start(); t.join()
            pump(100)
        finally:
            a.window.set_state = orig
        self.assertEqual(threads, {threading.main_thread().name})

    def test_overlay_disabled_in_settings_never_shows_the_orbit(self):
        a = self.app
        a.cfg.overlay_enabled = False
        try:
            a._ptt_down(); a._ptt_up()
            self.assertTrue(wait_for(lambda: a.core.idle, 5.0))
            pump(300)
            self.assertFalse(a.overlay.isVisible())
        finally:
            a.cfg.overlay_enabled = True

    def test_there_is_a_single_orbit_window(self):
        for _ in range(3):
            self.app._ptt_down(); self.app._ptt_up()
            self.assertTrue(wait_for(lambda: self.app.core.idle, 5.0))
        self.assertEqual(len([w for w in qapp.topLevelWidgets() if isinstance(w, OrbitOverlay) and w is self.app.overlay]), 1)
        orbits = [w for w in qapp.topLevelWidgets() if isinstance(w, OrbitOverlay) and w.isVisible()]
        self.assertLessEqual(len(orbits), 1)

    def test_captions_follow_the_conversation_and_never_outlive_the_orbit(self):
        a = self.app
        a.cfg.overlay_captions = True
        a.overlay.set_captions_enabled(True)
        self.player.seconds = 1.2
        seen = []
        orig = a.overlay.set_caption
        a.overlay.set_caption = lambda text, error=False: (seen.append(text), orig(text, error))[1]
        try:
            a._ptt_down()
            self.assertTrue(wait_for(lambda: self.overlay_label() == "LISTENING"))
            self.assertEqual(a.overlay.caption.text(), "", "a new request starts without an old caption")
            a._ptt_up()
            self.assertTrue(wait_for(lambda: "Sure, done." in a.overlay.caption.text(), 3.0), "what she says is shown while she speaks")
        finally:
            a.overlay.set_caption = orig
        self.assertIn("\u201chello\u201d", seen, "what MAVI heard was shown first")
        self.assertLess(seen.index("\u201chello\u201d"), seen.index("Sure, done."))
        self.finish_and_wait_hidden()
        self.assertEqual(a.overlay.caption.text(), "")

    def test_the_real_flow_remembers_what_was_said_for_follow_up_questions(self):
        a = self.app
        a.core.memory.forget()
        a._ptt_down(); a._ptt_up()
        self.assertTrue(wait_for(lambda: self.tr.calls == 1, 4.0), "the F8 cycle must actually run before we wait for it to finish")
        self.finish_and_wait_hidden()
        self.assertTrue(wait_for(lambda: a.core.memory.count() == 2, 2.0))
        self.assertEqual([(t.role, t.text) for t in a.core.memory.recent(4)], [("user", "hello"), ("assistant", "Sure, done.")])

    def test_memory_button_opens_the_memory_window(self):
        from mavi import qt_app
        opened = []
        class FakeDialog:
            def __init__(self, core, parent=None):
                opened.append((core is self.__class__.core, parent))
            def exec(self):
                opened.append("exec")
        FakeDialog.core = self.app.core
        orig, qt_app.MemoryDialog = qt_app.MemoryDialog, FakeDialog
        try:
            self.app.window.btn_memory.click()
        finally:
            qt_app.MemoryDialog = orig
        self.assertEqual(opened, [(True, self.app.window), "exec"])

    def test_z_exit_releases_microphone_keyboard_hook_and_timers(self):
        a = self.app
        a._ptt_down()
        self.assertTrue(wait_for(lambda: self.rec.recording))
        self.assertTrue(wait_for(lambda: a.overlay.isVisible()))
        a.cleanup()                                                 # what app.aboutToQuit triggers (Exit button / tray Exit)
        type(self).cleaned = True
        self.assertFalse(self.rec.recording, "microphone still open after exit")
        self.assertFalse(a.core.recording)
        self.assertFalse(a.overlay.isVisible())
        self.assertFalse(a.overlay.globe._timer.isActive())
        self.assertIsNone(a.hotkeys)                                # (no hook was installed in this test run)
        self.assertFalse(a.ipc.isListening())


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class SettingsNewOptions(unittest.TestCase):
    def make(self):
        import types
        from mavi.common import Config
        from mavi.ui.settings_dialog import SettingsDialog
        cfg = Config(load=False)
        core = types.SimpleNamespace(cfg=cfg, tts=None, memory=None, limiter=types.SimpleNamespace(cap=0), vision=types.SimpleNamespace(tesseract=lambda force=False: None))
        return SettingsDialog(core), cfg

    def test_youtube_browser_profile_and_globe_options_are_shown_and_saved(self):
        d, cfg = self.make()
        self.assertTrue(d.yt_own.isChecked(), "YouTube in the user's own Chrome is the default")
        self.assertEqual((d.quality.currentText(), d.orbit_size.value()), ("auto", 132))
        self.assertTrue(d.own_only.isChecked(), "own-browser-for-everything is the default")
        d.own_only.setChecked(False)
        d.yt_own.setChecked(False)
        d.chrome_profile.setText("  Profile 1 ")
        d.quality.setCurrentText("ultra")
        d.orbit_size.setValue(240)
        d._save()
        self.assertEqual((cfg.youtube_in_own_browser, cfg.chrome_profile, cfg.globe_quality, cfg.overlay_size), (False, "Profile 1", "ultra", 240))
        self.assertFalse(cfg.own_browser_only)
        d.deleteLater()

    def test_orbit_and_window_use_the_saved_quality_and_size(self):
        from mavi.ui.main_window import MainWindow
        w = MainWindow(lambda: 0.0, 30, quality="ultra")
        self.assertEqual(w.globe.quality, "ultra")
        o = OrbitOverlay(fps=24, size=240, quality="performance")
        self.assertEqual((o.SIZE, o.globe.quality), (240, "performance"))
        w.deleteLater(); o.deleteLater()


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class ExitButton(unittest.TestCase):
    def test_exit_button_is_wired_to_quit(self):
        """MainWindow.btn_exit -> MaviQtApp.exit -> QApplication.quit (-> aboutToQuit -> cleanup)."""
        import inspect
        from mavi import qt_app
        src = inspect.getsource(qt_app.MaviQtApp._connect)
        self.assertIn("w.btn_exit.clicked.connect(self.exit)", src)
        self.assertIn("app.aboutToQuit.connect(m.cleanup)", inspect.getsource(qt_app.main))
        self.assertIn("setQuitOnLastWindowClosed(False)", inspect.getsource(qt_app.main))


if __name__ == "__main__":
    unittest.main()
