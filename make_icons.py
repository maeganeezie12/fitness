"""Generate the home-screen icons into static/. Run once: python make_icons.py"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).parent / "static"


def make(size):
    # iOS rounds the corners itself, so draw a full-bleed square.
    im = Image.new("RGB", (size, size), "#fc4c02")
    d = ImageDraw.Draw(im)
    pad, w = size * 0.22, max(2, int(size * 0.07))
    d.ellipse([pad, pad, size - pad, size - pad], outline="white", width=w)
    pts = [(size * 0.36, size * 0.52), (size * 0.46, size * 0.62), (size * 0.66, size * 0.40)]
    d.line(pts, fill="white", width=w, joint="curve")
    return im


for s in (180, 192, 512):
    make(s).save(OUT / f"icon-{s}.png")
print("icons written to", OUT)
