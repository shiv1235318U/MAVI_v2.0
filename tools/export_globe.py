"""Export the MAVI orbit/globe as a crisp, transparent PNG at any resolution - 4096 (4K) or more.

    python tools/export_globe.py                       # 4096 x 4096, state "speaking"  ->  mavi_orbit_4096.png
    python tools/export_globe.py --size 8192 --state listening --level 0.5 --out big.png
    python tools/export_globe.py --size 4096 --opaque  # black background instead of transparent

It paints the real globe widget natively at that size (no upscaling), so lines, glow and sparks are vector-sharp.
Headless (Qt offscreen). Memory needed is about size*size*4 bytes (8192 px = 268 MB)."""
import argparse
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mavi.ui.globe_widget import GlobeWidget  # noqa: E402


def export(path: str, size: int = 4096, state: str = "speaking", level: float = 0.6, seconds: float = 8.0, opaque: bool = False) -> str:
    app = QApplication.instance() or QApplication([])
    g = GlobeWidget(fps=30, transparent=not opaque, quality="ultra")
    g.resize(size, size)
    g.set_state(state)
    for _ in range(int(seconds * 30)):                       # let the animation settle into a natural-looking pose
        g.scene.step(1 / 30, level)
    g._frame = g.scene.frame()
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor(3, 2, 1, 255) if opaque else QColor(0, 0, 0, 0))
    g.render(img)
    if not img.save(path):
        raise SystemExit(f"could not write {path}")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--size", type=int, default=4096, help="width = height in pixels (default 4096)")
    ap.add_argument("--state", default="speaking", choices=["idle", "listening", "thinking", "speaking"])
    ap.add_argument("--level", type=float, default=0.6, help="audio level 0..1 the globe reacts to (default 0.6)")
    ap.add_argument("--seconds", type=float, default=8.0, help="animation time before the snapshot")
    ap.add_argument("--opaque", action="store_true", help="black background instead of transparent")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    out = a.out or f"mavi_orbit_{a.size}.png"
    t0 = time.time()
    export(out, a.size, a.state, a.level, a.seconds, a.opaque)
    print(f"wrote {out}  ({a.size}x{a.size}, {os.path.getsize(out) / 1e6:.1f} MB, {time.time() - t0:.1f}s)")
