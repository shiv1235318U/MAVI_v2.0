# -*- coding: utf-8 -*-
"""Text-to-speech with a REAL audio amplitude signal for the globe.

How the animation is tied to the voice: pyttsx3/SAPI renders each sentence to a WAV file; MAVI then plays that WAV
itself. While playing, the audio callback measures the RMS of every block that is actually sent to the sound card
and publishes it through ``AmplitudeMeter``. The globe reads that meter every frame. Nothing is random.

If the ``sounddevice`` package is unavailable, playback falls back to winsound and the meter is driven by the RMS
envelope of the same WAV samples, advanced by the playback clock (still real samples, slightly less exact timing).
"""
from __future__ import annotations

import asyncio
import math
import os
import queue
import re
import tempfile
import threading
import time
import wave
from typing import Any, Callable, Optional

from ..common import MaviError, comtypes, edge_tts, log, miniaudio, numpy as np, pyttsx3, sounddevice as sd, winsound


# --------------------------------------------------------------------------
# Amplitude plumbing (pure Python, unit-tested)
# --------------------------------------------------------------------------
class AmplitudeMeter:
    """Thread-safe, auto-gain-normalised audio level in [0, 1]. Written by the audio thread, read by the UI."""

    def __init__(self, floor: float = 0.02, decay: float = 0.9985) -> None:
        self._lock = threading.Lock()
        self._raw = 0.0
        self._peak = 0.1
        self.floor, self.decay = floor, decay

    def push(self, rms: float) -> None:
        with self._lock:
            self._raw = max(0.0, float(rms))
            self._peak = max(self._peak * self.decay, self._raw, self.floor * 2)

    def reset(self) -> None:
        with self._lock:
            self._raw = 0.0

    def raw(self) -> float:
        with self._lock:
            return self._raw

    def level(self) -> float:
        with self._lock:
            if self._raw < self.floor * 0.5:
                return 0.0
            return min(1.0, (self._raw / self._peak) ** 0.8)


class LevelSmoother:
    """Fast attack / slower release exponential smoothing, frame-rate independent (no jerky motion)."""

    def __init__(self, attack: float = 0.04, release: float = 0.20) -> None:
        self.attack, self.release, self.value = attack, release, 0.0

    def update(self, target: float, dt: float) -> float:
        tau = self.attack if target > self.value else self.release
        k = 1.0 - math.exp(-max(dt, 1e-4) / tau)
        self.value += (target - self.value) * k
        if abs(self.value) < 1e-3 and target == 0.0:
            self.value = 0.0
        return self.value


def rms_of(block: Any) -> float:
    if np is None or block is None or len(block) == 0:
        return 0.0
    b = np.asarray(block, dtype=np.float32)
    return float(np.sqrt(np.mean(b * b)))


class WavStream:
    """A WAV file read as float32 blocks, reporting the RMS of each block as it is consumed."""

    def __init__(self, path: str) -> None:
        if np is None:
            raise MaviError("Audio playback needs numpy:  pip install numpy")
        with wave.open(path, "rb") as w:
            self.rate, self.channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
        if width == 2:
            data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        elif width == 1:
            data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif width == 4:
            data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
        else:
            raise MaviError(f"Unsupported WAV sample width {width}.")
        self.data = data.reshape(-1, self.channels)
        self.pos = 0

    @property
    def frames(self) -> int:
        return len(self.data)

    @property
    def seconds(self) -> float:
        return self.frames / float(self.rate)

    @property
    def done(self) -> bool:
        return self.pos >= self.frames

    def next_block(self, n: int) -> tuple[Any, float]:
        blk = self.data[self.pos:self.pos + n]
        self.pos += len(blk)
        return blk, rms_of(blk)

    def envelope(self, hop_s: float = 0.03) -> list[float]:
        hop = max(1, int(self.rate * hop_s))
        return [rms_of(self.data[i:i + hop]) for i in range(0, self.frames, hop)]


def split_for_tts(text: str, max_chars: int = 220) -> list[str]:
    parts = re.split(r"(?<=[.!?\u0964])\s+", text.strip())
    out: list[str] = []
    for p in parts:
        while len(p) > max_chars:
            cut = p.rfind(" ", 0, max_chars)
            cut = cut if cut > 40 else max_chars
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            out.append(p)
    return out


