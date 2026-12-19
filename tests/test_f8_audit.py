# -*- coding: utf-8 -*-
"""Focused regression tests from the F8 / floating-orbit / main-window audit.

Part 1 (this file) is pure Python and runs anywhere. The real-Qt tests live in tests/test_qt_gui.py and are skipped
when PySide6 or an offscreen Qt platform is unavailable.
"""
import threading
import time
import types
import unittest
from unittest import mock

from tests.helpers import make_core
from mavi.common import Config, MaviError
from mavi.tools import ToolResult
from mavi.voice.hotkey import PushToTalkMachine, WindowsHotkeys, parse_combo, resolve_combos

F8 = 0x77


def wait_until(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


# --------------------------------------------------------------------------------------------- hotkey machine
class HotkeyThreadSafety(unittest.TestCase):
    def test_keyup_racing_the_watchdog_stops_exactly_once(self):
        m = PushToTalkMachine(["f8"])
        m.on_key("down", F8, frozenset())
        out = []

        def key_is_down(vk):                      # the hook thread delivers the real key-up while the watchdog is mid-check
            out.append(m.on_key("up", F8, frozenset()))
            return False
        out.append(m.check_stuck(key_is_down))
        self.assertEqual(out.count("stop"), 1)

    def test_stale_watchdog_cannot_stop_a_newer_press(self):
        m = PushToTalkMachine(["f8"])
        m.on_key("down", F8, frozenset()); first = m.serial
        m.on_key("up", F8, frozenset())
        m.on_key("down", F8, frozenset()); second = m.serial
        self.assertNotEqual(first, second)
        self.assertIsNone(m.check_stuck(lambda k: False, serial=first))        # old press: ignored
        self.assertTrue(m.is_active(second))
        self.assertEqual(m.check_stuck(lambda k: False, serial=second), "stop")

    def test_concurrent_hammering_never_double_starts_or_double_stops(self):
        m = PushToTalkMachine(["f8"])
        starts, stops = [], []
        lock = threading.Lock()

        def hook():
            for _ in range(2000):
                a = m.on_key("down", F8, frozenset())
                b = m.on_key("up", F8, frozenset())
                with lock:
                    starts.append(a); stops.append(b)

        def watchdog():
            for _ in range(2000):
                a = m.check_stuck(lambda k: False)
                with lock:
                    stops.append(a)
        ts = [threading.Thread(target=hook), threading.Thread(target=watchdog)]
        [t.start() for t in ts]; [t.join() for t in ts]
        n_start, n_stop = starts.count("start"), stops.count("stop")
        self.assertEqual(n_start, n_stop, "every start must be matched by exactly one stop")


class WatchdogTiming(unittest.TestCase):
    """The watchdog thread logic is pure Python; only the key poll (_async_down) is Windows-specific and is patched."""

    def make(self, key_reads_down):
        calls = []
        hk = WindowsHotkeys(["f8"], lambda: calls.append("start"), lambda: calls.append("stop"))
        hk.WATCHDOG_GRACE = 0.3
        hk._async_down = lambda vk: key_reads_down()
        return hk, calls

    def test_no_instant_poll_right_after_key_down(self):
        # While the low-level hook is still running Windows reports the key as "up". An immediate poll would end the
        # recording the moment it started; the grace period prevents that.
        hk, calls = self.make(lambda: False)
        hk.machine.on_key("down", F8, frozenset())
        hk._start_watchdog()
        time.sleep(0.15)
        self.assertEqual(calls, [], "watchdog stopped the recording during the grace period")
        self.assertTrue(wait_until(lambda: calls == ["stop"], 2.0), "missed key-up must still be caught after the grace period")
        time.sleep(0.3)
        self.assertEqual(calls, ["stop"])

    def test_production_grace_period_is_not_zero(self):
        self.assertGreaterEqual(WindowsHotkeys.WATCHDOG_GRACE, 0.15)

    def test_normal_release_means_watchdog_stays_silent(self):
        hk, calls = self.make(lambda: True)
        hk.machine.on_key("down", F8, frozenset())
        hk._start_watchdog()
        hk.machine.on_key("up", F8, frozenset())               # the hook delivered the key-up in time
        time.sleep(0.6)
        self.assertEqual(calls, [])

    def test_watchdog_stops_after_max_hold(self):
        t = [0.0]
        calls = []
        hk = WindowsHotkeys(["f8"], lambda: None, lambda: calls.append("stop"), clock=lambda: t[0])
        hk.WATCHDOG_GRACE = 0.05
        hk.machine.max_hold = 5
        hk._async_down = lambda vk: True                        # key physically held the whole time
        hk.machine.on_key("down", F8, frozenset())
        hk._start_watchdog()
        time.sleep(0.2); self.assertEqual(calls, [])
        t[0] = 6.0
        self.assertTrue(wait_until(lambda: calls == ["stop"], 2.0))

    def test_old_watchdog_exits_when_a_new_press_begins(self):
        hk, calls = self.make(lambda: True)
        hk.machine.on_key("down", F8, frozenset()); hk._start_watchdog()
        hk.machine.on_key("up", F8, frozenset())
        hk.machine.on_key("down", F8, frozenset()); hk._start_watchdog()
        alive = [t for t in threading.enumerate() if t.name == "mavi-ptt-watchdog"]
        self.assertTrue(wait_until(lambda: len([t for t in threading.enumerate() if t.name == "mavi-ptt-watchdog"]) <= 1, 2.0), alive)
        hk._watch_stop.set()


class HotkeyConfig(unittest.TestCase):
    def test_valid_keys_pass_through(self):
        self.assertEqual(resolve_combos("F9", "Ctrl+Alt+Space"), (["f9", "ctrl+alt+space"], []))

    def test_typo_falls_back_to_default_and_is_reported(self):
        combos, warnings = resolve_combos("f88", "ctrl+alt+space")
        self.assertEqual(combos, ["f8", "ctrl+alt+space"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("f88", warnings[0])

    def test_empty_fallback_is_allowed_and_empty_primary_is_not(self):
        self.assertEqual(resolve_combos("f8", ""), (["f8"], []))
        combos, warnings = resolve_combos("", "")
        self.assertEqual(combos, ["f8"])
        self.assertEqual(len(warnings), 1)

    def test_both_invalid(self):
        combos, warnings = resolve_combos("hyper+f1", "ctrl+")
        self.assertEqual(combos, ["f8", "ctrl+alt+space"])
        self.assertEqual(len(warnings), 2)
        for c in combos:
            parse_combo(c)

    def test_identical_keys_are_not_duplicated(self):
        self.assertEqual(resolve_combos("f8", "f8")[0], ["f8"])


class ToggleFallback(unittest.TestCase):
    def make(self, is_recording=None, clock=None):
        calls = []
        hk = WindowsHotkeys(["f8"], lambda: calls.append("start"), lambda: calls.append("stop"),
                            is_recording=is_recording, clock=clock or time.monotonic)
        return hk, calls

    def test_press_to_start_press_again_to_stop(self):
        hk, calls = self.make()
        hk._on_toggle_pressed(); hk._on_toggle_pressed(); hk._on_toggle_pressed(); hk._on_toggle_pressed()
        self.assertEqual(calls, ["start", "stop", "start", "stop"])
        hk.stop()

    def test_resyncs_when_recording_ended_by_itself(self):
        # e.g. the microphone failed to open: the flag says "recording" but the core says it is not.
        t = [0.0]
        state = {"rec": False}
        hk, calls = self.make(is_recording=lambda: state["rec"], clock=lambda: t[0])
        hk._on_toggle_pressed()                                # start (the core never got to record)
        t[0] = 5.0
        hk._on_toggle_pressed()                                # must START again, not send a useless stop
        self.assertEqual(calls, ["start", "start"])
        hk.stop()

    def test_quick_second_press_is_a_stop_even_before_the_core_reports_recording(self):
        t = [0.0]
        hk, calls = self.make(is_recording=lambda: False, clock=lambda: t[0])
        hk._on_toggle_pressed(); t[0] = 0.2
        hk._on_toggle_pressed()
        self.assertEqual(calls, ["start", "stop"])
        hk.stop()

    def test_auto_stop_after_max_hold_and_only_once(self):
        hk, calls = self.make()
        hk.machine.max_hold = 0.15
        hk._on_toggle_pressed()
        self.assertTrue(wait_until(lambda: calls == ["start", "stop"], 2.0))
        time.sleep(0.3)
        self.assertEqual(calls, ["start", "stop"])
        hk.stop()

    def test_manual_stop_cancels_the_timer(self):
        hk, calls = self.make()
        hk.machine.max_hold = 0.2
        hk._on_toggle_pressed(); hk._on_toggle_pressed()
        time.sleep(0.5)
        self.assertEqual(calls, ["start", "stop"])
        hk.stop()


# --------------------------------------------------------------------------------------------- core state machine
class Rec:
    def __init__(self, delay=0.0, fail=None, order=None):
        self.recording, self.delay, self.fail, self.order = False, delay, fail, order
        self.starts = self.stops = 0

    def start(self):
        self.starts += 1
        if self.order is not None:
            self.order.append("recorder.start")
        if self.fail:
            raise self.fail
        time.sleep(self.delay)
        self.recording = True

    def stop(self):
        self.stops += 1
        self.recording = False
        return b"\x01\x00" * 8000, 1.0


class Tr:
    def __init__(self, text="hello", gate=None, error=None):
        self.text, self.gate, self.error, self.calls = text, gate, error, 0

    def transcribe(self, pcm, secs):
        self.calls += 1
        if self.gate:
            self.gate.wait(5)
        if self.error:
            raise self.error
        return self.text


class CoreStateConsistency(unittest.TestCase):
    def test_new_press_while_previous_request_finishes_keeps_listening(self):
        core, ui = make_core()
        gate = threading.Event()
        core.recorder, core.transcriber = Rec(), Tr()
        core.handle = lambda text, source="text": (gate.wait(3), [ToolResult(True, "done")])[1]
        core.begin_recording(); core.end_recording()
        time.sleep(0.15)
        core.begin_recording()                                  # user holds F8 again
        gate.set(); time.sleep(0.4)                             # request 1 finishes under the open microphone
        self.assertEqual(ui.states[-1], "listening")
        self.assertTrue(core.recording)
        core.end_recording()
        self.assertTrue(wait_until(lambda: core.idle))
        self.assertTrue(wait_until(lambda: ui.states[-1] == "idle"))

    def test_listening_is_announced_before_the_microphone_finishes_opening(self):
        order = []
        core, ui = make_core()
        core.ui.set_state = lambda s: (order.append("state:" + s), ui.states.append(s))
        core.recorder = Rec(delay=0.1, order=order)
        core.begin_recording()
        self.assertLess(order.index("state:listening"), order.index("recorder.start"))

    def test_unexpected_microphone_exception_does_not_brick_f8(self):
        core, ui = make_core()
        core.recorder = Rec(fail=OSError("device vanished"))
        core.begin_recording()
        self.assertFalse(core.recording, "the recording flag must be cleared or F8 stays dead")
        self.assertEqual(ui.states[-1], "idle")
        self.assertTrue(any(k == "error" for k, _ in ui.log))
        core.recorder = Rec()
        core.begin_recording()
        self.assertTrue(core.recording)
        core.cancel_recording()

    def test_transcription_counts_as_work_in_flight(self):
        core, ui = make_core()
        gate = threading.Event()
        core.recorder, core.transcriber = Rec(), Tr(gate=gate)
        core.handle = lambda text, source="text": [ToolResult(True, "ok")]
        core.begin_recording(); core.end_recording()
        self.assertFalse(core.idle, "while transcribing nobody may consider MAVI idle")
        gate.set()
        self.assertTrue(wait_until(lambda: core.idle))
        self.assertTrue(wait_until(lambda: ui.states[-1] == "idle"))

    def test_recognition_failure_returns_to_idle_and_shows_the_error(self):
        core, ui = make_core()
        core.recorder, core.transcriber = Rec(), Tr(error=MaviError("I couldn't understand that."))
        core.begin_recording(); core.end_recording()
        self.assertTrue(wait_until(lambda: ui.states[-1] == "idle"))
        self.assertIn(("error", "I couldn't understand that."), ui.log)
        self.assertTrue(core.idle)

    def test_unexpected_recognition_exception_returns_to_idle(self):
        core, ui = make_core()
        core.recorder, core.transcriber = Rec(), Tr(error=RuntimeError("boom"))
        core.begin_recording(); core.end_recording()
        self.assertTrue(wait_until(lambda: ui.states[-1] == "idle"))
        self.assertTrue(core.idle)

    def test_release_finalises_exactly_once_even_if_signalled_many_times(self):
        core, ui = make_core()
        rec, tr = Rec(), Tr()
        core.recorder, core.transcriber = rec, tr
        core.handle = lambda text, source="text": [ToolResult(True, "ok")]
        core.begin_recording()
        ts = [threading.Thread(target=core.end_recording) for _ in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertTrue(wait_until(lambda: core.idle))
        self.assertEqual((rec.stops, tr.calls), (1, 1))

    def test_repeated_press_does_not_start_a_second_recording(self):
        core, ui = make_core()
        rec = Rec()
        core.recorder = rec
        for _ in range(5):
            core.begin_recording()
        self.assertEqual(rec.starts, 1)
        self.assertEqual(ui.states.count("listening"), 1)
        core.cancel_recording()

    def test_no_speech_while_the_user_is_recording(self):
        core, ui = make_core()
        said = []
        core.tts = types.SimpleNamespace(say=said.append, stop=lambda: None, speaking=False, close=lambda: None)
        core.recorder = Rec()
        core.begin_recording()
        core.speak("late answer")
        self.assertEqual(said, [])
        core.cancel_recording()
        core.speak("normal answer")
        self.assertEqual(said, ["normal answer"])

    def test_barge_in_stops_speech_before_recording(self):
        core, ui = make_core()
        order = []
        core.tts = types.SimpleNamespace(say=lambda t: None, stop=lambda: order.append("tts.stop"), speaking=True, close=lambda: None)
        core.recorder = Rec(order=order)
        core.begin_recording()
        self.assertEqual(order, ["tts.stop", "recorder.start"])
        core.cancel_recording()

    def test_idle_is_false_while_tts_is_speaking(self):
        core, ui = make_core()
        core.tts = types.SimpleNamespace(speaking=True, stop=lambda: None, close=lambda: None)
        self.assertFalse(core.idle)
        core.tts.speaking = False
        self.assertTrue(core.idle)


# --------------------------------------------------------------------------------------------- speech recognition
class SttRobustness(unittest.TestCase):
    def _fake_sr(self, recognizer):
        return types.SimpleNamespace(Recognizer=recognizer, AudioData=lambda *a: None,
                                     UnknownValueError=type("UnknownValueError", (Exception,), {}),
                                     RequestError=type("RequestError", (Exception,), {}))

    def test_network_timeout_is_set(self):
        from mavi.voice import stt
        seen = {}

        class R:
            def recognize_google(self, audio, language):
                seen["timeout"] = self.operation_timeout
                return "ok"
        with mock.patch.object(stt, "sr", self._fake_sr(R)):
            stt.Transcriber(Config(load=False))._google(b"\x01\x00" * 100)
        self.assertEqual(seen["timeout"], 15)

    def test_socket_timeout_becomes_a_friendly_error_not_a_raw_exception(self):
        from mavi.voice import stt

        class R:
            def recognize_google(self, audio, language):
                raise TimeoutError("timed out")
        with mock.patch.object(stt, "sr", self._fake_sr(R)):
            with self.assertRaises(MaviError) as cm:
                stt.Transcriber(Config(load=False))._google(b"\x01\x00" * 100)
        self.assertIn("unreachable", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
