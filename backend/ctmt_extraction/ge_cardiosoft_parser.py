"""Phase 13C Stage C parser for GE CardioSoft (e.g. V6.73) CTMT reports."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional, Union

from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.pdf_io import PdfDocument, PdfValidationError, doc_id_from_bytes
from ctmt_extraction.alpha_parser import _PositionedWord
from ctmt_extraction.common import (
    REQUIRED_SUMMARY_KEYS,
    canonical_phase,
    extract_page_words,
    group_lines,
    line_text,
    parse_bp_token,
    parse_duration_token,
    parse_numeric_token,
    region_from_words,
    rotate_words,
)
from ctmt_extraction.schema import CtmtExtractionResult, ExtractedField

_GE_CARDIOSOFT_RE = re.compile(r"\bcardiosoft\b", re.IGNORECASE)
_GE_BRAND_OR_VERSION_RE = re.compile(
    r"\bge\s+(?:medical|healthcare|cardiosoft)\b|\bcardiosoft\s*v?\d",
    re.IGNORECASE,
)
_GE_STRUCT_RE = re.compile(
    r"(?:\bresting\s*hr\b|\bmax\s*hr\b|\bmax\s*mets\b|\bexercise\s*duration\b|\bstage\b.*\bmets\b)",
    re.IGNORECASE,
)
_CONFLICTING_VENDOR_RE = re.compile(
    r"\b(?:gemini\s*a[\s\-]*dx|allengers|vega\s*201|recorders\s+(?:and|&)\s+medicare|schiller|nasan|edan)\b",
    re.IGNORECASE,
)

_SUMMARY_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("resting_hr", re.compile(r"\brest(?:ing)?\s*hr\s*[:=\-]?\s*(\S+)", re.IGNORECASE), "bpm"),
    ("max_hr", re.compile(r"\b(?:max|peak)\s*hr\s*[:=\-]?\s*(\S+)", re.IGNORECASE), "bpm"),
    ("resting_bp", re.compile(r"\brest(?:ing)?\s*bp\s*[:=\-]?\s*(\S+)", re.IGNORECASE), "mmHg"),
    ("peak_bp", re.compile(r"\b(?:peak|max)\s*bp\s*[:=\-]?\s*(\S+)", re.IGNORECASE), "mmHg"),
    (
        "exercise_duration",
        re.compile(r"\b(?:exercise\s*duration|exercise\s*time|total\s*time)\s*[:=\-]?\s*(\S+)", re.IGNORECASE),
        "mm:ss",
    ),
    ("max_mets", re.compile(r"\b(?:max|peak)\s*mets\s*[:=\-]?\s*(\S+)", re.IGNORECASE), "METs"),
)


def has_positive_ge_cardiosoft_evidence(text: str) -> bool:
    """Require explicit GE/CardioSoft vendor evidence plus structural headers; generic 'GE' is insufficient."""
    if not text or _CONFLICTING_VENDOR_RE.search(text):
        return False
    has_vendor = bool(_GE_CARDIOSOFT_RE.search(text) and _GE_BRAND_OR_VERSION_RE.search(text))
    return bool(has_vendor and _GE_STRUCT_RE.search(text))


def _best_upright_lines(words: list[_PositionedWord]) -> tuple[int, list[list[_PositionedWord]]]:
    best_angle = 0
    best_score = -1
    best_lines = group_lines(words)
    for angle in (0, 90, 180, 270):
        lines = group_lines(rotate_words(words, angle))
        score = 0
        for ln in lines:
            txt = line_text(ln).lower()
            if "cardiosoft" in txt:
                score += 10
            if "resting hr" in txt or "max hr" in txt or "max mets" in txt or "exercise duration" in txt:
                score += 6
            if "stage" in txt and "mets" in txt:
                score += 6
        if score > best_score:
            best_score = score
            best_angle = angle
            best_lines = lines
    return best_angle, best_lines


def _parse_stage_line(
    ln: list[_PositionedWord],
    page_num: int,
    method: str,
) -> tuple[str, dict[str, ExtractedField]] | None:
    txt = line_text(ln)
    tokens = txt.split()
    if len(tokens) < 3:
        return None

    phase = None
    rest_tokens: list[_PositionedWord] = []
    if len(tokens) >= 2:
        phase = canonical_phase(f"{tokens[0]} {tokens[1]}")
        if phase is not None:
            rest_tokens = ln[2:]
    if phase is None:
        phase = canonical_phase(tokens[0])
        if phase is not None:
            rest_tokens = ln[1:]
    if phase is None or not rest_tokens:
        return None

    reg = region_from_words(ln)
    fields: dict[str, ExtractedField] = {}
    time_toks = [w for w in rest_tokens if re.match(r"^\d{1,2}:\d{2}$", w.text)]
    if time_toks:
        fields["stage_time"] = parse_duration_token(
            time_toks[0].text, name="stage_time", phase=phase, source_page=page_num,
            extraction_method=method, source_region=region_from_words([time_toks[0]]) or reg,
            original_text=txt, conf=time_toks[0].conf,
        )

    bp_toks = [w for w in rest_tokens if "/" in w.text]
    if bp_toks:
        fields["bp"] = parse_bp_token(
            bp_toks[0].text, name="bp", phase=phase, source_page=page_num,
            extraction_method=method, source_region=region_from_words([bp_toks[0]]) or reg,
            original_text=txt, conf=bp_toks[0].conf,
        )
    else:
        concat_bp = [w for w in rest_tokens if re.match(r"^\d{5,6}$", w.text)]
        if concat_bp:
            fields["bp"] = parse_bp_token(
                concat_bp[0].text, name="bp", phase=phase, source_page=page_num,
                extraction_method=method, source_region=region_from_words([concat_bp[0]]) or reg,
                original_text=txt, conf=concat_bp[0].conf,
            )

    nums = [
        w
        for w in rest_tokens
        if re.match(r"^\d+(?:\.\d+)?$", w.text) and not re.match(r"^\d{5,6}$", w.text)
    ]
    if len(nums) >= 4:
        fields["speed_kmh"] = parse_numeric_token(
            nums[0].text, name="speed_kmh", phase=phase, unit="km/h",
            source_page=page_num, extraction_method=method,
            source_region=region_from_words([nums[0]]) or reg, original_text=txt, conf=nums[0].conf,
        )
        fields["grade_pct"] = parse_numeric_token(
            nums[1].text, name="grade_pct", phase=phase, unit="%",
            source_page=page_num, extraction_method=method,
            source_region=region_from_words([nums[1]]) or reg, original_text=txt, conf=nums[1].conf,
        )
        fields["mets"] = parse_numeric_token(
            nums[2].text, name="mets", phase=phase, unit="METs",
            source_page=page_num, extraction_method=method,
            source_region=region_from_words([nums[2]]) or reg, original_text=txt, conf=nums[2].conf,
        )
        fields["hr_bpm"] = parse_numeric_token(
            nums[3].text, name="hr_bpm", phase=phase, unit="bpm",
            source_page=page_num, extraction_method=method,
            source_region=region_from_words([nums[3]]) or reg, original_text=txt, conf=nums[3].conf,
        )
    elif len(nums) >= 2:
        fields["mets"] = parse_numeric_token(
            nums[0].text, name="mets", phase=phase, unit="METs",
            source_page=page_num, extraction_method=method,
            source_region=region_from_words([nums[0]]) or reg, original_text=txt, conf=nums[0].conf,
        )
        fields["hr_bpm"] = parse_numeric_token(
            nums[1].text, name="hr_bpm", phase=phase, unit="bpm",
            source_page=page_num, extraction_method=method,
            source_region=region_from_words([nums[1]]) or reg, original_text=txt, conf=nums[1].conf,
        )

    return (phase, fields) if fields else None


def parse_ge_cardiosoft_pdf(
    pdf_source: Union[bytes, bytearray, str, Path],
    *,
    config: Optional[PipelineConfig] = None,
    dpi: int = 200,
) -> CtmtExtractionResult:
    """Parse a GE CardioSoft V6.73 CTMT PDF (embedded text, OCR, mixed layout, and rotated pages)."""
    cfg = config or PipelineConfig()
    pdf_bytes = bytes(pdf_source) if isinstance(pdf_source, (bytes, bytearray)) else Path(pdf_source).read_bytes()
    doc_id = doc_id_from_bytes(pdf_bytes)

    try:
        doc = PdfDocument(pdf_bytes, cfg)
    except PdfValidationError as exc:
        return CtmtExtractionResult(
            template="unknown",
            doc_id=doc_id,
            page_count=0,
            review_required=True,
            errors=[f"pdf_validation_error:{exc.code}"],
        )

    try:
        page_count = doc.page_count
        pages_lines: list[tuple[int, str, list[list[_PositionedWord]]]] = []
        all_text_parts: list[str] = []
        methods_used: list[str] = []

        for p_idx in range(page_count):
            words, method, _ = extract_page_words(
                doc, p_idx, ocr_dpi=dpi, enable_pink_grid_suppression=False
            )
            _, lines = _best_upright_lines(words)
            page_txt = "\n".join(line_text(ln) for ln in lines)
            if method == "local_ocr" and not has_positive_ge_cardiosoft_evidence(page_txt):
                for angle in (270, 90, 180):
                    cand_words, _, _ = extract_page_words(
                        doc, p_idx, ocr_dpi=dpi, enable_pink_grid_suppression=False, angle_cw=angle
                    )
                    cand_lines = group_lines(cand_words)
                    cand_txt = "\n".join(line_text(ln) for ln in cand_lines)
                    if has_positive_ge_cardiosoft_evidence(cand_txt):
                        lines = cand_lines
                        page_txt = cand_txt
                        break
            all_text_parts.append(page_txt)
            pages_lines.append((p_idx + 1, method, lines))
            if method not in methods_used:
                methods_used.append(method)

        combined_text = "\n".join(all_text_parts)
        if not has_positive_ge_cardiosoft_evidence(combined_text):
            return CtmtExtractionResult(
                template="unknown",
                doc_id=doc_id,
                page_count=page_count,
                extraction_methods_used=methods_used or ["none"],
                review_required=True,
                review_reasons=["template_not_ge_cardiosoft"],
            )

        summary: dict[str, ExtractedField] = {}
        stages: dict[str, dict[str, ExtractedField]] = {}
        pages_analyzed: list[int] = []

        for page_num, method, lines in pages_lines:
            page_had_hit = False
            for ln in lines:
                txt = line_text(ln)
                reg = region_from_words(ln)
                avg_conf = sum(w.conf for w in ln) / max(1, len(ln))

                for key, pat, unit in _SUMMARY_PATTERNS:
                    m = pat.search(txt)
                    if m and key not in summary:
                        tok = m.group(1).strip()
                        if key in ("resting_bp", "peak_bp"):
                            summary[key] = parse_bp_token(
                                tok, name=key, phase=None, source_page=page_num,
                                extraction_method=method, source_region=reg, original_text=txt, conf=avg_conf,
                            )
                        elif key == "exercise_duration":
                            summary[key] = parse_duration_token(
                                tok, name=key, phase=None, source_page=page_num,
                                extraction_method=method, source_region=reg, original_text=txt, conf=avg_conf,
                            )
                        else:
                            summary[key] = parse_numeric_token(
                                tok, name=key, phase=None, unit=unit, source_page=page_num,
                                extraction_method=method, source_region=reg, original_text=txt, conf=avg_conf,
                            )
                        page_had_hit = True

                st = _parse_stage_line(ln, page_num, method)
                if st is not None:
                    ph, flds = st
                    stages.setdefault(ph, {}).update(flds)
                    page_had_hit = True

            if page_had_hit:
                pages_analyzed.append(page_num)

        for req_k in REQUIRED_SUMMARY_KEYS:
            if req_k not in summary:
                unit = "mmHg" if "bp" in req_k else ("mm:ss" if req_k == "exercise_duration" else ("METs" if req_k == "max_mets" else "bpm"))
                summary[req_k] = ExtractedField(
                    name=req_k,
                    phase=None,
                    value=None,
                    numeric=None,
                    unit=unit,
                    source_page=pages_analyzed[0] if pages_analyzed else None,
                    original_text=None,
                    extraction_method="none",
                    status="missing",
                )

        review_reasons: list[str] = []
        for req_k in REQUIRED_SUMMARY_KEYS:
            if summary[req_k].status != "extracted":
                review_reasons.append(f"summary_{req_k}_{summary[req_k].status}")
        for ph, flds in stages.items():
            for fn, ef in flds.items():
                if ef.status in ("ambiguous", "unreadable"):
                    review_reasons.append(f"stage_{ph}_{fn}_{ef.status}")

        return CtmtExtractionResult(
            template="ge_cardiosoft",
            doc_id=doc_id,
            page_count=page_count,
            source_pages_analyzed=pages_analyzed,
            extraction_methods_used=methods_used or ["none"],
            summary=summary,
            stages=stages,
            review_required=bool(review_reasons),
            review_reasons=review_reasons,
        )
    finally:
        doc.close()