# --------------------------------------------------------------------------
# Players
# --------------------------------------------------------------------------
class SoundDevicePlayer:
    name = "sounddevice"

    @staticmethod
    def usable() -> bool:
        if sd is None or np is None:
            return False
        try:
            return bool(sd.query_devices(kind="output"))
        except Exception:
            return False

    def play(self, path: str, meter: AmplitudeMeter, stop: threading.Event) -> None:
        ws = WavStream(path)
        finished = threading.Event()

        def cb(outdata, frames, _time, _status):
            blk, rms = ws.next_block(frames)
            outdata[:len(blk)] = blk
            if len(blk) < frames:
                outdata[len(blk):] = 0
                finished.set()
                raise sd.CallbackStop
            meter.push(rms)

        with sd.OutputStream(samplerate=ws.rate, channels=ws.channels, dtype="float32", blocksize=1024, callback=cb,
                             finished_callback=finished.set):
            while not finished.is_set() and not stop.is_set():
                finished.wait(0.05)
        meter.reset()


class WinsoundPlayer:
    name = "winsound+envelope"

    @staticmethod
    def usable() -> bool:
        return winsound is not None and np is not None

    def play(self, path: str, meter: AmplitudeMeter, stop: threading.Event) -> None:
        ws = WavStream(path)
        env, hop = ws.envelope(0.03), 0.03
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        t0 = time.perf_counter()
        try:
            while not stop.is_set():
                t = time.perf_counter() - t0
                if t >= ws.seconds + 0.05:
                    break
                meter.push(env[min(int(t / hop), len(env) - 1)])
                time.sleep(0.015)
        finally:
            winsound.PlaySound(None, winsound.SND_PURGE)
            meter.reset()


def default_player() -> Any:
    for cls in (SoundDevicePlayer, WinsoundPlayer):
        if cls.usable():
            return cls()
    return None


# --------------------------------------------------------------------------
# Synthesis (pyttsx3 -> WAV)
# --------------------------------------------------------------------------
# --- choosing a WOMAN's voice (MAVI is a girl's name) --------------------------------------------------------------
FEMALE_NAMES = ("heera", "kalpana", "zira", "hazel", "susan", "eva", "linda", "catherine", "sabina", "hedda", "helena", "heather", "samantha",
                "aria", "jenny", "sonia", "natasha", "neerja", "swara", "libby", "emma", "ava", "michelle", "karen", "tessa", "veena", "fiona")
MALE_NAMES = ("david", "mark", "george", "ravi", "james", "richard", "sean", "guy", "hemant", "rishi", "stefan", "pablo", "paul", "ryan", "andrew",
              "brian", "christopher", "eric", "roger", "steffan", "prabhat", "madhur")


def pick_female_voice(voices: Any) -> Optional[str]:
    """Best installed female voice id (prefers Indian English, then US, then UK English), or None if none looks female."""
    best, best_score = None, 0
    for v in voices or []:
        name = (getattr(v, "name", "") or "").lower()
        vid = getattr(v, "id", "") or ""
        gender = str(getattr(v, "gender", "") or "").lower()
        langs = " ".join(str(x) for x in (getattr(v, "languages", None) or [])).lower() + " " + name + " " + vid.lower()
        score = 0
        if "female" in gender:
            score += 100
        elif "male" in gender:
            score -= 100
        if any(n in name or n in vid.lower() for n in FEMALE_NAMES):
            score += 60
        if any(n in name or n in vid.lower() for n in MALE_NAMES):
            score -= 80
        if "en-in" in langs or "en_in" in langs or "india" in name:
            score += 25
        elif "en-us" in langs or "en_us" in langs:
            score += 15
        elif "en-gb" in langs or "en_gb" in langs:
            score += 10
        elif "english" in langs or "en-" in langs:
            score += 5
        elif "hindi" in langs or "hi-in" in langs:
            score += 2
        else:
            score -= 200                                   # a voice for another language would mangle English: never eligible
        if score > best_score:
            best, best_score = vid, score
    return best


_FEMALE_CACHE: dict = {}


def _female_voice_id(engine: Any) -> str:
    if "id" not in _FEMALE_CACHE:
        try:
            _FEMALE_CACHE["id"] = pick_female_voice(engine.getProperty("voices")) or ""
        except Exception:
            _FEMALE_CACHE["id"] = ""
        if not _FEMALE_CACHE["id"]:
            log.warning("no female Windows voice found; using the system default voice")
    return _FEMALE_CACHE["id"]


