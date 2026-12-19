"""Renders GlobeScene frames with Pillow (same geometry the Qt widget paints) to PNG for visual checks."""
import math, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PIL import Image, ImageDraw, ImageFilter
from mavi.ui.scene import GlobeScene, PALETTE


def render(frame, size=640):
    S = 2
    W = size * S
    cx = cy = W / 2
    R = W / 2 * 0.86 * frame.scale
    glow = Image.new("RGB", (W, W), PALETTE["bg"])
    gd = ImageDraw.Draw(glow)
    for i in range(60, 0, -1):                            # soft halo
        rr = R * (0.15 + i / 60 * 1.0)
        a = (1 - i / 60) ** 2 * frame.glow
        col = tuple(int(c * a * 0.55) for c in PALETTE["orange"])
        gd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=tuple(min(255, PALETTE["bg"][k] + col[k]) for k in range(3)))
    layer = Image.new("RGB", (W, W), (0, 0, 0))
    d = ImageDraw.Draw(layer)
    col = lambda base, a: tuple(int(c * max(0.0, min(1.0, a))) for c in base)
    for x1, y1, x2, y2, a, w in frame.spokes:
        d.line([cx + x1 * R, cy + y1 * R, cx + x2 * R, cy + y2 * R], fill=col(PALETTE["orange"], a), width=max(1, int(w * S)))
    for rx, ry, tilt, a, w, dashed, rot in frame.rings:
        dashed = False                                    # (6th item is now the glow flag; the Pillow preview draws plain lines)
        pts = []
        for k in range(0, 181):
            t = k / 180 * math.tau
            x, y = rx * math.cos(t), ry * math.sin(t)
            c, s = math.cos(tilt), math.sin(tilt)
            pts.append((cx + (x * c - y * s) * R, cy + (x * s + y * c) * R))
        if dashed:
            for k in range(0, 180, 6):
                d.line(pts[k:k + 4], fill=col(PALETTE["gold"], a), width=max(1, int(w * S)))
        else:
            d.line(pts, fill=col(PALETTE["gold"], a), width=max(1, int(w * S)))
    for rx, ry, tilt, st, span, a, w in frame.arcs:
        pts = []
        for k in range(0, 31):
            t = st + span * k / 30
            x, y = rx * math.cos(t), ry * math.sin(t)
            c, s = math.cos(tilt), math.sin(tilt)
            pts.append((cx + (x * c - y * s) * R, cy + (x * s + y * c) * R))
        d.line(pts, fill=col(PALETTE["core"], a), width=max(1, int(w * S)))
    for x1, y1, x2, y2, a, w in frame.trails:
        d.line([cx + x1 * R, cy + y1 * R, cx + x2 * R, cy + y2 * R], fill=col(PALETTE["gold"], a), width=max(1, int(w * S)))
    for x1, y1, x2, y2, a in frame.sparks:
        d.line([cx + x1 * R, cy + y1 * R, cx + x2 * R, cy + y2 * R], fill=col(PALETTE["core"], a), width=S)
    for x, y, sz, a, hot in frame.particles:
        r = max(1.0, sz * R)
        d.ellipse([cx + x * R - r, cy + y * R - r, cx + x * R + r, cy + y * R + r], fill=col(PALETTE["core"] if hot else PALETTE["gold"], a))
    core = Image.new("RGB", (W, W), (0, 0, 0))
    cd = ImageDraw.Draw(core)
    for i in range(40, 0, -1):
        rr = frame.core * R * (0.4 + i / 40 * 3.0)
        a = (1 - i / 40) ** 1.6 * frame.core_light
        cd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=col((255, 235, 190), a))
    cr = frame.core * R
    cd.ellipse([cx - cr, cy - cr, cx + cr, cy + cr], fill=col(PALETTE["core"], frame.core_light))
    bloom = layer.filter(ImageFilter.GaussianBlur(5 * S))
    from PIL import ImageChops
    img = ImageChops.add(ImageChops.add(glow, layer), ImageChops.add(bloom.point(lambda v: v // 2), core))
    return img.resize((size, size), Image.LANCZOS)


def run(state, level, seconds=3.0, fps=30):
    sc = GlobeScene(); sc.set_state(state)
    for _ in range(int(seconds * fps)):
        sc.step(1 / fps, level)
    return render(sc.frame())


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/globe"
    os.makedirs(out, exist_ok=True)
    tiles = [("idle", 0), ("listening", 0.5), ("thinking", 0), ("speaking", 0.0), ("speaking", 0.5), ("speaking", 1.0)]
    sheet = Image.new("RGB", (3 * 420, 2 * 420))
    for i, (st, lv) in enumerate(tiles):
        im = run(st, lv).resize((420, 420))
        im.save(f"{out}/{st}_{int(lv*100)}.png")
        sheet.paste(im, ((i % 3) * 420, (i // 3) * 420))
    sheet.save(f"{out}/sheet.png")
    print("saved", out)
