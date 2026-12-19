import math
import os
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
import wave
from unittest import mock

from tests.helpers import FakeAI, TMP
from mavi.common import Config, MaviError, numpy as np
from mavi.ui.scene import GlobeScene, STATES
from mavi.voice.hotkey import PushToTalkMachine, parse_combo
from mavi.voice.tts import AmplitudeMeter, LevelSmoother, TTSEngine, WavStream, split_for_tts
from mavi.textutil import speakable


def write_wav(path, amp, seconds=0.6, rate=22050, freq=220.0):
    n = int(rate * seconds)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(32767 * amp * math.sin(2 * math.pi * freq * i / rate))) for i in range(n)))


class BlockPlayer:
    """Plays a WAV through the SAME WavStream/meter path as SoundDevicePlayer's audio callback, just without a sound card."""
    name = "test"

    def __init__(self):
        self.peaks, self.played = [], []

    def play(self, path, meter, stop):
        ws = WavStream(path)
        seen = []
        while not ws.done and not stop.is_set():
            _, rms = ws.next_block(1024)
            meter.push(rms)
            seen.append(meter.level())
            time.sleep(0.001)
        self.peaks.append(max(seen) if seen else 0)
        self.played.append(path)
        meter.reset()


@unittest.skipIf(np is None, "numpy needed")
class AudioSync(unittest.TestCase):
    def test_wav_rms_matches_signal_amplitude(self):
        for amp in (0.1, 0.4, 0.8):
            p = os.path.join(TMP, f"a{amp}.wav"); write_wav(p, amp)
            ws = WavStream(p)
            rms = [ws.next_block(1024)[1] for _ in range(8)]
            self.assertAlmostEqual(sum(rms) / len(rms), amp / math.sqrt(2), delta=0.02)

    def test_louder_speech_gives_higher_meter_level_and_bigger_globe(self):
        quiet, loud = os.path.join(TMP, "q.wav"), os.path.join(TMP, "l.wav")
        write_wav(quiet, 0.05); write_wav(loud, 0.7)
        meter = AmplitudeMeter()
        raw = {}
        for name, path in (("quiet", quiet), ("loud", loud)):
            ws = WavStream(path); vals = []
            while not ws.done:
                _, r = ws.next_block(1024); meter.push(r); vals.append(meter.raw())
            raw[name] = max(vals)
        self.assertGreater(raw["loud"], raw["quiet"] * 8)
        sizes = {}
        for lv in (0.0, 0.25, 0.5, 0.75, 1.0):
            sc = GlobeScene(); sc.set_state("speaking")
            for _ in range(60):
                sc.step(1 / 30, lv)
            sizes[lv] = sc.frame().scale
        ordered = [sizes[k] for k in sorted(sizes)]
        self.assertEqual(ordered, sorted(ordered))                           # monotonic: stronger audio -> larger globe
        self.assertGreater(sizes[1.0] - sizes[0.0], 0.15)

    def test_meter_normalises_and_silence_is_zero(self):
        m = AmplitudeMeter()
        self.assertEqual(m.level(), 0.0)
        m.push(0.5); self.assertGreater(m.level(), 0.8)
        m.push(0.0); self.assertEqual(m.level(), 0.0)

    def test_smoother_is_smooth_and_returns_to_idle(self):
        s = LevelSmoother()
        prev, deltas = 0.0, []
        for i in range(30):                                   # sudden loud sound
            v = s.update(1.0, 1 / 30); deltas.append(abs(v - prev)); prev = v
        self.assertGreater(s.value, 0.9)
        self.assertLess(max(deltas), 0.6)                    # no single-frame jump to full scale
        for _ in range(90):
            s.update(0.0, 1 / 30)
        self.assertEqual(s.value, 0.0)

    def test_globe_returns_smoothly_to_idle_after_speech(self):
        sc = GlobeScene(); sc.set_state("speaking")
        for _ in range(60): sc.step(1 / 30, 1.0)
        big = sc.frame().scale
        sc.set_state("idle")
        scales = []
        for _ in range(120):
            sc.step(1 / 30, 0.0); scales.append(sc.frame().scale)
        self.assertLess(scales[-1], 1.03)
        self.assertGreater(big, 1.12)
        self.assertLess(max(abs(a - b) for a, b in zip(scales, scales[1:])), 0.05)

    def test_state_parameters_follow_the_spec(self):
        self.assertGreater(STATES["listening"]["glow"], STATES["idle"]["glow"])
        self.assertGreater(STATES["listening"]["act"], STATES["idle"]["act"])
        self.assertGreater(STATES["thinking"]["rot"], STATES["listening"]["rot"] > 0 and STATES["idle"]["rot"])
        self.assertGreater(STATES["thinking"]["pspeed"], STATES["idle"]["pspeed"] * 3)

    def test_idle_speed_is_slow_and_thinking_is_fast(self):
        a, b = GlobeScene(), GlobeScene()
        a.set_state("idle"); b.set_state("thinking")
        for _ in range(90):
            a.step(1 / 30, 0); b.step(1 / 30, 0)
        self.assertGreater(b.rot, a.rot * 5)

    def test_tts_queue_orders_and_never_overlaps(self):
        player = BlockPlayer()
        order, states = [], []
        def synth(text, path):
            order.append(text); write_wav(path, 0.3, 0.12)
        cfg = Config(load=False)
        eng = TTSEngine(cfg, AmplitudeMeter(), on_speaking=states.append, synth=synth, player=player)
        eng.say("First sentence. Second sentence. Third one!")
        deadline = time.time() + 5
        while time.time() < deadline and (eng.speaking or len(player.played) < 3):
            time.sleep(0.02)
        self.assertEqual(order, ["First sentence.", "Second sentence.", "Third one!"])
        self.assertEqual(len(player.played), 3)
        self.assertEqual(states[0], True)
        self.assertEqual(states[-1], False)
        self.assertEqual(states.count(False), 1)                 # one SPEAKING session for the whole queue
        eng.close()

    def test_barge_in_interrupts_playback_and_clears_queue(self):
        started = threading.Event()
        class Slow:
            def play(self, path, meter, stop):
                started.set(); t0 = time.time()
                while not stop.is_set() and time.time() - t0 < 5: time.sleep(0.01)
                meter.reset()
        eng = TTSEngine(Config(load=False), AmplitudeMeter(), synth=lambda t, p: write_wav(p, 0.3, 0.1), player=Slow())
        eng.say("One. Two. Three. Four.")
        self.assertTrue(started.wait(3))
        t0 = time.time(); eng.stop()
        deadline = time.time() + 2
        while eng.speaking and time.time() < deadline: time.sleep(0.01)
        self.assertFalse(eng.speaking)
        self.assertLess(time.time() - t0, 1.5)
        eng.close()

    def test_muted_engine_stays_silent_but_remembers_text(self):
        cfg = Config(load=False); cfg.tts_enabled = False
        eng = TTSEngine(cfg, synth=lambda t, p: None, player=BlockPlayer())
        eng.say("hello there")
        self.assertEqual(eng.last_spoken, "hello there")
        self.assertFalse(eng.speaking)

    def test_split_and_speakable(self):
        self.assertEqual(split_for_tts("Hi there. How are you?"), ["Hi there.", "How are you?"])
        self.assertLessEqual(max(len(x) for x in split_for_tts("word " * 200)), 220)
        out = speakable("**Bold** `code` [site](http://x.com) 😀\n```py\nprint(1)\n```")
        for bad in ("**", "`", "http", "print(1)", "😀"):
            self.assertNotIn(bad, out)