def pyttsx3_synth(text: str, path: str, rate: int, voice_id: str = "") -> None:
    if pyttsx3 is None:
        raise MaviError("Voice output needs pyttsx3:  pip install pyttsx3")
    if comtypes is not None:
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
    engine = pyttsx3.init()
    try:
        engine.setProperty("rate", rate)
        voice_id = voice_id or _female_voice_id(engine)
        if voice_id:
            engine.setProperty("voice", voice_id)
        engine.save_to_file(text, path)
        engine.runAndWait()
    finally:
        try:
            engine.stop()
        except Exception:
            pass

# --- making the text sound like talking, not reading ---------------------------------------------------------------
_SPEECH_SUBS = [
    (re.compile(r"\be\.g\.", re.I), "for example"), (re.compile(r"\bi\.e\.", re.I), "that is"), (re.compile(r"\bvs\.?(?=\s)", re.I), "versus"),
    (re.compile(r"\bapprox\.", re.I), "approximately"), (re.compile(r"\betc\.", re.I), "and so on"), (re.compile(r"\s&\s"), " and "),
    (re.compile(r"(\d)\s?%"), r"\1 percent"), (re.compile(r"(\d)\s?\u00b0\s?C\b"), r"\1 degrees Celsius"),
    (re.compile(r"(\d)\s?\u00b0\s?F\b"), r"\1 degrees Fahrenheit"), (re.compile(r"\bkm/h\b"), "kilometres per hour"),
    (re.compile(r"\u20b9\s?([\d,.]+)"), r"\1 rupees"), (re.compile(r"\$\s?([\d,.]+)"), r"\1 dollars"),
    (re.compile(r"\s*(?:\u2014|\u2013| - )\s*"), ", "), (re.compile(r"\.{2,}|\u2026"), ", "),
    (re.compile(r"\s*[()\[\]]\s*"), ", "), (re.compile(r"[\"\u201c\u201d]"), ""),
]


def prepare_speech(text: str) -> str:
    """Spoken form of a reply: symbols and abbreviations become words, brackets and dashes become natural pauses."""
    t = text or ""
    for pat, rep in _SPEECH_SUBS:
        t = pat.sub(rep, t)
    t = re.sub(r"(,\s*){2,}", ", ", t)
    t = re.sub(r"\s+([,.;!?])", r"\1", t)
    t = re.sub(r"\s+", " ", t).strip(" ,")
    return t


# --- the natural (online neural) voice: Microsoft's Edge read-aloud voices via the optional ``edge-tts`` package ------
NATURAL_VOICES = [("Neerja - Indian English (female)", "en-IN-NeerjaNeural"), ("Swara - Hindi (female)", "hi-IN-SwaraNeural"),
                  ("Aria - US English (female)", "en-US-AriaNeural"), ("Jenny - US English (female)", "en-US-JennyNeural"),
                  ("Sonia - UK English (female)", "en-GB-SoniaNeural"), ("Natasha - Australian English (female)", "en-AU-NatashaNeural")]
HINDI_VOICE = "hi-IN-SwaraNeural"
DEFAULT_NATURAL_VOICE = "en-IN-NeerjaNeural"
_VOICE_NAME_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}-[A-Za-z]+Neural$")
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")


def choose_natural_voice(text: str, preferred: str = DEFAULT_NATURAL_VOICE) -> str:
    """The configured voice; Hindi (Devanagari) text is spoken by the Hindi voice. Invalid names fall back to the default."""
    voice = preferred if _VOICE_NAME_RE.match(preferred or "") else DEFAULT_NATURAL_VOICE
    letters = [c for c in text if c.isalpha()]
    if letters and sum(1 for c in letters if _DEVANAGARI.match(c)) / len(letters) > 0.3:
        return HINDI_VOICE
    return voice


def edge_rate(speech_rate: int) -> str:
    """MAVI's words-per-minute setting as an Edge rate string ('+0%' at 175 wpm)."""
    pct = max(-40, min(40, round((int(speech_rate) - 175) / 175.0 * 100)))
    return f"{pct:+d}%"


