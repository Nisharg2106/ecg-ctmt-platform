"""Shared helpers for Phase 13C CTMT template parsers (non-destructive to alpha/gemini_adx)."""
from __future__ import annotations

import re
from typing import Iterable

import cv2
import numpy as np
import pytesseract

from app.pdfpipeline.pdf_io import PdfDocument
from ctmt_extraction.alpha_parser import (
    _BP_RE,
    _MISSING_MARKERS,
    _NA_MARKERS,
    _NUM_RE,
    _TIME_RE,
    _PositionedWord,
    _extract_embedded_words,
    _extract_ocr_words,
)
from ctmt_extraction.schema import ExtractedField

REQUIRED_SUMMARY_KEYS = (
    "resting_hr",
    "max_hr",
    "resting_bp",
    "peak_bp",
    "exercise_duration",
    "max_mets",
)

_PHASE_CANONICAL_MAP = {
    "supine": "supine",
    "standing": "standing",
    "stand": "standing",
    "hv": "hypervent",
    "hypervent": "hypervent",
    "hyperventilation": "hypervent",
    "warm up": "warm_up",
    "warmup": "warm_up",
    "exstart": "ex_start",
    "ex start": "ex_start",
    "stage 1": "stage_1",
    "stage 2": "stage_2",
    "stage 3": "stage_3",
    "stage 4": "stage_4",
    "bruce stage 1": "stage_1",
    "bruce stage 2": "stage_2",
    "bruce stage 3": "stage_3",
    "bruce stage 4": "stage_4",
    "peakex": "peak_exercise",
    "peak ex": "peak_exercise",
    "peak exercise": "peak_exercise",
    "recovery 1": "recovery_1",
    "recovery 2": "recovery_2",
    "recovery 3": "recovery_3",
    "recovery 4": "recovery_4",
    "recovery 5": "recovery_5",
    "recovery 6": "recovery_6",
}


def canonical_phase(raw: str) -> str | None:
    norm = re.sub(r"\s+", " ", raw.strip().lower()).rstrip(":")
    if norm in _PHASE_CANONICAL_MAP:
        return _PHASE_CANONICAL_MAP[norm]
    m = re.match(r"^recovery[\s_\-]*([1-6])$", norm)
    if m:
        return f"recovery_{m.group(1)}"
    m2 = re.match(r"^stage[\s_\-]*([1-4])$", norm)
    if m2:
        return f"stage_{m2.group(1)}"
    return None


def rotate_words(words: list[_PositionedWord], angle_cw: int) -> list[_PositionedWord]:
    if angle_cw == 0:
        return words
    out: list[_PositionedWord] = []
    for w in words:
        if angle_cw == 90:
            nx0, ny0, nx1, ny1 = 1.0 - w.y1, w.x0, 1.0 - w.y0, w.x1
        elif angle_cw == 180:
            nx0, ny0, nx1, ny1 = 1.0 - w.x1, 1.0 - w.y1, 1.0 - w.x0, 1.0 - w.y0
        elif angle_cw == 270:
            nx0, ny0, nx1, ny1 = w.y0, 1.0 - w.x1, w.y1, 1.0 - w.x0
        else:
            nx0, ny0, nx1, ny1 = w.x0, w.y0, w.x1, w.y1
        out.append(_PositionedWord(w.text, nx0, ny0, nx1, ny1, w.conf))
    return out


def group_lines(words: list[_PositionedWord], y_tol: float = 0.014) -> list[list[_PositionedWord]]:
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (w.yc, w.x0))
    lines: list[list[_PositionedWord]] = [[ordered[0]]]
    for w in ordered[1:]:
        if abs(w.yc - lines[-1][0].yc) <= y_tol:
            lines[-1].append(w)
        else:
            lines[-1].sort(key=lambda t: t.x0)
            lines.append([w])
    lines[-1].sort(key=lambda t: t.x0)
    return lines


def line_text(line: list[_PositionedWord]) -> str:
    return " ".join(w.text for w in line).strip()


