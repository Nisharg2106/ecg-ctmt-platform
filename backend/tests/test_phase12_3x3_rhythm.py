"""Phase 12 tests for upright 3x3 + Lead II rhythm ECG layout and calibration separation."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "ml" / "datasets") not in sys.path:
    sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_render as sr  # noqa: E402
from digitization.pipeline import digitize_ecg_pdf
from digitization.schema import CalibrationState, LayoutType, LeadExtractionStatus


def _make_3x3_rhythm_pdf(
    *,
    swap_labels: bool = False,
    omit_labels: bool = False,
    pulse_width_mm: float = 5.0,
) -> bytes:
    """Build a synthetic 3x3 + full-width Lead II rhythm ECG PDF (25 mm/s, 10 mm/mV when pulse_width_mm=5.0)."""
    # Landscape A4-like ECG sheet (240 mm x 160 mm)
    w_mm, h_mm = 240.0, 160.0
    scene = sr.Scene(width_mm=w_mm, height_mm=h_mm)
    gx0, gy0, gx1, gy1 = 15.0, 20.0, 225.0, 145.0

    # Minor/major millimeter grid
    x = gx0
    while x <= gx1 + 1e-6:
        is_maj = abs((x - gx0) % 5.0) < 0.1
        scene.ops.append(
            sr.Line(((x, gy0), (x, gy1)), (235, 195, 195) if is_maj else (246, 225, 225), 0.25 if is_maj else 0.12)
        )
        x += 1.0
    y = gy0
    while y <= gy1 + 1e-6:
        is_maj = abs((y - gy0) % 5.0) < 0.1
        scene.ops.append(
            sr.Line(((gx0, y), (gx1, y)), (235, 195, 195) if is_maj else (246, 225, 225), 0.25 if is_maj else 0.12)
        )
        y += 1.0

    row_ys = [36.0, 66.0, 96.0, 126.0]
    col_w = (gx1 - gx0) / 3.0
    col_xs = [gx0 + c * col_w for c in range(3)]

    matrix = [
        ["I", "V1", "aVR"] if swap_labels else ["I", "aVR", "V1"],
        ["II", "V2", "aVL"] if swap_labels else ["II", "aVL", "V2"],
        ["III", "V3", "aVF"] if swap_labels else ["III", "aVF", "V3"],
    ]

    for r_idx, b_y in enumerate(row_ys[:3]):
        # Calibration pulse at start of row (1.0 mV = 10 mm tall, pulse_width_mm wide)
        px0 = gx0 + 0.2
        px1 = px0 + pulse_width_mm
        scene.ops.append(
            sr.Line(
                ((gx0, b_y), (px0, b_y), (px0, b_y - 10.0), (px1, b_y - 10.0), (px1, b_y), (px1 + 1.5, b_y)),
                (20, 20, 20),
                0.35,
            )
        )
        for c_idx, lbl in enumerate(matrix[r_idx]):
            cx0 = col_xs[c_idx]
            cx1 = col_xs[c_idx + 1] if c_idx < 2 else gx1
            tx0 = cx0 + (0.2 + pulse_width_mm + 2.5 if c_idx == 0 else 0.5)
            xs = np.linspace(tx0, cx1 - 1.5, 220)
            ys = b_y - 3.5 * np.exp(-((((xs - tx0) % 18.0) - 9.0) ** 2) / 0.8)
            scene.ops.append(sr.Line(tuple((float(px), float(py)) for px, py in zip(xs, ys)), (20, 20, 20), 0.35))

    # Row 3: full-width Lead II rhythm strip
    rb_y = row_ys[3]
    px0 = gx0 + 0.2
    px1 = px0 + pulse_width_mm
    scene.ops.append(
        sr.Line(
            ((gx0, rb_y), (px0, rb_y), (px0, rb_y - 10.0), (px1, rb_y - 10.0), (px1, rb_y), (px1 + 1.5, rb_y)),
            (20, 20, 20),
            0.35,
        )
    )
    rxs = np.linspace(gx0 + 0.2 + pulse_width_mm + 2.5, gx1 - 1.5, 520)
    rys = rb_y - 3.8 * np.exp(-((((rxs - gx0) % 18.0) - 9.0) ** 2) / 0.8)
    scene.ops.append(sr.Line(tuple((float(px), float(py)) for px, py in zip(rxs, rys)), (20, 20, 20), 0.35))

    img = sr.render_raster(scene, dpi=150)
    if not omit_labels:
        draw = ImageDraw.Draw(img)
        px_per_mm = 150.0 / 25.4
        font = None
        for fp in ("arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
            try:
                font = ImageFont.truetype(fp, 20)
                break
            except OSError:
                continue
        if font is None:
            font = ImageFont.load_default(size=20)
        for r_idx, b_y in enumerate(row_ys[:3]):
            by_px = int(round(b_y * px_per_mm))
            for c_idx, lbl in enumerate(matrix[r_idx]):
                lx_mm = col_xs[c_idx] + (1.2 if c_idx == 0 else 0.5)
                cx_px = int(round(lx_mm * px_per_mm))
                draw.text((cx_px, by_px - 38), lbl, fill=(0, 0, 0), font=font)
        draw.text((int(round((gx0 + 1.2) * px_per_mm)), int(round(rb_y * px_per_mm)) - 38), "II", fill=(0, 0, 0), font=font)
    return sr.build_pdf([sr.raster_pdf_page(img, dpi=150)])


def test_upright_3x3_rhythm_verified_labels_and_distinct_rhythm_strip():
    pdf = _make_3x3_rhythm_pdf()
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.layout == LayoutType.LAYOUT_3X3_RHYTHM
    assert res.calibration.state == CalibrationState.DETECTED
    assert res.calibration.paper_speed_mm_s == 25.0
    assert res.calibration.voltage_gain_mm_mv == 10.0

    expected_leads = {"I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "II_rhythm"}
    assert set(res.leads.keys()) == expected_leads
    assert res.leads["II"].duration_seconds != res.leads["II_rhythm"].duration_seconds
    for name in expected_leads:
        assert res.leads[name].status == LeadExtractionStatus.SUCCESS
        assert res.leads[name].is_calibrated is True


def test_3x3_rhythm_uncorroborated_speed_recovers_labels_uncalibrated_in_pixels():
    # ~16 mm/s pulse width (3.2 mm = 16.0 mm/s for 0.2s pulse) -> not a standard speed
    pdf = _make_3x3_rhythm_pdf(pulse_width_mm=3.2)
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.layout == LayoutType.LAYOUT_3X3_RHYTHM
    assert res.calibration.state == CalibrationState.UNKNOWN
    assert res.calibration.is_calibrated is False
    assert 13.0 <= float(res.calibration.evidence["raw_speed_mm_s"]) <= 19.0
    assert set(res.leads.keys()) == {"I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "II_rhythm"}
    assert all(lw.status == LeadExtractionStatus.UNCALIBRATED and not lw.is_calibrated for lw in res.leads.values())
    assert all(lw.raw_y_pixels is not None and len(lw.raw_y_pixels) > 0 for lw in res.leads.values())


def test_3x3_rhythm_rejects_swapped_or_missing_labels():
    swapped = _make_3x3_rhythm_pdf(swap_labels=True)
    res_swap = digitize_ecg_pdf(swapped, page_index=0, dpi=150)
    assert res_swap.layout == LayoutType.UNKNOWN
    assert res_swap.leads == {}

    omitted = _make_3x3_rhythm_pdf(omit_labels=True)
    res_omit = digitize_ecg_pdf(omitted, page_index=0, dpi=150)
    assert res_omit.layout == LayoutType.UNKNOWN
    assert res_omit.leads == {}
