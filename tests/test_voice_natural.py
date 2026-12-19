# -*- coding: utf-8 -*-
"""MAVI's voice: a woman's voice, natural flow, safe fallbacks.

No network is used: the online voice (edge-tts) and its MP3 decoder (miniaudio) are replaced by fakes that follow their real APIs
(signatures were checked against edge-tts 7.3 and miniaudio). What cannot be tested here: how the real voices SOUND, and Microsoft's
online service itself - that needs a listen on your PC.
"""
import array
import os
import tempfile
import time
import types
import unittest
import wave

from tests.helpers import TMP  # noqa: F401  (isolates the data dir)
from mavi.common import Config, MaviError
from mavi.voice.tts import (TTSEngine, VoiceSynth, choose_natural_voice, edge_rate, edge_synth, pick_female_voice, prepare_speech,
                            DEFAULT_NATURAL_VOICE, HINDI_VOICE)


def V(id_, name, gender=None, langs=None):
    return types.SimpleNamespace(id=id_, name=name, gender=gender, languages=langs or [])


ZIRA = V(r"HKLM\...\Tokens\TTS_MS_EN-US_ZIRA_11.0", "Microsoft Zira Desktop - English (United States)")
HEERA = V(r"HKLM\...\Tokens\TTS_MS_EN-IN_HEERA_11.0", "Microsoft Heera Desktop - English (India)")
HAZEL = V(r"HKLM\...\Tokens\TTS_MS_EN-GB_HAZEL_11.0", "Microsoft Hazel Desktop - English (Great Britain)")
DAVID = V(r"HKLM\...\Tokens\TTS_MS_EN-US_DAVID_11.0", "Microsoft David Desktop - English (United States)")
RAVI = V(r"HKLM\...\Tokens\TTS_MS_EN-IN_RAVI_11.0", "Microsoft Ravi Desktop - English (India)")
HELENA = V(r"HKLM\...\Tokens\TTS_MS_ES-ES_HELENA_11.0", "Microsoft Helena Desktop - Spanish (Spain)")


class FemaleVoiceChoice(unittest.TestCase):
    def test_prefers_a_woman_over_the_default_male_voice(self):
        self.assertEqual(pick_female_voice([DAVID, ZIRA]), ZIRA.id)

    def test_preference_order_indian_then_us_then_uk(self):
        self.assertEqual(pick_female_voice([DAVID, ZIRA, HAZEL, HEERA]), HEERA.id)
        self.assertEqual(pick_female_voice([HAZEL, ZIRA]), ZIRA.id)
        self.assertEqual(pick_female_voice([HAZEL]), HAZEL.id)

    def test_uses_the_gender_flag_when_the_name_is_unknown(self):
        mystery = V("x1", "Voice Alpha - English (United States)", gender="VoiceGenderFemale")
        male = V("x2", "Voice Beta - English (United States)", gender="VoiceGenderMale")
        self.assertEqual(pick_female_voice([male, mystery]), "x1")

    def test_never_picks_a_male_or_a_wrong_language_voice(self):
        self.assertIsNone(pick_female_voice([DAVID, RAVI]))
        self.assertIsNone(pick_female_voice([DAVID, HELENA]), "a Spanish voice would mangle English")
        self.assertIsNone(pick_female_voice([]))
        self.assertIsNone(pick_female_voice(None))


class SpeechText(unittest.TestCase):
    def test_symbols_and_abbreviations_become_words(self):
        cases = {"It's 25°C & sunny": "It's 25 degrees Celsius and sunny", "Sales rose 12% vs. last year": "Sales rose 12 percent versus last year",
                 "Pay ₹500 or $5": "Pay 500 rupees or 5 dollars", "Use e.g. tea": "Use for example tea", "Fast: 80 km/h": "Fast: 80 kilometres per hour"}
        for src, want in cases.items():
            self.assertEqual(prepare_speech(src), want, src)

    def test_brackets_dashes_and_ellipses_become_pauses(self):
        self.assertEqual(prepare_speech("He's 75 (born in 1950) - a long career..."), "He's 75, born in 1950, a long career")
        self.assertEqual(prepare_speech('She said "hello"'), "She said hello")

    def test_plain_sentences_are_untouched_and_empty_is_safe(self):
        self.assertEqual(prepare_speech("Narendra Modi is the Prime Minister."), "Narendra Modi is the Prime Minister.")
        self.assertEqual(prepare_speech(""), "")
        self.assertEqual(prepare_speech(None), "")


