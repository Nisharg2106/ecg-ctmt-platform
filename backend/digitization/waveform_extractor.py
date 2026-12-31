"""ECG Waveform Extraction Engine.

Performs adaptive grid suppression under variable contrast/illumination,
label isolation, continuity-guided vertical centroid extraction, clipping/overlap
detection, missing-sample tracking, and calibrated physical unit conversion.
"""

from __future__ import annotations

from typing import List, Optional, Tuple

import cv2
import numpy as np

from .label_verifier import compute_adaptive_trace_mask
from .layout_detector import LeadRegion
from .schema import CalibrationResult, LeadExtractionStatus, LeadWaveform


def _suppress_grid_and_labels(
    gray_box: np.ndarray,
    baseline_rel: float,
    dpi: int,
    has_cal_pulse: bool,
) -> Tuple[np.ndarray, float]:
    """Isolate ECG waveform ink adaptively and mask out floating lead labels."""
    dark_mask, peak_delta = compute_adaptive_trace_mask(
        gray_box, sensitivity=0.45, min_contrast_delta=28.0
    )

    h, w = dark_mask.shape
    if h == 0 or w == 0 or peak_delta < 28.0:
        return dark_mask, peak_delta

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(dark_mask, connectivity=8)
    label_zone_x_max = int(round(45 * (dpi / 100.0)))
    min_trace_span_px = max(12, int(round(12 * (dpi / 100.0))))

    cleaned = dark_mask.copy()
    for lbl in range(1, num_labels):
        comp_x = int(stats[lbl, cv2.CC_STAT_LEFT])
        comp_y = int(stats[lbl, cv2.CC_STAT_TOP])
        comp_w = int(stats[lbl, cv2.CC_STAT_WIDTH])
        comp_h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        comp_bot = comp_y + comp_h

        is_in_label_zone = (not has_cal_pulse) and (comp_x < label_zone_x_max) and (comp_bot < baseline_rel - 4)
        is_small_text = (comp_w < min_trace_span_px * 3) and (comp_h < int(round(20 * (dpi / 100.0))))
        if is_in_label_zone and is_small_text:
            cleaned[labels == lbl] = 0
            continue

        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area <= 3:
            cleaned[labels == lbl] = 0

    return cleaned, peak_delta


