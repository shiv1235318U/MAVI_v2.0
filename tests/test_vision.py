import os
import shutil
import unittest
from unittest import mock

from PIL import Image, ImageDraw, ImageFont

from tests.helpers import FakeAI, FakeUI, TMP
from mavi import vision
from mavi.common import Config, MaviError
from mavi.vision import Redactor, ScreenVision, locate_tesseract, probe_tesseract

HAVE_TESS = shutil.which("tesseract") is not None


def text_image(lines, size=(900, 260)):
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.load_default(size=34)
    for i, t in enumerate(lines):
        d.text((20, 15 + i * 55), t, fill="black", font=f)
    return img


class App:
    def __init__(self, ai):
        self.cfg = Config(load=False)
        self.ai = ai
        self.win = None
        self.ui = FakeUI()
        self.states = []

    def set_capture_state(self, s): self.states.append(s)
    def hide_main_window(self): pass
    def show_main_window(self): pass
    def pick_region(self, img): return (0, 0, 300, 100)
    def confirm(self, t, m): return self.ui.confirm(t, m)


@unittest.skipUnless(HAVE_TESS, "tesseract binary not installed in this environment")
class OcrWithRealTesseract(unittest.TestCase):
    def setUp(self):
        self.app = App(FakeAI("It is an error dialog."))
        self.v = ScreenVision(self.app)
        self.v._grab = lambda rect: text_image(["TypeError: A() got multiple", "values for argument name"])

    def test_detects_verifies_and_persists_path(self):
        self.app.cfg.tesseract_cmd = "/definitely/not/here/tesseract"       # wrong saved path must not break detection
        info = self.v.tesseract(force=True)
        self.assertTrue(info.found)
        self.assertIn("eng", info.langs)
        self.assertEqual(self.app.cfg.tesseract_cmd, info.path)             # corrected path persisted

    def test_failure_is_never_cached(self):
        with mock.patch.object(vision, "_candidates", return_value=[]):
            self.assertFalse(self.v.tesseract(force=True).found)
        self.assertTrue(self.v.tesseract(force=True).found)                 # works again as soon as it exists

    def test_not_installed_message_is_actionable(self):
        with mock.patch.object(vision, "_candidates", return_value=[]):
            with self.assertRaises(MaviError) as cm:
                self.v.ocr(text_image(["hello"]))
        msg = str(cm.exception)
        self.assertIn("github.com/UB-Mannheim/tesseract/wiki", msg)
        self.assertIn("Program Files\\Tesseract-OCR", msg)
        self.assertIn("Settings", msg)

    def test_broken_executable_is_rejected_by_probe(self):
        fake = os.path.join(TMP, "tesseract_fake")
        with open(fake, "w") as fh:
            fh.write("#!/bin/sh\nexit 3\n")
        os.chmod(fake, 0o755)
        self.assertFalse(probe_tesseract(fake).found)
        self.assertFalse(probe_tesseract(os.path.join(TMP, "missing")).found)

    def test_ocr_reads_text(self):
        text = self.v.read("screen", None)
        self.assertIn("TypeError", text)

    def test_diagnostics_report_real_results(self):
        rows = {n: (s, d) for s, n, d in self.v.diagnose()}
        self.assertEqual(rows["Tesseract executable"][0], "OK")
        self.assertEqual(rows["OCR language data"][0], "OK")
        self.assertEqual(rows["OCR round-trip"][0], "OK")
        self.assertEqual(rows["Vision model"][0], "SKIP")

    def test_redactor_blacks_out_secret_words(self):
        img = text_image(["password: hunter22secret", "card 4111111111111111 ok"])
        out, n = Redactor.image(img, True)
        self.assertGreaterEqual(n, 2)
        px = out.convert("L")
        dark = sum(1 for x in range(20, 400) for y in range(15, 60) if px.getpixel((x, y)) < 20)
        self.assertGreater(dark, 500)                                        # a black box now covers the secret

    def test_text_only_path_sends_untrusted_ocr_text_with_masked_secrets(self):
        self.v._grab = lambda rect: text_image(["Error: password: hunter22secret failed"])
        self.app.ui.answers.append(True)
        ans = self.v.analyze("What is this error?")
        call = self.app.ai.calls[0]
        self.assertIn("<untrusted_screen_ocr>", call["context"])
        self.assertNotIn("hunter22secret", call["context"])
        self.assertIsNone(call["images"])
        self.assertIn("OCR text only", ans)
        self.assertEqual(self.app.ui.prompts[0][0], "Send screen text to AI?")

    def test_declining_sends_nothing(self):
        with self.assertRaises(MaviError):
            self.v.analyze("explain")
        self.assertEqual(self.app.ai.calls, [])


