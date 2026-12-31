"""Multi-state ECG physical calibration detector.

Measures calibration pulses (1.0 mV height, 0.2 s width) across lead rows
and enforces explicit calibration state semantics without silent defaults.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .label_verifier import compute_adaptive_trace_mask
from .schema import CalibrationResult, CalibrationState, GridDetectionResult

STANDARD_SPEEDS_MM_S = (12.5, 25.0, 50.0)
STANDARD_GAINS_MM_MV = (2.5, 5.0, 10.0, 20.0, 40.0)
CAL_PULSE_DURATION_S = 0.2
CAL_PULSE_AMPLITUDE_MV = 1.0


def _snap_if_close(value: float, standards: Tuple[float, ...], rel_tol: float = 0.12) -> Tuple[float, bool]:
    """Snap measured calibration value to nearest clinical standard if within rel_tol."""
    best_std = min(standards, key=lambda s: abs(value - s))
    if abs(value - best_std) / best_std <= rel_tol:
        return float(best_std), True
    return float(value), False


def detect_pulse_in_row(
    gray_row: np.ndarray,
    px_per_mm: float,
    baseline_y_rel: float,
) -> Optional[Dict[str, Any]]:
    """Detect and measure a 1.0 mV, 0.2 s upward square calibration pulse near row start."""
    h, w = gray_row.shape
    # Search first 18 mm of the row (covers up to 50 mm/s * 0.2 s = 10 mm + margins)
    max_search_w = min(w, int(round(18.0 * px_per_mm)))
    if max_search_w < 12 or h < 12:
        return None

    strip_bool, peak_delta = compute_adaptive_trace_mask(
        gray_row[:, :max_search_w], sensitivity=0.45, min_contrast_delta=28.0
    )
    if peak_delta < 28.0:
        return None
    strip = strip_bool.astype(bool)
    col_counts = strip.sum(axis=0)

    # Vertical edges of square step span at least 3.0 mm
    vert_thresh = max(6, int(round(3.0 * px_per_mm)))
    vert_cols = np.where(col_counts >= vert_thresh)[0]
    if len(vert_cols) < 2:
        return None

    # Cluster nearby edge columns (gap <= 2 px)
    clusters: List[Tuple[int, int]] = []
    cur_start = int(vert_cols[0])
    cur_end = int(vert_cols[0])
    for c in vert_cols[1:]:
        ci = int(c)
        if ci <= cur_end + 2:
            cur_end = ci
        else:
            clusters.append((cur_start, cur_end))
            cur_start = ci
            cur_end = ci
    clusters.append((cur_start, cur_end))

    if len(clusters) < 2:
        return None

    # Check the first pair of vertical edges for a flat upward horizontal plateau between them
    c0_start, c0_end = clusters[0]
    c1_start, c1_end = clusters[1]

    plat_x0 = c0_end + 2
    plat_x1 = c1_start - 2
    if plat_x1 - plat_x0 < max(4, int(round(2.0 * px_per_mm))):
        return None

    # Measure falling edge vertical extent touching baseline_y_rel
    e2_mid = int(round(0.5 * (c1_start + c1_end)))
    e2_ys = np.where(strip[:, e2_mid])[0]
    if len(e2_ys) < vert_thresh:
        return None

    splits = np.where(np.diff(e2_ys) > 3)[0] + 1
    segs = np.split(e2_ys, splits)
    best_seg = min(segs, key=lambda s: abs(float(s[-1]) - baseline_y_rel))
    if len(best_seg) < vert_thresh:
        return None

    approx_top_y = int(best_seg[0])
    approx_bot_y = int(best_seg[-1])

    # Require strictly upward step from baseline (rejects inverted/upside-down steps)
    if approx_top_y >= baseline_y_rel - 2.5 * px_per_mm:
        return None

    band_y0 = max(0, approx_top_y - 3)
    band_y1 = min(h, approx_top_y + 5)
    plat_band = strip[band_y0:band_y1, plat_x0 : plat_x1 + 1]
    if plat_band.size == 0:
        return None

    col_has_plat = plat_band.any(axis=0)
    plateau_cov = float(np.mean(col_has_plat))
    if plateau_cov < 0.85:
        return None

    plat_ys = []
    for c in range(plat_x0, plat_x1 + 1):
        ys_local = np.where(plat_band[:, c - plat_x0])[0] + band_y0
        if len(ys_local) > 0:
            plat_ys.append(float(np.mean(ys_local)))

    if len(plat_ys) < 4:
        return None

    plateau_std = float(np.std(plat_ys))
    if plateau_std > 1.8:
        return None

    plateau_y = float(np.median(plat_ys))
    height_px = float(baseline_y_rel - plateau_y)
    if height_px < 3.0 * px_per_mm:
        return None

    # Physical pulse width from outer step transitions (no hardcoded pixel magic offsets)
    e1_center = 0.5 * (c0_start + c0_end)
    e2_center = 0.5 * (c1_start + c1_end)
    width_px = float(c1_end - c0_start + 1)

    pulse_end_x_rel = int(round(c1_end + max(4, round(1.2 * px_per_mm))))

    return {
        "c0_start": int(c0_start),
        "c1_end": int(c1_end),
        "e1_center_px": float(e1_center),
        "e2_center_px": float(e2_center),
        "width_px": float(width_px),
        "height_px": float(height_px),
        "plateau_y_rel": float(plateau_y),
        "plateau_cov": float(plateau_cov),
        "plateau_std": float(plateau_std),
        "pulse_end_x_rel": pulse_end_x_rel,
    }


def determine_calibration(
    gray: np.ndarray,
    grid: GridDetectionResult,
    row_bands: List[Tuple[int, int, float]],
    dpi: int = 150,
    user_speed_mm_s: Optional[float] = None,
    user_gain_mm_mv: Optional[float] = None,
    ground_truth_calibration: Optional[Dict[str, float]] = None,
) -> CalibrationResult:
    """Determine physical calibration using strict multi-state rules.

    Never silently falls back to 25 mm/s or 10 mm/mV.

    Args:
        gray: Full grayscale rendered page image.
        grid: GridDetectionResult containing bbox and px_per_mm.
        row_bands: List of (y_start, y_end, baseline_y_abs) for each detected horizontal trace row.
        dpi: Rendering DPI (used only when user/GT supplies calibration on plain paper).
        user_speed_mm_s: Optional user-supplied paper speed.
        user_gain_mm_mv: Optional user-supplied voltage gain.
        ground_truth_calibration: Optional known ground-truth parameters dict.

    Returns:
        CalibrationResult with explicit CalibrationState.
    """
    x_min, _, x_max, _ = grid.bbox

    # 1. Ground-Truth Known State
    if ground_truth_calibration is not None:
        gt_speed = ground_truth_calibration.get("paper_speed_mm_s")
        gt_gain = ground_truth_calibration.get("voltage_gain_mm_mv")
        gt_px_mm = ground_truth_calibration.get("px_per_mm") or grid.px_per_mm or (dpi / 25.4)
        if gt_speed is not None and gt_gain is not None and gt_px_mm is not None:
            return CalibrationResult(
                state=CalibrationState.GROUND_TRUTH_KNOWN,
                paper_speed_mm_s=float(gt_speed),
                voltage_gain_mm_mv=float(gt_gain),
                px_per_mm=float(gt_px_mm),
                confidence=1.0,
                evidence={"source": "ground_truth", "grid_px_per_mm": grid.px_per_mm},
            )

    # 2. User-Supplied State
    if user_speed_mm_s is not None and user_gain_mm_mv is not None:
        if user_speed_mm_s <= 0 or user_gain_mm_mv <= 0:
            return CalibrationResult(
                state=CalibrationState.FAILED,
                confidence=0.0,
                evidence={"error": "Invalid non-positive user calibration parameters"},
            )
        px_mm = grid.px_per_mm if grid.px_per_mm is not None else (dpi / 25.4)
        return CalibrationResult(
            state=CalibrationState.USER_SUPPLIED,
            paper_speed_mm_s=float(user_speed_mm_s),
            voltage_gain_mm_mv=float(user_gain_mm_mv),
            px_per_mm=float(px_mm),
            confidence=0.95 if grid.px_per_mm is not None else 0.75,
            evidence={"source": "user_supplied", "px_mm_from_grid": grid.px_per_mm is not None},
        )

    # If user supplied partial parameters (only speed or only gain), treat as invalid/failed calibration
    if (user_speed_mm_s is not None) != (user_gain_mm_mv is not None):
        return CalibrationResult(
            state=CalibrationState.FAILED,
            confidence=0.0,
            evidence={"error": "Partial user calibration provided; both speed and gain are required"},
        )

    # 3. Automatic Detection State (requires both detected grid scale AND detected calibration pulse)
    if grid.px_per_mm is None or not grid.has_grid:
        return CalibrationResult(
            state=CalibrationState.UNKNOWN,
            paper_speed_mm_s=None,
            voltage_gain_mm_mv=None,
            px_per_mm=None,
            confidence=0.0,
            evidence={"reason": "No millimeter grid scale detected and no external calibration supplied"},
        )

    if not row_bands:
        return CalibrationResult(
            state=CalibrationState.FAILED,
            px_per_mm=grid.px_per_mm,
            confidence=0.0,
            evidence={"reason": "No horizontal trace bands found for pulse detection"},
        )

    px_mm = float(grid.px_per_mm)
    # Include a small left slack before grid.bbox[0] so pulses resting on the left margin aren't clipped
    scan_x0 = max(0, x_min - int(round(3.0 * px_mm)))
    detected_pulses: List[Dict[str, Any]] = []
    for y0, y1, b_y_abs in row_bands:
        gray_row = gray[y0:y1, scan_x0:x_max]
        b_y_rel = b_y_abs - y0
        pulse = detect_pulse_in_row(gray_row, px_mm, b_y_rel)
        if pulse is not None:
            detected_pulses.append(pulse)

    if not detected_pulses:
        return CalibrationResult(
            state=CalibrationState.UNKNOWN,
            paper_speed_mm_s=None,
            voltage_gain_mm_mv=None,
            px_per_mm=px_mm,
            confidence=0.0,
            evidence={
                "reason": "Millimeter grid detected, but no valid 1.0 mV calibration pulse found",
                "rows_checked": len(row_bands),
            },
        )

    widths_px = [p["width_px"] for p in detected_pulses]
    heights_px = [p["height_px"] for p in detected_pulses]
    med_w_px = float(np.median(widths_px))
    med_h_px = float(np.median(heights_px))

    # Reject inconsistent/malformed pulses whose width or height varies wildly across rows
    if len(detected_pulses) >= 2:
        w_spread = (max(widths_px) - min(widths_px)) / max(1e-6, med_w_px)
        h_spread = (max(heights_px) - min(heights_px)) / max(1e-6, med_h_px)
        if w_spread > 0.35 or h_spread > 0.35:
            return CalibrationResult(
                state=CalibrationState.FAILED,
                px_per_mm=px_mm,
                confidence=0.0,
                evidence={
                    "reason": "Inconsistent/malformed calibration pulses across rows",
                    "width_spread": w_spread,
                    "height_spread": h_spread,
                    "pulses_detected": len(detected_pulses),
                },
            )

    raw_speed = (med_w_px / px_mm) / CAL_PULSE_DURATION_S
    raw_gain = (med_h_px / px_mm) / CAL_PULSE_AMPLITUDE_MV

    speed, speed_snapped = _snap_if_close(raw_speed, STANDARD_SPEEDS_MM_S)
    gain, gain_snapped = _snap_if_close(raw_gain, STANDARD_GAINS_MM_MV)

    base_evidence = {
        "pulses_detected": len(detected_pulses),
        "rows_checked": len(row_bands),
        "median_pulse_width_px": med_w_px,
        "median_pulse_height_px": med_h_px,
        "raw_speed_mm_s": raw_speed,
        "raw_gain_mm_mv": raw_gain,
        "speed_snapped": speed_snapped,
        "gain_snapped": gain_snapped,
        "pulse_end_x_rel": int(np.median([p["pulse_end_x_rel"] for p in detected_pulses])),
    }

    if not speed_snapped:
        base_evidence["reason"] = "Uncorroborated paper speed estimate (not snapped to standard speed)"
        return CalibrationResult(
            state=CalibrationState.UNKNOWN,
            paper_speed_mm_s=None,
            voltage_gain_mm_mv=None,
            px_per_mm=px_mm,
            confidence=0.0,
            evidence=base_evidence,
        )

    conf = 0.9 if (len(detected_pulses) >= 2 and speed_snapped and gain_snapped) else 0.75

    return CalibrationResult(
        state=CalibrationState.DETECTED,
        paper_speed_mm_s=speed,
        voltage_gain_mm_mv=gain,
        px_per_mm=px_mm,
        confidence=conf,
        evidence=base_evidence,
    )
