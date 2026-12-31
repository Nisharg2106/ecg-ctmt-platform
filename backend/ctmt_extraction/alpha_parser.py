"""Standalone Phase 11 Stage C parser for the synthetic `alpha` CTMT PDF template.

Reuses the bounded PDF wrapper (`app.pdfpipeline.pdf_io.PdfDocument`) and local
offline Tesseract OCR, while preserving word bounding boxes so stage/recovery
table columns remain aligned even when middle cells are missing (`--`) or
not applicable (`-`).

All identifiers are opaque; zero raw filenames or paths are emitted.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union

import pypdfium2.raw as pdfium_raw

from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.pdf_io import PdfDocument, PdfValidationError, doc_id_from_bytes
from ctmt_extraction.schema import CtmtExtractionResult, ExtractedField

REQUIRED_SUMMARY_KEYS = (
    "resting_hr",
    "max_hr",
    "resting_bp",
    "peak_bp",
    "exercise_duration",
    "max_mets",
)

PHASE_NAME_MAP = {
    "supine": "supine",
    "standing": "standing",
    "hyperventilation": "hypervent",
    "stage 1": "stage_1",
    "stage 2": "stage_2",
    "stage 3": "stage_3",
    "stage 4": "stage_4",
    "peak exercise": "peak_exercise",
    "recovery 1": "recovery_1",
    "recovery 2": "recovery_2",
    "recovery 3": "recovery_3",
    "recovery 4": "recovery_4",
    "recovery 5": "recovery_5",
}

_SUMMARY_SPECS = (
    ("resting_hr", re.compile(r"^resting\s*hr\s*:\s*(.+)$", re.IGNORECASE), "bpm"),
    ("max_hr", re.compile(r"^max\s*hr\s*:\s*(.+)$", re.IGNORECASE), "bpm"),
    ("resting_bp", re.compile(r"^resting\s*bp\s*:\s*(.+)$", re.IGNORECASE), "mmHg"),
    ("peak_bp", re.compile(r"^peak\s*bp\s*:\s*(.+)$", re.IGNORECASE), "mmHg"),
    ("exercise_duration", re.compile(r"^exercise\s*time\s*:\s*(.+)$", re.IGNORECASE), None),
    ("max_mets", re.compile(r"^max\s*mets\s*:\s*(.+)$", re.IGNORECASE), "METs"),
)

_COLUMN_UNITS = {
    "total_time": None,
    "stage_time": None,
    "speed_kmh": "km/h",
    "grade_pct": "%",
    "hr_bpm": "bpm",
    "bp": "mmHg",
    "mets": "METs",
    "st_ii_mm": "mm",
    "st_v1_mm": "mm",
    "st_v5_mm": "mm",
}

_MISSING_MARKERS = {"--", "—", "––", "- -"}
_NA_MARKERS = {"-", "–"}
_DISTRACTOR_PREFIXES = ("rev ", "filter:", "page ")

_NUM_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_BP_RE = re.compile(r"^(\d{2,3})\s*/\s*(\d{2,3})$")
_TIME_RE = re.compile(r"^(\d{1,2}:\d{2})$")


@dataclass(frozen=True)
class _PositionedWord:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 100.0

    @property
    def xc(self) -> float:
        return 0.5 * (self.x0 + self.x1)

    @property
    def yc(self) -> float:
        return 0.5 * (self.y0 + self.y1)


def _extract_embedded_words(doc: PdfDocument, page_index: int) -> list[_PositionedWord]:
    """Extract positioned text tokens from an embedded PDF text layer."""
    page = doc._pdf[page_index]
    words: list[_PositionedWord] = []
    try:
        w_pt, h_pt = page.get_size()
        if w_pt <= 0 or h_pt <= 0:
            return []
        tp = page.get_textpage()
        try:
            for obj in page.get_objects(filter=(pdfium_raw.FPDF_PAGEOBJ_TEXT,)):
                l, b, r, t = obj.get_bounds()
                raw_txt = (tp.get_text_bounded(l, b, r, t) or "").strip()
                if not raw_txt:
                    continue
                nx0 = max(0.0, l / w_pt)
                nx1 = min(1.0, r / w_pt)
                ny0 = max(0.0, (h_pt - t) / h_pt)
                ny1 = min(1.0, (h_pt - b) / h_pt)
                parts = raw_txt.split()
                if len(parts) == 1:
                    words.append(_PositionedWord(parts[0], nx0, ny0, nx1, ny1, 100.0))
                else:
                    total_chars = max(len(raw_txt), 1)
                    span = max(nx1 - nx0, 1e-4)
                    cursor = 0
                    for part in parts:
                        idx = raw_txt.find(part, cursor)
                        if idx < 0:
                            idx = cursor
                        wx0 = nx0 + span * (idx / total_chars)
                        wx1 = nx0 + span * ((idx + len(part)) / total_chars)
                        words.append(_PositionedWord(part, wx0, ny0, wx1, ny1, 100.0))
                        cursor = idx + len(part)
        finally:
            tp.close()
    finally:
        page.close()
    return words


def _extract_ocr_words(
    doc: PdfDocument,
    page_index: int,
    dpi: int,
) -> tuple[list[_PositionedWord], Optional[str]]:
    """Render page to grayscale and run local Tesseract OCR preserving word coordinates."""
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    try:
        import pytesseract
        from pytesseract import Output
    except ImportError:
        return [], "ocr_unavailable:pytesseract_missing"

    gray = doc.render_gray(page_index, dpi=dpi).copy()
    img_h, img_w = gray.shape[:2]
    if img_h <= 0 or img_w <= 0:
        return [], "ocr_error:empty_render"

    # Suppress full-width horizontal table rule lines so Tesseract reads header text cleanly
    dark_frac = (gray < 150).mean(axis=1)
    gray[dark_frac > 0.55, :] = 255

    try:
        data = pytesseract.image_to_data(
            gray,
            lang="eng",
            config="--psm 6",
            output_type=Output.DICT,
            timeout=60,
        )
    except Exception as exc:
        exc_name = type(exc).__name__
        if "TesseractNotFound" in exc_name:
            return [], "ocr_unavailable:tesseract_not_found"
        return [], f"ocr_error:{exc_name}"

    words: list[_PositionedWord] = []
    for tok, left, top, width, height, conf in zip(
        data["text"],
        data["left"],
        data["top"],
        data["width"],
        data["height"],
        data["conf"],
        strict=False,
    ):
        tok = (tok or "").strip()
        if not tok:
            continue
        try:
            c = float(conf)
        except (TypeError, ValueError):
            continue
        if c < 0:
            continue
        nx0 = max(0.0, float(left) / img_w)
        ny0 = max(0.0, float(top) / img_h)
        nx1 = min(1.0, float(left + width) / img_w)
        ny1 = min(1.0, float(top + height) / img_h)
        # Tesseract sometimes collapses "--" into "-" on raster tables; a double-dash is ~2x wider
        if tok in ("-", "–") and (float(width) / img_w) >= 0.0055:
            tok = "--"
        words.append(_PositionedWord(tok, nx0, ny0, nx1, ny1, c))
    return words, None


def _group_into_lines(words: list[_PositionedWord], y_tol: float = 0.008) -> list[list[_PositionedWord]]:
    """Group positioned words into top-to-bottom horizontal lines sorted left-to-right."""
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (w.yc, w.x0))
    lines: list[list[_PositionedWord]] = []
    current: list[_PositionedWord] = [ordered[0]]
    current_y = ordered[0].yc

    for w in ordered[1:]:
        if abs(w.yc - current_y) <= y_tol:
            current.append(w)
            current_y = sum(item.yc for item in current) / len(current)
        else:
            lines.append(sorted(current, key=lambda item: item.x0))
            current = [w]
            current_y = w.yc
    if current:
        lines.append(sorted(current, key=lambda item: item.x0))
    return lines


def _line_text(line: list[_PositionedWord]) -> str:
    return " ".join(w.text for w in line).strip()


def _is_alpha_page(lines: list[list[_PositionedWord]]) -> bool:
    """Detect whether a page matches the synthetic `alpha` CTMT template."""
    full_lower = " ".join(_line_text(ln).lower() for ln in lines)
    if "stress test summary" in full_lower or "speed mph" in full_lower:
        return False
    if "spd/grd" in full_lower or "st  ii / v1 / v5" in full_lower:
        return False

    has_title = "treadmill exercise test report" in full_lower
    has_summary = "resting hr:" in full_lower or "exercise time:" in full_lower
    has_table = "stage data" in full_lower or ("bp mmhg" in full_lower and "phase" in full_lower)
    return (has_title and (has_summary or has_table)) or (has_summary and has_table)


def _parse_numeric_token(raw: str) -> Optional[float]:
    cleaned = raw.strip()
    if _NUM_RE.fullmatch(cleaned):
        return float(cleaned)
    return None


def _parse_bp_token(raw: str) -> Optional[tuple[str, float, float]]:
    m = _BP_RE.fullmatch(raw.strip())
    if not m:
        return None
    sys_v = float(m.group(1))
    dia_v = float(m.group(2))
    if not (40.0 <= sys_v <= 320.0 and 20.0 <= dia_v <= 200.0):
        return None
    return f"{int(sys_v)}/{int(dia_v)}", sys_v, dia_v


def _parse_summary_line(
    key: str,
    raw_val_part: str,
    unit: Optional[str],
    line_str: str,
    page_num: int,
    method: str,
) -> ExtractedField:
    val_str = raw_val_part.strip()
    if val_str in _MISSING_MARKERS:
        return ExtractedField(
            name=key,
            phase=None,
            value=None,
            numeric=None,
            unit=unit,
            source_page=page_num,
            original_text=line_str,
            extraction_method=method,
            status="missing",
        )
    if val_str in _NA_MARKERS:
        return ExtractedField(
            name=key,
            phase=None,
            value=None,
            numeric=None,
            unit=unit,
            source_page=page_num,
            original_text=line_str,
            extraction_method=method,
            status="not_applicable",
        )

    if key in ("resting_hr", "max_hr"):
        stripped = re.sub(r"\s*bpm\b", "", val_str, flags=re.IGNORECASE).strip()
        num = _parse_numeric_token(stripped)
        if num is not None and 20.0 <= num <= 260.0:
            canon = str(int(num)) if num == int(num) else str(num)
            return ExtractedField(
                name=key,
                phase=None,
                value=canon,
                numeric=num,
                unit="bpm",
                source_page=page_num,
                original_text=line_str,
                extraction_method=method,
                status="extracted",
            )
        return ExtractedField(
            name=key,
            phase=None,
            value=None,
            numeric=None,
            unit="bpm",
            source_page=page_num,
            original_text=line_str,
            extraction_method=method,
            status="ambiguous",
        )

    if key in ("resting_bp", "peak_bp"):
        stripped = re.sub(r"\s*mmhg\b", "", val_str, flags=re.IGNORECASE).strip()
        parsed = _parse_bp_token(stripped)
        if parsed is not None:
            bp_str, sys_v, dia_v = parsed
            return ExtractedField(
                name=key,
                phase=None,
                value=bp_str,
                numeric=None,
                unit="mmHg",
                source_page=page_num,
                original_text=line_str,
                extraction_method=method,
                status="extracted",
                systolic=sys_v,
                diastolic=dia_v,
            )
        return ExtractedField(
            name=key,
            phase=None,
            value=None,
            numeric=None,
            unit="mmHg",
            source_page=page_num,
            original_text=line_str,
            extraction_method=method,
            status="ambiguous",
        )

    if key == "exercise_duration":
        m = _TIME_RE.fullmatch(val_str)
        if m:
            return ExtractedField(
                name=key,
                phase=None,
                value=m.group(1),
                numeric=None,
                unit=None,
                source_page=page_num,
                original_text=line_str,
                extraction_method=method,
                status="extracted",
            )
        return ExtractedField(
            name=key,
            phase=None,
            value=None,
            numeric=None,
            unit=None,
            source_page=page_num,
            original_text=line_str,
            extraction_method=method,
            status="ambiguous",
        )

    if key == "max_mets":
        stripped = re.sub(r"\s*mets?\b", "", val_str, flags=re.IGNORECASE).strip()
        num = _parse_numeric_token(stripped)
        if num is not None and 0.5 <= num <= 40.0:
            return ExtractedField(
                name=key,
                phase=None,
                value=f"{num:.1f}",
                numeric=num,
                unit="METs",
                source_page=page_num,
                original_text=line_str,
                extraction_method=method,
                status="extracted",
            )
        return ExtractedField(
            name=key,
            phase=None,
            value=None,
            numeric=None,
            unit="METs",
            source_page=page_num,
            original_text=line_str,
            extraction_method=method,
            status="ambiguous",
        )

    raise ValueError(f"Unsupported summary key: {key}")


def _detect_table_columns(header_line: list[_PositionedWord]) -> Optional[list[tuple[str, float, float]]]:
    """Map alpha stage-table headers to (col_key, x_min, x_max) intervals."""
    col_defs = (
        ("phase", ("phase",)),
        ("total_time", ("time",)),
        ("stage_time", ("stage",)),
        ("speed_kmh", ("speed",)),
        ("grade_pct", ("grade",)),
        ("hr_bpm", ("hr", "hrbpm")),
        ("bp", ("bp", "bpmmhg")),
        ("mets", ("mets",)),
        ("st_ii_mm", ("ii", "stii")),
        ("st_v1_mm", ("v1", "stv1")),
        ("st_v5_mm", ("v5", "stv5")),
    )

    starts: list[tuple[str, float]] = []
    idx = 0
    for col_key, tokens in col_defs:
        found_x: Optional[float] = None
        while idx < len(header_line):
            tok_lower = header_line[idx].text.lower().rstrip(":")
            if tok_lower in tokens:
                # For ST II / ST V1 / ST V5, anchor at the preceding "ST" token if present
                if col_key.startswith("st_") and idx > 0 and header_line[idx - 1].text.lower() == "st":
                    found_x = header_line[idx - 1].x0
                else:
                    found_x = header_line[idx].x0
                idx += 1
                break
            idx += 1
        if found_x is None:
            return None
        starts.append((col_key, found_x))

    pad = 0.010
    intervals: list[tuple[str, float, float]] = []
    for i, (col_key, x_start) in enumerate(starts):
        left = max(0.0, x_start - pad)
        right = (starts[i + 1][1] - pad) if i + 1 < len(starts) else 1.0
        if right <= left:
            return None
        intervals.append((col_key, left, right))
    return intervals


def _parse_table_cell(
    col_key: str,
    phase: str,
    cell_text: str,
    page_num: int,
    method: str,
) -> list[ExtractedField]:
    unit = _COLUMN_UNITS[col_key]
    txt = cell_text.strip()

    if not txt or txt in _MISSING_MARKERS:
        orig = txt if txt else None
        if col_key == "bp":
            return [
                ExtractedField("bp", phase, None, None, "mmHg", page_num if orig else None, orig, method, "missing"),
                ExtractedField("bp_sys", phase, None, None, "mmHg", page_num if orig else None, orig, method, "missing"),
                ExtractedField("bp_dia", phase, None, None, "mmHg", page_num if orig else None, orig, method, "missing"),
            ]
        return [ExtractedField(col_key, phase, None, None, unit, page_num if orig else None, orig, method, "missing")]

    if txt in _NA_MARKERS:
        return [ExtractedField(col_key, phase, None, None, unit, page_num, txt, method, "not_applicable")]

    if col_key in ("total_time", "stage_time"):
        m = _TIME_RE.fullmatch(txt)
        if m:
            return [ExtractedField(col_key, phase, m.group(1), None, None, page_num, txt, method, "extracted")]
        return [ExtractedField(col_key, phase, None, None, None, page_num, txt, method, "ambiguous")]

    if col_key == "bp":
        parsed = _parse_bp_token(txt)
        if parsed is not None:
            bp_str, sys_v, dia_v = parsed
            return [
                ExtractedField("bp", phase, bp_str, None, "mmHg", page_num, txt, method, "extracted", sys_v, dia_v),
                ExtractedField("bp_sys", phase, str(int(sys_v)), sys_v, "mmHg", page_num, txt, method, "extracted"),
                ExtractedField("bp_dia", phase, str(int(dia_v)), dia_v, "mmHg", page_num, txt, method, "extracted"),
            ]
        return [
            ExtractedField("bp", phase, None, None, "mmHg", page_num, txt, method, "ambiguous"),
            ExtractedField("bp_sys", phase, None, None, "mmHg", page_num, txt, method, "ambiguous"),
            ExtractedField("bp_dia", phase, None, None, "mmHg", page_num, txt, method, "ambiguous"),
        ]

    num = _parse_numeric_token(txt)
    if num is not None:
        if col_key in ("grade_pct", "hr_bpm"):
            val_str = str(int(round(num))) if num == int(num) else str(num)
        else:
            val_str = f"{num:.1f}"
        return [ExtractedField(col_key, phase, val_str, num, unit, page_num, txt, method, "extracted")]

    return [ExtractedField(col_key, phase, None, None, unit, page_num, txt, method, "ambiguous")]


def parse_alpha_ctmt_pdf(
    source: Union[str, Path, bytes],
    *,
    config: Optional[PipelineConfig] = None,
    ocr_dpi: int = 200,
) -> CtmtExtractionResult:
    """Parse structured CTMT measurements from a synthetic `alpha` PDF report."""
    cfg = config or PipelineConfig(write_images=False)
    try:
        if isinstance(source, (str, Path)):
            with open(source, "rb") as fh:
                data = fh.read()
        elif isinstance(source, (bytes, bytearray)):
            data = bytes(source)
        else:
            raise TypeError("source must be a file path or bytes")
    except OSError as exc:
        return CtmtExtractionResult(
            template="unknown",
            doc_id="doc_unknown",
            page_count=0,
            review_required=True,
            review_reasons=["pdf_read_failed"],
            errors=[f"Failed to read PDF: {type(exc).__name__}"],
        )

    doc_id = f"doc_{doc_id_from_bytes(data)[:12]}"

    try:
        with PdfDocument(data, cfg) as doc:
            page_count = doc.page_count
            pages_analyzed: list[int] = []
            methods_used: list[str] = []
            summary: dict[str, ExtractedField] = {}
            stages: dict[str, dict[str, ExtractedField]] = {}
            review_reasons: list[str] = []
            warnings: list[str] = []
            errors: list[str] = []
            found_alpha = False
            ocr_failed_pages: list[int] = []

            for page_idx in range(page_count):
                page_num = page_idx + 1
                pages_analyzed.append(page_num)

                embedded = doc.embedded_text(page_idx)
                if embedded.n_chars > 0:
                    method = "embedded_text"
                    words = _extract_embedded_words(doc, page_idx)
                else:
                    method = "local_ocr"
                    words, ocr_err = _extract_ocr_words(doc, page_idx, dpi=ocr_dpi)
                    if ocr_err is not None:
                        ocr_failed_pages.append(page_num)
                        errors.append(f"page_{page_num}:{ocr_err}")
                        review_reasons.append(f"page_{page_num}_{ocr_err}")
                        continue

                if method not in methods_used:
                    methods_used.append(method)

                lines = _group_into_lines(words)
                if not _is_alpha_page(lines):
                    continue

                found_alpha = True

                # 1. Summary key-value lines
                for line in lines:
                    lt = _line_text(line)
                    for key, pat, unit in _SUMMARY_SPECS:
                        m = pat.match(lt)
                        if not m:
                            continue
                        parsed_field = _parse_summary_line(key, m.group(1), unit, lt, page_num, method)
                        if key in summary:
                            prev = summary[key]
                            if prev.value != parsed_field.value or prev.status != parsed_field.status:
                                summary[key] = ExtractedField(
                                    name=key,
                                    phase=None,
                                    value=None,
                                    numeric=None,
                                    unit=unit,
                                    source_page=page_num,
                                    original_text=f"{prev.original_text} | {lt}",
                                    extraction_method=method,
                                    status="ambiguous",
                                )
                        else:
                            summary[key] = parsed_field
                        break

                # 2. Stage & recovery table
                header_idx: Optional[int] = None
                col_intervals: Optional[list[tuple[str, float, float]]] = None
                for li, line in enumerate(lines):
                    low = _line_text(line).lower()
                    if "phase" in low and ("hr" in low or "mets" in low or "bp" in low):
                        cols = _detect_table_columns(line)
                        if cols is not None:
                            header_idx = li
                            col_intervals = cols
                            break

                if header_idx is None or col_intervals is None:
                    review_reasons.append(f"page_{page_num}_stage_table_header_missing")
                    continue

                phase_min, phase_max = col_intervals[0][1], col_intervals[0][2]
                for line in lines[header_idx + 1 :]:
                    lt = _line_text(line)
                    lt_low = lt.lower()
                    if lt_low.startswith(_DISTRACTOR_PREFIXES):
                        continue

                    phase_words = [w.text for w in line if phase_min <= w.xc < phase_max]
                    phase_label = " ".join(phase_words).strip().lower()
                    canon_phase = PHASE_NAME_MAP.get(phase_label)
                    if canon_phase is None:
                        if len(line) >= 3:
                            review_reasons.append(f"page_{page_num}_unrecognized_table_row")
                        continue

                    row_dict = stages.setdefault(canon_phase, {})
                    for col_key, c_left, c_right in col_intervals[1:]:
                        cell_words = [w.text for w in line if c_left <= w.xc < c_right]
                        cell_text = " ".join(cell_words).strip()
                        for ef in _parse_table_cell(col_key, canon_phase, cell_text, page_num, method):
                            row_dict[ef.name] = ef

            if not found_alpha:
                if ocr_failed_pages:
                    return CtmtExtractionResult(
                        template="unknown",
                        doc_id=doc_id,
                        page_count=page_count,
                        source_pages_analyzed=pages_analyzed,
                        extraction_methods_used=methods_used,
                        review_required=True,
                        review_reasons=sorted(set(review_reasons)),
                        warnings=warnings,
                        errors=errors,
                    )
                return CtmtExtractionResult(
                    template="unknown",
                    doc_id=doc_id,
                    page_count=page_count,
                    source_pages_analyzed=pages_analyzed,
                    extraction_methods_used=methods_used,
                    review_required=True,
                    review_reasons=["unsupported_or_non_alpha_template"],
                    warnings=warnings,
                    errors=errors,
                )

            # Ensure all required summary keys exist
            default_method = methods_used[0] if methods_used else "none"
            for key, _, unit in _SUMMARY_SPECS:
                if key not in summary:
                    summary[key] = ExtractedField(
                        name=key,
                        phase=None,
                        value=None,
                        numeric=None,
                        unit=unit,
                        source_page=None,
                        original_text=None,
                        extraction_method=default_method,
                        status="missing",
                    )

            # Collect review reasons for missing or ambiguous fields (never for not_applicable!)
            missing_names: list[str] = []
            ambiguous_names: list[str] = []
            for key, ef in summary.items():
                if ef.status == "missing":
                    missing_names.append(key)
                elif ef.status == "ambiguous":
                    ambiguous_names.append(key)

            for phase, cols_map in stages.items():
                for col_name, ef in cols_map.items():
                    if col_name in ("bp_sys", "bp_dia"):
                        continue
                    if ef.status == "missing":
                        missing_names.append(f"stage.{phase}.{col_name}")
                    elif ef.status == "ambiguous":
                        ambiguous_names.append(f"stage.{phase}.{col_name}")

            if missing_names:
                review_reasons.append(f"missing_fields:{','.join(sorted(missing_names))}")
            if ambiguous_names:
                review_reasons.append(f"ambiguous_fields:{','.join(sorted(ambiguous_names))}")

            review_reasons = sorted(set(review_reasons))
            return CtmtExtractionResult(
                template="alpha",
                doc_id=doc_id,
                page_count=page_count,
                source_pages_analyzed=pages_analyzed,
                extraction_methods_used=methods_used,
                summary=summary,
                stages=stages,
                review_required=bool(review_reasons or errors),
                review_reasons=review_reasons,
                warnings=warnings,
                errors=errors,
            )

    except PdfValidationError as exc:
        return CtmtExtractionResult(
            template="unknown",
            doc_id=doc_id,
            page_count=0,
            review_required=True,
            review_reasons=["pdf_validation_failed"],
            errors=[f"Invalid PDF: {type(exc).__name__}"],
        )
