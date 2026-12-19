"""Renders the real redesigned UI to PNG (headless Qt):  python tests/preview_ui.py [out_dir]
   ui_preview_main.png    main window: empty state + a conversation
   ui_preview_orbit.png   the floating orbit: listening, thinking (caption: what MAVI heard), speaking (caption + voice ripples)"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mavi.ui.main_window import MainWindow  # noqa: E402
from mavi.ui.overlay import OrbitOverlay  # noqa: E402

app = QApplication.instance() or QApplication([])


def pump(ms=300):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def to_pil(pix):
    img = pix.toImage().convertToFormat(__import__("PySide6.QtGui", fromlist=["QImage"]).QImage.Format.Format_RGBA8888)
    return Image.frombuffer("RGBA", (img.width(), img.height()), bytes(img.constBits()), "raw", "RGBA", 0, 1)


class Turn:
    def __init__(self, role, text, ts):
        self.role, self.text, self.ts = role, text, ts


def main(out="."):
    w = MainWindow(lambda: 0.0, 30)
    w.show()
    pump(400)
    for _ in range(120):
        w.globe.scene.step(1 / 30, 0.0)
    pump(100)
    empty = to_pil(w.grab())
    now = time.time()
    w.load_history([Turn("user", "who is the pm of india", now - 86400), Turn("assistant", "Narendra Modi.", now - 86390)])
    w.show_message("user", "how old is he")
    w.show_message("mavi", "He's 75, born on 17 September 1950.")
    w.show_message("user", "write hello world in python")
    w.show_message("mavi", "Sure! Here you go:\n\n```python\nprint('hello, world')\n```\n\nRun it with **python hello.py**.")
    w.set_state("speaking")
    for _ in range(150):
        w.globe.scene.step(1 / 30, 0.5)
    pump(500)
    chat = to_pil(w.grab())
    sheet = Image.new("RGB", (empty.width * 2 + 30, empty.height + 20), (24, 24, 28))
    sheet.paste(empty.convert("RGB"), (10, 10))
    sheet.paste(chat.convert("RGB"), (empty.width + 20, 10))
    sheet.save(os.path.join(out, "ui_preview_main.png"))

    panels = []
    for state, level, caption in (("listening", 0.5, ""), ("thinking", 0.0, "\u201chow old is he\u201d"),
                                  ("speaking", 0.8, "He's 75, born on 17 September 1950.")):
        o = OrbitOverlay(fps=24)
        o.show_state(state)
        o.set_caption(caption)
        for _ in range(150):
            o.globe.scene.step(1 / 24, level)
        while state == "speaking" and not (o.globe.scene.ripples and o.globe.scene.ripples[-1][0] < 0.66):
            o.globe.scene.step(1 / 24, level)                 # catch a young ripple so the still image shows one
        o.globe._timer.stop()                                  # freeze: the widget must not advance the scene any further
        o.globe._frame = o.globe.scene.frame()
        pump(150)
        panels.append(to_pil(o.grab()))
        o.hide()
    bg = Image.new("RGB", (360 * 3 + 40, max(p.height for p in panels) + 30), (46, 52, 64))
    for i, im in enumerate(panels):
        bg.paste(im.convert("RGB"), (20 + i * 360 + (340 - im.width) // 2, 15), im.split()[3])
    bg = bg.resize((bg.width * 3 // 2, bg.height * 3 // 2), Image.LANCZOS)
    bg.save(os.path.join(out, "ui_preview_orbit.png"))
    print("wrote", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
