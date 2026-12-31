"""
Synthetic ECG image fixture generator.

Renders a printed-paper-style ECG image (grid + waveform + printed header
text including the calibration string) purely from a parametric waveform
model — no real patient data. Used by integration tests (§15.2) to
exercise the real preprocessing -> OCR -> digitization pipeline without
depending on network access to PTB-XL at test time.

This is NOT a substitute for the real-format fixture set required by
§15 item 2a (which must mimic the actual bundle structure observed,
including handwritten text) — it covers the printed-ECG-with-grid case
only.
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFont

PAPER_WIDTH_PX = 1200
PAPER_HEIGHT_PX = 600
PX_PER_MM = 4.0  # grid density
SMALL_SQUARE_MM = 1
BIG_SQUARE_MM = 5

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


def _load_font(size: int = 22) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _CANDIDATE_FONTS:
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    return ImageFont.load_default()



def _synthetic_ecg_waveform(n_samples: int = 1000, hr_bpm: int = 72) -> np.ndarray:
    """A crude parametric QRS-like waveform — NOT clinically derived, only
    shaped enough to exercise trace-extraction code paths in tests."""
    t = np.linspace(0, n_samples / 250.0, n_samples)
    beat_period_s = 60.0 / hr_bpm
    signal = np.zeros_like(t)
    beat_times = np.arange(0, t[-1], beat_period_s)
    for bt in beat_times:
        # P wave
        signal += 0.15 * np.exp(-((t - bt - 0.1) ** 2) / (2 * 0.02**2))
        # QRS complex (sharp)
        signal += 1.0 * np.exp(-((t - bt - 0.2) ** 2) / (2 * 0.008**2))
        signal -= 0.25 * np.exp(-((t - bt - 0.19) ** 2) / (2 * 0.005**2))
        # T wave
        signal += 0.3 * np.exp(-((t - bt - 0.35) ** 2) / (2 * 0.04**2))
    return signal


def render_ecg_fixture(
    hr_bpm: int = 72,
    paper_speed_mm_s: int = 25,
    gain_mm_per_mV: int = 10,
    include_calibration_text: bool = True,
) -> bytes:
    header_height_px = 60
    total_height = PAPER_HEIGHT_PX + header_height_px
    img = Image.new("L", (PAPER_WIDTH_PX, total_height), color=255)
    draw = ImageDraw.Draw(img)

    # Header band: plain white, no grid — this is where OCR looks (§7.2
    # point 1 separates header region from waveform region; the real
    # header-region crop is a TODO, so tests exercise the whole image and
    # rely on the header band being grid-free to stay legible).
    font = _load_font(22)
    draw.text((20, 8), f"HR: {hr_bpm} bpm", fill=0, font=font)
    if include_calibration_text:
        draw.text(
            (20, 34),
            f"{paper_speed_mm_s} mm/s {gain_mm_per_mV} mm/mV ~0.5-40Hz",
            fill=0,
            font=font,
        )

    # Grid: fine 1mm lines (light gray), bold 5mm lines (darker gray) —
    # confined to the waveform region below the header band.
    step_px = PX_PER_MM * SMALL_SQUARE_MM
    for x in np.arange(0, PAPER_WIDTH_PX, step_px):
        is_bold = round(x / PX_PER_MM) % BIG_SQUARE_MM == 0
        draw.line([(x, header_height_px), (x, total_height)], fill=180 if is_bold else 225, width=1)
    for y in np.arange(header_height_px, total_height, step_px):
        is_bold = round((y - header_height_px) / PX_PER_MM) % BIG_SQUARE_MM == 0
        draw.line([(0, y), (PAPER_WIDTH_PX, y)], fill=180 if is_bold else 225, width=1)

    # Waveform: convert mV -> pixels using gain, and samples -> pixels using speed.
    signal_mv = _synthetic_ecg_waveform(n_samples=PAPER_WIDTH_PX - 40, hr_bpm=hr_bpm)
    baseline_y = header_height_px + PAPER_HEIGHT_PX * 0.65
    px_per_mv = PX_PER_MM * gain_mm_per_mV
    points = [
        (40 + i, baseline_y - v * px_per_mv) for i, v in enumerate(signal_mv)
    ]
    draw.line(points, fill=0, width=2)

    import io

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


if __name__ == "__main__":
    import sys

    out_path = sys.argv[1] if len(sys.argv) > 1 else "/tmp/synthetic_ecg_fixture.png"
    with open(out_path, "wb") as f:
        f.write(render_ecg_fixture())
    print(f"Wrote {out_path}")
