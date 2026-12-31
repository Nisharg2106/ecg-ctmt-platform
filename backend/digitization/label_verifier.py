"""Offline Printed ECG Lead Label Verifier & Adaptive Ink Mask Utilities.

Provides:
1. Local background-normalized adaptive trace segmentation (resilient to faded
   contrast and uneven illumination without external dependencies).
2. Template-matched verification of printed 12-lead identifiers (I-V6) above
   candidate baselines so unfamiliar lead orders, swapped labels, non-ECG tables,
   and invalid labels are explicitly rejected rather than guessed.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

LEAD_NAMES_12 = ("I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6")


def compute_adaptive_trace_mask(
    gray_roi: np.ndarray,
    sensitivity: float = 0.45,
    min_contrast_delta: float = 28.0,
) -> Tuple[np.ndarray, float]:
    """Segment dark foreground ink robustly under faded contrast or uneven shading.

    Uses morphological closing to estimate smooth local paper/grid background so
    gradual shadows do not create false dark regions, while enforcing a minimum
    contrast delta floor so blank white regions remain cleanly empty.

    Returns:
        (binary_uint8_mask, peak_contrast_delta)
    """
    h, w = gray_roi.shape
    if h == 0 or w == 0:
        return np.zeros((h, w), dtype=np.uint8), 0.0

    if min(h, w) >= 40:
        small = cv2.resize(gray_roi, (max(1, w // 2), max(1, h // 2)), interpolation=cv2.INTER_AREA)
        k = max(7, min(21, (min(small.shape) // 3) | 1))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        bg_small = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
        bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)
    else:
        k = max(5, (min(h, w) // 2) | 1)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        bg = cv2.morphologyEx(gray_roi, cv2.MORPH_CLOSE, kernel)

    diff = np.clip(bg.astype(np.float32) - gray_roi.astype(np.float32), 0.0, 255.0)
    peak_delta = float(np.percentile(diff, 99.5))

    if peak_delta < min_contrast_delta:
        return np.zeros((h, w), dtype=np.uint8), peak_delta

    thresh = max(min_contrast_delta, sensitivity * peak_delta)
    mask = (diff >= thresh).astype(np.uint8)
    return mask, peak_delta


def _load_sans_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "arial.ttf",
        "DejaVuSans.ttf",
        "LiberationSans-Regular.ttf",
        "C:\\Windows\\Fonts\\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default()


@lru_cache(maxsize=1)
def _build_lead_templates() -> Dict[str, List[np.ndarray]]:
    """Render normalized reference templates across multiple native pixel sizes."""
    templates: Dict[str, List[np.ndarray]] = {name: [] for name in LEAD_NAMES_12}
    for font_px in (15, 20, 26):
        font = _load_sans_font(font_px)
        for name in LEAD_NAMES_12:
            img = Image.new("L", (160, 70), 255)
            draw = ImageDraw.Draw(img)
            draw.text((12, 12), name, fill=0, font=font)
            arr = 255.0 - np.array(img, dtype=np.float32)
            ys, xs = np.where(arr > 40.0)
            if len(ys) > 0:
                templates[name].append(arr[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1])
    return templates


def _score_word_crop(
    crop: np.ndarray,
    crop_mask: np.ndarray,
    sc: float,
    templates: Dict[str, List[np.ndarray]],
    min_confidence: float,
    has_left_riser: bool = False,
) -> Tuple[Optional[str], float]:
    """Match a tight cropped label bitmap against all 12 standard lead templates."""
    ch, cw = crop.shape
    if ch < 3 or cw < 1:
        return None, 0.0

    # Handle vertical-stroke Roman numerals ('I', 'II', 'III') cleanly using column height uniformity
    # (Roman numerals have full-height vertical bars at every bar column, unlike 'V5'/'V6'/'aVR')
    if cw <= int(round(10.5 * sc)) and ch >= 4.5 * sc:
        col_heights = crop_mask.sum(axis=0).astype(np.float32)
        bar_cols = col_heights >= 0.70 * ch
        if cw <= int(round(3.5 * sc)) and float(np.mean(crop_mask)) > 0.55:
            return "I", 0.90
        if has_left_riser and np.sum(bar_cols) >= 2:
            # Ensure no curved/short horizontal tail dominates (all active ink belongs to uniform bars)
            active_cols_cnt = int(np.sum(crop_mask.any(axis=0)))
            if np.sum(bar_cols) >= 0.65 * max(1, active_cols_cnt):
                n_bars = int(np.sum(np.diff(np.concatenate(([0], bar_cols.astype(int), [0]))) == 1))
                if n_bars == 2 and cw <= int(round(7.5 * sc)):
                    return "II", 0.90
                if n_bars == 3 and cw <= int(round(10.5 * sc)):
                    return "III", 0.90

    best_name: Optional[str] = None
    best_score = -1.0

    for name, tmpl_list in templates.items():
        for tmpl in tmpl_list:
            ar_t = tmpl.shape[1] / max(1, tmpl.shape[0])
            ar_c = cw / max(1, ch)
            if max(ar_t / ar_c, ar_c / ar_t) > 1.65:
                continue

            c_res = cv2.resize(crop, (tmpl.shape[1], tmpl.shape[0]), interpolation=cv2.INTER_AREA).astype(np.float32)
            c_pad = np.pad(c_res, 2)
            t_pad = np.pad(tmpl, 2)
            c_n = c_pad - float(np.mean(c_pad))
            t_n = t_pad - float(np.mean(t_pad))
            denom = float(np.sqrt(np.sum(c_n * c_n) * np.sum(t_n * t_n)))
            if denom < 1e-6:
                continue
            score = float(np.sum(c_n * t_n) / denom)
            if score > best_score:
                best_score = score
                best_name = name

    if best_name is None or best_score < min_confidence:
        return None, max(0.0, best_score)

    return best_name, best_score


def recognize_printed_lead_label(
    gray: np.ndarray,
    slot_x0: int,
    baseline_y: float,
    dpi: int = 150,
    min_confidence: float = 0.60,
) -> Tuple[Optional[str], float]:
    """Extract and classify the printed ECG lead label near (slot_x0, baseline_y).

    Separates floating text letters from baseline waves and calibration pulses
    across 5, 10, and 20 mm/mV gains without using external OCR APIs.
    """
    sc = dpi / 100.0
    h_img, w_img = gray.shape
    y_top = max(0, int(round(baseline_y - 34.0 * sc)))
    y_bot = max(y_top + 12, int(round(baseline_y - 8.0 * sc)))
    x_l = max(0, int(round(slot_x0 - 2.0 * sc)))
    x_r = min(w_img, int(round(slot_x0 + 46.0 * sc)))

    if y_bot <= y_top + 6 or x_r <= x_l + 6:
        return None, 0.0

    band = gray[y_top:y_bot, x_l:x_r]
    mask, peak_delta = compute_adaptive_trace_mask(band, sensitivity=0.40, min_contrast_delta=25.0)
    if peak_delta < 25.0:
        return None, 0.0

    bg_val = float(np.percentile(band, 90))
    inv = np.clip(bg_val - band.astype(np.float32), 0.0, 255.0)
    templates = _build_lead_templates()

    # Path A: Clean floating text (no component touching bottom of search band -> unencumbered by pulse)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    ph = mask.shape[0]
    floating = np.zeros_like(mask)
    bottom_touched = False
    for lbl in range(1, num):
        _, cy, cw, ch, area = stats[lbl]
        if area < 2:
            continue
        if cy + ch >= ph - 1:
            bottom_touched = True
            continue
        if ch > int(round(18.0 * sc)) or cw > int(round(28.0 * sc)):
            continue
        floating[labels == lbl] = 1

    # Path A: Clean floating text word in left zone (works even if a tall QRS later touches edge at right)
    ys_f, xs_f = np.where(floating > 0)
    if len(ys_f) >= 3:
        min_x = int(xs_f.min())
        if min_x <= int(round(12.0 * sc)):
            sel = xs_f <= min_x + int(round(30.0 * sc))
            ys_w, xs_w = ys_f[sel], xs_f[sel]
            crop_f = (inv * floating.astype(np.float32))[ys_w.min() : ys_w.max() + 1, xs_w.min() : xs_w.max() + 1]
            crop_fm = floating[ys_w.min() : ys_w.max() + 1, xs_w.min() : xs_w.max() + 1]
            # Use Path A directly when word is wider than narrow 'I'/'II' bars (>= 5.5*sc) OR no pulse touched bottom
            if (not bottom_touched) or (xs_w.max() - xs_w.min() + 1 >= int(round(5.5 * sc))):
                name_f, score_f = _score_word_crop(crop_f, crop_fm, sc, templates, min_confidence, has_left_riser=False)
                if name_f is not None and score_f >= 0.65:
                    return name_f, score_f

    # Path B: Pulse-overlapping label extraction (handles 5 mm/mV plateau & 10/20 mm/mV risers)
    h_k = max(12, int(round(13.0 * sc)))
    h_lines = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((1, h_k), np.uint8))
    clean = mask.copy()
    clean[h_lines > 0] = 0

    below_y1 = min(h_img, int(round(baseline_y - 1.0)))
    riser_cols = []
    if below_y1 > y_bot + 3:
        below_patch = gray[y_bot:below_y1, x_l:x_r]
        b_mask, _ = compute_adaptive_trace_mask(below_patch, sensitivity=0.40, min_contrast_delta=25.0)
        band_bot_half = clean[ph // 2 :, :]
        riser_cols = np.where((band_bot_half.mean(axis=0) > 0.70) & (b_mask.mean(axis=0) > 0.65))[0].tolist()
        for rc in riser_cols:
            if rc > int(round(5.0 * sc)):
                clean[:, rc] = 0

    left_r_end = max([rc for rc in riser_cols if rc <= int(round(5.0 * sc))], default=-1)
    ty0_rel = max(0, int(round(baseline_y - 27.5 * sc)) - y_top)
    ty1_rel = min(ph, int(round(baseline_y - 12.0 * sc)) - y_top)
    band_clean = clean[ty0_rel:ty1_rel, :]
    band_inv = inv[ty0_rel:ty1_rel, :]

    right_part = band_clean[:, left_r_end + 2 :]
    r_rows = np.where(right_part[:, : int(round(28.0 * sc))].any(axis=1))[0]

    if len(r_rows) == 0:
        if left_r_end >= 0:
            return "I", 0.90
        return None, 0.0

    r0, r1 = int(r_rows.min()), int(r_rows.max()) + 1
    text_mask = band_clean[r0:r1, :]
    text_inv = band_inv[r0:r1, :] * text_mask.astype(np.float32)

    col_any = np.where(text_mask.any(axis=0))[0]
    if len(col_any) == 0:
        return None, 0.0
    word_end = int(col_any[0])
    for cx in col_any[1:]:
        if cx - word_end <= int(round(4.5 * sc)):
            word_end = int(cx)
        else:
            break

    sub_m = text_mask[:, col_any[0] : word_end + 1]
    ys_c, xs_c = np.where(sub_m > 0)
    if len(ys_c) < 3:
        return None, 0.0

    crop = text_inv[:, col_any[0] : word_end + 1][ys_c.min() : ys_c.max() + 1, xs_c.min() : xs_c.max() + 1]
    crop_m = sub_m[ys_c.min() : ys_c.max() + 1, xs_c.min() : xs_c.max() + 1]

    return _score_word_crop(crop, crop_m, sc, templates, min_confidence, has_left_riser=(left_r_end >= 0))