class Hotkeys(unittest.TestCase):
    F8 = 0x77

    def setUp(self):
        self.t = [0.0]
        self.m = PushToTalkMachine(["f8", "ctrl+alt+space"], max_hold=5, clock=lambda: self.t[0])

    def test_hold_and_release(self):
        self.assertEqual(self.m.on_key("down", self.F8, frozenset()), "start")
        self.assertIsNone(self.m.on_key("down", self.F8, frozenset()))        # auto-repeat ignored: no duplicate starts
        self.assertIsNone(self.m.on_key("down", self.F8, frozenset()))
        self.assertEqual(self.m.on_key("up", self.F8, frozenset()), "stop")
        self.assertIsNone(self.m.on_key("up", self.F8, frozenset()))

    def test_other_keys_ignored(self):
        self.assertIsNone(self.m.on_key("down", 0x41, frozenset()))
        self.assertIsNone(self.m.on_key("up", 0x41, frozenset()))

    def test_fallback_combo_and_modifier_release(self):
        self.assertEqual(self.m.on_key("down", 0x20, frozenset({"ctrl", "alt"})), "start")
        self.assertEqual(self.m.on_key("up", 0x11, frozenset({"alt"})), "stop")        # ctrl released first
        self.assertIsNone(self.m.on_key("down", 0x20, frozenset({"ctrl"})))            # alt missing: no start

    def test_stuck_key_watchdog_and_max_hold(self):
        self.m.on_key("down", self.F8, frozenset())
        self.assertIsNone(self.m.check_stuck(lambda k: True))
        self.assertEqual(self.m.check_stuck(lambda k: False), "stop")                  # key-up never arrived
        self.m.on_key("down", self.F8, frozenset()); self.t[0] = 6.0
        self.assertEqual(self.m.check_stuck(lambda k: True), "stop")                   # held too long
        self.assertEqual(self.m.on_key("down", self.F8, frozenset()), "start")         # recovers

    def test_parse_combo(self):
        self.assertEqual(parse_combo("F8"), (frozenset(), 0x77))
        self.assertEqual(parse_combo("Ctrl+Alt+Space"), (frozenset({"ctrl", "alt"}), 0x20))
        for bad in ("", "ctrl+", "hyper+f1", "f99"):
            with self.assertRaises(ValueError):
                parse_combo(bad)


