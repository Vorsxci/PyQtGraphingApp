"""Regenerate the app icon (graphsuite/resources/icon.png + icon.ico).

Run from the repo root: ``python packaging/make_icon.py`` (needs Pillow).
The generated files are committed, so this is only needed to change the icon.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "graphsuite" / "resources"
S = 1024  # draw large, then downsample for crisp small sizes


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([40, 40, S - 40, S - 40], radius=200, fill=(28, 46, 84, 255))
    # axes
    d.line([(220, 210), (220, 800), (830, 800)], fill=(220, 228, 240, 255), width=36, joint="curve")
    # columns
    bars = [(300, 560), (450, 430), (600, 500), (750, 330)]
    for x, top in bars:
        d.rounded_rectangle([x - 50, top, x + 50, 782], radius=14, fill=(86, 156, 214, 255))
    # trend line with markers
    pts = [(300, 470), (450, 360), (600, 400), (750, 240)]
    d.line(pts, fill=(255, 176, 59, 255), width=34, joint="curve")
    for x, y in pts:
        d.ellipse([x - 40, y - 40, x + 40, y + 40], fill=(255, 176, 59, 255))
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    img = draw()
    img.resize((256, 256), Image.LANCZOS).save(OUT / "icon.png")
    img.save(OUT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"wrote {OUT / 'icon.png'} and {OUT / 'icon.ico'}")


if __name__ == "__main__":
    main()
