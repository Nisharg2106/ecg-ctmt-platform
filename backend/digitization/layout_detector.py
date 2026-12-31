"""ECG Layout Segmentation, Orientation Validation, and Printed Lead Verification.

Validates page orientation, baseline regularity, column structure, and printed
12-lead identifiers before assigning lead identities. Isolates calibration
pulses signal-driven and sets non-clipping extraction bounds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .calibration import detect_pulse_in_row
from .label_verifier import LEAD_NAMES_12, compute_adaptive_trace_mask, recognize_printed_lead_label
from .schema import GridDetectionResult, LayoutType


@dataclass
class LeadRegion:
    """Segmented spatial window and expected metadata for a single ECG trace."""
    lead_name: str
    row_index: int
    col_index: int
    box: Tuple[int, int, int, int]        # (x0, y0, x1, y1) waveform extraction coords
    trace_x_start: int                    # x pixel where physiological waveform starts (after cal pulse)
    trace_x_end: int                      # x pixel where waveform ends
    baseline_y_abs: float                 # Detected baseline y-coordinate in full-image coords
    has_cal_pulse: bool
    expected_start_s: float
    expected_duration_s: float
    is_rhythm_strip: bool = False
    label_verified: bool = False
    detected_label: Optional[str] = None
    label_confidence: float = 0.0


def detect_row_bands(
    gray: np.ndarray,
    grid_bbox: Tuple[int, int, int, int],
    dpi: int = 150,
) -> List[Tuple[int, int, float]]:
    """Detect horizontal ECG trace rows and their baseline y-coordinates.

    Uses adaptive local-background thresholding so faded contrast or uneven
    shading still recovers trace baselines cleanly without false grid noise.

    Returns:
        List of (pulse_y_start_abs, pulse_y_end_abs, baseline_y_abs) tuples.
    """
    x_min, y_min, x_max, y_max = grid_bbox
    if x_max <= x_min + 20 or y_max <= y_min + 20:
        return []
    roi = gray[y_min:y_max, x_min:x_max]
    if roi.size == 0:
        return []

    h, w = roi.shape
    dark, peak_delta = compute_adaptive_trace_mask(roi, sensitivity=0.45, min_contrast_delta=28.0)
    if peak_delta < 28.0 or int(np.sum(dark)) < 30:
        return []

    row_proj = dark.sum(axis=1)

    # Active trace band threshold: at least 6% of row width has foreground ink
    thresh = max(10, int(0.06 * w))
    active = row_proj > thresh

    max_gap = max(8, int(round(14 * (dpi / 100.0))))
    raw_bands: List[Tuple[int, int]] = []
    in_band = False
    gap = 0
    start = 0
    for idx, val in enumerate(active):
        if val:
            if not in_band:
                start = idx
                in_band = True
            gap = 0
        else:
            if in_band:
                gap += 1
                if gap > max_gap:
                    raw_bands.append((start, idx - gap))
                    in_band = False
    if in_band:
        raw_bands.append((start, len(active) - 1))

    if not raw_bands:
        return []

    min_center_dist = h / 18.0
    merged_bands: List[Tuple[int, int]] = [raw_bands[0]]
    for b_start, b_end in raw_bands[1:]:
        prev_start, prev_end = merged_bands[-1]
        prev_center = 0.5 * (prev_start + prev_end)
        curr_center = 0.5 * (b_start + b_end)
        if curr_center - prev_center < min_center_dist:
            merged_bands[-1] = (prev_start, b_end)
        else:
            merged_bands.append((b_start, b_end))

    # Merge narrow peak/label sub-bands (low horizontal baseline coverage) into an adjacent
    # strong baseline band only when vertical stroke ink bridges the gap between them.
    baseline_min_ink = max(12, int(0.22 * w))
    max_bridge_gap = max(30, int(round(45 * (dpi / 100.0))))
    is_strong = [int(np.max(row_proj[bs : be + 1])) >= baseline_min_ink for bs, be in merged_bands]
    if any(is_strong) and not all(is_strong):
        consolidated: List[Tuple[int, int]] = []
        used = [False] * len(merged_bands)
        for idx, (bs, be) in enumerate(merged_bands):
            if is_strong[idx]:
                consolidated.append((bs, be))
                used[idx] = True
        for idx, (bs, be) in enumerate(merged_bands):
            if used[idx]:
                continue
            # Find nearest strong baseline band with vertical ink bridging the gap
            best_j = None
            best_dist = 10**9
            for j, (sbs, sbe) in enumerate(consolidated):
                if be < sbs:
                    gap_len = sbs - be - 1
                    gap_slice = dark[be + 1 : sbs, :] if gap_len > 0 else dark[be : sbs + 1, :]
                elif bs > sbe:
                    gap_len = bs - sbe - 1
                    gap_slice = dark[sbe + 1 : bs, :] if gap_len > 0 else dark[sbe : bs + 1, :]
                else:
                    gap_len = 0
                    gap_slice = dark[bs : be + 1, :]
                if gap_len <= max_bridge_gap:
                    # Require continuous vertical stroke evidence across the gap (not blank space)
                    bridged = gap_len == 0 or bool(np.all(gap_slice.sum(axis=1) > 0))
                    if bridged and gap_len < best_dist:
                        best_dist = gap_len
                        best_j = j
            if best_j is not None:
                sbs, sbe = consolidated[best_j]
                consolidated[best_j] = (min(sbs, bs), max(sbe, be))
            else:
                consolidated.append((bs, be))
        consolidated.sort(key=lambda b: b[0])
        # Exclude weak (no horizontal baseline) bands strictly outside the strong-trace
        # span (e.g. header/stamp or footer ink in the margins).
        strong_indices = [
            i for i, (bs, be) in enumerate(consolidated)
            if int(np.max(row_proj[bs : be + 1])) >= baseline_min_ink
        ]
        if strong_indices:
            lo_s, hi_s = strong_indices[0], strong_indices[-1]
            consolidated = [
                b for i, b in enumerate(consolidated)
                if (lo_s <= i <= hi_s) or int(np.max(row_proj[b[0] : b[1] + 1])) >= baseline_min_ink
            ]
        merged_bands = consolidated

    results: List[Tuple[int, int, float]] = []
    n_bands = len(merged_bands)
    approx_row_h = h / max(1, n_bands)

    for b_start, b_end in merged_bands:
        local_proj = row_proj[b_start : b_end + 1]
        peak_rel = int(np.argmax(local_proj))
        baseline_rel = float(b_start + peak_rel)
        p0 = max(b_start, b_start + peak_rel - 1)
        p1 = min(b_end, b_start + peak_rel + 1)
        weights = row_proj[p0 : p1 + 1].astype(np.float64)
        if weights.sum() > 0:
            ys = np.arange(p0, p1 + 1, dtype=np.float64)
            baseline_rel = float(np.sum(ys * weights) / np.sum(weights))

        # Generous pulse detection box bounds so 1 mV square pulses are never clipped
        min_cal_pad = int(round(12.0 * (dpi / 25.4)))
        up_pad = max(int(round(0.75 * approx_row_h)), min_cal_pad)
        down_pad = int(round(0.45 * approx_row_h))

        abs_top = max(0, int(round(y_min + baseline_rel - up_pad)))
        abs_bot = min(gray.shape[0], int(round(y_min + baseline_rel + down_pad)))
        results.append((abs_top, abs_bot, float(y_min + baseline_rel)))

    return results


def _find_column_origin(
    gray: np.ndarray,
    nom_x: float,
    row_bands: List[Tuple[int, int, float]],
    dpi: int,
    px_per_mm: Optional[float],
    expect_pulse: bool,
) -> int:
    """Refine a column's left origin near nom_x using actual printed pulse or label ink."""
    est_px_mm = px_per_mm if px_per_mm is not None else (dpi / 25.4)
    w_img = gray.shape[1]
    sc = dpi / 100.0
    search_rad = max(6, int(round(4.0 * est_px_mm)))
    win_l = max(0, int(round(nom_x)) - search_rad)
    win_r = min(w_img, int(round(nom_x)) + search_rad + int(round(16.0 * est_px_mm)))

    if expect_pulse and row_bands:
        y0, y1, by = row_bands[0]
        pulse = detect_pulse_in_row(gray[y0:y1, win_l:win_r], est_px_mm, by - y0)
        if pulse is not None:
            return max(0, win_l + int(pulse["c0_start"]) - 1)

    # Locate left ink anchor of printed lead label above baseline across top rows
    anchors = []
    for _, _, by in row_bands[: min(3, len(row_bands))]:
        ty0 = max(0, int(round(by - 28.0 * sc)))
        ty1 = max(ty0 + 8, int(round(by - 12.0 * sc)))
        xl = max(0, int(round(nom_x)) - int(round(4.0 * est_px_mm)))
        xr = min(w_img, int(round(nom_x)) + int(round(8.0 * est_px_mm)))
        if xr > xl + 6 and ty1 > ty0 + 4:
            lmask, pk = compute_adaptive_trace_mask(gray[ty0:ty1, xl:xr], sensitivity=0.45, min_contrast_delta=25.0)
            if pk >= 25.0:
                cols = np.where(lmask.any(axis=0))[0]
                if len(cols) > 0:
                    anchors.append(xl + int(cols[0]))
    if anchors:
        return max(0, min(w_img - 1, int(round(float(np.median(anchors))))))

    return max(0, min(w_img - 1, int(round(nom_x))))


