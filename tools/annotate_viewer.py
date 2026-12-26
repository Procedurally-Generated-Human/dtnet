#!/usr/bin/env python3
"""Draw labelled arrows on the run viewer screenshots for the docs.

Reads docs/assets/viewer-*.png and writes docs/assets/viewer-*-annotated.png:
the screenshot inside a margin, a label in the margin for each element, and
an arrow from the label to the element. Run from the repository root:

    python3 tools/annotate_viewer.py

Coordinates below are in the screenshot's own pixels divided by SCALE[name]
(the size the screenshot was measured at); a label outside 0..width or
0..height sits in the margin.
"""
import math
import os

from PIL import Image, ImageDraw, ImageFont

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "assets")
FONT = "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"
INK = (109, 40, 217)          # violet: no element of the viewer uses it
HALO = (255, 255, 255)
BG = (255, 255, 255)
MARGIN = (520, 190)           # left/right, top/bottom, in measured units
FONT_PX = 58                  # in measured units
LINE = 9                      # arrow width, measured units

# name: (scale from measured units to pixels, [(label, label centre, target)])
SHOTS = {
    "viewer-map": (3000 / 2576, [
        ("Metrics panel", (-260, 420), (40, 420)),
        ("Compare", (400, -95), (560, 105)),
        ("Active faults", (850, -95), (880, 178)),
        ("View, Layout, Links", (1400, -95), (1300, 108)),
        ("Legend", (1900, -95), (2040, 178)),
        ("Search", (2330, -95), (2330, 108)),
        ("Lists", (2836, 176), (2560, 176)),
        ("Timeline", (650, 1497), (1200, 1240)),
        ("Play and speed", (1150, 1497), (1400, 1340)),
        ("Busy link, full queue", (1780, 1497), (1790, 800)),
        ("Faults on the map", (2450, 1497), (1950, 850)),
    ]),
    "viewer-open": (3000 / 2576, [
        ("Open run file", (2460, -95), (2460, 16)),
        ("The run that is open", (390, -95), (390, 26)),
    ]),
    "viewer-fault": (3000 / 2576, [
        ("The fault's\nsettings", (-260, 330), (40, 330)),
        ("Link buttons", (-260, 518), (55, 518)),
        ("Clients on\nthe link", (-260, 720), (40, 720)),
        ("The delay fault in\nthe Faults tab", (2836, 360), (2560, 360)),
        ("The link on the map", (1000, 1497), (1100, 870)),
        ("The fault on\nthe timeline", (1700, 1497), (1290, 1255)),
    ]),
    "viewer-client": (2640 / 2520, [
        ("Its video", (-260, 600), (50, 600)),
        ("Its TCP\nconnection", (-260, 1330), (50, 1330)),
        ("The client", (2780, 980), (2490, 980)),
        ("The path of\nits video", (1700, -95), (1475, 480)),
    ]),
    "viewer-compare": (2640 / 2520, [
        ("Done ends\nthe comparison", (676, -95), (676, 112)),
        ("The elements\ncompared", (-260, 270), (50, 270)),
        ("One colour\neach", (-260, 880), (50, 880)),
        ("Both on the map", (1420, 1577), (1420, 1000)),
    ]),
    "viewer-first-run": (2640 / 2520, [
        ("Link flap in\nthe Faults tab", (2780, 256), (2490, 256)),
        ("The link,\nmarked down", (1800, 1577), (1420, 975)),
        ("The nine clients\non the link", (-260, 800), (50, 800)),
        ("Both directions\nof the link", (-260, 1300), (50, 1300)),
        ("The fault on\nthe timeline", (1100, 1577), (1300, 1300)),
    ]),
}

SOURCE = {"viewer-open": "viewer-map"}     # annotated name -> screenshot it is drawn on


def arrow(d, a, b, w, ink):
    """A line from a to b with a filled head at b, white halo first."""
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    head = w * 4.2
    base = (b[0] - head * math.cos(ang), b[1] - head * math.sin(ang))
    left = (base[0] + head * 0.55 * math.sin(ang), base[1] - head * 0.55 * math.cos(ang))
    right = (base[0] - head * 0.55 * math.sin(ang), base[1] + head * 0.55 * math.cos(ang))
    for col, extra in ((HALO, w * 0.9), (ink, 0)):
        d.line([a, base], fill=col, width=int(w + extra))
        if extra:
            d.polygon([b, left, right], outline=col, width=int(extra))
        else:
            d.polygon([b, left, right], fill=col)


def edge_point(box, toward):
    """Where the line from the box centre to `toward` leaves the box."""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    tx = (x1 - cx) / abs(dx) if dx else float("inf")
    ty = (y1 - cy) / abs(dy) if dy else float("inf")
    t = min(tx, ty)
    return cx + dx * t, cy + dy * t


def annotate(name, scale, items):
    src = SOURCE.get(name, name)
    shot = Image.open(os.path.join(ASSETS, src + ".png")).convert("RGB")
    mx, my = (round(m * scale) for m in MARGIN)
    out = Image.new("RGB", (shot.width + 2 * mx, shot.height + 2 * my), BG)
    out.paste(shot, (mx, my))
    d = ImageDraw.Draw(out)
    d.rectangle([mx - 1, my - 1, mx + shot.width, my + shot.height], outline=(200, 204, 212), width=3)
    font = ImageFont.truetype(FONT, round(FONT_PX * scale))
    pad = round(18 * scale)
    w = round(LINE * scale)
    place = lambda p: (p[0] * scale + mx, p[1] * scale + my)
    boxes = []
    for label, at, target in items:
        cx, cy = place(at)
        l, t, r, b = d.multiline_textbbox((0, 0), label, font=font, align="center", spacing=round(6 * scale))
        bw, bh = r - l + 2 * pad, b - t + 2 * pad
        # keep the label inside the canvas
        cx = min(max(cx, bw / 2 + 8), out.width - bw / 2 - 8)
        cy = min(max(cy, bh / 2 + 8), out.height - bh / 2 - 8)
        box = (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2)
        boxes.append((box, label, (l, t)))
        tgt = place(target)
        arrow(d, edge_point(box, tgt), tgt, w, INK)
    for box, label, (l, t) in boxes:      # labels on top of every arrow
        d.rounded_rectangle(box, radius=round(14 * scale), fill=INK)
        d.multiline_text((box[0] + pad - l, box[1] + pad - t), label, font=font, fill=(255, 255, 255),
                         align="center", spacing=round(6 * scale))
    path = os.path.join(ASSETS, name + "-annotated.png")
    out.save(path, optimize=True)
    print(f"wrote {path} ({out.width}x{out.height})")


if __name__ == "__main__":
    for name, (scale, items) in SHOTS.items():
        annotate(name, scale, items)
