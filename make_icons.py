"""Home-screen icons for the app.

  python make_icons.py                 write the default (yellow) icons to static/icon-*.png  (committed to git)
  python make_icons.py <picture.png>   write YOUR icon to static/appicon-*.png; these are git-ignored, so copy them to
                                       the server yourself (see README). The app uses appicon-* whenever it exists.
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).parent / "static"
SIZES = (180, 192, 512)


def default(size):
    im = Image.new("RGB", (size, size), "#ffd60a")                     # iOS rounds the corners itself
    d = ImageDraw.Draw(im)
    pad, w = size * 0.22, max(2, int(size * 0.07))
    d.ellipse([pad, pad, size - pad, size - pad], outline="#111111", width=w)
    d.line([(size * 0.36, size * 0.52), (size * 0.46, size * 0.62), (size * 0.66, size * 0.40)], fill="#111111", width=w, joint="curve")
    return im


def from_picture(path):
    im = Image.open(path).convert("RGB")
    side = min(im.size)                                                # centre-crop to a square
    left, top = (im.width - side) // 2, (im.height - side) // 2
    return im.crop((left, top, left + side, top + side))


if len(sys.argv) > 1:
    src = from_picture(sys.argv[1])
    for s in SIZES:
        src.resize((s, s), Image.LANCZOS).save(OUT / f"appicon-{s}.png")
    print("wrote", ", ".join(f"appicon-{s}.png" for s in SIZES), "to", OUT)
else:
    for s in SIZES:
        default(s).save(OUT / f"icon-{s}.png")
    print("wrote default icons to", OUT)
