"""Deterministic, label-free visual features for a page image (no OCR text, no ML weights).

These are generic layout/texture statistics. They are NOT diagnostic features: they only describe what kind of
page it is (dense waveform grid, sparse text, photographic content, table lines...). Input must be UPRIGHT grayscale.
"""
from __future__ import annotations

import cv2
import numpy as np

FEATURES_VERSION = "pagefeat/1"
FEATURE_NAMES: tuple[str, ...] = (
    "aspect_ratio", "mean_intensity", "contrast_std", "ink_ratio", "dark_frac", "mid_gray_frac", "log_laplacian_var",
    "edge_density", "row_profile_std", "col_profile_std", "row_periodicity", "col_periodicity", "log_n_components",
    "log_median_component_area", "largest_component_ink_frac", "header_ink_frac", "left_margin_ink", "right_margin_ink",
    "horizontal_line_frac", "vertical_line_frac",
)
_LONG_SIDE = 1000


def _periodicity(profile: np.ndarray, lo: int = 3, hi: int = 60) -> float:
    p = profile - profile.mean()
    var = float((p * p).mean())
    if var < 1e-12 or len(p) <= hi + 1:
        return 0.0
    ac = np.correlate(p, p, mode="full")[len(p) - 1:] / (var * len(p))
    return float(np.clip(ac[lo:hi].max(), -1.0, 1.0))


def page_features(gray: np.ndarray) -> np.ndarray:
    if gray.ndim != 2 or gray.size == 0:
        raise ValueError("page_features expects a non-empty 2-D grayscale image")
    h0, w0 = gray.shape
    scale = _LONG_SIDE / max(h0, w0)
    g8 = cv2.resize(gray.astype(np.uint8), None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    g = g8.astype(np.float64)
    h, w = g.shape
    blur = cv2.GaussianBlur(g8, (3, 3), 0)
    _, bw = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ink = (bw > 0).astype(np.float64)
    ink_ratio = float(ink.mean())
    contrast = float(g.std()) / 255.0
    if contrast < 0.02:                 # (almost) uniform page: Otsu would split noise, so call it blank
        ink, ink_ratio = np.zeros_like(ink), 0.0
        bw = np.zeros_like(bw)
    row_p, col_p = ink.mean(axis=1), ink.mean(axis=0)
    n_cc, _, stats, _ = cv2.connectedComponentsWithStats(bw, connectivity=8)
    areas = stats[1:, cv2.CC_STAT_AREA].astype(np.float64) if n_cc > 1 else np.zeros(0)
    ink_total = max(float(areas.sum()), 1.0)
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(w // 20, 3), 1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(h // 20, 3)))
    hl = cv2.morphologyEx(bw, cv2.MORPH_OPEN, hk)
    vl = cv2.morphologyEx(bw, cv2.MORPH_OPEN, vk)
    edges = cv2.Canny(g8, 50, 150)
    top, side = max(int(0.15 * h), 1), max(int(0.10 * w), 1)
    vec = np.array([
        w0 / h0, g.mean() / 255.0, contrast, ink_ratio, float((g < 64).mean()), float(((g >= 64) & (g < 192)).mean()),
        float(np.log1p(cv2.Laplacian(g8, cv2.CV_64F).var())), float((edges > 0).mean()), float(row_p.std()), float(col_p.std()),
        _periodicity(row_p), _periodicity(col_p), float(np.log1p(len(areas))),
        float(np.log1p(np.median(areas))) if len(areas) else 0.0, float(areas.max() / ink_total) if len(areas) else 0.0,
        float(ink[:top].mean()), float(ink[:, :side].mean()), float(ink[:, -side:].mean()),
        float((hl > 0).mean()), float((vl > 0).mean()),
    ], dtype=np.float64)
    if vec.shape != (len(FEATURE_NAMES),) or not np.isfinite(vec).all():
        raise ValueError("feature extraction produced a non-finite or mis-sized vector")
    return vec