def region_from_words(words: Iterable[_PositionedWord]) -> list[float] | None:
    ws = list(words)
    if not ws:
        return None
    x0 = max(0.0, min(w.x0 for w in ws))
    y0 = max(0.0, min(w.y0 for w in ws))
    x1 = min(1.0, max(w.x1 for w in ws))
    y1 = min(1.0, max(w.y1 for w in ws))
    if x1 <= x0 or y1 <= y0:
        return None
    return [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]


def has_pink_grid(bgr: np.ndarray) -> bool:
    """Detect whether an image contains substantial pink/magenta ECG grid ink."""
    if bgr.size == 0:
        return False
    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)
    pink_mask = (r - g > 18) & (r - b > 12) & (r > 130) & (np.minimum(np.minimum(r, g), b) >= 85)
    return float(np.mean(pink_mask)) >= 0.015


def suppress_pink_grid_bgr(bgr: np.ndarray) -> np.ndarray:
    """Color-selective pink-grid suppression preserving dark text, decimals, and '/'."""
    out = bgr.copy()
    b = out[:, :, 0].astype(np.int16)
    g = out[:, :, 1].astype(np.int16)
    r = out[:, :, 2].astype(np.int16)
    min_ch = np.minimum(np.minimum(r, g), b)
    # Only lift pink/red-tinted grid pixels; never lift dark/neutral ink (min_ch < 85).
    pink_mask = (r - g > 18) & (r - b > 12) & (r > 130) & (min_ch >= 85)
    out[pink_mask] = (255, 255, 255)
    return out


def _render_bgr(doc: PdfDocument, page_index: int, dpi: int) -> np.ndarray:
    arr = doc._pdf[page_index].render(scale=dpi / 72.0).to_numpy()
    if arr.ndim == 2:
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    if arr.shape[2] == 4:
        return cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
    return arr


def _rotate_img(img: np.ndarray, angle_cw: int) -> np.ndarray:
    if angle_cw == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if angle_cw == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if angle_cw == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def extract_page_words(
    doc: PdfDocument,
    page_index: int,
    *,
    ocr_dpi: int = 200,
    enable_pink_grid_suppression: bool = False,
    angle_cw: int = 0,
) -> tuple[list[_PositionedWord], str, bool]:
    """Return (words, extraction_method, pink_grid_suppressed)."""
    if angle_cw == 0:
        emb = _extract_embedded_words(doc, page_index)
        if len(emb) >= 12:
            return emb, "embedded_text", False

    bgr = _rotate_img(_render_bgr(doc, page_index, ocr_dpi), angle_cw)
    pink_applied = False
    if enable_pink_grid_suppression and has_pink_grid(bgr):
        bgr = suppress_pink_grid_bgr(bgr)
        pink_applied = True
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h_px, w_px = gray.shape[:2]
    data = pytesseract.image_to_data(
        gray,
        config="--psm 6",
        output_type=pytesseract.Output.DICT,
    )
    words: list[_PositionedWord] = []
    n = len(data.get("text", []))
    for i in range(n):
        txt = (data["text"][i] or "").strip()
        if not txt:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0:
            continue
        x0 = max(0.0, float(data["left"][i]) / max(1, w_px))
        y0 = max(0.0, float(data["top"][i]) / max(1, h_px))
        x1 = min(1.0, float(data["left"][i] + data["width"][i]) / max(1, w_px))
        y1 = min(1.0, float(data["top"][i] + data["height"][i]) / max(1, h_px))
        if x1 > x0 and y1 > y0:
            words.append(_PositionedWord(txt, x0, y0, x1, y1, conf))
    return words, "local_ocr", pink_applied


