"""90/270-degree orientation detection and correction for ECG PDF pages.

Uses trace-band structure plus upright lead-label/calibration evidence
(`validate_and_infer_layout` and `determine_calibration`) to choose between
0, 90, and 270 degrees clockwise. Leaves ambiguous pages unrotated and reports
the uncertainty. (180-degree correction is deferred to a separate pass.)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Tuple

import cv2
import numpy as np

from .calibration import determine_calibration
from .grid_detector import detect_grid_and_region
from .layout_detector import detect_row_bands, validate_and_infer_layout
from .schema import LayoutType
from .source_loader import load_ecg_page


@dataclass(frozen=True)
class OrientationDecision:
    bgr: np.ndarray
    gray: np.ndarray
    rotation_cw_deg: int
    ambiguous: bool
    details: Dict[str, Any]


def _rotate_pair(bgr: np.ndarray, gray: np.ndarray, rot_cw: int) -> Tuple[np.ndarray, np.ndarray]:
    if rot_cw == 90:
        return (
            cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE),
            cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE),
        )
    if rot_cw == 270:
        return (
            cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE),
            cv2.rotate(gray, cv2.ROTATE_90_COUNTERCLOCKWISE),
        )
    return bgr, gray


def _score_orientation(bgr: np.ndarray, gray: np.ndarray, dpi: int) -> Tuple[bool, float, Dict[str, Any]]:
    grid = detect_grid_and_region(bgr, gray, dpi=dpi)
    row_bands = detect_row_bands(gray, grid.bbox, dpi=dpi)
    layout, layout_ev = validate_and_infer_layout(row_bands, grid, gray, dpi=dpi)
    if layout == LayoutType.UNKNOWN:
        return False, 0.0, {
            "layout": layout.value,
            "orient_ratio": float(grid.details.get("orientation_ratio", 0.0)),
            "row_bands": len(row_bands),
        }

    cal = determine_calibration(gray=gray, grid=grid, row_bands=row_bands, dpi=dpi)
    matched_leads = int(layout_ev.get("verified_lead_labels", layout_ev.get("matched_labels", 0)) or 0)
    orient_ratio = float(grid.details.get("orientation_ratio", 1.0))
    score = 10.0 + (3.0 if cal.is_calibrated else 0.0) + min(matched_leads, 12) * 0.5 + min(orient_ratio, 3.0)
    return True, score, {
        "layout": layout.value,
        "calibrated": cal.is_calibrated,
        "matched_leads": matched_leads,
        "orient_ratio": orient_ratio,
        "score": round(score, 3),
    }


def detect_and_correct_90deg_orientation(
    bgr: np.ndarray,
    gray: np.ndarray,
    *,
    dpi: int = 150,
) -> OrientationDecision:
    """Detect 0, 90, or 270 deg CW orientation; leave ambiguous pages unrotated."""
    orig_shape = [int(gray.shape[0]), int(gray.shape[1])]
    ok0, score0, ev0 = _score_orientation(bgr, gray, dpi)
    if ok0:
        return OrientationDecision(
            bgr=bgr,
            gray=gray,
            rotation_cw_deg=0,
            ambiguous=False,
            details={"original_image_shape": orig_shape, "candidates": {0: ev0}},
        )

    candidates: Dict[int, Dict[str, Any]] = {0: ev0}
    winners: list[Tuple[int, float, np.ndarray, np.ndarray]] = []
    for rot_cw in (90, 270):
        rbgr, rgray = _rotate_pair(bgr, gray, rot_cw)
        ok, score, ev = _score_orientation(rbgr, rgray, dpi)
        candidates[rot_cw] = ev
        if ok:
            winners.append((rot_cw, score, rbgr, rgray))

    if len(winners) == 1:
        rot_cw, _, rbgr, rgray = winners[0]
        return OrientationDecision(
            bgr=rbgr,
            gray=rgray,
            rotation_cw_deg=rot_cw,
            ambiguous=False,
            details={"original_image_shape": orig_shape, "candidates": candidates},
        )

    if len(winners) == 2:
        winners.sort(key=lambda item: item[1], reverse=True)
        best_rot, best_score, best_bgr, best_gray = winners[0]
        second_score = winners[1][1]
        if best_score - second_score >= 1.0:
            return OrientationDecision(
                bgr=best_bgr,
                gray=best_gray,
                rotation_cw_deg=best_rot,
                ambiguous=False,
                details={"original_image_shape": orig_shape, "candidates": candidates},
            )
        # Ambiguous tie between 90 and 270: leave unrotated
        return OrientationDecision(
            bgr=bgr,
            gray=gray,
            rotation_cw_deg=0,
            ambiguous=True,
            details={"original_image_shape": orig_shape, "candidates": candidates, "reason": "ambiguous_90_vs_270"},
        )

    # Neither 90 nor 270 verified; check if 0 had a rotated orientation_ratio (< 0.75)
    orient_0 = float(ev0.get("orient_ratio", 1.0))
    return OrientationDecision(
        bgr=bgr,
        gray=gray,
        rotation_cw_deg=0,
        ambiguous=(orient_0 < 0.75),
        details={"original_image_shape": orig_shape, "candidates": candidates},
    )


def has_visual_ecg_waveform(pdf_bytes: bytes, page_index: int, *, dpi: int = 150) -> bool:
    """Return True only when a rendered page shows verified ECG trace/layout evidence (0/90/270 deg)."""
    try:
        rendered = load_ecg_page(pdf_bytes, page_index=page_index, dpi=dpi)
    except Exception:
        return False
    orient = detect_and_correct_90deg_orientation(rendered.bgr, rendered.gray, dpi=dpi)
    if orient.ambiguous:
        return False
    grid = detect_grid_and_region(orient.bgr, orient.gray, dpi=dpi)
    row_bands = detect_row_bands(orient.gray, grid.bbox, dpi=dpi)
    layout, _ = validate_and_infer_layout(row_bands, grid, orient.gray, dpi=dpi)
    return layout != LayoutType.UNKNOWN