def extract_lead_waveform(
    gray: np.ndarray,
    region: LeadRegion,
    calibration: CalibrationResult,
    dpi: int = 150,
    horizontal_overflow: bool = False,
) -> LeadWaveform:
    """Extract waveform time/voltage (or pixel) samples for a single LeadRegion."""
    x0, y0, x1, y1 = region.box
    tx0 = max(x0, region.trace_x_start)
    tx1 = min(x1, region.trace_x_end)

    if tx1 <= tx0 + 10 or y1 <= y0 + 10:
        return LeadWaveform(
            lead_name=region.lead_name,
            status=LeadExtractionStatus.FAILED,
            is_calibrated=calibration.is_calibrated,
            lead_box=region.box,
            baseline_y_px=region.baseline_y_abs,
            label_verified=region.label_verified,
            detected_label=region.detected_label,
            label_confidence=region.label_confidence,
            error_message="Degenerate trace bounding box",
        )

    gray_trace = gray[y0:y1, tx0:tx1]
    baseline_rel = region.baseline_y_abs - y0

    ink_mask, peak_delta = _suppress_grid_and_labels(
        gray_trace,
        baseline_rel=baseline_rel,
        dpi=dpi,
        has_cal_pulse=region.has_cal_pulse,
    )

    col_any = ink_mask.any(axis=0)
    active_cols = np.where(col_any)[0]
    if len(active_cols) < 10 or peak_delta < 28.0:
        return LeadWaveform(
            lead_name=region.lead_name,
            status=LeadExtractionStatus.MISSING_LEAD,
            is_calibrated=calibration.is_calibrated,
            lead_box=region.box,
            baseline_y_px=region.baseline_y_abs,
            label_verified=region.label_verified,
            detected_label=region.detected_label,
            label_confidence=region.label_confidence,
            error_message="No readable waveform contrast/ink pixels detected in lead region",
        )

    first_col = int(active_cols[0])
    last_col = int(active_cols[-1])
    if calibration.is_calibrated and calibration.px_per_mm and calibration.paper_speed_mm_s:
        expected_px = int(round((region.expected_duration_s + 0.08) * calibration.paper_speed_mm_s * calibration.px_per_mm))
        if last_col > expected_px:
            last_col = min(last_col, expected_px)

    # Vertical clipping check is evaluated after tracing valid_y (so stray neighbor labels at edges don't trigger falsely)
    h_box = ink_mask.shape[0]

    # Smooth local background estimate for shading-invariant sub-pixel intensity refinement
    bg_local = float(np.percentile(gray_trace, 90))

    raw_x: List[int] = []
    raw_y: List[float] = []
    seg_bounds: List[Optional[Tuple[int, int]]] = []
    missing_count = 0
    multi_component_cols = 0
    prev_y: float = baseline_rel
    start_col = first_col

    for c in range(start_col, last_col + 1):
        ys = np.where(ink_mask[:, c])[0]
        if len(ys) == 0:
            missing_count += 1
            raw_x.append(tx0 + c)
            raw_y.append(float("nan"))
            seg_bounds.append(None)
            continue

        splits = np.where(np.diff(ys) > 10)[0] + 1
        if len(splits) > 0:
            segs = np.split(ys, splits)
            substantial = [s for s in segs if len(s) >= 2]
            if len(substantial) >= 2:
                multi_component_cols += 1
            pool = substantial if substantial else segs
            chosen_seg = min(pool, key=lambda s: abs(float(np.mean(s)) - prev_y))
            y_val = float(np.mean(chosen_seg))
        else:
            chosen_seg = ys
            y_val = float(np.mean(ys))
        seg_bounds.append((int(chosen_seg[0]), int(chosen_seg[-1])))

        y_int_lo = max(0, int(np.floor(y_val)) - 1)
        y_int_hi = min(gray_trace.shape[0], int(np.ceil(y_val)) + 2)
        patch = bg_local - gray_trace[y_int_lo:y_int_hi, c].astype(np.float64)
        patch = np.maximum(patch - 0.15 * peak_delta, 0.0)
        if patch.sum() > 0:
            y_coords = np.arange(y_int_lo, y_int_hi, dtype=np.float64)
            y_val = float(np.sum(y_coords * patch) / np.sum(patch))

        abs_y = y0 + y_val
        raw_x.append(tx0 + c)
        raw_y.append(abs_y)
        prev_y = y_val

    valid_y = np.array([v for v in raw_y if not np.isnan(v)], dtype=np.float64)
    total_cols = len(raw_x)
    valid_count = len(valid_y)

    if valid_count < 10:
        return LeadWaveform(
            lead_name=region.lead_name,
            status=LeadExtractionStatus.FAILED,
            is_calibrated=calibration.is_calibrated,
            raw_x_pixels=raw_x,
            raw_y_pixels=raw_y,
            sample_count=total_cols,
            missing_sample_count=missing_count,
            lead_box=region.box,
            baseline_y_px=region.baseline_y_abs,
            label_verified=region.label_verified,
            detected_label=region.detected_label,
            label_confidence=region.label_confidence,
            error_message="Insufficient valid samples extracted",
        )

    missing_frac = missing_count / max(1, total_cols)
    ptp_px = float(np.ptp(valid_y))
    std_px = float(np.std(valid_y))
    is_flatline = (ptp_px < 1.8) and (std_px < 0.45)

    # Multi-trace overlap inside ROI: ignore isolated neighbor-label text near bottom edge
    # by checking only components near the middle of the vertical ROI
    mid_lo = max(0, int(round(baseline_rel - 0.45 * h_box)))
    mid_hi = min(h_box, int(round(baseline_rel + 0.45 * h_box)))
    # Recount genuine multi-trace collisions along the active trace band (mid_lo..mid_hi)
    interior_multi = 0
    for idx_c, c in enumerate(range(start_col, last_col + 1)):
        ys_m = np.where(ink_mask[mid_lo:mid_hi, c])[0]
        if len(ys_m) >= 2 and np.any(np.diff(ys_m) > 10):
            interior_multi += 1

    # Detect genuine boundary-exit clipping where a steep peak leaves the ROI top/bottom and re-enters after a gap
    boundary_gap_clipped = False
    n_sb = len(seg_bounds)
    idx_sb = 0
    while idx_sb < n_sb:
        if seg_bounds[idx_sb] is None:
            g_start = idx_sb
            while idx_sb < n_sb and seg_bounds[idx_sb] is None:
                idx_sb += 1
            g_end = idx_sb - 1
            if g_start > 0 and g_end + 1 < n_sb:
                b_before = seg_bounds[g_start - 1]
                b_after = seg_bounds[g_end + 1]
                if b_before is not None and b_after is not None:
                    top_exit = (b_before[0] <= 1) and (b_after[0] <= 1)
                    bot_exit = (b_before[1] >= h_box - 2) and (b_after[1] >= h_box - 2)
                    if top_exit or bot_exit:
                        boundary_gap_clipped = True
                        break
        else:
            idx_sb += 1

    # Also flag single-column boundary exits where the selected trace segment touches y=0 or y=h_box-1
    boundary_touch_clipped = any(
        b is not None and (b[0] == 0 or b[1] >= h_box - 1)
        for b in seg_bounds
    )

    # Compute genuine trace vertical clipping (using valid_y against ROI bounds, boundary-exit gap, or border touch)
    vertical_clipped_or_overlap = bool(
        boundary_gap_clipped
        or boundary_touch_clipped
        or np.any(valid_y <= (y0 + 2.0))
        or np.any(valid_y >= (y1 - 2.5))
    )

    has_overlap_or_clip = (
        vertical_clipped_or_overlap
        or horizontal_overflow
        or (interior_multi > max(15, int(0.06 * total_cols)))
    )

    error_msg: Optional[str] = None
    if is_flatline:
        status = LeadExtractionStatus.MISSING_LEAD
        error_msg = "Flatline trace detected (zero physiological amplitude; likely missing lead)"
    elif not calibration.is_calibrated:
        status = LeadExtractionStatus.UNCALIBRATED
        error_msg = "Calibration unavailable; physical units not assigned"
    elif has_overlap_or_clip:
        status = LeadExtractionStatus.OVERLAP_OR_CLIPPED
        reasons = []
        if vertical_clipped_or_overlap:
            reasons.append("vertical ROI boundary clipping/row collision")
        if horizontal_overflow:
            reasons.append("horizontal column duration overflow at high paper speed")
        if interior_multi > max(15, int(0.06 * total_cols)):
            reasons.append(f"multi-trace vertical overlap in {interior_multi} columns")
        error_msg = "Extraction compromised: " + "; ".join(reasons)
    elif not region.label_verified:
        status = LeadExtractionStatus.PARTIAL
        error_msg = f"Unverified printed lead label (detected={region.detected_label})"
    elif missing_frac > 0.25:
        status = LeadExtractionStatus.PARTIAL
        error_msg = f"High missing sample fraction ({missing_frac:.1%})"
    else:
        status = LeadExtractionStatus.SUCCESS

    time_s: Optional[List[float]] = None
    voltage_mv: Optional[List[float]] = None
    fs_hz: Optional[float] = None
    dur_s: Optional[float] = None

    if calibration.is_calibrated and calibration.px_per_mm and calibration.paper_speed_mm_s and calibration.voltage_gain_mm_mv:
        px_mm = calibration.px_per_mm
        speed = calibration.paper_speed_mm_s
        gain = calibration.voltage_gain_mm_mv

        px_per_s = px_mm * speed
        px_per_mv = px_mm * gain

        x_origin = float(raw_x[0])
        time_arr = [(float(x) - x_origin) / px_per_s for x in raw_x]
        volt_arr = [
            float("nan") if np.isnan(y) else float((region.baseline_y_abs - y) / px_per_mv)
            for y in raw_y
        ]

        time_s = time_arr
        voltage_mv = volt_arr
        fs_hz = float(px_per_s)
        dur_s = float(time_arr[-1] - time_arr[0]) if len(time_arr) > 1 else 0.0

    return LeadWaveform(
        lead_name=region.lead_name,
        status=status,
        is_calibrated=calibration.is_calibrated,
        time_seconds=time_s,
        voltage_mv=voltage_mv,
        raw_x_pixels=raw_x,
        raw_y_pixels=raw_y,
        sample_count=total_cols,
        missing_sample_count=missing_count,
        sampling_rate_hz=fs_hz,
        duration_seconds=dur_s,
        lead_box=region.box,
        baseline_y_px=region.baseline_y_abs,
        label_verified=region.label_verified,
        detected_label=region.detected_label,
        label_confidence=region.label_confidence,
        error_message=error_msg,
    )
