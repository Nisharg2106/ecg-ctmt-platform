"""ECG Grid and Plotting Region Detection Engine.

Detects the ECG plotting region bounding box [x_min, y_min, x_max, y_max],
identifies grid style (pink, green, gray, plain), estimates skew angle,
and measures pixel-to-millimeter spatial scale (px_per_mm) via 1D FFT.
"""

from __future__ import annotations

from typing import Optional, Tuple

import cv2
import numpy as np

from .label_verifier import compute_adaptive_trace_mask
from .schema import GridDetectionResult


def _estimate_period_fft(projection: np.ndarray, min_period_px: float = 3.0, max_period_px: float = 35.0) -> Tuple[Optional[float], float]:
    """Estimate dominant spatial period (1mm grid spacing) using FFT with parabolic interpolation.

    Returns:
        (estimated_period_px, peak_confidence)
    """
    n = len(projection)
    if n < 32:
        return None, 0.0

    sig = projection.astype(np.float64)
    sig = sig - np.mean(sig)
    if np.allclose(sig, 0.0):
        return None, 0.0

    # Apply Hann window to reduce spectral leakage
    window = np.hanning(n)
    spectrum = np.fft.rfft(sig * window)
    freqs = np.fft.rfftfreq(n)
    mag = np.abs(spectrum)

    valid_mask = (freqs >= 1.0 / max_period_px) & (freqs <= 1.0 / min_period_px)
    if not np.any(valid_mask):
        return None, 0.0

    masked_mag = np.where(valid_mask, mag, 0.0)
    best_idx = int(np.argmax(masked_mag))
    best_mag = masked_mag[best_idx]
    mean_mag = float(np.mean(mag[valid_mask])) if np.any(valid_mask) else 1e-9

    if best_mag <= 0 or mean_mag <= 0:
        return None, 0.0

    snr = float(best_mag / (mean_mag + 1e-9))

    # Parabolic interpolation around peak bin for sub-pixel precision
    if 0 < best_idx < len(mag) - 1:
        y0, y1, y2 = mag[best_idx - 1], mag[best_idx], mag[best_idx + 1]
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-12:
            delta = 0.5 * (y0 - y2) / denom
            delta = float(np.clip(delta, -0.5, 0.5))
        else:
            delta = 0.0
        freq_interp = (best_idx + delta) / float(n)
    else:
        freq_interp = float(freqs[best_idx])

    if freq_interp <= 0:
        return None, 0.0

    period_px = 1.0 / freq_interp
    confidence = float(np.clip((snr - 2.0) / 10.0, 0.0, 1.0))
    return period_px, confidence


def estimate_skew_angle(gray: np.ndarray, bgr: np.ndarray) -> float:
    """Estimate small skew/rotation angle in degrees (-10 to +10 deg) using long line orientations."""
    h, w = gray.shape
    # Crop middle 50% of image at native resolution (4x fewer pixels, zero resize aliasing)
    y0, y1 = h // 4, (3 * h) // 4
    x0, x1 = w // 4, (3 * w) // 4
    crop = gray[y0:y1, x0:x1]
    if crop.size == 0:
        return 0.0

    edges = cv2.Canny(crop, 30, 100)
    lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 1800.0,  # 0.1 degree precision
        threshold=100,
        minLineLength=max(80, crop.shape[1] // 3),
        maxLineGap=10,
    )
    if lines is None or len(lines) == 0:
        return 0.0

    angles = []
    for line in lines.reshape(-1, 4):
        lx1, ly1, lx2, ly2 = line
        dx = float(lx2 - lx1)
        dy = float(ly2 - ly1)
        if abs(dx) < 1e-3:
            continue
        angle = np.degrees(np.arctan2(dy, dx))
        if -12.0 <= angle <= 12.0:
            angles.append(angle)

    # Require tight parallel line consensus
    if len(angles) < 5 or float(np.std(angles)) > 1.5:
        return 0.0

    median_angle = float(np.median(angles))
    if abs(median_angle) < 0.2:
        return 0.0

    # Verify deskewing improves horizontal dark-ink projection sharpness (prevents false rotations)
    dark0 = (crop < 120).astype(np.float32)
    var0 = float(np.var(dark0.sum(axis=1)))
    ch, cw = crop.shape
    mat = cv2.getRotationMatrix2D((cw / 2.0, ch / 2.0), median_angle, 1.0)
    crop_rot = cv2.warpAffine(crop, mat, (cw, ch), flags=cv2.INTER_LINEAR, borderValue=255)
    dark_rot = (crop_rot < 120).astype(np.float32)
    var_rot = float(np.var(dark_rot.sum(axis=1)))

    if var_rot <= var0 * 1.10:
        return 0.0

    return median_angle