def edge_synth(text: str, path: str, voice: str, rate: str = "+0%", timeout: float = 15.0, edge: Any = None, mini: Any = None) -> None:
    """Render ``text`` with a natural online voice into a WAV file at ``path`` (raises on any failure; the caller falls back)."""
    edge, mini = edge or edge_tts, mini or miniaudio
    if edge is None or mini is None:
        raise MaviError("The natural voice needs two small packages:  pip install edge-tts miniaudio")

    async def run() -> bytes:
        try:
            comm = edge.Communicate(text, voice, rate=rate, connect_timeout=8, receive_timeout=int(timeout))
        except TypeError:                                          # older edge-tts without the timeout options
            comm = edge.Communicate(text, voice, rate=rate)
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                buf += chunk["data"]
        return bytes(buf)

    data = asyncio.run(asyncio.wait_for(run(), timeout))
    if not data:
        raise MaviError("The online voice returned no audio.")
    dec = mini.decode(data, output_format=mini.SampleFormat.SIGNED16, nchannels=1, sample_rate=24000)
    with wave.open(path, "wb") as w:
        w.setnchannels(dec.nchannels)
        w.setsampwidth(2)
        w.setframerate(dec.sample_rate)
        w.writeframes(dec.samples.tobytes())


class VoiceSynth:
    """MAVI's voice. 'natural' (online neural woman's voice) when allowed and reachable, otherwise a FEMALE Windows voice.

    * voice_engine = "offline"  -> never goes online.
    * voice_engine = "natural"  -> the user chose the online voice in Settings (that choice is their consent).
    * voice_engine = "auto"     -> online only after the user said yes once (``consent()`` asks; the answer is remembered).
    The spoken text is sent to Microsoft's online voice service only when the online voice is in use. After a failure the online
    voice is not retried for 90 seconds (no long waits on every sentence while offline)."""
    BACKOFF_S = 90.0

    def __init__(self, cfg: Any, rate_fn: Callable[[], int], consent: Optional[Callable[[], Optional[bool]]] = None,
                 natural: Optional[Callable[..., None]] = None, offline: Optional[Callable[..., None]] = None,
                 clock: Callable[[], float] = time.monotonic, natural_available: Optional[Callable[[], bool]] = None) -> None:
        self.cfg, self.rate_fn, self.consent = cfg, rate_fn, consent
        self._natural = natural or edge_synth
        self._offline = offline or pyttsx3_synth
        self._clock = clock
        self._available = natural_available or (lambda: edge_tts is not None and miniaudio is not None)
        self._down_until = 0.0
        self._asked = False
        self._lock = threading.Lock()
        self.last_engine = ""

    def _online_allowed(self) -> bool:
        engine = getattr(self.cfg, "voice_engine", "auto")
        if engine == "offline" or not self._available() or self._clock() < self._down_until:
            return False
        if engine == "natural":
            return True
        state = getattr(self.cfg, "online_voice_consent", None)
        if state is not None:
            return bool(state)
        with self._lock:
            state = getattr(self.cfg, "online_voice_consent", None)
            if state is None and not self._asked and self.consent is not None:
                self._asked = True
                try:
                    answer = self.consent()
                except Exception:
                    answer = None
                if answer is not None:
                    self.cfg.online_voice_consent = bool(answer)
                    try:
                        self.cfg.save()
                    except Exception:
                        pass
                state = answer
            return bool(state)

    def __call__(self, text: str, path: str) -> None:
        spoken = prepare_speech(text) or text
        if self._online_allowed():
            try:
                voice = choose_natural_voice(spoken, getattr(self.cfg, "voice_name", DEFAULT_NATURAL_VOICE))
                self._natural(spoken, path, voice, edge_rate(self.rate_fn()))
                self.last_engine = "natural"
                return
            except Exception as exc:
                self._down_until = self._clock() + self.BACKOFF_S
                log.info("natural voice unavailable (%s) - using the Windows voice for a while", type(exc).__name__)
        self._offline(spoken, path, self.rate_fn(), getattr(self.cfg, "voice_id", ""))
        self.last_engine = "offline"

    def usable(self) -> bool:
        return pyttsx3 is not None or self._available()


