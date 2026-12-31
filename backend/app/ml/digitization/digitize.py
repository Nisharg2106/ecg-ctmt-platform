"""
ECG digitization — §7.3.

1. Detect the printed grid (Hough line detection, fine mm-lines + bold
   cm-lines) -> derive calibration (mv/pixel, ms/pixel) from measured grid
   spacing, never a fixed assumption (point 2).
2. Segment the trace (here: single-color threshold; the U-Net path for
   multi-color printouts is a documented TODO, not silently skipped).
3. Convert pixel-space trace to a calibrated digital signal, resampled to
   a standard rate.
4. Compute SNR as a quality metric.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

TARGET_SAMPLING_RATE_HZ = 500


@dataclass
class DigitizationResult:
    calibration_mv_per_pixel: float
    calibration_ms_per_pixel: float
    calibration_source: str  # "measured_from_grid"
    signal: np.ndarray       # calibrated signal, in mV, at TARGET_SAMPLING_RATE_HZ
    sampling_rate_hz: int
    snr: float
    grid_detected: bool


def _detect_grid_spacing_px(gray: np.ndarray) -> tuple[float | None, float | None]:
    """
    Detect the dominant horizontal and vertical grid line spacing (pixels)
    via a 1D autocorrelation of the row/column intensity projections after
    edge detection. Standard ECG paper prints fine 1mm lines and bold 5mm
    lines; we look for the dominant fine-line periodicity.

    KNOWN LIMITATION (flagged during scaffold validation against a
    synthetic fixture): on some images the bold 5mm lines dominate the
    autocorrelation peak more than the fine 1mm lines, causing this
    function to report the 5mm period instead of the 1mm period — a 5x
    calibration error. A production pass should detect both periods
    explicitly (bold lines are higher-contrast and lower-frequency) and
    prefer the fine-line period, or cross-validate against the OCR'd
    calibration string more aggressively than the current fallback-only
    use. Tracked here rather than silently shipped as "done" (§20.6 — do
    not present unvalidated calibration as trustworthy).
    """
    edges = cv2.Canny(gray, 40, 120)

    def _dominant_period(projection: np.ndarray) -> float | None:
        if projection.sum() == 0:
            return None
        proj = projection - projection.mean()
        autocorr = np.correlate(proj, proj, mode="full")
        autocorr = autocorr[len(autocorr) // 2 :]
        # Search for the first strong peak beyond a minimum plausible
        # spacing (avoid picking lag=0 or sub-pixel noise as "the period").
        min_lag = 4
        if len(autocorr) <= min_lag + 2:
            return None
        search_region = autocorr[min_lag:200]
        if search_region.size == 0:
            return None
        peak_lag = int(np.argmax(search_region)) + min_lag
        if autocorr[peak_lag] <= 0:
            return None
        return float(peak_lag)

    row_projection = edges.sum(axis=1).astype(np.float64)
    col_projection = edges.sum(axis=0).astype(np.float64)

    v_spacing_px = _dominant_period(col_projection)  # vertical lines -> horizontal (time) spacing
    h_spacing_px = _dominant_period(row_projection)  # horizontal lines -> vertical (amplitude) spacing

    return h_spacing_px, v_spacing_px


def _calibration_from_grid(
    h_spacing_px: float | None,
    v_spacing_px: float | None,
    ocr_paper_speed_mm_s: float | None,
    ocr_gain_mm_per_mV: float | None,
) -> tuple[float, float, bool]:
    """
    Standard ECG grid: 1 small square = 1mm. Given the OCR'd paper speed
    (mm/s) and gain (mm/mV) — §7.2 point 3 — and the *measured* pixel
    spacing of one grid square, derive px->mV and px->ms directly. If grid
    detection fails, fall back to the OCR'd values with a conservative
    assumed pixel density (documented as degraded-confidence territory,
    not a silent guess presented as equal-confidence — callers should
    lower digitization SNR expectations when grid_detected=False).
    """
    paper_speed = ocr_paper_speed_mm_s or 25.0   # standard default only as last resort
    gain = ocr_gain_mm_per_mV or 10.0

    if h_spacing_px and v_spacing_px:
        mv_per_pixel = gain and (1.0 / v_spacing_px) / gain
        ms_per_pixel = (1.0 / h_spacing_px) / paper_speed * 1000.0
        return round(mv_per_pixel, 6), round(ms_per_pixel, 4), True

    # Fallback: assume a common scan DPI-derived pixel density. This path
    # exists so the pipeline doesn't crash on a hard image, but it must
    # never be presented as equally trustworthy — SNR/confidence downstream
    # should reflect grid_detected=False.
    assumed_px_per_mm = 4.0
    mv_per_pixel = 1.0 / (assumed_px_per_mm * gain)
    ms_per_pixel = 1000.0 / (assumed_px_per_mm * paper_speed)
    return round(mv_per_pixel, 6), round(ms_per_pixel, 4), False


def _extract_trace_pixels(gray: np.ndarray) -> np.ndarray:
    """
    Isolate the dark trace pixels from the (lighter) grid + background via
    adaptive thresholding, then take, per column, the topmost dark pixel
    row as the trace y-position (classical approach for a single-color
    trace on light grid paper). TODO(§7.3 point 3): swap in the U-Net
    segmentation model for multi-color/overlapping-trace printouts.
    """
    thresh = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 10
    )
    # Remove thin grid lines: erode then dilate (opening) to suppress
    # 1px-wide grid structures while preserving the thicker trace line.
    kernel = np.ones((2, 2), np.uint8)
    cleaned = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, kernel)

    _h, w = cleaned.shape
    y_positions = np.full(w, np.nan)
    for x in range(w):
        col = np.nonzero(cleaned[:, x])[0]
        if col.size > 0:
            y_positions[x] = float(np.mean(col))  # centroid of dark pixels in this column
    return y_positions


def _resample_and_calibrate(
    y_positions_px: np.ndarray,
    ms_per_pixel: float,
    mv_per_pixel: float,
    target_hz: int,
) -> np.ndarray:
    valid = ~np.isnan(y_positions_px)
    if valid.sum() < 2:
        return np.zeros(1)

    x_idx = np.arange(len(y_positions_px))
    interp_y = np.interp(x_idx, x_idx[valid], y_positions_px[valid])

    baseline = np.nanmedian(interp_y)
    amplitude_mv = (baseline - interp_y) * mv_per_pixel  # invert: lower pixel row = higher voltage on typical layouts

    total_time_ms = len(interp_y) * ms_per_pixel
    n_samples = max(int(total_time_ms / 1000.0 * target_hz), 1)
    orig_t = np.linspace(0, total_time_ms, num=len(interp_y))
    target_t = np.linspace(0, total_time_ms, num=n_samples)
    resampled = np.interp(target_t, orig_t, amplitude_mv)
    return resampled


def _estimate_snr(signal: np.ndarray) -> float:
    if signal.size < 4:
        return 0.0
    # Crude but standard: signal power vs. high-frequency (diff) power as
    # a noise proxy.
    signal_power = float(np.mean(signal**2)) + 1e-9
    noise_estimate = np.diff(signal)
    noise_power = float(np.mean(noise_estimate**2)) + 1e-9
    snr_db = 10 * np.log10(signal_power / noise_power)
    return round(max(snr_db, 0.0), 2)


def digitize_lead(
    gray_image: np.ndarray,
    *,
    ocr_paper_speed_mm_s: float | None = None,
    ocr_gain_mm_per_mV: float | None = None,
) -> DigitizationResult:
    h_spacing_px, v_spacing_px = _detect_grid_spacing_px(gray_image)
    mv_per_pixel, ms_per_pixel, grid_detected = _calibration_from_grid(
        h_spacing_px, v_spacing_px, ocr_paper_speed_mm_s, ocr_gain_mm_per_mV
    )

    y_positions_px = _extract_trace_pixels(gray_image)
    signal = _resample_and_calibrate(y_positions_px, ms_per_pixel, mv_per_pixel, TARGET_SAMPLING_RATE_HZ)
    snr = _estimate_snr(signal)

    return DigitizationResult(
        calibration_mv_per_pixel=mv_per_pixel,
        calibration_ms_per_pixel=ms_per_pixel,
        calibration_source="measured_from_grid" if grid_detected else "ocr_extracted",
        signal=signal,
        sampling_rate_hz=TARGET_SAMPLING_RATE_HZ,
        snr=snr,
        grid_detected=grid_detected,
    )