class CorePushToTalk(unittest.TestCase):
    def test_release_transcribes_thinks_and_answers(self):
        from tests.helpers import make_core
        core, ui = make_core()
        class Rec:
            recording = False
            def start(self): self.recording = True
            def stop(self): self.recording = False; return b"\x01\x00" * 8000, 1.0
        class Tr:
            def transcribe(self, pcm, secs): return "what is 6 times 7"
        spoken = []
        core.recorder, core.transcriber = Rec(), Tr()
        core.speak = spoken.append
        core.begin_recording()
        self.assertEqual(ui.states[-1], "listening")
        core.begin_recording()                                    # duplicate start is ignored
        self.assertEqual(ui.states.count("listening"), 1)
        core.end_recording()
        deadline = time.time() + 5
        while time.time() < deadline and not spoken: time.sleep(0.02)
        self.assertEqual(spoken, ["42"])
        self.assertIn("thinking", ui.states)
        self.assertEqual(ui.states[-1], "idle")

    def test_microphone_failure_is_reported_not_raised(self):
        from tests.helpers import make_core
        core, ui = make_core()
        class Bad:
            def start(self): raise MaviError("No microphone found.")
        core.recorder = Bad()
        core.begin_recording()
        self.assertIn(("error", "No microphone found."), ui.log)
        self.assertEqual(ui.states[-1], "idle")

    def test_stt_error_messages(self):
        from mavi.voice.stt import Transcriber
        t = Transcriber(Config(load=False))
        with self.assertRaises(MaviError) as cm: t.transcribe(b"", 0.1)
        self.assertIn("too short", str(cm.exception))
        if np is not None:
            with self.assertRaises(MaviError) as cm: t.transcribe(b"\x00\x00" * 16000, 1.0)
            self.assertIn("silence", str(cm.exception))

    def test_stt_tries_hindi_after_english(self):
        from mavi.voice import stt as stt_mod
        langs = []
        class R:
            def recognize_google(self, audio, language):
                langs.append(language)
                if language == "en-IN": raise stt_mod.sr.UnknownValueError()
                return "  YouTube kholo "
        fake = types.SimpleNamespace(Recognizer=R, AudioData=lambda *a: None, UnknownValueError=type("U", (Exception,), {}), RequestError=type("E", (Exception,), {}))
        fake.UnknownValueError = type("UnknownValueError", (Exception,), {})
        class R2(R):
            def recognize_google(self, audio, language):
                langs.append(language)
                if language == "en-IN": raise fake.UnknownValueError()
                return "  YouTube kholo "
        fake.Recognizer = R2
        with mock.patch.object(stt_mod, "sr", fake):
            out = stt_mod.Transcriber(Config(load=False))._google(b"\x01\x00" * 100)
        self.assertEqual((out, langs), ("YouTube kholo", ["en-IN", "hi-IN"]))


class Autostart(unittest.TestCase):
    def test_registry_value_and_default_off(self):
        from mavi import autostart
        store = {}
        class Key:
            def __enter__(s): return s
            def __exit__(s, *a): return False
        fake = types.SimpleNamespace(HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, REG_SZ=1,
                                     OpenKey=lambda *a: Key(), SetValueEx=lambda k, n, r, t, v: store.__setitem__(n, v),
                                     DeleteValue=lambda k, n: store.pop(n) if n in store else (_ for _ in ()).throw(FileNotFoundError()),
                                     QueryValueEx=lambda k, n: (store[n], 1) if n in store else (_ for _ in ()).throw(OSError()))
        with mock.patch.object(autostart, "IS_WINDOWS", True), mock.patch.object(autostart, "winreg", fake):
            self.assertFalse(autostart.is_enabled())                      # disabled by default
            autostart.set_enabled(True, launcher="C:/MAVI/mavi_app.py")
            self.assertTrue(autostart.is_enabled())
            self.assertIn("--background", store["MAVI"])
            self.assertIn("mavi_app.py", store["MAVI"])
            autostart.set_enabled(False)
            self.assertFalse(autostart.is_enabled())
            autostart.set_enabled(False)                                  # idempotent


class SingleInstanceTest(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "uses the POSIX lock fallback")
    def test_second_instance_is_refused_until_release(self):
        from mavi.singleton import SingleInstance
        name = f"MAVI-TEST-{os.getpid()}"
        a, b = SingleInstance(name), SingleInstance(name)
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        a.release()
        self.assertTrue(SingleInstance(name).acquire())


if __name__ == "__main__":
    unittest.main()