class VoiceNameAndRate(unittest.TestCase):
    def test_default_and_configured_voice(self):
        self.assertEqual(choose_natural_voice("Hello there"), DEFAULT_NATURAL_VOICE)
        self.assertEqual(choose_natural_voice("Hello", "en-US-AriaNeural"), "en-US-AriaNeural")

    def test_hindi_text_gets_the_hindi_voice_but_roman_hinglish_does_not(self):
        self.assertEqual(choose_natural_voice("नमस्ते, आप कैसे हैं?"), HINDI_VOICE)
        self.assertEqual(choose_natural_voice("aap kaise hain"), DEFAULT_NATURAL_VOICE)
        self.assertEqual(choose_natural_voice("मैं देखती हूँ, okay"), HINDI_VOICE)
        self.assertEqual(choose_natural_voice("Okay so मैं"), DEFAULT_NATURAL_VOICE, "mostly Latin text stays with the English voice")

    def test_invalid_voice_names_cannot_be_injected(self):
        for bad in ("", "x", "en-IN-Neerja; rm -rf /", "../../etc/passwd", None):
            self.assertEqual(choose_natural_voice("hi", bad), DEFAULT_NATURAL_VOICE)

    def test_rate_mapping_is_clamped(self):
        self.assertEqual((edge_rate(175), edge_rate(200), edge_rate(150)), ("+0%", "+14%", "-14%"))
        self.assertEqual((edge_rate(100), edge_rate(300)), ("-40%", "+40%"))


def fake_edge(chunks=None, delay=0.0, seen=None, old_api=False):
    class Communicate:
        def __init__(self, text, voice, **kw):
            if old_api and "connect_timeout" in kw:
                raise TypeError("unexpected keyword")
            if seen is not None:
                seen.update(text=text, voice=voice, **kw)

        async def stream(self):
            import asyncio
            for c in (chunks if chunks is not None else [{"type": "WordBoundary"}, {"type": "audio", "data": b"mp3-1"}, {"type": "audio", "data": b"mp3-2"}]):
                if delay:
                    await asyncio.sleep(delay)
                yield c
    return types.SimpleNamespace(Communicate=Communicate)


def fake_mini(seen=None):
    def decode(data, output_format=None, nchannels=2, sample_rate=44100, **kw):
        if seen is not None:
            seen.update(data=data, nchannels=nchannels, sample_rate=sample_rate)
        return types.SimpleNamespace(nchannels=nchannels, sample_rate=sample_rate, samples=array.array("h", [0, 1000, -1000, 500] * 600))
    return types.SimpleNamespace(decode=decode, SampleFormat=types.SimpleNamespace(SIGNED16=2))


class EdgeSynth(unittest.TestCase):
    def path(self):
        return os.path.join(tempfile.mkdtemp(), "o.wav")

    def test_writes_a_valid_wav_from_the_online_audio(self):
        seen, mseen, p = {}, {}, self.path()
        edge_synth("Hello", p, "en-IN-NeerjaNeural", "+5%", edge=fake_edge(seen=seen), mini=fake_mini(mseen))
        self.assertEqual((seen["text"], seen["voice"], seen["rate"]), ("Hello", "en-IN-NeerjaNeural", "+5%"))
        self.assertEqual(mseen["data"], b"mp3-1mp3-2", "only audio chunks are collected, in order")
        with wave.open(p) as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()), (1, 2, 24000, 2400))

    def test_older_edge_tts_without_timeout_options_still_works(self):
        p = self.path()
        edge_synth("Hi", p, "en-IN-NeerjaNeural", edge=fake_edge(old_api=True), mini=fake_mini())
        self.assertGreater(os.path.getsize(p), 100)

    def test_no_audio_or_missing_packages_raise_instead_of_producing_silence(self):
        with self.assertRaises(MaviError):
            edge_synth("Hi", self.path(), "en-IN-NeerjaNeural", edge=fake_edge(chunks=[{"type": "WordBoundary"}]), mini=fake_mini())
        with mock_missing():
            with self.assertRaises(MaviError) as cm:
                edge_synth("Hi", self.path(), "en-IN-NeerjaNeural")
        self.assertIn("pip install edge-tts miniaudio", str(cm.exception))

    def test_a_stalled_connection_times_out_quickly(self):
        t0 = time.time()
        with self.assertRaises(Exception):
            edge_synth("Hi", self.path(), "en-IN-NeerjaNeural", timeout=0.3, edge=fake_edge(delay=2.0), mini=fake_mini())
        self.assertLess(time.time() - t0, 1.5)


class mock_missing:
    def __enter__(self):
        import mavi.voice.tts as t
        self.t, self.old = t, (t.edge_tts, t.miniaudio)
        t.edge_tts = t.miniaudio = None

    def __exit__(self, *a):
        self.t.edge_tts, self.t.miniaudio = self.old


