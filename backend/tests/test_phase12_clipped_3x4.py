"""Phase 12 tests for clipped 3x4 ECG layout (aVR/V1/V4, aVL/V2/V5, aVF/V3/V6; no I/II/III, no II_rhythm)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "ml" / "datasets") not in sys.path:
    sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_render as sr  # noqa: E402
from digitization.pipeline import digitize_ecg_pdf
from digitization.schema import CalibrationState, LayoutType, LeadExtractionStatus


def _make_clipped_3x4_pdf(
    *,
    swap_labels: bool = False,
    omit_labels: bool = False,
    include_footer_band: bool = False,
) -> bytes:
    """Build a synthetic clipped 3x4 ECG PDF with 3 visible columns (aVR/V1/V4, aVL/V2/V5, aVF/V3/V6)."""
    w_mm, h_mm = 246.0, 150.0
    scene = sr.Scene(width_mm=w_mm, height_mm=h_mm)
    gx0, gy0, gx1, gy1 = 15.0, 18.0, 231.0, 132.0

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

    row_ys = [36.0, 66.0, 96.0]
    col_w = (gx1 - gx0) / 3.0
    col_xs = [gx0 + c * col_w for c in range(3)]

    matrix = [
        ["aVR", "V4", "V1"] if swap_labels else ["aVR", "V1", "V4"],
        ["aVL", "V5", "V2"] if swap_labels else ["aVL", "V2", "V5"],
        ["aVF", "V6", "V3"] if swap_labels else ["aVF", "V3", "V6"],
    ]

    for r_idx, b_y in enumerate(row_ys):
        px0 = gx0 + 6.5
        px1 = px0 + 5.0
        scene.ops.append(
            sr.Line(
                ((gx0, b_y), (px0, b_y), (px0, b_y - 10.0), (px1, b_y - 10.0), (px1, b_y), (px1 + 1.5, b_y)),
                (20, 20, 20),
                0.35,
            )
        )
        for c_idx in range(3):
            cx0 = col_xs[c_idx]
            cx1 = col_xs[c_idx + 1] if c_idx < 2 else gx1
            tx0 = cx0 + (6.5 + 5.0 + 2.0 if c_idx == 0 else 0.5)
            xs = np.linspace(tx0, cx1 - 1.5, 200)
            ys = b_y - 3.5 * np.exp(-((((xs - tx0) % 18.0) - 9.0) ** 2) / 0.8)
            scene.ops.append(sr.Line(tuple((float(px), float(py)) for px, py in zip(xs, ys)), (20, 20, 20), 0.35))

    if include_footer_band:
        # Thin footer baseline/text band producing a 4th detected row band (must not become II_rhythm)
        fy = 122.0
        fxs = np.linspace(gx0 + 1.0, gx1 - 1.0, 260)
        fys = fy - 0.6 * np.sin(2.0 * np.pi * (fxs - gx0) / 6.0)
        scene.ops.append(sr.Line(tuple((float(px), float(py)) for px, py in zip(fxs, fys)), (40, 40, 40), 0.35))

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
        for r_idx, b_y in enumerate(row_ys):
            by_px = int(round(b_y * px_per_mm))
            for c_idx, lbl in enumerate(matrix[r_idx]):
                lx_mm = col_xs[c_idx] + (6.8 if c_idx == 0 else 0.5)
                cx_px = int(round(lx_mm * px_per_mm))
                draw.text((cx_px, by_px - 38), lbl, fill=(0, 0, 0), font=font)
    return sr.build_pdf([sr.raster_pdf_page(img, dpi=150)])


def test_clipped_3x4_recovers_nine_leads_and_calibration():
    pdf = _make_clipped_3x4_pdf()
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.layout == LayoutType.LAYOUT_3X4_CLIPPED_LEFT
    assert res.calibration.state == CalibrationState.DETECTED
    assert res.calibration.paper_speed_mm_s == 25.0
    assert res.calibration.voltage_gain_mm_mv == 10.0

    expected_leads = {"aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"}
    assert set(res.leads.keys()) == expected_leads
    assert "II_rhythm" not in res.leads
    for name in expected_leads:
        assert res.leads[name].is_calibrated is True
        assert res.leads[name].voltage_mv is not None and len(res.leads[name].voltage_mv) > 0
        if name.startswith("V"):
            assert res.leads[name].status == LeadExtractionStatus.SUCCESS
            assert res.leads[name].label_verified is True
        else:
            assert res.leads[name].status in (LeadExtractionStatus.SUCCESS, LeadExtractionStatus.PARTIAL)


def test_clipped_3x4_with_footer_band_emits_no_rhythm_strip():
    pdf = _make_clipped_3x4_pdf(include_footer_band=True)
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.layout == LayoutType.LAYOUT_3X4_CLIPPED_LEFT
    assert res.layout_evidence.get("row_bands_detected") == 4
    expected_leads = {"aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"}
    assert set(res.leads.keys()) == expected_leads
    assert "II_rhythm" not in res.leads


def test_clipped_3x4_rejects_swapped_and_unlabeled_fixtures():
    swapped_pdf = _make_clipped_3x4_pdf(swap_labels=True)
    res_swapped = digitize_ecg_pdf(swapped_pdf, page_index=0, dpi=150)
    assert res_swapped.layout == LayoutType.UNKNOWN
    assert len(res_swapped.leads) == 0

    unlabeled_pdf = _make_clipped_3x4_pdf(omit_labels=True)
    res_unlabeled = digitize_ecg_pdf(unlabeled_pdf, page_index=0, dpi=150)
    assert res_unlabeled.layout == LayoutType.UNKNOWN
    assert len(res_unlabeled.leads) == 0
