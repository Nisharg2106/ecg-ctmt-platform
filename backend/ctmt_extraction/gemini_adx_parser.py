"""Standalone Phase 12 parser for the `Gemini A-DX by Allengers` CTMT PDF template.

Reuses the bounded PDF wrapper (`app.pdfpipeline.pdf_io.PdfDocument`) and
positioned word extraction from `alpha_parser` without modifying `alpha_parser`.
Handles 0/90/180/270-degree page orientations and preserves exact printed values,
units, ExStart/PeakEx/recovery_1..N phases, and 1-based source_page numbers.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional, Union

import cv2
import numpy as np

from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.pdf_io import PdfDocument, PdfValidationError, doc_id_from_bytes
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
from ctmt_extraction.schema import CtmtExtractionResult, ExtractedField

_EXPLICIT_GEMINI_RE = re.compile(r"\bgemini\s*a[\s\-]*dx\b", re.IGNORECASE)
_ALLENGERS_BRAND_RE = re.compile(r"\ballengers\b", re.IGNORECASE)
_GEMINI_FEATURE_RE = re.compile(
    r"max\s*hr\s*attained|belt\s*speed|max\s*workload\s*attained|exercise\s*time|exercise\s*duration",
    re.IGNORECASE,
)
_CONFLICTING_CTMT_VENDOR_RE = re.compile(
    r"\b(?:schiller|spandan|nasan|st[\s\-]*win|recorders\s+and\s+medicare|vega\s*201|edan|ge\s+mac)\b",
    re.IGNORECASE,
)

_PHASE_MAP = {
    "supine": "supine",
    "standing": "standing",
    "hv": "hypervent",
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
}


def has_positive_gemini_adx_evidence(text: str) -> bool:
    """Return True only when explicit Gemini A-DX / Allengers template evidence is present."""
    if not text:
        return False
    if _EXPLICIT_GEMINI_RE.search(text):
        return True
    return bool(_ALLENGERS_BRAND_RE.search(text) and _GEMINI_FEATURE_RE.search(text))


def _rotate_words(words: list[_PositionedWord], angle_cw: int) -> list[_PositionedWord]:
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


def _group_lines(words: list[_PositionedWord], y_tol: float = 0.012) -> list[list[_PositionedWord]]:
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


def _line_text(line: list[_PositionedWord]) -> str:
    return " ".join(w.text for w in line).strip()


def _best_upright_lines(words: list[_PositionedWord]) -> tuple[int, list[list[_PositionedWord]]]:
    """Pick the rotation (0/90/180/270) where Gemini A-DX headers/findings align horizontally."""
    best_angle = 0
    best_score = -1
    best_lines = _group_lines(words)
    for angle in (0, 90, 180, 270):
        rot = _rotate_words(words, angle)
        lines = _group_lines(rot)
        score = 0
        for ln in lines:
            txt = _line_text(ln).lower()
            if "stage" in txt and "mets" in txt and "rate" in txt:
                score += 10
            if "exercise time" in txt or "max hr attained" in txt or "max bp" in txt:
                score += 4
            if "gemini a-dx" in txt or "allengers" in txt:
                score += 2
        if score > best_score:
            best_score = score
            best_angle = angle
            best_lines = lines
    return best_angle, best_lines


def _render_upright_gray(
    doc: PdfDocument,
    page_index: int,
    dpi: int,
    angle_cw: int,
) -> np.ndarray:
    gray = doc.render_gray(page_index, dpi=dpi).copy()
    if angle_cw == 90:
        gray = cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE)
    elif angle_cw == 180:
        gray = cv2.rotate(gray, cv2.ROTATE_180)
    elif angle_cw == 270:
        gray = cv2.rotate(gray, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return gray


def _ocr_psm7_crop(
    gray: np.ndarray,
    x0_norm: float,
    y0_norm: float,
    x1_norm: float,
    y1_norm: float,
    *,
    pad_x: int = 12,
    pad_y: int = 8,
) -> Optional[str]:
    try:
        import pytesseract
    except ImportError:
        return None
    h, w = gray.shape[:2]
    x0 = max(0, int(x0_norm * w) - pad_x)
    x1 = min(w, int(x1_norm * w) + pad_x)
    y0 = max(0, int(y0_norm * h) - pad_y)
    y1 = min(h, int(y1_norm * h) + pad_y)
    if x1 <= x0 or y1 <= y0:
        return None
    crop = cv2.resize(gray[y0:y1, x0:x1], None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    txt = pytesseract.image_to_string(crop, config="--psm 7").strip()
    return txt or None


def _extract_ocr_words_rotated(
    doc: PdfDocument,
    page_index: int,
    dpi: int,
    angle_cw: int,
) -> tuple[list[_PositionedWord], Optional[str]]:
    if angle_cw == 0:
        return _extract_ocr_words(doc, page_index, dpi=dpi)
    try:
        import pytesseract
        from pytesseract import Output
    except ImportError:
        return [], "ocr_unavailable:pytesseract_missing"

    gray = _render_upright_gray(doc, page_index, dpi, angle_cw)

    img_h, img_w = gray.shape[:2]
    if img_h <= 0 or img_w <= 0:
        return [], "ocr_error:empty_render"

    data = pytesseract.image_to_data(gray, config="--psm 6", output_type=Output.DICT)
    words: list[_PositionedWord] = []
    n = len(data.get("text", []))
    for i in range(n):
        txt = (data["text"][i] or "").strip()
        if not txt:
            continue
        x = float(data["left"][i]) / img_w
        y = float(data["top"][i]) / img_h
        w = float(data["width"][i]) / img_w
        h = float(data["height"][i]) / img_h
        conf = float(data["conf"][i]) if str(data["conf"][i]) != "-1" else 0.0
        words.append(_PositionedWord(txt, x, y, x + w, y + h, conf))
    return words, None


def _parse_summary_lines(
    lines: list[list[_PositionedWord]],
    page_num: int,
    method: str,
) -> dict[str, ExtractedField]:
    summary: dict[str, ExtractedField] = {}
    for ln in lines:
        raw = _line_text(ln)
        low = raw.lower()

        if ("exercise time" in low or "exercise duration" in low) and "exercise_duration" not in summary:
            m = re.search(r"exercise\s*(?:time|duration)\s*[:+=|\-\s>‘“'\"]*(\d{1,2}:\d{2})", raw, re.IGNORECASE)
            if m:
                summary["exercise_duration"] = ExtractedField(
                    name="exercise_duration",
                    phase=None,
                    value=m.group(1),
                    numeric=None,
                    unit=None,
                    source_page=page_num,
                    original_text=raw,
                    extraction_method=method,
                    status="extracted",
                )

        if "max hr attained" in low and "max_hr" not in summary:
            m = re.search(
                r"max\s*hr\s*attained\s*[:+=|\-\s>‘“'\"]*(\d{2,3})(?:\s*(bpm))?",
                raw,
                re.IGNORECASE,
            )
            if m:
                summary["max_hr"] = ExtractedField(
                    name="max_hr",
                    phase=None,
                    value=m.group(1),
                    numeric=float(m.group(1)),
                    unit="bpm" if m.group(2) else None,
                    source_page=page_num,
                    original_text=raw,
                    extraction_method=method,
                    status="extracted",
                )

        if re.search(r"\bmax\s*bp\b", low) and "max_bp" not in summary:
            m = re.search(
                r"max\s*bp(?:\s*attained)?\s*[:+=|\-\s>‘“'\"]*(\d{2,3}\s*/\s*\d{2,3})(?:\s*(mmhg))?",
                raw,
                re.IGNORECASE,
            )
            if m:
                bp_m = _BP_RE.match(m.group(1).strip())
                sys_v = float(bp_m.group(1)) if bp_m else None
                dia_v = float(bp_m.group(2)) if bp_m else None
                summary["max_bp"] = ExtractedField(
                    name="max_bp",
                    phase=None,
                    value=f"{int(sys_v)}/{int(dia_v)}" if sys_v is not None and dia_v is not None else m.group(1),
                    numeric=None,
                    systolic=sys_v,
                    diastolic=dia_v,
                    unit="mmHg" if m.group(2) else None,
                    source_page=page_num,
                    original_text=raw,
                    extraction_method=method,
                    status="extracted",
                )

        if "max workload attained" in low and "max_mets" not in summary and "max_workload" not in summary:
            m = re.search(
                r"max\s*workload\s*attained\s*[:+=|\-\s>‘“'\"]*(\d+(?:\.\d+)?)\s*(mets?)?",
                raw,
                re.IGNORECASE,
            )
            if m:
                has_mets = bool(m.group(2))
                field_key = "max_mets" if has_mets else "max_workload"
                summary[field_key] = ExtractedField(
                    name=field_key,
                    phase=None,
                    value=m.group(1),
                    numeric=float(m.group(1)),
                    unit="METs" if has_mets else None,
                    source_page=page_num,
                    original_text=raw,
                    extraction_method=method,
                    status="extracted",
                )
    return summary


def _parse_cell_field(
    field_name: str,
    phase: str,
    raw_val: Optional[str],
    unit: Optional[str],
    page_num: int,
    method: str,
) -> ExtractedField:
    if raw_val is None or raw_val.strip() in _MISSING_MARKERS:
        return ExtractedField(
            name=field_name,
            phase=phase,
            value=None,
            numeric=None,
            unit=unit,
            source_page=page_num if raw_val is not None else None,
            original_text=raw_val,
            extraction_method=method,
            status="missing",
        )
    txt = raw_val.strip().rstrip(".,)")
    if txt in _NA_MARKERS:
        return ExtractedField(
            name=field_name,
            phase=phase,
            value=txt,
            numeric=None,
            unit=unit,
            source_page=page_num,
            original_text=txt,
            extraction_method=method,
            status="not_applicable",
        )
    if field_name == "bp":
        m = _BP_RE.match(txt)
        if m:
            return ExtractedField(
                name=field_name,
                phase=phase,
                value=f"{m.group(1)}/{m.group(2)}",
                numeric=None,
                systolic=float(m.group(1)),
                diastolic=float(m.group(2)),
                unit=unit,
                source_page=page_num,
                original_text=txt,
                extraction_method=method,
                status="extracted",
            )
    elif field_name == "total_time":
        if _TIME_RE.match(txt):
            return ExtractedField(
                name=field_name,
                phase=phase,
                value=txt,
                numeric=None,
                unit=unit,
                source_page=page_num,
                original_text=txt,
                extraction_method=method,
                status="extracted",
            )
    else:
        if _NUM_RE.match(txt):
            return ExtractedField(
                name=field_name,
                phase=phase,
                value=txt,
                numeric=float(txt),
                unit=unit,
                source_page=page_num,
                original_text=txt,
                extraction_method=method,
                status="extracted",
            )

    return ExtractedField(
        name=field_name,
        phase=phase,
        value=txt,
        numeric=None,
        unit=unit,
        source_page=page_num,
        original_text=txt,
        extraction_method=method,
        status="ambiguous",
    )


def _parse_stage_table(
    lines: list[list[_PositionedWord]],
    page_num: int,
    method: str,
) -> tuple[dict[str, dict[str, ExtractedField]], bool, dict[tuple[str, str], _PositionedWord]]:
    header_idx = None
    col_centers: dict[str, float] = {}
    speed_unit: Optional[str] = None

    for idx, ln in enumerate(lines):
        low_tokens = [w.text.lower() for w in ln]
        joined = " ".join(low_tokens)
        hdr_hits = sum(
            1
            for kw in ("elevation", "met", "rate", "bp", "speed", "spoed", "duration", "buation", "rpp")
            if kw in joined
        )
        if "stage" in joined and hdr_hits >= 2:
            header_idx = idx
            for w in ln:
                wl = re.sub(r"^[^a-z0-9(]+|[^a-z0-9)]+$", "", w.text.lower())
                if wl in ("duration", "buation", "duation") or wl.startswith("dur"):
                    col_centers["total_time"] = w.xc
                elif wl in ("speed", "spoed") or "speed" in wl:
                    col_centers["speed_mph"] = w.xc
                    if "(mph)" in wl:
                        speed_unit = "mph"
                elif wl == "(mph)":
                    speed_unit = "mph"
                elif wl.startswith("elev"):
                    col_centers["grade_pct"] = w.xc
                elif wl in ("met", "mets"):
                    col_centers["mets"] = w.xc
                elif wl in ("rate", "ato"):
                    col_centers["hr_bpm"] = w.xc
                elif wl in ("bp", "rbp", "sp"):
                    col_centers["bp"] = w.xc
            break

    if header_idx is None:
        return {}, False, {}

    # Data-driven fallback for columns whose header words were garbled by OCR
    candidate_rows: list[tuple[str, list[_PositionedWord]]] = []
    for ln in lines[header_idx + 1 :]:
        raw_line = _line_text(ln)
        if not raw_line or raw_line.lower().startswith("findings"):
            break
        # Skip leading pure-punctuation tokens (e.g. "_" before "Recovery")
        start_i = 0
        while start_i < len(ln) and not re.search(r"[A-Za-z0-9]", ln[start_i].text):
            start_i += 1
        rem = ln[start_i:]
        if not rem:
            continue
        clean_tokens = [re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", w.text) for w in rem]
        one_tok = clean_tokens[0].lower()
        two_tok = f"{clean_tokens[0]} {clean_tokens[1]}".lower() if len(clean_tokens) > 1 else ""
        three_tok = (
            f"{clean_tokens[0]} {clean_tokens[1]} {clean_tokens[2]}".lower() if len(clean_tokens) > 2 else ""
        )
        if three_tok in _PHASE_MAP:
            phase_key = _PHASE_MAP[three_tok]
            label_end_x = rem[2].x1
        elif two_tok in _PHASE_MAP:
            phase_key = _PHASE_MAP[two_tok]
            label_end_x = rem[1].x1
        elif one_tok == "recovery":
            phase_key = "recovery"
            label_end_x = rem[0].x1
        elif one_tok in _PHASE_MAP:
            phase_key = _PHASE_MAP[one_tok]
            label_end_x = rem[0].x1
        else:
            continue
        candidate_rows.append((phase_key, [w for w in rem if w.x0 > label_end_x + 0.005]))

    if not candidate_rows:
        return {}, True, {}

    if "bp" not in col_centers:
        bp_xs = [w.xc for _, dws in candidate_rows for w in dws if _BP_RE.match(w.text.strip().rstrip(".,)"))]
        if bp_xs:
            bp_xs.sort()
            col_centers["bp"] = bp_xs[len(bp_xs) // 2]

    if "total_time" not in col_centers:
        tm_xs = [w.xc for _, dws in candidate_rows for w in dws if _TIME_RE.match(w.text.strip().rstrip(".,)"))]
        if tm_xs:
            tm_xs.sort()
            col_centers["total_time"] = tm_xs[len(tm_xs) // 2]

    if "hr_bpm" not in col_centers and "mets" in col_centers and "bp" in col_centers:
        mx, bx = col_centers["mets"], col_centers["bp"]
        hr_xs = [
            w.xc
            for _, dws in candidate_rows
            for w in dws
            if mx + 0.01 < w.xc < bx - 0.01 and w.text.strip().isdigit() and 30 <= int(w.text.strip()) <= 250
        ]
        if hr_xs:
            hr_xs.sort()
            col_centers["hr_bpm"] = hr_xs[len(hr_xs) // 2]

    if not col_centers:
        return {}, True, {}

    stages: dict[str, dict[str, ExtractedField]] = {}
    cell_words: dict[tuple[str, str], _PositionedWord] = {}
    recovery_idx = 0
    col_units = {
        "total_time": None,
        "speed_mph": speed_unit,
        "grade_pct": None,
        "mets": "METs",
        "hr_bpm": None,
        "bp": None,
    }
    ordered_cols = sorted(col_centers.items(), key=lambda kv: kv[1])

    for raw_phase, data_words in candidate_rows:
        if raw_phase == "recovery":
            recovery_idx += 1
            phase_key = f"recovery_{recovery_idx}"
        else:
            phase_key = raw_phase

        row_fields: dict[str, ExtractedField] = {}
        for col_name, col_x in ordered_cols:
            # Find nearest word within column tolerance
            candidates = [
                w
                for w in data_words
                if abs(w.xc - col_x) <= 0.045
            ]
            if not candidates:
                # For early resting rows (Supine/Standing/HV/ExStart), Duration/Speed/Elevation are blank (not applicable)
                if phase_key in ("supine", "standing", "hypervent", "ex_start") and col_name in (
                    "total_time",
                    "speed_mph",
                    "grade_pct",
                ):
                    continue
                row_fields[col_name] = _parse_cell_field(
                    col_name, phase_key, None, col_units[col_name], page_num, method
                )
            else:
                nearest = min(candidates, key=lambda w: abs(w.xc - col_x))
                cell_words[(phase_key, col_name)] = nearest
                row_fields[col_name] = _parse_cell_field(
                    col_name, phase_key, nearest.text, col_units[col_name], page_num, method
                )

        if row_fields:
            stages[phase_key] = row_fields

    return stages, True, cell_words


def _refine_local_ocr_with_psm7(
    gray: np.ndarray,
    lines: list[list[_PositionedWord]],
    page_sum: dict[str, ExtractedField],
    page_stages: dict[str, dict[str, ExtractedField]],
    cell_words: dict[tuple[str, str], _PositionedWord],
    page_num: int,
    method: str,
) -> None:
    """Cross-check summary lines and table cells using targeted 2x upscaled --psm 7 crops."""
    # 1. Cross-check summary lines
    for ln in lines:
        raw = _line_text(ln)
        low = raw.lower()
        if not any(k in low for k in ("exercise time", "exercise duration", "max hr attained", "max bp", "max workload attained")):
            continue
        txt7 = _ocr_psm7_crop(
            gray,
            min(w.x0 for w in ln),
            min(w.y0 for w in ln),
            max(w.x1 for w in ln),
            max(w.y1 for w in ln),
            pad_x=12,
            pad_y=8,
        )
        if not txt7:
            continue
        pseudo_line = [_PositionedWord(txt7, 0.0, 0.0, 1.0, 0.02, 90.0)]
        sum7 = _parse_summary_lines([pseudo_line], page_num, method)
        for k, f7 in sum7.items():
            if k not in page_sum:
                page_sum[k] = f7
                continue
            f6 = page_sum[k]
            if f6.status == "extracted" and f7.status == "extracted" and f6.value != f7.value:
                page_sum[k] = ExtractedField(
                    name=k,
                    phase=None,
                    value=None,
                    numeric=None,
                    unit=f6.unit or f7.unit,
                    source_page=page_num,
                    original_text=f"psm6: {f6.original_text} | psm7: {f7.original_text}",
                    extraction_method=method,
                    status="ambiguous",
                )

    # 2. Cross-check table cells
    for (phase_key, col_name), word in cell_words.items():
        if phase_key not in page_stages or col_name not in page_stages[phase_key]:
            continue
        f6 = page_stages[phase_key][col_name]
        txt7 = _ocr_psm7_crop(gray, word.x0, word.y0, word.x1, word.y1, pad_x=10, pad_y=6)
        if not txt7:
            continue
        # Only take the first clean token if psm7 emits trailing space/noise
        tok7 = txt7.split()[0] if txt7.split() else txt7
        f7 = _parse_cell_field(col_name, phase_key, tok7, f6.unit, page_num, method)
        if f6.status == "ambiguous" and f7.status == "extracted":
            page_stages[phase_key][col_name] = ExtractedField(
                name=f7.name,
                phase=f7.phase,
                value=f7.value,
                numeric=f7.numeric,
                systolic=f7.systolic,
                diastolic=f7.diastolic,
                unit=f7.unit,
                source_page=page_num,
                original_text=f"psm6: {f6.original_text} | psm7: {f7.original_text}",
                extraction_method=method,
                status="extracted",
            )
        elif f6.status == "extracted" and f7.status == "extracted" and f6.value != f7.value:
            page_stages[phase_key][col_name] = ExtractedField(
                name=f6.name,
                phase=f6.phase,
                value=None,
                numeric=None,
                unit=f6.unit,
                source_page=page_num,
                original_text=f"psm6: {f6.original_text} | psm7: {f7.original_text}",
                extraction_method=method,
                status="ambiguous",
            )


def _has_distinctive_gemini_summary_fields(joined_text: str) -> bool:
    """Return True only when at least 2 distinctive Gemini A-DX summary labels appear."""
    if not joined_text:
        return False
    hits = 0
    for pat in (
        r"max\s*hr\s*attained",
        r"max\s*bp(?:\s*attained)?",
        r"max\s*workload\s*attained",
        r"exercise\s*time",
    ):
        if re.search(pat, joined_text, re.IGNORECASE):
            hits += 1
    return hits >= 2


def parse_gemini_adx_pdf(
    pdf_source: Union[bytes, bytearray, str, Path],
    *,
    config: Optional[PipelineConfig] = None,
    dpi: int = 200,
) -> CtmtExtractionResult:
    """Parse a `Gemini A-DX by Allengers` CTMT PDF into a CtmtExtractionResult."""
    cfg = config or PipelineConfig()
    if isinstance(pdf_source, (bytes, bytearray)):
        pdf_bytes = bytes(pdf_source)
    else:
        pdf_bytes = Path(pdf_source).read_bytes()

    doc_id = doc_id_from_bytes(pdf_bytes)
    try:
        doc = PdfDocument(pdf_bytes, cfg)
    except PdfValidationError as exc:
        return CtmtExtractionResult(
            template="unknown",
            doc_id=doc_id,
            page_count=0,
            review_required=True,
            review_reasons=["pdf_validation_failed"],
            errors=[str(exc)],
        )

    methods_used: list[str] = []
    analyzed_pages: list[int] = []
    warnings: list[str] = []
    errors: list[str] = []
    all_summary: dict[str, ExtractedField] = {}
    all_stages: dict[str, dict[str, ExtractedField]] = {}
    doc_has_allengers_vendor = False
    direct_pages: list[tuple[int, int, str, list[list[_PositionedWord]], Optional[int], int]] = []
    candidate_pages: list[tuple[int, int, str, list[list[_PositionedWord]], Optional[int], int]] = []

    try:
        for page_idx in range(doc.page_count):
            page_num = page_idx + 1
            emb_words = _extract_embedded_words(doc, page_idx)
            method = "embedded_text"
            lines: list[list[_PositionedWord]] = []
            ocr_angle: Optional[int] = None
            ocr_dpi_used = dpi
            is_direct = False
            is_candidate = False

            if len(emb_words) >= 15:
                _, emb_lines = _best_upright_lines(emb_words)
                joined = "\n".join(_line_text(ln) for ln in emb_lines)
                if _EXPLICIT_GEMINI_RE.search(joined) or _ALLENGERS_BRAND_RE.search(joined):
                    doc_has_allengers_vendor = True
                if has_positive_gemini_adx_evidence(joined):
                    is_direct = True
                    lines = emb_lines
                elif _has_distinctive_gemini_summary_fields(joined) and not _CONFLICTING_CTMT_VENDOR_RE.search(joined):
                    stages_chk, hdr_chk, _ = _parse_stage_table(emb_lines, page_num, method)
                    if hdr_chk and stages_chk:
                        is_candidate = True
                        lines = emb_lines

            if not lines:
                # Fallback to local OCR across 0/90/180/270 orientations
                for angle in (0, 270, 90, 180):
                    ocr_words, ocr_err = _extract_ocr_words_rotated(doc, page_idx, dpi=dpi, angle_cw=angle)
                    if ocr_err:
                        warnings.append(f"page_{page_num}:{ocr_err}")
                        break
                    ocr_lines = _group_lines(ocr_words)
                    joined_ocr = "\n".join(_line_text(ln) for ln in ocr_lines)
                    if _EXPLICIT_GEMINI_RE.search(joined_ocr) or _ALLENGERS_BRAND_RE.search(joined_ocr):
                        doc_has_allengers_vendor = True
                    if has_positive_gemini_adx_evidence(joined_ocr):
                        is_direct = True
                        method = "local_ocr"
                        ocr_angle = angle
                        low_ocr = joined_ocr.lower()
                        if dpi < 300 and any(
                            k in low_ocr
                            for k in ("exercise time", "exercise duration", "max hr", "max bp", "stage", "supine", "recovery")
                        ):
                            hi_words, hi_err = _extract_ocr_words_rotated(doc, page_idx, dpi=300, angle_cw=angle)
                            if not hi_err and hi_words:
                                ocr_lines = _group_lines(hi_words)
                                ocr_dpi_used = 300
                        lines = ocr_lines
                        break
                    if _has_distinctive_gemini_summary_fields(joined_ocr) and not _CONFLICTING_CTMT_VENDOR_RE.search(joined_ocr):
                        stages_chk, hdr_chk, _ = _parse_stage_table(ocr_lines, page_num, "local_ocr")
                        if hdr_chk and stages_chk:
                            is_candidate = True
                            method = "local_ocr"
                            ocr_angle = angle
                            if dpi < 300:
                                hi_words, hi_err = _extract_ocr_words_rotated(doc, page_idx, dpi=300, angle_cw=angle)
                                if not hi_err and hi_words:
                                    ocr_lines = _group_lines(hi_words)
                                    ocr_dpi_used = 300
                            lines = ocr_lines
                            break

            if is_direct:
                direct_pages.append((page_idx, page_num, method, lines, ocr_angle, ocr_dpi_used))
            elif is_candidate:
                candidate_pages.append((page_idx, page_num, method, lines, ocr_angle, ocr_dpi_used))

        pages_to_parse = list(direct_pages)
        if doc_has_allengers_vendor and candidate_pages:
            pages_to_parse.extend(candidate_pages)
        pages_to_parse.sort(key=lambda item: item[1])

        if not pages_to_parse:
            return CtmtExtractionResult(
                template="unknown",
                doc_id=doc_id,
                page_count=doc.page_count,
                source_pages_analyzed=analyzed_pages,
                extraction_methods_used=methods_used or ["none"],
                review_required=True,
                review_reasons=["unsupported_or_non_gemini_adx_template"],
                warnings=warnings,
                errors=errors,
            )

        empty_stage_table_pages: list[int] = []
        for page_idx, page_num, method, lines, ocr_angle, ocr_dpi_used in pages_to_parse:
            page_sum = _parse_summary_lines(lines, page_num, method)
            page_stages, stage_hdr_found, cell_words = _parse_stage_table(lines, page_num, method)
            if method == "local_ocr" and ocr_angle is not None and (page_sum or page_stages):
                gray = _render_upright_gray(doc, page_idx, ocr_dpi_used, ocr_angle)
                _refine_local_ocr_with_psm7(gray, lines, page_sum, page_stages, cell_words, page_num, method)
            if stage_hdr_found and not page_stages:
                empty_stage_table_pages.append(page_num)

            if page_sum or page_stages or (stage_hdr_found and not page_stages):
                analyzed_pages.append(page_num)
                if method not in methods_used:
                    methods_used.append(method)

            for k, v in page_sum.items():
                if k not in all_summary:
                    all_summary[k] = v

            for p_key, p_fields in page_stages.items():
                if p_key not in all_stages:
                    all_stages[p_key] = p_fields

        review_reasons: list[str] = []
        for req_key in ("exercise_duration", "max_hr", "max_bp"):
            if req_key not in all_summary:
                review_reasons.append(f"summary.{req_key}:missing")
        if "max_mets" not in all_summary and "max_workload" not in all_summary:
            review_reasons.append("summary.max_workload:missing")

        for pg in empty_stage_table_pages:
            review_reasons.append(f"page_{pg}_stage_table_empty")
        if not all_stages:
            review_reasons.append("stage_table:no_rows_extracted")

        for ef in all_summary.values():
            if ef.status in ("missing", "ambiguous", "unreadable"):
                review_reasons.append(f"summary.{ef.name}:{ef.status}")
        for p_key, p_fields in all_stages.items():
            for f_name, ef in p_fields.items():
                if ef.status in ("missing", "ambiguous", "unreadable"):
                    review_reasons.append(f"stage.{p_key}.{f_name}:{ef.status}")

        return CtmtExtractionResult(
            template="gemini_adx",
            doc_id=doc_id,
            page_count=doc.page_count,
            source_pages_analyzed=analyzed_pages,
            extraction_methods_used=methods_used or ["none"],
            summary=all_summary,
            stages=all_stages,
            review_required=bool(review_reasons),
            review_reasons=review_reasons,
            warnings=warnings,
            errors=errors,
        )
    finally:
        doc.close()