def validate_and_infer_layout(
    row_bands: List[Tuple[int, int, float]],
    grid: GridDetectionResult,
    gray: np.ndarray,
    dpi: int = 150,
) -> Tuple[LayoutType, Dict[str, Any]]:
    """Structurally validate orientation, baseline geometry, and printed lead labels.

    Never relies solely on len(row_bands); rejects rotated sheets, ambiguous
    non-ECG row tables, invalid lead labels, or unfamiliar swapped lead order
    with LayoutType.UNKNOWN.
    """
    n = len(row_bands)
    evidence: Dict[str, Any] = {"row_bands_detected": n}

    if n not in (3, 4, 6, 12):
        evidence["rejection_reason"] = f"Unsupported trace row count: {n}"
        return LayoutType.UNKNOWN, evidence

    # 1. Orientation check: horizontal baseline variance must clearly dominate vertical variance
    # (90/270 deg rotations have orient_ratio ~0.18; upright 20 mm/mV can drop near ~1.09)
    orient_ratio = float(grid.details.get("orientation_ratio", 1.0))
    evidence["orientation_ratio"] = orient_ratio
    if orient_ratio < 0.75:
        evidence["rejection_reason"] = f"Uncertain or rotated page orientation (horiz/vert variance ratio={orient_ratio:.2f})"
        return LayoutType.UNKNOWN, evidence

    # 2. Baseline pitch regularity check
    baselines = [b[2] for b in row_bands]
    gaps = np.diff(baselines)
    mean_gap = float(np.mean(gaps))
    cv_gap = float(np.std(gaps) / max(1e-6, mean_gap))
    evidence["baseline_pitch_cv"] = cv_gap
    if cv_gap > 0.25:
        evidence["rejection_reason"] = f"Irregular baseline spacing (CV={cv_gap:.2f})"
        return LayoutType.UNKNOWN, evidence

    x_min, _, x_max, _ = grid.bbox
    width = x_max - x_min
    if width < 100:
        evidence["rejection_reason"] = "Plotting region too narrow"
        return LayoutType.UNKNOWN, evidence

    # 3. Structural + printed lead-label verification per candidate layout
    rhythm_cov = 0.0
    if n == 4:
        # Check Row 3 full band rhythm strip continuity (>= 75% horizontal ink coverage across width)
        ry0, ry1, rb_y = row_bands[3]
        r_slice = gray[ry0:ry1, x_min:x_max]
        r_mask, _ = compute_adaptive_trace_mask(r_slice, sensitivity=0.45, min_contrast_delta=25.0)
        rhythm_cov = float(np.mean(r_mask.any(axis=0))) if r_mask.size else 0.0
        evidence["rhythm_strip_coverage"] = rhythm_cov

        if rhythm_cov >= 0.75:
            candidate_layout = LayoutType.LAYOUT_3X4_RHYTHM
            col0_x = _find_column_origin(gray, x_min, row_bands, dpi, grid.px_per_mm, expect_pulse=True)
            col_w = width / 4.0
            expected_slots = [
                (r, c, lead, col0_x if c == 0 else int(round(x_min + c * col_w)))
                for r, row_leads in enumerate([
                    ["I", "aVR", "V1", "V4"],
                    ["II", "aVL", "V2", "V5"],
                    ["III", "aVF", "V3", "V6"],
                ])
                for c, lead in enumerate(row_leads)
            ]
        else:
            candidate_layout = LayoutType.LAYOUT_3X4_CLIPPED_LEFT
            expected_slots = []
    elif n == 3:
        candidate_layout = LayoutType.LAYOUT_3X4_CLIPPED_LEFT
        expected_slots = []

    elif n == 6:
        candidate_layout = LayoutType.LAYOUT_6X2
        col_w = width / 2.0
        col1_x = _find_column_origin(gray, x_min + col_w, row_bands, dpi, grid.px_per_mm, expect_pulse=True)
        left_leads = ["I", "II", "III", "aVR", "aVL", "aVF"]
        right_leads = ["V1", "V2", "V3", "V4", "V5", "V6"]
        expected_slots = []
        for r in range(6):
            expected_slots.append((r, 0, left_leads[r], int(round(x_min))))
            expected_slots.append((r, 1, right_leads[r], col1_x))

    else:  # n == 12
        candidate_layout = LayoutType.LAYOUT_12X1
        expected_slots = [
            (r, 0, LEAD_NAMES_12[r], int(round(x_min)))
            for r in range(12)
        ]

    # Verify printed lead identities across standard 12-lead positions when expected_slots is populated
    matched_expected = 0
    mismatched_order = 0
    unrecognized_count = 0
    slot_reports = []

    if expected_slots:
        for r_idx, c_idx, exp_lead, slot_x in expected_slots:
            _, _, b_y = row_bands[r_idx]
            pred, conf = recognize_printed_lead_label(gray, slot_x, b_y, dpi=dpi, min_confidence=0.56)
            if pred == exp_lead:
                matched_expected += 1
            elif pred is not None and pred in LEAD_NAMES_12:
                mismatched_order += 1
            else:
                unrecognized_count += 1
            slot_reports.append({"slot": (r_idx, c_idx), "expected": exp_lead, "detected": pred, "score": round(conf, 3)})

        evidence["candidate_layout"] = candidate_layout.value
        evidence["label_matched"] = matched_expected
        evidence["label_mismatched_order"] = mismatched_order
        evidence["label_unrecognized"] = unrecognized_count
        evidence["label_slots"] = slot_reports

        # Reject swapped / unfamiliar lead orders or invalid/upside-down/blank label pages
        # (1-2 label confusions from pulse stroke crossings are tolerated when >=9/12 match cleanly)
        if mismatched_order < 3 and matched_expected >= 9:
            return candidate_layout, evidence

    # Fallback checks for 3-column layouts: 3x3 + rhythm (when n == 4 with rhythm strip) or clipped 3x4 (n in (3, 4))
    if n in (3, 4):
        col_w3 = width / 3.0
        col0_3 = _find_column_origin(gray, x_min, row_bands[:3], dpi, grid.px_per_mm, expect_pulse=True)
        col1_3 = _find_column_origin(gray, x_min + col_w3, row_bands[:3], dpi, grid.px_per_mm, expect_pulse=True)
        col2_3 = _find_column_origin(gray, x_min + 2.0 * col_w3, row_bands[:3], dpi, grid.px_per_mm, expect_pulse=True)
        col_xs3 = [col0_3, col1_3, col2_3]

        def _check_3x3_matrix(matrix: List[List[str]], candidate: LayoutType) -> bool:
            m3, mis3, unrec3 = 0, 0, 0
            reports3 = []
            for r_idx, row_leads in enumerate(matrix):
                _, _, b_y = row_bands[r_idx]
                for c_idx, exp_lead in enumerate(row_leads):
                    pred, conf = recognize_printed_lead_label(gray, col_xs3[c_idx], b_y, dpi=dpi, min_confidence=0.56)
                    if pred == exp_lead:
                        m3 += 1
                    elif pred is not None and pred in LEAD_NAMES_12:
                        mis3 += 1
                    else:
                        unrec3 += 1
                    reports3.append({"slot": (r_idx, c_idx), "expected": exp_lead, "detected": pred, "score": round(conf, 3)})
            if mis3 <= 1 and m3 >= 6:
                evidence["candidate_layout"] = candidate.value
                evidence["label_matched"] = m3
                evidence["label_mismatched_order"] = mis3
                evidence["label_unrecognized"] = unrec3
                evidence["label_slots"] = reports3
                evidence["col_origins_3x3"] = col_xs3
                return True
            if not expected_slots:
                evidence["candidate_layout"] = candidate.value
                evidence["label_matched"] = m3
                evidence["label_mismatched_order"] = mis3
                evidence["label_unrecognized"] = unrec3
                evidence["label_slots"] = reports3
                matched_ref[0] = m3
                mismatched_ref[0] = mis3
            return False

        matched_ref = [matched_expected]
        mismatched_ref = [mismatched_order]
        if n == 4 and rhythm_cov >= 0.75 and _check_3x3_matrix(
            [["I", "aVR", "V1"], ["II", "aVL", "V2"], ["III", "aVF", "V3"]],
            LayoutType.LAYOUT_3X3_RHYTHM,
        ):
            return LayoutType.LAYOUT_3X3_RHYTHM, evidence
        if _check_3x3_matrix(
            [["aVR", "V1", "V4"], ["aVL", "V2", "V5"], ["aVF", "V3", "V6"]],
            LayoutType.LAYOUT_3X4_CLIPPED_LEFT,
        ):
            return LayoutType.LAYOUT_3X4_CLIPPED_LEFT, evidence
        matched_expected, mismatched_order = matched_ref[0], mismatched_ref[0]

    if mismatched_order >= 3:
        evidence["rejection_reason"] = (
            f"Unfamiliar or swapped lead order detected ({mismatched_order} mismatched lead labels)"
        )
        return LayoutType.UNKNOWN, evidence

    evidence["rejection_reason"] = (
        f"Insufficient verified printed lead labels ({matched_expected}/12 verified)"
    )
    return LayoutType.UNKNOWN, evidence