def parse_bp_token(
    raw: str,
    *,
    name: str,
    phase: str | None,
    source_page: int,
    extraction_method: str,
    source_region: list[float] | None,
    original_text: str,
    conf: float = 100.0,
) -> ExtractedField:
    """Parse BP strictly; never repair concatenated OCR digits like '140190' by guessing."""
    cleaned = raw.strip()
    if cleaned in _MISSING_MARKERS:
        return ExtractedField(
            name=name, phase=phase, value=None, numeric=None, unit="mmHg",
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="missing",
            source_region=source_region,
        )
    if cleaned in _NA_MARKERS:
        return ExtractedField(
            name=name, phase=phase, value=None, numeric=None, unit="mmHg",
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="not_applicable",
            source_region=source_region,
        )
    if conf < 30.0:
        return ExtractedField(
            name=name, phase=phase, value=None, numeric=None, unit="mmHg",
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="unreadable",
            source_region=source_region,
        )
    m = _BP_RE.match(cleaned)
    if m:
        sys_v = float(m.group(1))
        dia_v = float(m.group(2))
        if 50 <= sys_v <= 300 and 20 <= dia_v <= 200 and sys_v > dia_v:
            return ExtractedField(
                name=name, phase=phase, value=f"{int(sys_v)}/{int(dia_v)}",
                numeric=sys_v, systolic=sys_v, diastolic=dia_v, unit="mmHg",
                source_page=source_page, original_text=original_text,
                extraction_method=extraction_method, status="extracted",
                source_region=source_region,
            )
    return ExtractedField(
        name=name, phase=phase, value=None, numeric=None, unit="mmHg",
        source_page=source_page, original_text=original_text,
        extraction_method=extraction_method, status="ambiguous",
        source_region=source_region,
    )


def parse_numeric_token(
    raw: str,
    *,
    name: str,
    phase: str | None,
    unit: str | None,
    source_page: int,
    extraction_method: str,
    source_region: list[float] | None,
    original_text: str,
    conf: float = 100.0,
) -> ExtractedField:
    cleaned = raw.strip()
    if cleaned in _MISSING_MARKERS:
        return ExtractedField(
            name=name, phase=phase, value=None, numeric=None, unit=unit,
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="missing",
            source_region=source_region,
        )
    if cleaned in _NA_MARKERS:
        return ExtractedField(
            name=name, phase=phase, value=None, numeric=None, unit=unit,
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="not_applicable",
            source_region=source_region,
        )
    if conf < 30.0:
        return ExtractedField(
            name=name, phase=phase, value=None, numeric=None, unit=unit,
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="unreadable",
            source_region=source_region,
        )
    m = _NUM_RE.match(cleaned)
    if m:
        val = float(cleaned)
        return ExtractedField(
            name=name, phase=phase, value=cleaned, numeric=val, unit=unit,
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="extracted",
            source_region=source_region,
        )
    return ExtractedField(
        name=name, phase=phase, value=None, numeric=None, unit=unit,
        source_page=source_page, original_text=original_text,
        extraction_method=extraction_method, status="ambiguous",
        source_region=source_region,
    )


def parse_duration_token(
    raw: str,
    *,
    name: str,
    phase: str | None,
    source_page: int,
    extraction_method: str,
    source_region: list[float] | None,
    original_text: str,
    conf: float = 100.0,
) -> ExtractedField:
    cleaned = raw.strip()
    if cleaned in _MISSING_MARKERS:
        return ExtractedField(
            name=name, phase=phase, value=None, numeric=None, unit="mm:ss",
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="missing",
            source_region=source_region,
        )
    if conf < 30.0:
        return ExtractedField(
            name=name, phase=phase, value=None, numeric=None, unit="mm:ss",
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="unreadable",
            source_region=source_region,
        )
    m = _TIME_RE.match(cleaned)
    if m:
        mm, ss = cleaned.split(":")
        secs = float(int(mm) * 60 + int(ss))
        return ExtractedField(
            name=name, phase=phase, value=cleaned, numeric=secs, unit="mm:ss",
            source_page=source_page, original_text=original_text,
            extraction_method=extraction_method, status="extracted",
            source_region=source_region,
        )
    return ExtractedField(
        name=name, phase=phase, value=None, numeric=None, unit="mm:ss",
        source_page=source_page, original_text=original_text,
        extraction_method=extraction_method, status="ambiguous",
        source_region=source_region,
    )
