# -*- coding: utf-8 -*-
"""Settings dialog (tabs). Secrets: the API key is only kept in memory unless the user opts in to Windows
Credential Manager; it is never written to settings.json."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from .. import autostart
from ..common import MaviError, keyring
from ..voice.tts import NATURAL_VOICES
from ..voice.hotkey import parse_combo


def _form(parent: QWidget) -> QFormLayout:
    f = QFormLayout(parent)
    return f


class SettingsDialog(QDialog):
    def __init__(self, core: Any, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.core, self.cfg = core, core.cfg
        self.setWindowTitle("MAVI settings")
        self.resize(560, 520)
        tabs = QTabWidget()
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        c = self.cfg

        # ---- general
        w = QWidget(); f = _form(w)
        self.voice_on = QCheckBox("Speak answers aloud"); self.voice_on.setChecked(c.tts_enabled)
        self.rate = QSpinBox(); self.rate.setRange(100, 300); self.rate.setValue(c.speech_rate)
        self.engine = QComboBox()
        for label, key in (("Auto - natural online voice if I allow it, else a Windows woman's voice", "auto"),
                           ("Natural online voice (text is sent to Microsoft)", "natural"), ("Offline Windows voice only", "offline")):
            self.engine.addItem(label, key)
        self.engine.setCurrentIndex(max(0, self.engine.findData(c.voice_engine)))
        self.voice_name = QComboBox()
        for label, key in NATURAL_VOICES:
            self.voice_name.addItem(label, key)
        self.voice_name.setCurrentIndex(max(0, self.voice_name.findData(c.voice_name)))
        self.test_voice = QPushButton("Test voice")
        self.test_voice.clicked.connect(self._test_voice)
        self.mem_on = QCheckBox("Remember our conversations (kept only on this PC)"); self.mem_on.setChecked(c.memory_enabled)
        self.mem_days = QSpinBox(); self.mem_days.setRange(7, 3650); self.mem_days.setSuffix(" days"); self.mem_days.setValue(c.memory_days)
        self.mem_sum = QCheckBox("Summarize old conversations (sends them to your AI provider once)"); self.mem_sum.setChecked(c.memory_summarize)
        self.captions = QCheckBox("Show captions under the floating orbit"); self.captions.setChecked(c.overlay_captions)
        self.lang = QLineEdit(c.language); self.lang_fb = QLineEdit(c.language_fallback)
        self.stt = QComboBox(); self.stt.addItems(["google", "whisper"]); self.stt.setCurrentText(c.stt_engine)
        self.overlay = QCheckBox("Show the floating mini-orbit while talking"); self.overlay.setChecked(c.overlay_enabled)
        self.gesture_enabled = QCheckBox("Enable orb pinch control automatically (uses webcam)"); self.gesture_enabled.setChecked(c.gesture_enabled)
        self.gesture_enabled.setToolTip("When enabled, MAVI starts hand tracking after launch so two-hand pinching can expand or shrink the orb. Turn this off to keep the webcam inactive.")
        self.start_hidden = QCheckBox("Start hidden in the tray"); self.start_hidden.setChecked(c.start_hidden)
        self.autostart = QCheckBox("Start MAVI when I sign in to Windows (off by default)")
        self.autostart.setChecked(autostart.is_enabled())
        self.fps = QSpinBox(); self.fps.setRange(10, 60); self.fps.setValue(c.globe_fps)
        self.quality = QComboBox(); self.quality.addItems(["auto", "ultra", "performance"]); self.quality.setCurrentText(c.globe_quality)
        self.quality.setToolTip("auto: as sharp as your PC can keep smooth. ultra: always full resolution (4K). performance: low-res, lightest.")
        self.orbit_size = QSpinBox(); self.orbit_size.setRange(96, 480); self.orbit_size.setSuffix(" px"); self.orbit_size.setValue(c.overlay_size)
        for label, wd in (("Voice", self.voice_on), ("Voice engine", self.engine), ("Natural voice", self.voice_name), ("", self.test_voice), ("Speech rate", self.rate), ("Speech language", self.lang),
                          ("Fallback language", self.lang_fb), ("Speech recognition", self.stt), ("Globe frame rate", self.fps), ("Globe sharpness (restart)", self.quality), ("Floating orbit size (restart)", self.orbit_size),
                          ("", self.overlay), ("", self.captions), ("Gesture control", self.gesture_enabled), ("Memory", self.mem_on), ("Remember for", self.mem_days), ("", self.mem_sum), ("", self.start_hidden), ("", self.autostart)):
            f.addRow(label, wd)
        tabs.addTab(w, "General")

        # ---- hotkeys
        w = QWidget(); f = _form(w)
        self.ptt = QLineEdit(c.ptt_key); self.ptt_fb = QLineEdit(c.ptt_fallback_key)
        self.swallow = QCheckBox("Hide the key from other apps while it is used for talking"); self.swallow.setChecked(c.swallow_ptt)
        f.addRow("Push-to-talk key", self.ptt); f.addRow("Fallback key", self.ptt_fb); f.addRow("", self.swallow)
        f.addRow(QLabel("Examples: f8, f9, ctrl+alt+space. Changes apply after restarting MAVI."))
        tabs.addTab(w, "Hotkeys")

        # ---- AI
        w = QWidget(); f = _form(w)
        self.key = QLineEdit(); self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("set" if c.api_key else "OpenRouter API key (not shown)")
        self.remember = QCheckBox("Remember in Windows Credential Manager"); self.remember.setEnabled(keyring is not None)
        self.remember.setChecked(c.remember_key)
        self.model = QLineEdit(c.openrouter_model); self.vision_model = QLineEdit(c.vision_model)
        self.ollama = QLineEdit(c.ollama_model); self.ollama_v = QLineEdit(c.ollama_vision_model)
        self.planner = QCheckBox("Let the AI plan unusual requests (tools are still validated)"); self.planner.setChecked(c.planner_use_llm)
        for label, wd in (("API key", self.key), ("", self.remember), ("Text model", self.model), ("Vision model (cloud)", self.vision_model),
                          ("Ollama text model", self.ollama), ("Ollama vision model", self.ollama_v), ("", self.planner)):
            f.addRow(label, wd)
        tabs.addTab(w, "AI")

        # ---- screen
        w = QWidget(); f = _form(w)
        self.tess = QLineEdit(c.tesseract_cmd)
        b = QPushButton("Browse..."); b.clicked.connect(self._browse)
        row = QHBoxLayout(); row.addWidget(self.tess); row.addWidget(b)
        self.ocr_lang = QLineEdit(c.ocr_lang)
        self.cloud_shots = QCheckBox("Allow sending screenshots to a cloud vision model"); self.cloud_shots.setChecked(c.allow_cloud_screenshots)
        self.confirm_cloud = QCheckBox("Always ask before sending screen content to the cloud"); self.confirm_cloud.setChecked(c.confirm_cloud)
        run = QPushButton("Detect / run diagnostics"); run.clicked.connect(self._diag)
        self.diag = QPlainTextEdit(); self.diag.setReadOnly(True); self.diag.setMinimumHeight(150)
        f.addRow("Tesseract path", row); f.addRow("OCR languages (e.g. eng+hin)", self.ocr_lang)
        f.addRow("", self.cloud_shots); f.addRow("", self.confirm_cloud); f.addRow("", run); f.addRow(self.diag)
        tabs.addTab(w, "Screen")

        # ---- safety & social
        w = QWidget(); f = _form(w)
        self.trust_follow = QCheckBox("Follow/unfollow without asking (not recommended)"); self.trust_follow.setChecked(c.trust_follow)
        self.trusted = QLineEdit(", ".join(c.trusted_recipients)); self.trusted.setPlaceholderText("usernames MAVI may message without asking")
        self.gap = QSpinBox(); self.gap.setRange(3, 120); self.gap.setValue(c.social_min_gap_s)
        self.cap = QSpinBox(); self.cap.setRange(1, 50); self.cap.setValue(c.social_daily_limit)
        self.channel = QComboBox(); self.channel.addItems(["chrome", "msedge", "chromium"]); self.channel.setCurrentText(c.browser_channel)
        self.own_only = QCheckBox("Use my own browser for EVERYTHING (never start MAVI's automation browser)")
        self.own_only.setChecked(c.own_browser_only)
        self.own_only.setToolTip("On: Instagram, WhatsApp Web and YouTube open in your own signed-in browser. MAVI can open pages but "
                                 "cannot click buttons there, so follow/unfollow/send are handed to you. "
                                 "Off: MAVI uses its separate automation browser for those.")
        self.yt_own = QCheckBox("Play YouTube in my own Chrome (signed in as me)"); self.yt_own.setChecked(c.youtube_in_own_browser)
        self.yt_own.setToolTip("Off = MAVI's separate automation browser. Google does not allow signing in to it.")
        self.chrome_profile = QLineEdit(c.chrome_profile); self.chrome_profile.setPlaceholderText("blank = Chrome's last used profile, or e.g. Profile 1")
        self.sms = QComboBox(); self.sms.addItems(["", "twilio"]); self.sms.setCurrentText(c.sms_provider)
        self.root = QLineEdit(c.projects_root); self.root.setPlaceholderText("blank = your real Desktop")
        self.extra = QLineEdit(", ".join(c.extra_allowed_dirs))
        for label, wd in (("", self.trust_follow), ("Trusted message recipients", self.trusted), ("Seconds between social actions", self.gap),
                          ("Max follow/message actions per day", self.cap), ("", self.own_only), ("", self.yt_own), ("Chrome profile folder", self.chrome_profile), ("Automation browser", self.channel), ("SMS provider", self.sms),
                          ("Projects folder", self.root), ("Extra approved folders", self.extra)):
            f.addRow(label, wd)
        tabs.addTab(w, "Safety & services")

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._save); bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Locate tesseract.exe", "", "tesseract (tesseract.exe);;All files (*)")
        if path:
            self.tess.setText(path)

    def _diag(self) -> None:
        self.cfg.tesseract_cmd = self.tess.text().strip()
        self.diag.setPlainText("Running checks...")
        self.diag.repaint()
        try:
            self.diag.setPlainText(self.core.vision.diagnose_text())
        except Exception as exc:
            self.diag.setPlainText(f"Diagnostics failed: {type(exc).__name__}: {exc}")

    def _apply_voice_fields(self) -> None:
        c = self.cfg
        c.voice_engine, c.voice_name, c.speech_rate = self.engine.currentData(), self.voice_name.currentData(), self.rate.value()
        if c.voice_engine == "natural":
            c.online_voice_consent = True                         # choosing the online voice here IS the consent
        elif c.voice_engine == "offline":
            c.online_voice_consent = False

    def _test_voice(self) -> None:
        """Speaks a sample with the voice settings as they are in this dialog right now (restored if the dialog is cancelled)."""
        c = self.cfg
        if not hasattr(self, "_voice_backup"):
            self._voice_backup = (c.voice_engine, c.voice_name, c.speech_rate, c.online_voice_consent)
        self._apply_voice_fields()
        tts = self.core.tts
        if tts is None:
            return
        tts.rate, tts.muted = c.speech_rate, False
        tts.stop()
        tts.say("Hi, I'm Mavi. This is how I sound. How can I help you today?")

    def reject(self) -> None:
        if hasattr(self, "_voice_backup"):
            c = self.cfg
            c.voice_engine, c.voice_name, c.speech_rate, c.online_voice_consent = self._voice_backup
            if self.core.tts:
                self.core.tts.rate = c.speech_rate
                self.core.tts.muted = not c.tts_enabled
        super().reject()

    def _hotkeys_valid(self) -> bool:
        for label, edit, optional in (("Push-to-talk key", self.ptt, False), ("Fallback key", self.ptt_fb, True)):
            spec = edit.text().strip()
            if not spec and optional:
                continue
            try:
                parse_combo(spec)
            except ValueError as exc:
                QMessageBox.warning(self, "MAVI settings", f"{label}: {exc}.\nExamples: f8, f9, ctrl+alt+space.")
                edit.setFocus()
                return False
        return True

    def _save(self) -> None:
        if not self._hotkeys_valid():
            return
        c = self.cfg
        c.tts_enabled, c.speech_rate = self.voice_on.isChecked(), self.rate.value()
        self._apply_voice_fields()
        c.memory_enabled, c.memory_days, c.memory_summarize = self.mem_on.isChecked(), self.mem_days.value(), self.mem_sum.isChecked()
        c.overlay_captions = self.captions.isChecked()
        if self.core.memory is not None:
            self.core.memory.enabled, self.core.memory.retention_days = c.memory_enabled, c.memory_days
        c.language, c.language_fallback, c.stt_engine = self.lang.text().strip() or "en-IN", self.lang_fb.text().strip(), self.stt.currentText()
        c.overlay_enabled, c.start_hidden, c.globe_fps = self.overlay.isChecked(), self.start_hidden.isChecked(), self.fps.value()
        c.gesture_enabled = self.gesture_enabled.isChecked()
        c.globe_quality, c.overlay_size = self.quality.currentText(), self.orbit_size.value()
        c.youtube_in_own_browser, c.chrome_profile = self.yt_own.isChecked(), self.chrome_profile.text().strip()
        c.own_browser_only = self.own_only.isChecked()
        c.ptt_key, c.ptt_fallback_key, c.swallow_ptt = self.ptt.text().strip().lower() or "f8", self.ptt_fb.text().strip().lower(), self.swallow.isChecked()
        c.openrouter_model, c.vision_model = self.model.text().strip() or "openrouter/auto", self.vision_model.text().strip()
        c.ollama_model, c.ollama_vision_model = self.ollama.text().strip(), self.ollama_v.text().strip()
        c.planner_use_llm = self.planner.isChecked()
        if self.key.text().strip():
            c.set_api_key(self.key.text(), self.remember.isChecked())
        c.tesseract_cmd, c.ocr_lang = self.tess.text().strip(), self.ocr_lang.text().strip() or "eng"
        c.allow_cloud_screenshots, c.confirm_cloud = self.cloud_shots.isChecked(), self.confirm_cloud.isChecked()
        c.trust_follow = self.trust_follow.isChecked()
        c.trusted_recipients = [x.strip().lstrip("@") for x in self.trusted.text().split(",") if x.strip()]
        c.social_min_gap_s, c.social_daily_limit = self.gap.value(), self.cap.value()
        self.core.limiter.min_gap, self.core.limiter.cap = float(c.social_min_gap_s), int(c.social_daily_limit)
        c.browser_channel, c.sms_provider = self.channel.currentText(), self.sms.currentText()
        c.projects_root = self.root.text().strip()
        c.extra_allowed_dirs = [x.strip() for x in self.extra.text().split(",") if x.strip()]
        c.save()
        if self.core.tts:
            self.core.tts.rate = c.speech_rate
            self.core.tts.muted = not c.tts_enabled
        try:
            autostart.set_enabled(self.autostart.isChecked())
        except MaviError:
            pass
        self.core.vision.tesseract(force=True)
        self.accept()
