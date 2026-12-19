# -*- coding: utf-8 -*-
"""Push-to-talk recording and transcription (English / Hindi / Hinglish as far as the engine supports).

Audio is captured ONLY between F8-down and F8-up, directly from sounddevice (no PyAudio needed), and the input
stream is closed the moment recording stops so the microphone is released."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

from ..common import MaviError, log, numpy as np, sounddevice as sd, sr
from .tts import AmplitudeMeter, rms_of

RATE = 16000


class MicRecorder:
    MAX_SECONDS = 30.0

    def __init__(self, meter: Optional[AmplitudeMeter] = None, device: Any = None) -> None:
        self.meter = meter or AmplitudeMeter()
        self.device = device
        self._frames: list = []
        self._stream: Any = None
        self._lock = threading.Lock()
        self._t0 = 0.0
        self.recording = False

    @staticmethod
    def usable() -> tuple[bool, str]:
        if sd is None or np is None:
            return False, "Voice input needs sounddevice and numpy:  pip install sounddevice numpy"
        try:
            if not sd.query_devices(kind="input"):
                return False, "No microphone found. Plug one in and set it as the default input in Windows Sound settings."
        except Exception as exc:
            return False, f"No usable microphone ({type(exc).__name__}). Check Windows Settings > Privacy > Microphone."
        return True, ""

    def start(self) -> None:
        ok, why = self.usable()
        if not ok:
            raise MaviError(why)
        with self._lock:
            if self.recording:
                return
            self._frames = []

            def cb(indata, frames, _t, _status):
                self._frames.append(indata.copy())
                self.meter.push(rms_of(indata.astype("float32") / 32768.0))
                if time.time() - self._t0 > self.MAX_SECONDS:
                    raise sd.CallbackStop

            try:
                self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=1024, callback=cb,
                                              device=self.device)
                self._t0 = time.time()
                self._stream.start()
            except Exception as exc:
                self._stream = None
                raise MaviError("I couldn't open the microphone. Another app may be using it, or Windows blocks desktop "
                                f"apps (Settings > Privacy > Microphone). ({type(exc).__name__})")
            self.recording = True

    def stop(self) -> tuple[bytes, float]:
        """Returns (PCM16 mono bytes, seconds). Always releases the device."""
        with self._lock:
            stream, self._stream = self._stream, None
            self.recording = False
        if stream is not None:
            try:
                stream.stop()
            finally:
                try:
                    stream.close()
                except Exception:
                    pass
        self.meter.reset()
        if not self._frames or np is None:
            return b"", 0.0
        pcm = np.concatenate(self._frames).astype("<i2").tobytes()
        self._frames = []
        return pcm, len(pcm) / 2 / RATE


class Transcriber:
    def __init__(self, cfg: Any) -> None:
        self.cfg = cfg
        self._whisper: Any = None

    def transcribe(self, pcm: bytes, seconds: float) -> str:
        if seconds < 0.3 or not pcm:
            raise MaviError("That was too short - hold F8 while you speak.")
        if np is not None:
            arr = np.frombuffer(pcm, dtype="<i2")
            if float(np.abs(arr).max()) < 200:
                raise MaviError("I heard silence. Check your microphone level and try again.")
        if (self.cfg.stt_engine or "google") == "whisper":
            text = self._whisper_text(pcm)
            if text:
                return text
        return self._google(pcm)

    def _google(self, pcm: bytes) -> str:
        if sr is None:
            raise MaviError("Speech recognition needs the SpeechRecognition package:  pip install SpeechRecognition")
        r = sr.Recognizer()
        r.operation_timeout = 15                       # default None = wait forever on a stalled connection
        audio = sr.AudioData(pcm, RATE, 2)
        langs = [self.cfg.language] + ([self.cfg.language_fallback] if self.cfg.language_fallback and
                                       self.cfg.language_fallback != self.cfg.language else [])
        for lang in langs:
            try:
                return r.recognize_google(audio, language=lang).strip()
            except sr.UnknownValueError:
                continue
            except (sr.RequestError, TimeoutError, OSError):
                raise MaviError("The speech-recognition service is unreachable (it needs internet). Type the command instead, "
                                "or switch the speech engine to 'whisper' in Settings for offline use.")
        raise MaviError("I couldn't understand that. Please try again, or type it.")

    def _whisper_text(self, pcm: bytes) -> str:
        try:
            if self._whisper is None:
                from faster_whisper import WhisperModel          # optional: pip install faster-whisper
                self._whisper = WhisperModel(self.cfg.whisper_model or "tiny", device="cpu", compute_type="int8")
            audio = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768.0
            segments, _ = self._whisper.transcribe(audio, beam_size=1, vad_filter=True)
            return " ".join(s.text.strip() for s in segments).strip()
        except ImportError:
            log.warning("faster-whisper not installed; using Google recognition")
        except Exception as exc:
            log.warning("whisper failed: %s", type(exc).__name__)
        return ""
