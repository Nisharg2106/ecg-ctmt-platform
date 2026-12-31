"""Synthetic PDF builders. No real patient data is used anywhere in the test-suite."""
from __future__ import annotations

import io
import os

from PIL import Image, ImageDraw, ImageFont

_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]


def _font(size: int) -> ImageFont.ImageFont:
    for p in _FONTS:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


def text_page(lines: list[str], size=(850, 1100), rotate_cw: int = 0, size_px: int = 30) -> Image.Image:
    img = Image.new("L", size, 255)
    d = ImageDraw.Draw(img)
    f = _font(size_px)
    y = 40
    for ln in lines:
        d.text((40, y), ln, fill=0, font=f)
        y += size_px + 22
    # PIL rotates counter-clockwise; a page that must be rotated cw by N to be
    # upright was scanned rotated ccw by N.
    return img.rotate(rotate_cw, expand=True) if rotate_cw else img


def pages_to_pdf(pages: list[Image.Image]) -> bytes:
    buf = io.BytesIO()
    pages[0].convert("RGB").save(buf, format="PDF", save_all=True,
                                 append_images=[p.convert("RGB") for p in pages[1:]], resolution=100)
    return buf.getvalue()


STAGE_LINES = ["Test Report", "Protocol: Bruce", "Stage: Standing", "Linked Median", "Speed 25 mm/s   Filter 35 Hz"]
ECG_LINES = ["Resting ECG 12 lead", "Heart Rate 72 bpm", "QRS 90 ms   QT 400 ms   PR 160 ms", "25 mm/s   10 mm/mV"]
XRAY_LINES = ["Radiology Report", "X-RAY CHEST PA VIEW", "Lungs are clear"]