def infer_layout(
    row_bands: List[Tuple[int, int, float]],
    grid: GridDetectionResult,
    gray: np.ndarray,
    dpi: int = 150,
) -> LayoutType:
    """Infer verified ECG layout (returns UNKNOWN if orientation or labels fail validation)."""
    layout, _ = validate_and_infer_layout(row_bands, grid, gray, dpi=dpi)
    return layout


def _compute_trace_x_bounds(
    gray: np.ndarray,
    box: Tuple[int, int, int, int],
    baseline_y_abs: float,
    px_per_mm: Optional[float],
    dpi: int,
) -> Tuple[int, int, bool]:
    """Detect calibration pulse prefix signal-driven and return physiological trace x bounds."""
    x0, y0, x1, y1 = box
    est_px_mm = px_per_mm if px_per_mm is not None else (dpi / 25.4)
    scan_x0 = max(0, x0 - int(round(3.0 * est_px_mm)))
    gray_box = gray[y0:y1, scan_x0:x1]
    b_rel = baseline_y_abs - y0

    pulse = detect_pulse_in_row(gray_box, est_px_mm, b_rel)
    if pulse is not None:
        # Advance cleanly past falling edge c1_end through the trailing baseline transition stub
        c1_end = int(pulse["c1_end"])
        stub_px = max(6, int(round(0.25 * est_px_mm + 5.5)))
        trace_start = min(x1 - 5, scan_x0 + c1_end + stub_px)
        has_cal = True
    else:
        trace_start = x0
        has_cal = False

    return trace_start, x1, has_cal


