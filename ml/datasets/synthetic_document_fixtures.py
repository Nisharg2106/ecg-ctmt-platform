"""
Synthetic fixture generators for document-triage testing (§7.0, §15.2a).

Companions to synthetic_ecg_fixture.py — renders plausible-layout, purely
placeholder-text pages for the other three document types so
`classify_document` (app/ml/triage/classify.py) can be exercised against
all four categories without needing the real evidence bundle (§20.9 —
that bundle's content is never retained, only its structural pattern).
"""
from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw, ImageFont

_CANDIDATE_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/calibri.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _CANDIDATE_FONTS:
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    return ImageFont.load_default()


def _to_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_tmt_summary_table_fixture() -> bytes:
    """A printed phase-by-phase TMT results table (§7.5 point 1)."""
    img = Image.new("L", (1200, 700), color=255)
    draw = ImageDraw.Draw(img)
    title_font = _font(24)
    body_font = _font(16)

    draw.text((20, 15), "TREADMILL EXERCISE TEST REPORT (BRUCE PROTOCOL)", fill=0, font=title_font)

    headers = ["Phase", "Total Time", "Stage Time", "Speed", "Grade", "HR", "BP", "RPP", "ST-II", "METS"]
    rows = [
        ["Supine", "-", "-", "-", "-", "72", "120/80", "8640", "0.0", "-"],
        ["Standing", "0:30", "-", "-", "-", "78", "122/82", "9516", "0.1", "-"],
        ["Hypervent", "1:00", "-", "-", "-", "90", "124/84", "11160", "-0.2", "-"],
        ["Stage 1", "3:00", "3:00", "2.7", "10", "110", "140/86", "15400", "-0.3", "5.0"],
        ["Stage 2", "6:00", "3:00", "4.0", "12", "130", "150/88", "19500", "-0.5", "7.0"],
        ["Stage 3", "9:00", "3:00", "5.5", "14", "150", "165/90", "24750", "-0.8", "9.5"],
        ["Peak Exercise", "10:30", "1:30", "5.5", "14", "162", "180/92", "29160", "-1.0", "10.2"],
        ["Recovery 1", "11:30", "1:00", "-", "-", "140", "160/88", "22400", "-0.6", "-"],
    ]

    draw.text((20, 60), " | ".join(f"{h:>10}" for h in headers), fill=0, font=body_font)
    y = 90
    for row in rows:
        draw.text((20, y), " | ".join(f"{c:>10}" for c in row), fill=0, font=body_font)
        y += 28

    draw.text(
        (20, y + 20),
        "Results: Exercise duration 10:30. Max HR 162. Max BP 180/92.",
        fill=0,
        font=body_font,
    )
    draw.text((20, y + 45), "Impression: Negative for Provocable myocardial ischemia.", fill=0, font=body_font)

    return _to_png_bytes(img)


def render_tmt_median_capture_fixture(phase_label: str = "Peak Exercise") -> bytes:
    """A per-phase linked-median 12-lead capture (§7.5 point 2)."""
    img = Image.new("L", (1200, 800), color=255)
    draw = ImageDraw.Draw(img)
    title_font = _font(22)
    body_font = _font(16)

    draw.text((20, 15), f"Linked Median Complexes — {phase_label}", fill=0, font=title_font)
    draw.text((20, 45), "HR: 162 bpm   BP: 180/92   25 mm/s 10 mm/mV ~0.5-40Hz", fill=0, font=body_font)

    leads = ["I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"]
    cols, rows = 4, 3
    cell_w, cell_h = 280, 220
    x0, y0 = 20, 90
    for i, lead in enumerate(leads):
        col, row = i % cols, i // cols
        x = x0 + col * cell_w
        y = y0 + row * cell_h
        draw.rectangle([x, y, x + cell_w - 10, y + cell_h - 10], outline=150)
        draw.text((x + 5, y + 5), lead, fill=0, font=body_font)
        # A tiny placeholder trace inside the cell.
        pts = [(x + 10 + j, y + cell_h / 2 - 20 * np.sin(j / 10)) for j in range(0, cell_w - 30, 4)]
        draw.line(pts, fill=0, width=1)
        draw.text((x + 5, y + cell_h - 40), "0.8mV / -0.3mV", fill=0, font=body_font)

    draw.text((20, y0 + rows * cell_h + 10), "ST Deviation summary chart (bar chart placeholder)", fill=0, font=body_font)

    return _to_png_bytes(img)


def render_out_of_scope_fixture(report_type: str = "CHEST X-RAY REPORT") -> bytes:
    """An unrelated diagnostic page — must be rejected by triage (§7.0)."""
    img = Image.new("L", (1000, 700), color=255)
    draw = ImageDraw.Draw(img)
    title_font = _font(24)
    body_font = _font(16)

    draw.text((20, 15), report_type, fill=0, font=title_font)
    draw.text((20, 60), "Findings: No acute cardiopulmonary abnormality.", fill=0, font=body_font)
    draw.text((20, 90), "Impression: Normal study.", fill=0, font=body_font)
    draw.rectangle([250, 150, 750, 550], outline=100)  # placeholder "image" region

    return _to_png_bytes(img)
