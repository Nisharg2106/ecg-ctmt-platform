"""Phase 12 regression tests for boundary-exit clipping vs. clean high-amplitude, interior gap, and row overlap."""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from digitization.layout_detector import LeadRegion
from digitization.schema import CalibrationResult, CalibrationState, LeadExtractionStatus
from digitization.waveform_extractor import extract_lead_waveform


def _render_roi(
    *,
    dpi: int = 200,
    gain_mm_mv: float = 10.0,
    duration_s: float = 2.5,
    r_amp_mv: float = 1.2,
    gap_window_s: tuple[float, float] | None = None,
    add_neighbor_overlap: bool = False,
):
    px_per_mm = dpi / 25.4
    speed = 25.0
    px_per_s = px_per_mm * speed
    px_per_mv = px_per_mm * gain_mm_mv

    h_box = int(round(55.0 * (dpi / 100.0)))
    w_box = int(round(duration_s * px_per_s)) + 40
    baseline_rel = round(0.60 * h_box, 2)

    fs = 500
    t = np.arange(int(round(duration_s * fs)), dtype=np.float64) / fs
    v = np.full_like(t, 0.08)
    for bt in np.arange(0.45, duration_s - 0.30, 0.80):
        v += r_amp_mv * np.exp(-0.5 * ((t - bt) / 0.012) ** 2)
        v -= 0.30 * np.exp(-0.5 * ((t - (bt + 0.028)) / 0.012) ** 2)
        v += 0.26 * np.exp(-0.5 * ((t - (bt + 0.22)) / 0.045) ** 2)

    img = Image.new("L", (w_box, h_box), 255)
    draw = ImageDraw.Draw(img)
    xs = 20.0 + t * px_per_s
    ys = baseline_rel - v * px_per_mv

    if gap_window_s is not None:
        g0, g1 = gap_window_s
        idx_l = np.where(t < g0)[0]
        idx_r = np.where(t > g1)[0]
        draw.line([(float(xs[i]), float(ys[i])) for i in idx_l], fill=0, width=2)
        draw.line([(float(xs[i]), float(ys[i])) for i in idx_r], fill=0, width=2)
    else:
        draw.line([(float(xs[i]), float(ys[i])) for i in range(len(t))], fill=0, width=2)

    if add_neighbor_overlap:
        ys_nb = (baseline_rel - 0.28 * h_box) - (0.8 * np.exp(-0.5 * ((t - 1.0) / 0.02) ** 2)) * px_per_mv
        draw.line([(float(xs[i]), float(ys_nb[i])) for i in range(len(t))], fill=0, width=2)

    gray = np.array(img, dtype=np.uint8)
    region = LeadRegion(
        lead_name="V3",
        row_index=0,
        col_index=0,
        box=(0, 0, w_box, h_box),
        trace_x_start=18,
        trace_x_end=w_box - 10,
        baseline_y_abs=baseline_rel,
        has_cal_pulse=True,
        expected_start_s=0.0,
        expected_duration_s=duration_s,
        label_verified=True,
        detected_label="V3",
        label_confidence=0.95,
    )
    cal = CalibrationResult(
        state=CalibrationState.DETECTED,
        paper_speed_mm_s=speed,
        voltage_gain_mm_mv=gain_mm_mv,
        px_per_mm=px_per_mm,
        confidence=0.95,
    )
    return gray, region, cal


def test_boundary_exit_gap_clipping_rejected_and_gap_not_reconstructed():
    gray, region, cal = _render_roi(dpi=200, gain_mm_mv=10.0, duration_s=10.0, r_amp_mv=1.80)
    lw = extract_lead_waveform(gray, region, cal, dpi=200)
    assert lw.status == LeadExtractionStatus.OVERLAP_OR_CLIPPED
    assert lw.missing_sample_count > 0
    assert any(np.isnan(v) for v in lw.voltage_mv)


def test_clean_high_amplitude_inside_roi_stays_success():
    # baseline_rel = 66 px; at 200 DPI 10 mm/mV (78.74 px/mV), +0.72 mV + 0.08 baseline = 63 px above baseline (y ~ 3 px, inside)
    gray, region, cal = _render_roi(dpi=200, gain_mm_mv=10.0, duration_s=2.5, r_amp_mv=0.68)
    lw = extract_lead_waveform(gray, region, cal, dpi=200)
    assert lw.status == LeadExtractionStatus.SUCCESS
    assert lw.missing_sample_count == 0


def test_interior_obscured_gap_stays_success_and_preserves_missing_samples():
    gray, region, cal = _render_roi(
        dpi=200,
        gain_mm_mv=10.0,
        duration_s=2.5,
        r_amp_mv=0.65,
        gap_window_s=(1.10, 1.40),
    )
    lw = extract_lead_waveform(gray, region, cal, dpi=200)
    assert lw.status == LeadExtractionStatus.SUCCESS
    assert lw.missing_sample_count > 20
    assert any(np.isnan(v) for v in lw.voltage_mv)


def test_row_overlap_still_rejected():
    gray, region, cal = _render_roi(
        dpi=150,
        gain_mm_mv=10.0,
        duration_s=5.0,
        r_amp_mv=0.70,
        add_neighbor_overlap=True,
    )
    lw = extract_lead_waveform(gray, region, cal, dpi=150)
    assert lw.status == LeadExtractionStatus.OVERLAP_OR_CLIPPED