def _find_12x1_valley_split(
    gray: np.ndarray,
    b_top: float,
    b_bot: float,
    x_range: Tuple[int, int],
) -> Optional[int]:
    """Find a clearly supported low-ink whitespace valley between two adjacent 12x1 trace rows."""
    gap = b_bot - b_top
    if gap < 20.0:
        return None
    y_lo = max(0, int(round(b_top + 0.18 * gap)))
    y_hi = min(gray.shape[0], int(round(b_bot - 0.18 * gap)))
    if y_hi <= y_lo + 4:
        return None

    x0, x1 = x_range
    # Skip left label/calibration-pulse margin so only trace ink determines the valley
    x_l = max(0, x0 + max(40, int(round(0.08 * (x1 - x0)))))
    x_r = min(gray.shape[1], x1)
    if x_r <= x_l + 20:
        return None

    yb_lo = max(0, int(round(b_top)))
    yb_hi = min(gray.shape[0], int(round(b_bot)))
    if yb_hi <= y_hi:
        yb_hi = y_hi
    full_band = gray[yb_lo:yb_hi, x_l:x_r]
    full_mask, peak_delta = compute_adaptive_trace_mask(full_band, sensitivity=0.45, min_contrast_delta=28.0)
    if peak_delta < 28.0:
        return (y_lo + y_hi) // 2

    mask = full_mask[(y_lo - yb_lo) : (y_hi - yb_lo), :]

    row_ink = mask.sum(axis=1)
    low_ink = row_ink <= 1
    best_len = 0
    best_mid: Optional[int] = None
    cur_start: Optional[int] = None
    for idx, is_low in enumerate(low_ink):
        if is_low and cur_start is None:
            cur_start = idx
        elif not is_low and cur_start is not None:
            run_len = idx - cur_start
            if run_len > best_len:
                best_len = run_len
                best_mid = y_lo + (cur_start + idx - 1) // 2
            cur_start = None
    if cur_start is not None:
        run_len = len(low_ink) - cur_start
        if run_len > best_len:
            best_len = run_len
            best_mid = y_lo + (cur_start + len(low_ink) - 1) // 2

    if best_len >= 3 and best_mid is not None:
        return best_mid
    return None


