"""Phase 12 synthetic 6x2 row-separation benchmark tests."""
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


def _make_6x2_pdf(
    *,
    row_pitch_mm: float = 24.0,
    r_amp_mm: float = 6.0,
    s_amp_mm: float = 2.0,
    beats_per_col: int = 4,
    return_gt: bool = False,
):
    """Build a synthetic upright 6x2 ECG PDF with known labels, baselines, pulses, and waveforms."""
    w_mm, h_mm = 295.0, max(130.0, 42.0 + 6.0 * row_pitch_mm)
    scene = sr.Scene(width_mm=w_mm, height_mm=h_mm)
    gx0, gy0, gx1, gy1 = 15.0, 14.0, 280.0, h_mm - 14.0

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

    first_row_y = gy0 + 18.0
    row_ys = [first_row_y + r * row_pitch_mm for r in range(6)]
    col_w = (gx1 - gx0) / 2.0
    col_xs = [gx0, gx0 + col_w]

    left_leads = ["I", "II", "III", "aVR", "aVL", "aVF"]
    right_leads = ["V1", "V2", "V3", "V4", "V5", "V6"]
    matrix = [[left_leads[r], right_leads[r]] for r in range(6)]

    gt_signals: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for r_idx, b_y in enumerate(row_ys):
        for c_idx in range(2):
            lead_name = matrix[r_idx][c_idx]
            cx0 = col_xs[c_idx]
            cx1 = col_xs[c_idx + 1] if c_idx == 0 else gx1
            px0 = cx0 + 1.5
            px1 = px0 + 5.0
            scene.ops.append(
                sr.Line(
                    ((cx0, b_y), (px0, b_y), (px0, b_y - 10.0), (px1, b_y - 10.0), (px1, b_y), (px1 + 1.5, b_y)),
                    (20, 20, 20),
                    0.35,
                )
            )
            tx0 = px1 + 2.5
            tx1 = cx1 - 2.0
            xs = np.linspace(tx0, tx1, 750)
            # Slightly vary beat count per row so each row has a distinct reference waveform
            row_beats = max(1, beats_per_col + (r_idx % 3) - 1)
            period = (tx1 - tx0) / row_beats
            phase = ((xs - tx0) % period) / period
            r_spike = r_amp_mm * np.exp(-((phase - 0.35) ** 2) / 0.004)
            s_dip = s_amp_mm * np.exp(-((phase - 0.42) ** 2) / 0.004)
            ys = b_y - r_spike + s_dip
            scene.ops.append(sr.Line(tuple((float(px), float(py)) for px, py in zip(xs, ys)), (20, 20, 20), 0.35))
            t_s = (xs - tx0) / 25.0
            v_mv = (r_spike - s_dip) / 10.0
            gt_signals[lead_name] = (t_s, v_mv)

    img = sr.render_raster(scene, dpi=150)
    draw = ImageDraw.Draw(img)
    px_per_mm = 150.0 / 25.4
    font = None
    for fp in ("arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        try:
            font = ImageFont.truetype(fp, 19)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default(size=19)
    for r_idx, b_y in enumerate(row_ys):
        by_px = int(round(b_y * px_per_mm))
        for c_idx, lbl in enumerate(matrix[r_idx]):
            lx_mm = col_xs[c_idx] + 2.0
            cx_px = int(round(lx_mm * px_per_mm))
            draw.text((cx_px, by_px - 38), lbl, fill=(0, 0, 0), font=font)
    pdf_bytes = sr.build_pdf([sr.raster_pdf_page(img, dpi=150)])
    return (pdf_bytes, gt_signals) if return_gt else pdf_bytes


def test_6x2_clean_upright_control():
    pdf = _make_6x2_pdf(row_pitch_mm=24.0, r_amp_mm=6.0, s_amp_mm=2.0, beats_per_col=4)
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.layout == LayoutType.LAYOUT_6X2
    assert res.layout_evidence.get("row_bands_detected") == 6
    assert res.calibration.state == CalibrationState.DETECTED
    assert len(res.leads) == 12
    verified = [k for k, v in res.leads.items() if v.status == LeadExtractionStatus.SUCCESS]
    assert len(verified) == 12


def test_6x2_tall_tight_but_separable_traces():
    # Visually separable (19.5 mm pitch > 7.5 + 2.0 = 9.5 mm peak-to-trough), high beat density
    pdf, gt_signals = _make_6x2_pdf(row_pitch_mm=19.5, r_amp_mm=7.5, s_amp_mm=2.0, beats_per_col=9, return_gt=True)
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.layout_evidence.get("row_bands_detected") == 6
    assert res.layout == LayoutType.LAYOUT_6X2
    assert res.calibration.state == CalibrationState.DETECTED
    assert len(res.leads) == 12
    for lead_name, lw in res.leads.items():
        assert lw.status == LeadExtractionStatus.SUCCESS
        assert lw.label_verified is True
        assert lw.time_seconds is not None and lw.voltage_mv is not None
        ext_t = np.asarray(lw.time_seconds, dtype=np.float64)
        ext_v = np.asarray(lw.voltage_mv, dtype=np.float64)
        valid = np.isfinite(ext_v) & (ext_t >= 0.35)
        gt_t, gt_v = gt_signals[lead_name]

        def _best_corr(ref_t: np.ndarray, ref_v: np.ndarray) -> float:
            best = -1.0
            for dt in np.linspace(-0.45, 0.45, 181):
                interp_v = np.interp(ext_t[valid] + dt, ref_t, ref_v)
                if np.std(interp_v) > 1e-9 and np.std(ext_v[valid]) > 1e-9:
                    c = float(np.corrcoef(ext_v[valid], interp_v)[0, 1])
                    if c > best:
                        best = c
            return best

        corr = _best_corr(gt_t, gt_v)
        assert corr >= 0.90, f"Lead {lead_name} waveform correlation too low ({corr:.3f}); possible row contamination"


def test_6x2_genuinely_overlapping_traces_no_confident_mislabeling():
    # Genuinely overlapping (+10 mm / -10 mm across 12 mm pitch -> 20 mm > 12 mm)
    pdf = _make_6x2_pdf(row_pitch_mm=12.0, r_amp_mm=10.0, s_amp_mm=10.0, beats_per_col=8)
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    # Must not produce confidently mislabeled leads
    confident_mislabeled = [
        k for k, v in res.leads.items() if v.label_verified and v.detected_label != k
    ]
    assert confident_mislabeled == []
