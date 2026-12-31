"""Phase 12 regression tests for 12x1 valley-based row-boundary selection."""
from __future__ import annotations

import numpy as np
from PIL import ImageDraw

from digitization.pipeline import digitize_ecg_pdf
from digitization.schema import LayoutType, LeadExtractionStatus
from tests.fixtures.phase11.ecg_generator import EcgRenderConfig, render_ecg_page
from tests.fixtures.phase11.ecg_signal_math import EcgGroundTruth, LEAD_NAMES_12


def _make_12x1_gt(per_lead_signals: dict[str, list[float]], seed: int = 101) -> EcgGroundTruth:
    return EcgGroundTruth(
        sample_rate_hz=500,
        duration_s=10.0,
        heart_rate_bpm=72.0,
        lead_names=list(LEAD_NAMES_12),
        clean_signals=per_lead_signals,
        noisy_signals=None,
        calibration_pulse={"amplitude_mv": 1.0, "duration_s": 0.2},
        math_validation={"source": "synthetic_12x1_row_bounds"},
        noise_config=None,
        seed=seed,
    )


def _base_wave(r_amp: float = 0.7, s_amp: float = 0.2) -> list[float]:
    t = np.arange(5000, dtype=np.float64) / 500.0
    v = np.zeros_like(t)
    for bt in np.arange(0.6, 9.6, 0.85):
        v += r_amp * np.exp(-0.5 * ((t - bt) / 0.012) ** 2)
        v -= s_amp * np.exp(-0.5 * ((t - (bt + 0.03)) / 0.014) ** 2)
        v += 0.20 * np.exp(-0.5 * ((t - (bt + 0.22)) / 0.045) ** 2)
    return v.tolist()


def test_deep_s_waves_with_clear_separation_recover_and_match_waveform():
    # V1..V4 have deep downward S-waves (-1.45 mV) and small R-waves (+0.20 mV),
    # while remaining rows stay compact (+0.35 mV / -0.15 mV) so clear whitespace separates rows.
    signals = {}
    for ld in LEAD_NAMES_12:
        if ld in ("V1", "V2", "V3", "V4"):
            signals[ld] = _base_wave(r_amp=0.20, s_amp=1.45)
        else:
            signals[ld] = _base_wave(r_amp=0.35, s_amp=0.15)

    gt = _make_12x1_gt(signals, seed=201)
    cfg = EcgRenderConfig(layout="12x1", paper_speed_mm_s=25.0, voltage_gain_mm_mv=5.0, grid_style="pink", dpi=200)
    img = render_ecg_page(gt, cfg)
    import io
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=200.0)
    res = digitize_ecg_pdf(buf.getvalue(), page_index=0, dpi=200)

    assert res.layout == LayoutType.LAYOUT_12X1
    # Verify non-overlapping disjoint ROI y-bounds across all 12 rows
    boxes = [res.leads[ld].lead_box for ld in LEAD_NAMES_12]
    for i in range(11):
        assert boxes[i][3] <= boxes[i + 1][1], f"Row {i} overlaps row {i+1}: {boxes[i]} vs {boxes[i+1]}"

    t_grid = np.arange(5000, dtype=np.float64) / 500.0
    for ld in ("V1", "V2", "V3", "V4"):
        lw = res.leads[ld]
        assert lw.status == LeadExtractionStatus.SUCCESS, f"{ld} failed: {lw.status} ({lw.error_message})"
        xt = np.asarray(lw.time_seconds, dtype=np.float64)
        yv = np.asarray(lw.voltage_mv, dtype=np.float64)
        fin = np.isfinite(xt) & np.isfinite(yv)
        ext_500 = np.interp(t_grid, xt[fin], yv[fin])
        ref_500 = np.asarray(signals[ld], dtype=np.float64)
        corr = float(np.corrcoef(ext_500 - np.median(ext_500), ref_500 - np.median(ref_500))[0, 1])
        rmse = float(np.sqrt(np.mean(((ext_500 - np.median(ext_500)) - (ref_500 - np.median(ref_500))) ** 2)))
        assert corr > 0.95, f"{ld} correlation too low: {corr}"
        assert rmse < 0.12, f"{ld} RMSE too high: {rmse}"