class TTSEngine:
    """Queue-based, non-overlapping, interruptible speech. ``on_speaking(True/False)`` drives the SPEAKING state."""

    def __init__(self, cfg: Any, meter: Optional[AmplitudeMeter] = None, on_speaking: Optional[Callable[[bool], None]] = None,
                 on_error: Optional[Callable[[str], None]] = None, synth: Optional[Callable] = None, player: Any = None,
                 consent: Optional[Callable[[], Optional[bool]]] = None) -> None:
        self.cfg = cfg
        self.meter = meter or AmplitudeMeter()
        self.on_speaking = on_speaking or (lambda _s: None)
        self.on_error = on_error or (lambda _m: None)
        self._custom_synth = synth is not None
        self.rate = cfg.speech_rate
        self.voice = None if synth is not None else VoiceSynth(cfg, lambda: self.rate, consent)
        self.synth = synth or self.voice
        self.player = player if player is not None else default_player()
        self.muted = not cfg.tts_enabled
        self.last_spoken = ""
        self._texts: "queue.Queue[Optional[tuple[int, str]]]" = queue.Queue()
        self._wavs: "queue.Queue[Optional[tuple[int, str]]]" = queue.Queue(maxsize=2)
        self._gen = 0
        self._stop = threading.Event()
        self._busy = 0
        self._lock = threading.Lock()
        self._warned = False
        self._tmp = tempfile.mkdtemp(prefix="mavi_tts_")
        self._threads = [threading.Thread(target=self._synth_loop, name="mavi-tts-synth", daemon=True),
                         threading.Thread(target=self._play_loop, name="mavi-tts-play", daemon=True)]
        for t in self._threads:
            t.start()

    # ---- public
    @property
    def speaking(self) -> bool:
        return self._busy > 0

    def say(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.last_spoken = text
        if self.muted:
            return
        if self.player is None or (not self._custom_synth and not (self.voice and self.voice.usable())):
            if not self._warned:
                self._warned = True
                self.on_error("Voice output is unavailable: install pyttsx3, numpy and sounddevice (see requirements.txt).")
            return
        for chunk in split_for_tts(text):
            with self._lock:
                self._busy += 1
            self._texts.put((self._gen, chunk))

    def stop(self) -> None:
        """Interrupt speech immediately (barge-in) and discard everything queued."""
        with self._lock:
            self._gen += 1
        self._stop.set()
        for q in (self._texts, self._wavs):
            try:
                while True:
                    item = q.get_nowait()
                    if item and q is self._wavs:
                        self._drop(item[1])
                    if item:
                        self._done_one()
            except queue.Empty:
                pass
        self.meter.reset()

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            self.stop()
        self.cfg.tts_enabled = not muted
        self.cfg.save()

    def change_rate(self, delta: int) -> int:
        self.rate = max(100, min(300, self.rate + delta))
        self.cfg.speech_rate = self.rate
        self.cfg.save()
        return self.rate

    def close(self) -> None:
        self.stop()
        self._texts.put(None)
        self._wavs.put(None)

    # ---- internals
    def _done_one(self) -> None:
        with self._lock:
            self._busy = max(0, self._busy - 1)
            idle = self._busy == 0
        if idle:
            self.meter.reset()
            self.on_speaking(False)

    @staticmethod
    def _drop(path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass

    def _synth_loop(self) -> None:
        n = 0
        while True:
            item = self._texts.get()
            if item is None:
                return
            gen, text = item
            if gen != self._gen:             # interrupted while queued: it was counted, so release it
                self._done_one()
                continue
            n += 1
            path = os.path.join(self._tmp, f"s{n}.wav")
            try:
                self.synth(text, path)
                if gen != self._gen:
                    self._drop(path)
                    self._done_one()
                    continue
                if not os.path.isfile(path) or os.path.getsize(path) < 100:
                    raise MaviError("The voice engine produced no audio (is a Windows voice installed?).")
                self._wavs.put((gen, path))
            except Exception as exc:
                log.warning("TTS synth failed: %s", type(exc).__name__)
                self._done_one()
                if not self._warned:
                    self._warned = True
                    self.on_error(f"Text-to-speech problem ({type(exc).__name__}). Check that a Windows voice is installed.")

    def _play_loop(self) -> None:
        while True:
            item = self._wavs.get()
            if item is None:
                return
            gen, path = item
            try:
                if gen == self._gen:
                    self._stop.clear()
                    self.on_speaking(True)
                    self.player.play(path, self.meter, self._stop)
            except Exception as exc:
                log.warning("TTS playback failed: %s", type(exc).__name__)
                if not self._warned:
                    self._warned = True
                    self.on_error(f"Audio playback problem ({type(exc).__name__}). Check your default output device.")
            finally:
                self._drop(path)
                self._done_one()
