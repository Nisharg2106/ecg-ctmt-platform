"""
Preprocessing pipeline — §7.1.

Implements: grayscale -> denoise -> deskew (Hough-line angle detection) ->
perspective correction (phone-photo case: detect the document quadrilateral,
apply homography) -> quality score (blur + brightness + doc-detection
confidence).

`[EVIDENCE]` (§7.1 point 2): the real sample's ECG strip was a phone photo
of a printed strip at a slight angle, with visible paper-edge and shadow
artifacts. Perspective correction and shadow-normalization are treated as
the expected common case here, not an edge-case branch.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

# Tunable via Settings in a later pass; kept as module constants for now
# with the exact §7.1 point 3 checks named explicitly.
BLUR_VARIANCE_MIN = 60.0          # Laplacian variance below this = "too blurry"
BRIGHTNESS_MIN = 25.0             # mean pixel value below this = "too dark"
BRIGHTNESS_MAX = 250.0            # above this = "blown out / too bright" (white ECG paper legitimately runs bright)
DOC_DETECTION_MIN_AREA_FRACTION = 0.15  # quadrilateral must cover a plausible fraction of the frame


@dataclass
class PreprocessingOutcome:
    image: np.ndarray              # final, corrected grayscale image
    denoise_applied: bool
    deskew_angle_deg: float
    perspective_corrected: bool
    quality_score: float           # 0-1
    quality_gate_passed: bool
    rejection_reason: str | None


def _to_grayscale(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3:
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img


def _denoise(gray: np.ndarray) -> np.ndarray:
    # Non-local-means: effective against phone-camera sensor noise without
    # smearing the thin ECG trace lines the way a large median filter would.
    return cv2.fastNlMeansDenoising(gray, h=10, templateWindowSize=7, searchWindowSize=21)


def _estimate_skew_deg(gray: np.ndarray) -> float:
    """Hough-line-based angle detection (§7.1 point 2)."""
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    lines = cv2.HoughLines(edges, 1, np.pi / 180, threshold=150)
    if lines is None:
        return 0.0
    angles = []
    for rho_theta in lines[:50]:
        _, theta = rho_theta[0]
        deg = np.degrees(theta) - 90
        # Only count near-horizontal/vertical candidates (grid/table lines),
        # discard steep diagonals which are usually noise.
        if -45 <= deg <= 45:
            angles.append(deg)
    if not angles:
        return 0.0
    return float(np.median(angles))


def _deskew(gray: np.ndarray, angle_deg: float) -> np.ndarray:
    if abs(angle_deg) < 0.1:
        return gray
    h, w = gray.shape[:2]
    center = (w // 2, h // 2)
    matrix = cv2.getRotationMatrix2D(center, angle_deg, 1.0)
    return cv2.warpAffine(
        gray, matrix, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
    )


def _detect_document_quad(gray: np.ndarray) -> np.ndarray | None:
    """Detect the largest quadrilateral contour — the photographed page's
    edge — for perspective correction on phone photos (§7.1 point 2)."""
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 30, 100)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None

    frame_area = gray.shape[0] * gray.shape[1]
    best_quad = None
    best_area = 0.0
    for c in contours:
        area = cv2.contourArea(c)
        if area < DOC_DETECTION_MIN_AREA_FRACTION * frame_area:
            continue
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.02 * peri, True)
        if len(approx) == 4 and area > best_area:
            best_quad = approx.reshape(4, 2)
            best_area = area
    return best_quad


def _order_quad_points(pts: np.ndarray) -> np.ndarray:
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]  # top-left
    rect[2] = pts[np.argmax(s)]  # bottom-right
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]  # top-right
    rect[3] = pts[np.argmax(diff)]  # bottom-left
    return rect


def _perspective_correct(gray: np.ndarray, quad: np.ndarray) -> np.ndarray:
    rect = _order_quad_points(quad.astype("float32"))
    (tl, tr, br, bl) = rect

    width_a = np.linalg.norm(br - bl)
    width_b = np.linalg.norm(tr - tl)
    max_width = max(int(width_a), int(width_b))

    height_a = np.linalg.norm(tr - br)
    height_b = np.linalg.norm(tl - bl)
    max_height = max(int(height_a), int(height_b))

    if max_width < 10 or max_height < 10:
        return gray  # degenerate quad — bail out rather than distort the image

    dst = np.array(
        [[0, 0], [max_width - 1, 0], [max_width - 1, max_height - 1], [0, max_height - 1]],
        dtype="float32",
    )
    matrix = cv2.getPerspectiveTransform(rect, dst)
    return cv2.warpPerspective(gray, matrix, (max_width, max_height))


def _blur_variance(gray: np.ndarray) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _quality_score(gray: np.ndarray, doc_detected: bool) -> tuple[float, str | None]:
    """Combines blur metric + brightness histogram + doc-detection
    confidence into one 0-1 score (§7.1 point 3). Returns (score, reason)
    where reason is only set when the gate would fail, so callers get a
    *specific* rejection reason (F2), never a generic failure."""
    blur_var = _blur_variance(gray)
    mean_brightness = float(gray.mean())

    blur_score = min(blur_var / (BLUR_VARIANCE_MIN * 3), 1.0)
    if BRIGHTNESS_MIN <= mean_brightness <= BRIGHTNESS_MAX:
        brightness_score = 1.0
    else:
        dist = min(abs(mean_brightness - BRIGHTNESS_MIN), abs(mean_brightness - BRIGHTNESS_MAX))
        brightness_score = max(0.0, 1.0 - dist / 50.0)
    doc_score = 1.0 if doc_detected else 0.6  # not fatal alone — a flatbed scan has no quad to find

    score = 0.5 * blur_score + 0.3 * brightness_score + 0.2 * doc_score

    reason = None
    if blur_var < BLUR_VARIANCE_MIN:
        reason = "Image is too blurry to process reliably."
    elif mean_brightness < BRIGHTNESS_MIN:
        reason = "Image is too dark to process reliably."
    elif mean_brightness > BRIGHTNESS_MAX:
        reason = "Image is overexposed/too bright to process reliably."

    return round(score, 3), reason


def preprocess_image(raw_bytes: bytes, quality_gate_threshold: float = 0.5) -> PreprocessingOutcome:
    """Full §7.1 pipeline entry point. Accepts raw image bytes (already
    rendered from PDF page -> image by the caller, if the source was a PDF)."""
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return PreprocessingOutcome(
            image=np.zeros((1, 1), dtype=np.uint8),
            denoise_applied=False,
            deskew_angle_deg=0.0,
            perspective_corrected=False,
            quality_score=0.0,
            quality_gate_passed=False,
            rejection_reason="Could not decode image file — unsupported or corrupt format.",
        )

    gray = _to_grayscale(img)
    gray = _denoise(gray)

    quad = _detect_document_quad(gray)
    perspective_corrected = False
    if quad is not None:
        gray = _perspective_correct(gray, quad)
        perspective_corrected = True

    skew_angle = _estimate_skew_deg(gray)
    gray = _deskew(gray, skew_angle)

    score, gate_reason = _quality_score(gray, doc_detected=quad is not None)
    gate_passed = score >= quality_gate_threshold and gate_reason is None

    return PreprocessingOutcome(
        image=gray,
        denoise_applied=True,
        deskew_angle_deg=round(skew_angle, 2),
        perspective_corrected=perspective_corrected,
        quality_score=score,
        quality_gate_passed=gate_passed,
        rejection_reason=gate_reason if not gate_passed else None,
    )
