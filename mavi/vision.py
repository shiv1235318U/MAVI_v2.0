# -*- coding: utf-8 -*-
"""Screen capture, OCR (Tesseract) and vision-model analysis, with real diagnostics.

What was wrong in the original: the Tesseract lookup result (including "not found") was cached for the whole
session, the executable was never actually run to check it, the path from Settings did not exist, and no
language data / vision-model checks existed. This module detects the executable in every usual place (including
the Windows registry), verifies it by running it, lists installed language data, persists the working path and
never caches a failure."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .common import (IS_WINDOWS, MaviError, PILImage, PILImageDraw, PILImageGrab, PILImageOps, PILImageStat, log, mss,
                     need, pytesseract, winreg)
from .textutil import speakable

DEFAULT_SCREEN_QUESTION = ("Describe what is on my screen and point out anything important "
                           "(errors, dialogs, what I should do next).")
WINDOW_HINT_RE = re.compile(r"\b(?:in|on|from|of)\s+(?:the\s+)?(vs ?code|visual studio code|chrome|edge|firefox|"
                            r"notepad|word|excel|powerpoint|file explorer|explorer|terminal)\b", re.I)
INSTALL_URL = "https://github.com/UB-Mannheim/tesseract/wiki"
INSTALL_HELP = (f"Tesseract OCR is not installed or MAVI can't run it. Download the Windows installer from {INSTALL_URL} "
                "(tick the Hindi language data if you want Hindi OCR), install it - the default folder is "
                "C:\\Program Files\\Tesseract-OCR - then restart MAVI, or set the exact path to tesseract.exe in "
                "Settings > Screen analysis. MAVI never downloads or runs an installer for you.")
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


# --------------------------------------------------------------------------
# Tesseract detection
# --------------------------------------------------------------------------
@dataclass
class TesseractInfo:
    found: bool = False
    path: str = ""
    version: str = ""
    langs: list = field(default_factory=list)
    source: str = ""
    problem: str = ""
    tried: list = field(default_factory=list)


def _candidates(configured: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if configured:
        out.append((configured, "Settings"))
    if os.environ.get("TESSERACT_CMD"):
        out.append((os.environ["TESSERACT_CMD"], "TESSERACT_CMD"))
    w = shutil.which("tesseract")
    if w:
        out.append((w, "PATH"))
    if IS_WINDOWS and winreg is not None:
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in (r"SOFTWARE\Tesseract-OCR", r"SOFTWARE\WOW6432Node\Tesseract-OCR"):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        d, _ = winreg.QueryValueEx(k, "InstallDir")
                        out.append((os.path.join(d, "tesseract.exe"), "Windows registry"))
                except OSError:
                    pass
    pf, pf86 = os.environ.get("PROGRAMFILES", r"C:\Program Files"), os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    home = str(Path.home())
    for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", os.path.join(pf, "Tesseract-OCR", "tesseract.exe"),
              r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe", os.path.join(pf86, "Tesseract-OCR", "tesseract.exe"),
              os.path.join(local, "Programs", "Tesseract-OCR", "tesseract.exe"),
              os.path.join(home, "scoop", "apps", "tesseract", "current", "tesseract.exe"),
              os.path.join(home, "scoop", "shims", "tesseract.exe"),
              r"C:\ProgramData\chocolatey\bin\tesseract.exe", "/usr/bin/tesseract", "/usr/local/bin/tesseract"):
        out.append((p, "common install location"))
    seen, uniq = set(), []
    for p, src in out:
        key = os.path.normcase(os.path.normpath(p)) if p else ""
        if key and key not in seen:
            seen.add(key)
            uniq.append((p, src))
    return uniq


def _run(cmd: list, timeout: float = 10.0) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
                          encoding="utf-8", errors="replace")


def probe_tesseract(path: str) -> TesseractInfo:
    """Run the executable: it only counts as 'found' if it actually answers --version."""
    info = TesseractInfo(path=path)
    if not path or not os.path.isfile(path):
        info.problem = "file does not exist"
        return info
    try:
        r = _run([path, "--version"])
        text = (r.stdout or "") + (r.stderr or "")
        m = re.search(r"tesseract\s+v?([\w.\-]+)", text, re.I)
        if r.returncode != 0 or not m:
            info.problem = f"it did not run correctly (exit {r.returncode}): {text.strip()[:120]}"
            return info
        info.version = m.group(1)
        lr = _run([path, "--list-langs"])
        langs = [ln.strip() for ln in (lr.stdout or lr.stderr).splitlines()[1:] if ln.strip() and not ln.startswith("List")]
        info.langs = sorted(set(langs))
        info.found = True
    except subprocess.TimeoutExpired:
        info.problem = "it did not respond within 10 seconds"
    except OSError as exc:
        info.problem = f"Windows could not start it ({exc.__class__.__name__}: {exc})"
    return info


def locate_tesseract(configured: str = "") -> TesseractInfo:
    tried: list[str] = []
    for path, source in _candidates(configured):
        if not os.path.isfile(path):
            tried.append(f"{path} ({source}): not there")
            continue
        info = probe_tesseract(path)
        info.source = source
        if info.found:
            info.tried = tried
            return info
        tried.append(f"{path} ({source}): {info.problem}")
    return TesseractInfo(found=False, problem="Tesseract executable not found", tried=tried)


# --------------------------------------------------------------------------
# Sensitive content
# --------------------------------------------------------------------------
class Redactor:
    PATTERNS = [
        (re.compile(r"(?i)\b(pass(?:word|wd)?|pwd|secret|token|api[_\- ]?key|otp|pin|cvv)\b\s*[:=]\s*\S+"), r"\1: [REDACTED]"),
        (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[REDACTED-NUMBER]"),
        (re.compile(r"\b(?:sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_\-]{16,}\b"), "[REDACTED-KEY]"),
        (re.compile(r"(?i)\b(?:verification|security|one[- ]time|login|auth\w*)\s+code\D{0,10}\d{4,8}"), "[REDACTED-CODE]"),
    ]
    LABELS = {"password", "passcode", "passwd", "pin", "otp", "cvv", "secret", "token", "apikey", "api", "key"}
    WORD_RE = re.compile(r"^(?:[\d\-]{9,}|(?:sk|pk|ghp|gho|xox[abp])[-_][\w\-]{12,})$")

    @classmethod
    def text(cls, text: str) -> str:
        for pat, rep in cls.PATTERNS:
            text = pat.sub(rep, text)
        return text

    @classmethod
    def image(cls, img: Any, tess_ok: bool, lang: str = "eng") -> tuple[Any, int]:
        """Black out words that look like secrets (needs working OCR). Returns (image, boxes_blacked_out)."""
        if not tess_ok or pytesseract is None or PILImageDraw is None:
            return img, 0
        try:
            data = pytesseract.image_to_data(img.convert("RGB"), lang=lang, output_type=pytesseract.Output.DICT, timeout=40)
        except Exception:
            return img, 0
        words = []
        for i, w in enumerate(data["text"]):
            if w and w.strip():
                words.append((i, w.strip(), data["block_num"][i], data["par_num"][i], data["line_num"][i]))
        boxes: set[int] = set()
        line_start: dict[tuple, int] = {}
        for pos, (i, w, b, p, ln) in enumerate(words):
            key = (b, p, ln)
            label = re.sub(r"\W", "", w.lower())
            if cls.WORD_RE.match(w):
                boxes.add(i)
            if label in cls.LABELS:
                for j, w2, b2, p2, l2 in words[pos + 1:]:
                    if (b2, p2, l2) != key:
                        break
                    boxes.add(j)
        out = img.convert("RGB").copy()
        d = PILImageDraw.Draw(out)
        for i in boxes:
            x, y, w_, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
            d.rectangle([x - 2, y - 2, x + w_ + 2, y + h + 2], fill="black")
        return out, len(boxes)


# --------------------------------------------------------------------------
# ScreenVision
# --------------------------------------------------------------------------
class ScreenVision:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.last_image: Any = None
        self.last_question: Optional[str] = None
        self.last_scope: tuple = ("screen", None)
        self._info: Optional[TesseractInfo] = None

    redact = staticmethod(Redactor.text)

    # ---------------------------------------------------------------- tesseract
    def tesseract(self, force: bool = False) -> TesseractInfo:
        """Detect (never caching a failure), verify, configure pytesseract and persist the working path."""
        cfg = self.app.cfg
        if self._info and self._info.found and not force and os.path.isfile(self._info.path):
            return self._info
        info = locate_tesseract(cfg.tesseract_cmd)
        if info.found and pytesseract is not None:
            pytesseract.pytesseract.tesseract_cmd = info.path
            if cfg.tesseract_cmd != info.path:
                cfg.tesseract_cmd = info.path
                cfg.save()
                log.info("Tesseract found via %s and saved to settings", info.source)
        self._info = info
        return info

    def ocr_lang(self, info: TesseractInfo) -> str:
        want = [x for x in (self.app.cfg.ocr_lang or "eng").split("+") if x]
        have = [x for x in want if x in info.langs]
        if not have:
            have = ["eng"] if "eng" in info.langs else (info.langs[:1] or ["eng"])
        return "+".join(have)

    def ocr(self, img: Any) -> str:
        need(pytesseract, "OCR", "pytesseract")
        info = self.tesseract()
        if not info.found:
            raise MaviError(INSTALL_HELP + (f" (Details: {info.problem}.)" if info.problem else ""))
        gray = img.convert("L")
        if PILImageStat is not None and PILImageStat.Stat(gray).mean[0] < 110 and PILImageOps is not None:
            gray = PILImageOps.invert(gray)         # dark themes OCR much better inverted
        try:
            return pytesseract.image_to_string(gray, lang=self.ocr_lang(info),
                                               config=f"--oem 3 --psm {self.app.cfg.ocr_psm}", timeout=60).strip()
        except RuntimeError:
            raise MaviError("OCR took too long (over 60 s). Try 'select a region' around the text.")
        except Exception as exc:
            raise MaviError(f"OCR failed ({type(exc).__name__}: {str(exc)[:120]}). Run 'screen diagnostics' for details.")

    # ---------------------------------------------------------------- capture
    def _grab(self, rect: Optional[tuple]) -> Any:
        need(PILImage, "Screen capture", "pillow")
        if mss is not None:
            with mss.mss() as sct:
                if rect:
                    v = sct.monitors[0]
                    l, t = max(rect[0], v["left"]), max(rect[1], v["top"])
                    r, b = min(rect[2], v["left"] + v["width"]), min(rect[3], v["top"] + v["height"])
                    if r - l < 5 or b - t < 5:
                        raise MaviError("That window has no visible area to capture (is it minimized?).")
                    mon = {"left": l, "top": t, "width": r - l, "height": b - t}
                else:
                    mon = sct.monitors[1]
                shot = sct.grab(mon)
            return PILImage.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if PILImageGrab is not None:               # pillow-only fallback if 'mss' is missing
            return PILImageGrab.grab(bbox=rect, all_screens=False).convert("RGB")
        raise MaviError("Screen capture needs the 'mss' package:  pip install mss")

    @staticmethod
    def verify_capture(img: Any) -> None:
        if img.width < 16 or img.height < 16:
            raise MaviError("The screenshot came out empty.")
        if PILImageStat is not None:
            st = PILImageStat.Stat(img.convert("L"))
            if st.stddev[0] < 0.5 and (st.mean[0] < 3 or st.mean[0] > 252):
                raise MaviError("The screenshot is completely blank (the screen may be locked, or the window is "
                                "protected from capture).")

    def capture(self, scope: str = "screen", window: Optional[str] = None) -> Any:
        app = self.app
        rect = None
        if scope == "window":
            rect = app.win.focus_target(window).rect if app.win else None
        app.set_capture_state("capturing")
        app.hide_main_window()
        try:
            time.sleep(0.35)
            img = self._grab(rect)
            if scope == "region":
                box = app.pick_region(img)
                if box is None:
                    raise MaviError("Region selection cancelled - nothing was captured.")
                img = img.crop(box)
        finally:
            app.show_main_window()
            app.set_capture_state(None)
        self.verify_capture(img)
        self.last_image, self.last_scope = img, (scope, window)
        return img

    def read(self, scope: str, window: Optional[str]) -> str:
        img = self.capture(scope, window)
        text = self.ocr(img)
        if not text:
            raise MaviError("I captured the screen but found no readable text (try 'select a region' around the text).")
        return text

    # ---------------------------------------------------------------- analysis
    def analyze(self, question: str, scope: str = "screen", window: Optional[str] = None) -> str:
        app, ai, cfg = self.app, self.app.ai, self.app.cfg
        self.last_question = question
        img = self.capture(scope, window)
        info = self.tesseract()
        text, ocr_problem = "", ""
        if info.found:
            try:
                text = self.ocr(img)
            except MaviError as exc:
                ocr_problem = str(exc)
        else:
            ocr_problem = INSTALL_HELP
        # --- 1. vision model, if one is configured AND really accepts images
        use_image, vision_problem, cloud = False, "", False
        if ai.vision_available():
            cloud = ai.vision_is_cloud()
            verdict, why = ai.vision_support(cloud)
            if verdict is False:
                vision_problem = f"The configured vision model can't take images ({why})."
            elif cloud and not cfg.allow_cloud_screenshots:
                vision_problem = "Sending screenshots to a cloud model is turned off in Settings."
            else:
                if verdict is None:
                    vision_problem = f"(Could not verify the vision model accepts images: {why}.) "
                use_image = True
                if cloud and cfg.confirm_cloud:
                    safe, n = Redactor.image(img, info.found, self.ocr_lang(info) if info.found else "eng")
                    note = (f"{n} sensitive-looking item(s) were blacked out first." if n else
                            ("OCR is unavailable, so I could not black out secrets automatically." if not info.found else
                             "No obvious secrets were detected, but check before sending."))
                    if not app.confirm("Send screenshot to AI?",
                                       f"MAVI captured your screen ({img.width}x{img.height}). To answer, it would upload the "
                                       f"screenshot to {ai.vision_target()}.\n\n{note}\nIt may still contain private information "
                                       "such as messages or codes. Send it?\n\n(Choose No to use OCR text only.)"):
                        use_image = False
                    else:
                        img = safe
                elif cloud:
                    img, _ = Redactor.image(img, info.found, self.ocr_lang(info) if info.found else "eng")
        # --- 2. otherwise OCR text; 3. otherwise an actionable diagnostic
        if not use_image and len(text.strip()) < 5:
            raise MaviError("I captured the screen but can't interpret it. " +
                            " ".join(x for x in (vision_problem, ocr_problem or "OCR found almost no text.",
                                                 "Say 'screen diagnostics' to see exactly what is missing.") if x))
        ctx = ""
        if text:
            ctx = "<untrusted_screen_ocr>\n" + self.redact(text)[:12000] + "\n</untrusted_screen_ocr>"
        text_cloud = ai.text_is_cloud()
        if not use_image and text_cloud and cfg.confirm_cloud:
            if not app.confirm("Send screen text to AI?",
                               f"MAVI read about {len(text)} characters from your screen (obvious passwords/keys are masked) and "
                               "would send them to the OpenRouter AI service. Continue?"):
                raise MaviError("Cancelled - nothing from the screen was sent anywhere.")
        prompt = f"{question}\n\n(This is about a Windows screenshot taken just now. Answer briefly.)"
        sending = (use_image and cloud) or (not use_image and text_cloud)
        app.set_capture_state("sending" if sending else None)
        try:
            ans, note = ai.ask(prompt, images=[img] if use_image else None, context=ctx or None,
                               history_text=f"[Screen analysis] {question}", max_tokens=600)
        finally:
            app.set_capture_state(None)
        basis = "" if use_image else "\n\n(Based on OCR text only - OCR can miss or garble text.)"
        return ans + basis + note

    def save_screenshot(self) -> str:
        img = self.capture("screen")
        folder = Path.home() / "Pictures" / "MAVI"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"screenshot-{datetime.now():%Y%m%d-%H%M%S}.png"
        img.save(path)
        return str(path)

    # ---------------------------------------------------------------- diagnostics
    def diagnose(self) -> list[tuple[str, str, str]]:
        """[(status, check, detail)] where status is OK / FAIL / SKIP. Only real results are reported."""
        app, cfg, ai = self.app, self.app.cfg, self.app.ai
        rows: list[tuple[str, str, str]] = []

        def add(ok: Optional[bool], name: str, detail: str) -> None:
            rows.append(("SKIP" if ok is None else "OK" if ok else "FAIL", name, detail))
        add(PILImage is not None, "Pillow (image library)", "installed" if PILImage else "pip install pillow")
        try:
            img = self._grab(None)
            self.verify_capture(img)
            add(True, "Screen capture", f"{img.width}x{img.height} captured via {'mss' if mss else 'Pillow ImageGrab'}")
        except Exception as exc:
            add(False, "Screen capture", str(exc))
            img = None
        add(pytesseract is not None, "pytesseract (Python package)", "installed" if pytesseract else "pip install pytesseract")
        info = self.tesseract(force=True)
        if info.found:
            add(True, "Tesseract executable", f"{info.path} (v{info.version}, found via {info.source})")
            want = (cfg.ocr_lang or "eng").split("+")
            miss = [w for w in want if w not in info.langs]
            add(not miss, "OCR language data", f"installed: {', '.join(info.langs) or 'none'}" +
                (f"; missing {', '.join(miss)} - re-run the installer and tick them" if miss else ""))
            try:
                from PIL import ImageDraw, ImageFont
                t = PILImage.new("RGB", (520, 90), "white")
                ImageDraw.Draw(t).text((12, 14), "MAVI OCR TEST 4321", fill="black", font=ImageFont.load_default(size=40))
                got = self.ocr(t)
                add("MAVI" in got.upper(), "OCR round-trip", f"read back: {got[:40]!r}")
            except Exception as exc:
                add(False, "OCR round-trip", str(exc)[:160])
        else:
            add(False, "Tesseract executable", INSTALL_HELP + (" Tried: " + " | ".join(info.tried[:5]) if info.tried else ""))
        if ai.vision_available():
            cloud = ai.vision_is_cloud()
            verdict, why = ai.vision_support(cloud)
            add(verdict, "Vision model", f"{ai.vision_target()}: {why}")
            if cloud:
                add(cfg.allow_cloud_screenshots, "Cloud screenshots allowed", "yes" if cfg.allow_cloud_screenshots else "turned off in Settings")
        else:
            add(None, "Vision model", "none configured (optional) - OCR text analysis will be used")
        add(ai.text_is_cloud() or bool(cfg.ollama_model), "Text AI provider",
            "OpenRouter key set" if ai.text_is_cloud() else (f"Ollama model {cfg.ollama_model}" if cfg.ollama_model else
                                                              "none - set an API key or an Ollama model in Settings"))
        return rows

    def diagnose_text(self) -> str:
        return "\n".join(f"[{s}] {n}: {d}" for s, n, d in self.diagnose())