def test_genuine_row_overlap_still_flagged():
    signals = {ld: _base_wave(r_amp=0.60, s_amp=0.20) for ld in LEAD_NAMES_12}
    # Force III to physically collide into aVR below it (-3.2 mV downward excursion)
    signals["III"] = _base_wave(r_amp=0.40, s_amp=3.20)
    gt = _make_12x1_gt(signals, seed=202)
    cfg = EcgRenderConfig(layout="12x1", paper_speed_mm_s=25.0, voltage_gain_mm_mv=5.0, grid_style="pink", dpi=200)
    img = render_ecg_page(gt, cfg)
    import io
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=200.0)
    res = digitize_ecg_pdf(buf.getvalue(), page_index=0, dpi=200)

    assert res.layout == LayoutType.LAYOUT_12X1
    assert res.leads["III"].status == LeadExtractionStatus.OVERLAP_OR_CLIPPED


def test_clean_12x1_and_obscured_gap_preserve_behavior():
    signals = {ld: _base_wave(r_amp=0.70, s_amp=0.20) for ld in LEAD_NAMES_12}
    gt = _make_12x1_gt(signals, seed=203)
    cfg = EcgRenderConfig(layout="12x1", paper_speed_mm_s=25.0, voltage_gain_mm_mv=5.0, grid_style="pink", dpi=200)
    img = render_ecg_page(gt, cfg)

    # Clean control
    import io
    buf_clean = io.BytesIO()
    img.save(buf_clean, "PDF", resolution=200.0)
    res_clean = digitize_ecg_pdf(buf_clean.getvalue(), page_index=0, dpi=200)
    assert res_clean.layout == LayoutType.LAYOUT_12X1
    assert all(res_clean.leads[ld].status == LeadExtractionStatus.SUCCESS for ld in LEAD_NAMES_12)

    # Obscured-gap control: whiteout an interior 0.3s window in Lead II
    img_gap = img.copy()
    draw = ImageDraw.Draw(img_gap)
    ii_box = res_clean.leads["II"].lead_box
    x_mid = (ii_box[0] + ii_box[2]) // 2
    draw.rectangle([(x_mid - 30, ii_box[1] + 5), (x_mid + 30, ii_box[3] - 5)], fill=(255, 255, 255))
    buf_gap = io.BytesIO()
    img_gap.save(buf_gap, "PDF", resolution=200.0)
    res_gap = digitize_ecg_pdf(buf_gap.getvalue(), page_index=0, dpi=200)

    lw_ii = res_gap.leads["II"]
    assert lw_ii.status == LeadExtractionStatus.SUCCESS
    assert lw_ii.missing_sample_count > 20
    assert any(np.isnan(v) for v in lw_ii.voltage_mv)


def test_narrow_single_column_spike_crossing_roi_top_stays_clipped():
    signals = {ld: _base_wave(r_amp=0.50, s_amp=0.20) for ld in LEAD_NAMES_12}
    # Add a single sharp 1-sample spike (+2.6 mV) on aVF that exits the top of aVF's ROI without a NaN gap
    avf = np.asarray(signals["aVF"], dtype=np.float64)
    avf[800] = 2.60
    signals["aVF"] = avf.tolist()

    gt = _make_12x1_gt(signals, seed=204)
    cfg = EcgRenderConfig(layout="12x1", paper_speed_mm_s=25.0, voltage_gain_mm_mv=5.0, grid_style="pink", dpi=200)
    img = render_ecg_page(gt, cfg)
    import io
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=200.0)
    res = digitize_ecg_pdf(buf.getvalue(), page_index=0, dpi=200)

    assert res.layout == LayoutType.LAYOUT_12X1
    assert res.leads["aVF"].status == LeadExtractionStatus.OVERLAP_OR_CLIPPED