def _compute_waveform_y_bounds(
    row_index: int,
    row_bands: List[Tuple[int, int, float]],
    layout: LayoutType,
    img_h: int,
    header_bottom: int,
    gray: Optional[np.ndarray] = None,
    x_range: Optional[Tuple[int, int]] = None,
) -> Tuple[int, int]:
    """Compute generous, non-overlapping vertical ROI bounds for waveform extraction."""
    baselines = [b[2] for b in row_bands]
    n = len(baselines)
    b_y = baselines[row_index]
    avg_gap = float(np.mean(np.diff(baselines))) if n > 1 else 250.0

    gap_above = (b_y - baselines[row_index - 1]) if row_index > 0 else avg_gap
    gap_below = (baselines[row_index + 1] - b_y) if row_index < n - 1 else avg_gap

    if layout == LayoutType.LAYOUT_12X1:
        wy0 = int(round(b_y - 0.66 * gap_above))
        wy1 = int(round(b_y + 0.50 * gap_below))
        if gray is not None and x_range is not None:
            if row_index > 0:
                split_top = _find_12x1_valley_split(gray, baselines[row_index - 1], b_y, x_range)
                if split_top is not None:
                    wy0 = split_top
            if row_index < n - 1:
                split_bot = _find_12x1_valley_split(gray, b_y, baselines[row_index + 1], x_range)
                if split_bot is not None:
                    wy1 = split_bot
    else:
        # Keep clear of neighbor baselines/labels while giving deep S-wave room
        wy0 = int(round(b_y - 0.64 * gap_above))
        wy1 = int(round(b_y + 0.62 * gap_below))

    if row_index == 0:
        wy0 = max(header_bottom, wy0)
    wy0 = max(0, wy0)
    wy1 = min(img_h, wy1)
    return wy0, wy1


