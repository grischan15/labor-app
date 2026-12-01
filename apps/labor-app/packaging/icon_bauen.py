"""Draws packaging/labor-app.ico: a report page with one redacted line. Neutral, no brand.

Usage: uv run python packaging/icon_bauen.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

GRUND, BLATT, ZEILE, SCHWARZ = (46, 106, 98, 255), (255, 255, 255, 255), (176, 190, 187, 255), (20, 24, 24, 255)
GROESSEN = [16, 24, 32, 48, 64, 128, 256]
ZIEL = Path(__file__).with_name("labor-app.ico")


def kachel() -> Image.Image:
    bild = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(bild)
    d.rounded_rectangle((0, 0, 255, 255), radius=20, fill=GRUND)
    d.rectangle((64, 36, 192, 220), fill=BLATT)
    d.rectangle((80, 60, 160, 84), fill=SCHWARZ)  # the redacted name
    for y in (112, 144, 176):
        d.rectangle((80, y, 176, y + 12), fill=ZEILE)
    return bild


if __name__ == "__main__":
    kachel().save(ZIEL, sizes=[(g, g) for g in GROESSEN])
    print(f"Icon: {ZIEL}")
