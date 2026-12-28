"""Draws assets/icon.ico (16..256 px). Run: python scripts/make_icon.py"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "assets" / "icon.ico"
BG, GOLD, INK = "#1c1f24", "#e8b84b", "#1c1f24"


def icon(size):
    s = size * 4  # draw big, downscale for smooth edges
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.24), fill=BG)
    # gold subtitle bar along the bottom
    bar = [int(s * 0.14), int(s * 0.70), int(s * 0.86), int(s * 0.86)]
    d.rounded_rectangle(bar, radius=int(s * 0.05), fill=GOLD)
    # dark dashes inside the bar = subtitle text
    dash_h, dash_y = int(s * 0.055), int(s * 0.78) - int(s * 0.027)
    for x0, x1 in ((0.22, 0.52), (0.58, 0.78)):
        d.rounded_rectangle([int(s * x0), dash_y, int(s * x1), dash_y + dash_h], radius=dash_h // 2, fill=INK)
    # big translation glyph
    f = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", int(s * 0.56))
    d.text((s * 0.5, s * 0.36), "译", font=f, fill="white", anchor="mm")
    return im.resize((size, size), Image.LANCZOS)


sizes = [16, 24, 32, 48, 64, 128, 256]
icons = [icon(n) for n in sizes]
icons[-1].save(OUT, format="ICO", sizes=[(n, n) for n in sizes])
icons[-1].save(OUT.with_suffix(".png"))
print(OUT, OUT.stat().st_size)
