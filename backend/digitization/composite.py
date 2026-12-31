"""Composite two-strip ECG region detection on unrotated page coordinates.

Splits a page into two regions ONLY when a clear whitespace gutter separates
two substantial candidate ECG regions. Returns [] when the boundary is unclear
or overlapping so uncertain layouts remain unsplit for manual review.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

import numpy as np


@dataclass(frozen=True)
class StripRegion:
    strip_index: int
    bbox: Tuple[int, int, int, int]  # (x0, y0, x1, y1) in unrotated original page px


def _find_best_gutter(
    ink_profile: np.ndarray,
    total_len: int,
    min_gutter_px: int,
    max_ink_density: float = 0.004,
) -> Tuple[int, int] | None:
    """Find widest low-ink interior run in [0.25*L, 0.75*L] with substantial ink on both sides."""
    lo = int(0.25 * total_len)
    hi = int(0.75 * total_len)
    if hi <= lo + min_gutter_px:
        return None

    is_blank = ink_profile <= max_ink_density
    best_span: Tuple[int, int] | None = None
    best_w = 0
    cur_start: int | None = None
    for i in range(lo, hi):
        if is_blank[i]:
            if cur_start is None:
                cur_start = i
        else:
            if cur_start is not None:
                w = i - cur_start
                if w >= min_gutter_px and w > best_w:
                    best_w = w
                    best_span = (cur_start, i)
                cur_start = None
    if cur_start is not None:
        w = hi - cur_start
        if w >= min_gutter_px and w > best_w:
            best_w = w
            best_span = (cur_start, hi)

    if best_span is None:
        return None

    mid = (best_span[0] + best_span[1]) // 2
    left_ink = float(np.mean(ink_profile[:mid])) if mid > 0 else 0.0
    right_ink = float(np.mean(ink_profile[mid:])) if mid < total_len else 0.0
    if left_ink < 0.004 or right_ink < 0.004:
        return None
    return best_span[0], best_span[1]


def detect_two_strip_regions(gray: np.ndarray) -> List[StripRegion]:
    """Return 2 StripRegions in unrotated original page coordinates, or [] if unclear."""
    if gray.ndim != 2 or gray.size == 0:
        return []
    h, w = gray.shape[:2]
    if h < 200 or w < 200:
        return []

    ink = (gray < 210).astype(np.float32)
    col_profile = np.mean(ink, axis=0)
    row_profile = np.mean(ink, axis=1)

    v_span = _find_best_gutter(col_profile, w, min_gutter_px=max(12, int(0.012 * w)))
    h_span = _find_best_gutter(row_profile, h, min_gutter_px=max(12, int(0.012 * h)))

    v_w = (v_span[1] - v_span[0]) if v_span is not None else 0
    h_w = (h_span[1] - h_span[0]) if h_span is not None else 0

    if v_w == 0 and h_w == 0:
        return []

    if v_w >= h_w and v_span is not None:
        split_x = (v_span[0] + v_span[1]) // 2
        return [
            StripRegion(0, (0, 0, split_x, h)),
            StripRegion(1, (split_x, 0, w, h)),
        ]

    assert h_span is not None
    split_y = (h_span[0] + h_span[1]) // 2
    return [
        StripRegion(0, (0, 0, w, split_y)),
        StripRegion(1, (0, split_y, w, h)),
    ]