def deskew_image(bgr: np.ndarray, gray: np.ndarray, angle_deg: float) -> Tuple[np.ndarray, np.ndarray]:
    """Rotate BGR and grayscale images to correct detected skew angle."""
    if abs(angle_deg) < 0.15:
        return bgr, gray
    h, w = gray.shape
    center = (w / 2.0, h / 2.0)
    mat = cv2.getRotationMatrix2D(center, angle_deg, 1.0)
    bgr_rot = cv2.warpAffine(
        bgr, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255)
    )
    gray_rot = cv2.cvtColor(bgr_rot, cv2.COLOR_BGR2GRAY)
    return bgr_rot, gray_rot


def _detect_grid_mask_and_style(bgr: np.ndarray) -> Tuple[np.ndarray, str]:
    """Classify grid style and build a binary mask of grid-line pixels cleanly under shading.

    Uses local morphological dilation to extract local paper brightness so uneven
    illumination shadows never impersonate gray grid lines.
    Note: OpenCV uses BGR channel ordering.
    """
    h, w = bgr.shape[:2]
    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)
    gray_val = (r + g + b) // 3

    # Estimate local paper background luminance via downsampled dilation (immune to shading gradients)
    small_gray = cv2.resize(gray_val.astype(np.uint8), (max(1, w // 2), max(1, h // 2)), interpolation=cv2.INTER_AREA)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    bg_small = cv2.dilate(small_gray, k)
    bg_gray = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.int16)
    local_drop = bg_gray - gray_val

    top_margin_cut = int(0.06 * h)

    # Pink/Red grid: R noticeably higher than G and B (resilient down to ~0.45 contrast + shading, blocks white JPEG chroma bleed)
    pink_mask = (r > 110) & ((r - g) >= 6) & ((r - b) >= 6) & (gray_val >= 110) & (gray_val <= 248) & (local_drop >= 3)
    pink_body_count = int(np.sum(pink_mask[top_margin_cut:, :]))

    # Green grid: G noticeably higher than R (blocks white JPEG chroma bleed via local_drop & gray_val cap)
    green_mask = (g > 110) & ((g - r) >= 7) & (gray_val >= 110) & (gray_val <= 248) & (local_drop >= 3)
    green_body_count = int(np.sum(green_mask[top_margin_cut:, :]))

    # Gray grid: neutral channels that actually drop darker than local surrounding paper background!
    max_diff = np.maximum(np.abs(r - g), np.abs(g - b))
    gray_mask = (max_diff <= 14) & (gray_val >= 120) & (gray_val <= 246) & (local_drop >= 5)
    gray_body_count = int(np.sum(gray_mask[top_margin_cut:, :]))

    min_pixels = int(0.015 * h * w)

    if pink_body_count >= min_pixels and pink_body_count >= green_body_count:
        return pink_mask.astype(np.uint8), "pink"
    if green_body_count >= min_pixels and green_body_count > pink_body_count:
        return green_mask.astype(np.uint8), "green"
    if gray_body_count >= min_pixels:
        return gray_mask.astype(np.uint8), "gray"

    return np.zeros((h, w), dtype=np.uint8), "plain"


def _find_header_bottom(gray: np.ndarray, dpi: int) -> int:
    """Detect the bottom y-coordinate of the header banner to exclude header text."""
    h, w = gray.shape
    # Look in the upper 25% of the page for horizontal text bands followed by whitespace gap
    search_h = min(int(0.25 * h), int(round(140 * (dpi / 100.0))))
    if search_h <= 10:
        return 0
    dark, peak_delta = compute_adaptive_trace_mask(gray[:search_h, :], sensitivity=0.45, min_contrast_delta=28.0)
    if peak_delta < 28.0:
        return 0
    row_sums = dark.sum(axis=1)

    # Header typically resides in top ~70*(dpi/100) px, followed by clear margin before waveforms/grid
    min_expected_header = int(round(55 * (dpi / 100.0)))
    # Scan downward after min_expected_header for a clean quiet band (at least 6 quiet rows)
    quiet_run = 0
    for y in range(min_expected_header, search_h):
        if row_sums[y] <= max(3, int(0.003 * w)):
            quiet_run += 1
            if quiet_run >= 6:
                return y - 3
        else:
            quiet_run = 0
    return int(round(75 * (dpi / 100.0)))


def _compute_orientation_metrics(gray_roi: np.ndarray) -> dict:
    """Measure horizontal vs. vertical baseline projection variance on adaptive ink mask."""
    if gray_roi.size == 0:
        return {"horiz_var": 0.0, "vert_var": 0.0, "orientation_ratio": 1.0, "ink_pixels": 0}
    dark, peak_delta = compute_adaptive_trace_mask(gray_roi, sensitivity=0.45, min_contrast_delta=28.0)
    ink_pixels = int(np.sum(dark))
    if ink_pixels < 20 or peak_delta < 28.0:
        return {"horiz_var": 0.0, "vert_var": 0.0, "orientation_ratio": 1.0, "ink_pixels": ink_pixels}
    h_var = float(np.var(dark.sum(axis=1).astype(np.float64)))
    v_var = float(np.var(dark.sum(axis=0).astype(np.float64)))
    ratio = h_var / max(1e-6, v_var)
    return {
        "horiz_var": h_var,
        "vert_var": v_var,
        "orientation_ratio": ratio,
        "ink_pixels": ink_pixels,
    }


def detect_grid_and_region(
    bgr: np.ndarray,
    gray: np.ndarray,
    dpi: int = 150,
) -> GridDetectionResult:
    """Detect ECG grid style, plotting region bounding box, and pixel-to-mm scale."""
    h, w = gray.shape
    mask, style = _detect_grid_mask_and_style(bgr)

    if style != "plain":
        # Mask out top watermark region when finding grid line spans
        top_cut = int(0.05 * h)
        row_counts = mask.sum(axis=1)
        col_counts = mask[top_cut:, :].sum(axis=0)

        # Grid lines span a substantial fraction of the plotting area
        grid_rows = np.where(row_counts > int(0.25 * w))[0]
        grid_rows = grid_rows[grid_rows >= top_cut]
        grid_cols = np.where(col_counts > int(0.25 * h))[0]

        if len(grid_rows) > 10 and len(grid_cols) > 10:
            x_min = int(grid_cols[0])
            x_max = int(grid_cols[-1])
            y_min = int(grid_rows[0])
            y_max = int(grid_rows[-1])

            # Extract interior region for clean FFT spacing measurement
            pad_x = max(10, (x_max - x_min) // 10)
            pad_y = max(10, (y_max - y_min) // 10)
            sub_mask = mask[y_min + pad_y : y_max - pad_y, x_min + pad_x : x_max - pad_x]

            col_proj = sub_mask.sum(axis=0)
            row_proj = sub_mask.sum(axis=1)

            expected_1mm = dpi / 25.4
            max_p = max(45.0, 6.0 * expected_1mm)
            px_x, conf_x = _estimate_period_fft(col_proj, max_period_px=max_p)
            px_y, conf_y = _estimate_period_fft(row_proj, max_period_px=max_p)

            # Check whether FFT locked onto 1mm minor grid, 5mm major grid, or its 2.5mm 2nd harmonic
            candidates = []
            for p, c in [(px_x, conf_x), (px_y, conf_y)]:
                if p is not None:
                    # If p is close to 5x expected_1mm (only major lines picked up), divide by 5
                    if abs(p / 5.0 - expected_1mm) < 0.25 * expected_1mm and abs(p - expected_1mm) > 2.0 * expected_1mm:
                        p = p / 5.0
                    # If 2nd harmonic of 5mm major grid (2.5mm) dominated due to attenuated 1mm minor lines, divide by 2.5
                    elif abs(p / 2.5 - expected_1mm) < 0.15 * expected_1mm and abs(p - expected_1mm) > 1.0 * expected_1mm:
                        p = p / 2.5
                    candidates.append((p, c))

            if len(candidates) == 2:
                # Average horizontal and vertical estimates weighted by confidence
                p1, c1 = candidates[0]
                p2, c2 = candidates[1]
                if abs(p1 - p2) <= 0.15 * max(p1, p2):
                    px_per_mm = float((p1 + p2) / 2.0)
                    confidence = float(max(c1, c2))
                else:
                    # Pick higher confidence axis
                    px_per_mm, confidence = (p1, c1) if c1 >= c2 else (p2, c2)
            elif len(candidates) == 1:
                px_per_mm, confidence = candidates[0]
            else:
                px_per_mm, confidence = None, 0.0

            orient = _compute_orientation_metrics(gray[y_min:y_max, x_min:x_max])

            return GridDetectionResult(
                has_grid=True,
                grid_style=style,
                bbox=(x_min, y_min, x_max, y_max),
                px_per_mm=px_per_mm,
                confidence=confidence,
                details={
                    "px_per_mm_x": px_x,
                    "px_per_mm_y": px_y,
                    "conf_x": conf_x,
                    "conf_y": conf_y,
                    **orient,
                },
            )

    # Plain background or insufficient grid line span
    header_bottom = _find_header_bottom(gray, dpi)
    body_dark, peak_delta = compute_adaptive_trace_mask(gray[header_bottom:, :], sensitivity=0.45, min_contrast_delta=28.0)
    ys, xs = np.where(body_dark > 0)
    if len(xs) > 50 and len(ys) > 50 and peak_delta >= 28.0:
        x_min = max(0, int(np.min(xs)) - 5)
        x_max = min(w - 1, int(np.max(xs)) + 5)
        y_min = max(header_bottom, header_bottom + int(np.min(ys)) - 10)
        y_max = min(h - 1, header_bottom + int(np.max(ys)) + 10)
        orient = _compute_orientation_metrics(gray[y_min:y_max, x_min:x_max])
    else:
        x_min, y_min, x_max, y_max = (0, 0, 0, 0)
        orient = {"horiz_var": 0.0, "vert_var": 0.0, "orientation_ratio": 1.0, "ink_pixels": int(len(xs))}

    return GridDetectionResult(
        has_grid=False,
        grid_style="plain",
        bbox=(x_min, y_min, x_max, y_max),
        px_per_mm=None,
        confidence=0.0,
        details={"header_bottom_y": header_bottom, "note": "No millimeter grid detected", **orient},
    )