class VisionModelSelection(unittest.TestCase):
    def setUp(self):
        self.img = text_image(["some window text here"])

    def make(self, **ai_kw):
        app = App(FakeAI("It is a code editor.", **ai_kw))
        v = ScreenVision(app)
        v._grab = lambda rect: self.img
        return app, v

    def test_vision_model_is_preferred_and_gets_a_redacted_image_after_consent(self):
        app, v = self.make(vision=True, vision_ok=True)
        app.ui.answers.append(True)
        with mock.patch.object(vision, "locate_tesseract", return_value=vision.TesseractInfo()):
            ans = v.analyze("what is on screen")
        self.assertIsNotNone(app.ai.calls[0]["images"])
        self.assertIn("screenshot", app.ui.prompts[0][1])
        self.assertNotIn("OCR text only", ans)

    def test_model_without_image_support_is_not_used_for_images(self):
        app, v = self.make(vision=True, vision_ok=False)
        app.ui.answers.append(True)
        info = vision.TesseractInfo(found=True, path="x", langs=["eng"])
        with mock.patch.object(v, "tesseract", return_value=info), mock.patch.object(v, "ocr", return_value="Traceback: boom in module main"):
            v.analyze("explain")
        self.assertIsNone(app.ai.calls[0]["images"])
        self.assertIn("boom", app.ai.calls[0]["context"])

    def test_cloud_screenshots_disabled_in_settings(self):
        app, v = self.make(vision=True, vision_ok=True)
        app.cfg.allow_cloud_screenshots = False
        info = vision.TesseractInfo(found=True, path="x", langs=["eng"])
        app.ui.answers.append(True)
        with mock.patch.object(v, "tesseract", return_value=info), mock.patch.object(v, "ocr", return_value="some visible text here"):
            v.analyze("explain")
        self.assertIsNone(app.ai.calls[0]["images"])

    def test_neither_available_gives_actionable_diagnostic(self):
        app, v = self.make(vision=False)
        with mock.patch.object(vision, "locate_tesseract", return_value=vision.TesseractInfo(problem="not found")):
            with self.assertRaises(MaviError) as cm:
                v.analyze("explain")
        self.assertIn("screen diagnostics", str(cm.exception))
        self.assertIn("Tesseract", str(cm.exception))

    def test_blank_capture_is_detected(self):
        app, v = self.make()
        v._grab = lambda rect: Image.new("RGB", (300, 200), "black")
        with self.assertRaises(MaviError) as cm:
            v.capture("screen")
        self.assertIn("blank", str(cm.exception))

    def test_region_scope_crops(self):
        app, v = self.make()
        img = v.capture("region")
        self.assertEqual(img.size, (300, 100))
        self.assertEqual(app.states[-1], None)

    def test_secret_text_patterns(self):
        out = Redactor.text("password: abc12345 key sk-abcdefghijklmnop1234 card 4111 1111 1111 1111 login code 884213")
        for secret in ("abc12345", "sk-abcdefghijklmnop1234", "4111 1111", "884213"):
            self.assertNotIn(secret, out)


class VisionSupportCheck(unittest.TestCase):
    def test_openrouter_catalogue_modalities(self):
        from mavi.ai import AIClient
        cfg = Config(load=False); cfg.vision_model = "vendor/vision-x"; cfg.api_key = "k"
        ai = AIClient(cfg)
        data = {"data": [{"id": "vendor/vision-x", "architecture": {"input_modalities": ["text", "image"]}},
                         {"id": "vendor/text-y", "architecture": {"input_modalities": ["text"]}}]}
        with mock.patch("mavi.ai.requests") as rq:
            rq.get.return_value = mock.Mock(status_code=200, json=lambda: data)
            self.assertEqual(ai.vision_support(True)[0], True)
            cfg.vision_model = "vendor/text-y"; ai._cap_cache.clear()
            self.assertEqual(ai.vision_support(True)[0], False)

    def test_ollama_capabilities_and_missing_model(self):
        from mavi.ai import AIClient
        cfg = Config(load=False); cfg.ollama_vision_model = "llava"
        ai = AIClient(cfg)
        with mock.patch("mavi.ai.requests") as rq:
            rq.post.return_value = mock.Mock(status_code=200, json=lambda: {"capabilities": ["completion", "vision"]})
            self.assertTrue(ai.vision_support(False)[0])
            ai._cap_cache.clear()
            rq.post.return_value = mock.Mock(status_code=404, json=lambda: {})
            ok, why = ai.vision_support(False)
            self.assertFalse(ok)
            self.assertIn("ollama pull", why)

    def test_no_model_configured(self):
        from mavi.ai import AIClient
        self.assertFalse(AIClient(Config(load=False)).vision_support(True)[0])


if __name__ == "__main__":
    unittest.main()