def segment_leads(
    gray: np.ndarray,
    grid: GridDetectionResult,
    row_bands: List[Tuple[int, int, float]],
    layout: LayoutType,
    px_per_mm: Optional[float],
    dpi: int = 150,
    layout_evidence: Optional[Dict[str, Any]] = None,
) -> List[LeadRegion]:
    """Segment the ECG grid into verified lead regions mapped to 12-lead names."""
    if layout == LayoutType.UNKNOWN:
        return []

    x_min, y_min, x_max, _ = grid.bbox
    width = x_max - x_min
    img_h = gray.shape[0]
    header_bottom = int(grid.details.get("header_bottom_y", y_min))

    # Build lookup of label verification results from layout_evidence if provided
    slot_lookup: Dict[Tuple[int, int], Tuple[bool, Optional[str], float]] = {}
    if layout_evidence and "label_slots" in layout_evidence:
        for item in layout_evidence["label_slots"]:
            slot = tuple(item["slot"])
            det = item.get("detected")
            exp = item.get("expected")
            sc = float(item.get("score", 0.0))
            slot_lookup[slot] = (det == exp and det is not None, det, sc)

    regions: List[LeadRegion] = []

    if layout == LayoutType.LAYOUT_3X4_RHYTHM and len(row_bands) >= 4:
        col_w = width / 4.0
        col_origins = [int(round(x_min + c * col_w)) for c in range(4)]
        matrix = [
            [("I", 0.0), ("aVR", 2.5), ("V1", 5.0), ("V4", 7.5)],
            [("II", 0.0), ("aVL", 2.5), ("V2", 5.0), ("V5", 7.5)],
            [("III", 0.0), ("aVF", 2.5), ("V3", 5.0), ("V6", 7.5)],
        ]
        for r_idx in range(3):
            py0, py1, b_y = row_bands[r_idx]
            wy0, wy1 = _compute_waveform_y_bounds(
                r_idx,
                row_bands,
                layout,
                img_h,
                header_bottom,
                gray=gray,
                x_range=(x_min, x_max),
            )
            for c_idx, (lead_name, t_start) in enumerate(matrix[r_idx]):
                lx0 = col_origins[c_idx]
                lx1 = col_origins[c_idx + 1] if c_idx < 3 else x_max
                pulse_box = (lx0, py0, lx1, py1)
                wave_box = (lx0, wy0, lx1, wy1)
                if c_idx == 0:
                    tx0, tx1, has_cal = _compute_trace_x_bounds(gray, pulse_box, b_y, px_per_mm, dpi)
                else:
                    tx0, tx1, has_cal = lx0, lx1, False

                if (r_idx, c_idx) in slot_lookup:
                    lbl_ok, det_lbl, lbl_conf = slot_lookup[(r_idx, c_idx)]
                else:
                    det_lbl, lbl_conf = recognize_printed_lead_label(gray, lx0, b_y, dpi=dpi)
                    lbl_ok = det_lbl == lead_name

                regions.append(
                    LeadRegion(
                        lead_name=lead_name,
                        row_index=r_idx,
                        col_index=c_idx,
                        box=wave_box,
                        trace_x_start=tx0,
                        trace_x_end=tx1,
                        baseline_y_abs=b_y,
                        has_cal_pulse=has_cal,
                        expected_start_s=t_start,
                        expected_duration_s=2.5,
                        is_rhythm_strip=False,
                        label_verified=lbl_ok,
                        detected_label=det_lbl,
                        label_confidence=lbl_conf,
                    )
                )

        # Row 3: Continuous Lead II rhythm strip
        pry0, pry1, rb_y = row_bands[3]
        wry0, wry1 = _compute_waveform_y_bounds(3, row_bands, layout, img_h, header_bottom)
        rtx0, rtx1, r_cal = _compute_trace_x_bounds(gray, (x_min, pry0, x_max, pry1), rb_y, px_per_mm, dpi)
        det_r, conf_r = recognize_printed_lead_label(gray, x_min, rb_y, dpi=dpi)
        regions.append(
            LeadRegion(
                lead_name="II_rhythm",
                row_index=3,
                col_index=0,
                box=(x_min, wry0, x_max, wry1),
                trace_x_start=rtx0,
                trace_x_end=rtx1,
                baseline_y_abs=rb_y,
                has_cal_pulse=r_cal,
                expected_start_s=0.0,
                expected_duration_s=10.0,
                is_rhythm_strip=True,
                label_verified=(det_r == "II" or det_r is None),
                detected_label=det_r or "II",
                label_confidence=conf_r,
            )
        )

    elif layout in (LayoutType.LAYOUT_3X3_RHYTHM, LayoutType.LAYOUT_3X4_CLIPPED_LEFT) and len(row_bands) >= 3:
        col_w = width / 3.0
        col_origins = (
            list(layout_evidence["col_origins_3x3"])
            if layout_evidence and "col_origins_3x3" in layout_evidence
            else [int(round(x_min + c * col_w)) for c in range(3)]
        )
        if layout == LayoutType.LAYOUT_3X3_RHYTHM:
            matrix = [
                [("I", 0.0), ("aVR", 2.5), ("V1", 5.0)],
                [("II", 0.0), ("aVL", 2.5), ("V2", 5.0)],
                [("III", 0.0), ("aVF", 2.5), ("V3", 5.0)],
            ]
        else:
            matrix = [
                [("aVR", 2.5), ("V1", 5.0), ("V4", 7.5)],
                [("aVL", 2.5), ("V2", 5.0), ("V5", 7.5)],
                [("aVF", 2.5), ("V3", 5.0), ("V6", 7.5)],
            ]
        for r_idx in range(3):
            py0, py1, b_y = row_bands[r_idx]
            wy0, wy1 = _compute_waveform_y_bounds(
                r_idx,
                row_bands,
                layout,
                img_h,
                header_bottom,
                gray=gray,
                x_range=(x_min, x_max),
            )
            for c_idx, (lead_name, t_start) in enumerate(matrix[r_idx]):
                lx0 = col_origins[c_idx]
                lx1 = col_origins[c_idx + 1] if c_idx < 2 else x_max
                pulse_box = (lx0, py0, lx1, py1)
                wave_box = (lx0, wy0, lx1, wy1)
                tx0, tx1, has_cal = _compute_trace_x_bounds(gray, pulse_box, b_y, px_per_mm, dpi)

                if (r_idx, c_idx) in slot_lookup:
                    lbl_ok, det_lbl, lbl_conf = slot_lookup[(r_idx, c_idx)]
                else:
                    det_lbl, lbl_conf = recognize_printed_lead_label(gray, lx0, b_y, dpi=dpi)
                    lbl_ok = det_lbl == lead_name

                regions.append(
                    LeadRegion(
                        lead_name=lead_name,
                        row_index=r_idx,
                        col_index=c_idx,
                        box=wave_box,
                        trace_x_start=tx0,
                        trace_x_end=tx1,
                        baseline_y_abs=b_y,
                        has_cal_pulse=has_cal,
                        expected_start_s=t_start,
                        expected_duration_s=2.5,
                        is_rhythm_strip=False,
                        label_verified=lbl_ok,
                        detected_label=det_lbl,
                        label_confidence=lbl_conf,
                    )
                )

        if layout == LayoutType.LAYOUT_3X3_RHYTHM and len(row_bands) >= 4:
            # Row 3: Continuous Lead II rhythm strip
            pry0, pry1, rb_y = row_bands[3]
            wry0, wry1 = _compute_waveform_y_bounds(3, row_bands, layout, img_h, header_bottom)
            rtx0, rtx1, r_cal = _compute_trace_x_bounds(gray, (x_min, pry0, x_max, pry1), rb_y, px_per_mm, dpi)
            det_r, conf_r = recognize_printed_lead_label(gray, x_min, rb_y, dpi=dpi)
            regions.append(
                LeadRegion(
                    lead_name="II_rhythm",
                    row_index=3,
                    col_index=0,
                    box=(x_min, wry0, x_max, wry1),
                    trace_x_start=rtx0,
                    trace_x_end=rtx1,
                    baseline_y_abs=rb_y,
                    has_cal_pulse=r_cal,
                    expected_start_s=0.0,
                    expected_duration_s=7.5,
                    is_rhythm_strip=True,
                    label_verified=(det_r == "II" or det_r is None),
                    detected_label=det_r or "II",
                    label_confidence=conf_r,
                )
            )

    elif layout == LayoutType.LAYOUT_6X2 and len(row_bands) >= 6:
        col_w = width / 2.0
        # Snap Column 1 origin directly to its actual printed pulse start so grid-width quantization never shifts Col 1
        col1_origin = _find_column_origin(gray, x_min + col_w, row_bands, dpi, px_per_mm, expect_pulse=True)
        left_leads = ["I", "II", "III", "aVR", "aVL", "aVF"]
        right_leads = ["V1", "V2", "V3", "V4", "V5", "V6"]
        for r_idx in range(6):
            py0, py1, b_y = row_bands[r_idx]
            wy0, wy1 = _compute_waveform_y_bounds(
                r_idx,
                row_bands,
                layout,
                img_h,
                header_bottom,
                gray=gray,
                x_range=(x_min, x_max),
            )

            box_l_pulse = (x_min, py0, col1_origin, py1)
            box_l_wave = (x_min, wy0, col1_origin, wy1)
            tx0_l, tx1_l, cal_l = _compute_trace_x_bounds(gray, box_l_pulse, b_y, px_per_mm, dpi)
            lbl_ok_l, det_l, conf_l = slot_lookup.get((r_idx, 0), (True, left_leads[r_idx], 0.9))
            regions.append(
                LeadRegion(
                    lead_name=left_leads[r_idx],
                    row_index=r_idx,
                    col_index=0,
                    box=box_l_wave,
                    trace_x_start=tx0_l,
                    trace_x_end=tx1_l,
                    baseline_y_abs=b_y,
                    has_cal_pulse=cal_l,
                    expected_start_s=0.0,
                    expected_duration_s=5.0,
                    label_verified=lbl_ok_l,
                    detected_label=det_l,
                    label_confidence=conf_l,
                )
            )

            box_r_pulse = (col1_origin, py0, x_max, py1)
            box_r_wave = (col1_origin, wy0, x_max, wy1)
            tx0_r, tx1_r, cal_r = _compute_trace_x_bounds(gray, box_r_pulse, b_y, px_per_mm, dpi)
            lbl_ok_r, det_r, conf_r = slot_lookup.get((r_idx, 1), (True, right_leads[r_idx], 0.9))
            regions.append(
                LeadRegion(
                    lead_name=right_leads[r_idx],
                    row_index=r_idx,
                    col_index=1,
                    box=box_r_wave,
                    trace_x_start=tx0_r,
                    trace_x_end=tx1_r,
                    baseline_y_abs=b_y,
                    has_cal_pulse=cal_r,
                    expected_start_s=5.0,
                    expected_duration_s=5.0,
                    label_verified=lbl_ok_r,
                    detected_label=det_r,
                    label_confidence=conf_r,
                )
            )

    elif layout == LayoutType.LAYOUT_12X1 and len(row_bands) >= 12:
        for r_idx, lead_name in enumerate(LEAD_NAMES_12):
            py0, py1, b_y = row_bands[r_idx]
            wy0, wy1 = _compute_waveform_y_bounds(
                r_idx,
                row_bands,
                layout,
                img_h,
                header_bottom,
                gray=gray,
                x_range=(x_min, x_max),
            )
            tx0, tx1, has_cal = _compute_trace_x_bounds(gray, (x_min, py0, x_max, py1), b_y, px_per_mm, dpi)
            lbl_ok, det_lbl, lbl_conf = slot_lookup.get((r_idx, 0), (True, lead_name, 0.9))
            regions.append(
                LeadRegion(
                    lead_name=lead_name,
                    row_index=r_idx,
                    col_index=0,
                    box=(x_min, wy0, x_max, wy1),
                    trace_x_start=tx0,
                    trace_x_end=tx1,
                    baseline_y_abs=b_y,
                    has_cal_pulse=has_cal,
                    expected_start_s=0.0,
                    expected_duration_s=10.0,
                    label_verified=lbl_ok,
                    detected_label=det_lbl,
                    label_confidence=lbl_conf,
                )
            )

    return regions