class Chain(unittest.TestCase):
    def make(self, engine="auto", consent=None, natural=None, available=True, rate=172, **cfgkw):
        cfg = Config(load=False)
        cfg.voice_engine, cfg.voice_name = engine, "en-IN-NeerjaNeural"
        cfg.online_voice_consent = cfg.__dict__.get("online_voice_consent") if False else cfgkw.pop("online_voice_consent", None)
        saved = []
        cfg.save = lambda: saved.append(cfg.online_voice_consent)
        self.calls, self.now = [], [1000.0]
        def online(text, path, voice, rate_str):
            self.calls.append(("natural", text, voice, rate_str))
            if natural:
                raise natural
        def offline(text, path, rate, voice_id):
            self.calls.append(("offline", text, rate, voice_id))
        vs = VoiceSynth(cfg, lambda: rate, consent=consent, natural=online, offline=offline, clock=lambda: self.now[0],
                        natural_available=lambda: available)
        return vs, cfg, saved

    def test_offline_engine_never_goes_online(self):
        vs, _, _ = self.make("offline", online_voice_consent=True)         # even if consent was given earlier
        vs("Hello", "p")
        self.assertEqual([c[0] for c in self.calls], ["offline"])
        self.assertEqual(vs.last_engine, "offline")

    def test_natural_engine_is_the_users_own_choice_and_needs_no_question(self):
        asked = []
        vs, _, _ = self.make("natural", consent=lambda: asked.append(1) or False)
        vs("Hello there", "p")
        self.assertEqual(self.calls[0][:3], ("natural", "Hello there", "en-IN-NeerjaNeural"))
        self.assertEqual((asked, vs.last_engine), ([], "natural"))

    def test_auto_asks_once_remembers_yes_and_uses_the_online_voice(self):
        asked = []
        vs, cfg, saved = self.make("auto", consent=lambda: asked.append(1) or True)
        vs("one", "p"); vs("two", "p")
        self.assertEqual((len(asked), cfg.online_voice_consent, saved), (1, True, [True]))
        self.assertEqual([c[0] for c in self.calls], ["natural", "natural"])

    def test_auto_no_means_the_offline_voice_and_never_asks_again(self):
        asked = []
        vs, cfg, _ = self.make("auto", consent=lambda: asked.append(1) or False)
        vs("one", "p"); vs("two", "p")
        self.assertEqual((len(asked), cfg.online_voice_consent), (1, False))
        self.assertEqual([c[0] for c in self.calls], ["offline", "offline"])

    def test_auto_without_a_way_to_ask_or_a_failing_prompt_stays_offline_and_unsaved(self):
        vs, cfg, saved = self.make("auto", consent=None)
        vs("x", "p")
        self.assertEqual((self.calls[0][0], cfg.online_voice_consent, saved), ("offline", None, []))
        def boom():
            raise RuntimeError("dialog failed")
        vs, cfg, saved = self.make("auto", consent=boom)
        vs("x", "p")
        self.assertEqual((self.calls[0][0], cfg.online_voice_consent, saved), ("offline", None, []))

    def test_online_failure_falls_back_to_the_windows_voice_with_a_backoff(self):
        vs, _, _ = self.make("natural", natural=ConnectionError("offline"))
        vs("one", "p")
        self.assertEqual([c[0] for c in self.calls], ["natural", "offline"])
        vs("two", "p")                                                # within 90 s: no new online attempt
        self.assertEqual([c[0] for c in self.calls], ["natural", "offline", "offline"])
        self.now[0] += VoiceSynth.BACKOFF_S + 1
        vs("three", "p")                                              # later: tries the online voice again
        self.assertEqual(self.calls[-2][0], "natural")

    def test_missing_packages_mean_offline_and_no_prompt(self):
        asked = []
        vs, _, _ = self.make("auto", consent=lambda: asked.append(1) or True, available=False)
        vs("x", "p")
        self.assertEqual(([c[0] for c in self.calls], asked), (["offline"], []))

    def test_text_is_prepared_the_rate_is_mapped_and_hindi_switches_voice(self):
        vs, _, _ = self.make("natural", rate=200)
        vs("It's 25°C (warm) & sunny", "p")
        self.assertEqual(self.calls[0][1:], ("It's 25 degrees Celsius, warm, and sunny", "en-IN-NeerjaNeural", "+14%"))
        vs("नमस्ते, कैसे हैं आप?", "p")
        self.assertEqual(self.calls[1][2], HINDI_VOICE)

    def test_offline_gets_the_rate_and_the_users_voice_override(self):
        vs, cfg, _ = self.make("offline", rate=160)
        cfg.voice_id = "MY_VOICE"
        vs("hi", "p")
        self.assertEqual(self.calls[0], ("offline", "hi", 160, "MY_VOICE"))


class EngineIntegration(unittest.TestCase):
    def test_engine_builds_the_voice_chain_unless_a_custom_synth_is_given(self):
        cfg = Config(load=False)
        e = TTSEngine(cfg, player=object(), consent=lambda: False)
        self.assertIsInstance(e.voice, VoiceSynth)
        self.assertIs(e.synth, e.voice)
        e.close()
        e2 = TTSEngine(cfg, player=object(), synth=lambda t, p: None)
        self.assertIsNone(e2.voice)
        e2.close()

    def test_changing_speech_rate_reaches_the_voice(self):
        cfg = Config(load=False)
        cfg.save = lambda: None
        e = TTSEngine(cfg, player=object())
        e.change_rate(+20)
        self.assertEqual(e.voice.rate_fn(), e.rate)
        e.close()

    def test_defaults_describe_a_woman_with_a_calm_pace(self):
        c = Config(load=False)
        self.assertEqual((c.voice_engine, c.voice_name, c.speech_rate), ("auto", "en-IN-NeerjaNeural", 172))
        self.assertIsNone(c.online_voice_consent)
        for k in ("voice_engine", "voice_name", "online_voice_consent", "memory_enabled", "memory_days", "overlay_captions"):
            self.assertIn(k, Config.PERSISTED)


if __name__ == "__main__":
    unittest.main()
