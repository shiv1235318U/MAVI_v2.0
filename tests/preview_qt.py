"""Renders the REAL Qt globe (the widget the app paints) to PNG for visual checks:
   python tests/preview_qt.py [out.png]      -> main-window globe in 3 states + the 132 px orbit in all 4 states.
Headless (Qt offscreen); needs PySide6 and Pillow."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PIL import Image  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mavi.ui.globe_widget import GlobeWidget  # noqa: E402


def shot(app, state, level, size, transparent=False, seconds=7.0):
    g = GlobeWidget(fps=30, transparent=transparent)
    g.resize(size, size)
    g.set_state(state)
    for _ in range(int(seconds * 30)):
        g.scene.step(1 / 30, level)
    g._frame = g.scene.frame()
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor(3, 2, 1, 255) if not transparent else QColor(0, 0, 0, 0))
    g.render(img)
    buf = img.convertToFormat(QImage.Format.Format_RGBA8888)
    return Image.frombuffer("RGBA", (size, size), bytes(buf.constBits()), "raw", "RGBA", 0, 1)


def main(out):
    app = QApplication.instance() or QApplication([])
    big = [shot(app, s, lv, 420) for s, lv in (("idle", 0.0), ("listening", 0.5), ("speaking", 0.7))]
    small = [shot(app, s, lv, 132, True) for s, lv in (("idle", 0.0), ("listening", 0.5), ("thinking", 0.0), ("speaking", 0.7))]
    sheet = Image.new("RGB", (3 * 420 + 40, 420 + 132 + 40), (36, 40, 48))
    for i, im in enumerate(big):
        bg = Image.new("RGB", im.size, (3, 2, 1)); bg.paste(im, mask=im.split()[3]); sheet.paste(bg, (10 + i * 430, 10))
    for i, im in enumerate(small):
        sheet.paste(im, (30 + i * 150, 440), im.split()[3])
    sheet.save(out)
    print("wrote", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "globe_preview_qt.png")
