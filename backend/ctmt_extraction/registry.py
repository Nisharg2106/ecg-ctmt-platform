"""Extensible Phase 13C CTMT parser registry with ambiguous-template guard."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.pdf_io import doc_id_from_bytes
from ctmt_extraction.alpha_parser import parse_alpha_ctmt_pdf
from ctmt_extraction.ge_cardiosoft_parser import parse_ge_cardiosoft_pdf
from ctmt_extraction.gemini_adx_parser import parse_gemini_adx_pdf
from ctmt_extraction.rms_vega_201_parser import parse_rms_vega_201_pdf
from ctmt_extraction.schema import CtmtExtractionResult

ParserFn = Callable[..., CtmtExtractionResult]


@dataclass(frozen=True)
class CtmtTemplateSpec:
    name: str
    extractor_version: str
    parse_fn: ParserFn
    is_fallback: bool = False


TEMPLATE_REGISTRY: tuple[CtmtTemplateSpec, ...] = (
    CtmtTemplateSpec(
        name="gemini_adx",
        extractor_version="stage_c_gemini_adx_v2",
        parse_fn=parse_gemini_adx_pdf,
    ),
    CtmtTemplateSpec(
        name="rms_vega_201",
        extractor_version="stage_c_rms_vega_201_v1",
        parse_fn=parse_rms_vega_201_pdf,
    ),
    CtmtTemplateSpec(
        name="ge_cardiosoft",
        extractor_version="stage_c_ge_cardiosoft_v1",
        parse_fn=parse_ge_cardiosoft_pdf,
    ),
    CtmtTemplateSpec(
        name="alpha",
        extractor_version="stage_c_alpha_v1",
        parse_fn=lambda b, config=None, dpi=200: parse_alpha_ctmt_pdf(b, config=config, ocr_dpi=dpi),
        is_fallback=True,
    ),
)


def dispatch_ctmt_pdf(
    pdf_bytes: bytes,
    *,
    config: Optional[PipelineConfig] = None,
    dpi: int = 200,
) -> CtmtExtractionResult:
    """Run registered vendor parsers; reject ambiguous multi-template matches; fallback to alpha."""
    specialized_matches: list[CtmtTemplateSpec] = []
    specialized_results: dict[str, CtmtExtractionResult] = {}

    for spec in TEMPLATE_REGISTRY:
        if spec.is_fallback:
            continue
        res = spec.parse_fn(pdf_bytes, config=config, dpi=dpi)
        if res.template == spec.name:
            specialized_matches.append(spec)
            specialized_results[spec.name] = res

    if len(specialized_matches) > 1:
        return CtmtExtractionResult(
            template="unknown",
            doc_id=doc_id_from_bytes(pdf_bytes),
            page_count=specialized_results[specialized_matches[0].name].page_count,
            review_required=True,
            review_reasons=["ambiguous_ctmt_template"],
            warnings=[f"conflicting_templates:{','.join(s.name for s in specialized_matches)}"],
        )

    if len(specialized_matches) == 1:
        return specialized_results[specialized_matches[0].name]

    for spec in TEMPLATE_REGISTRY:
        if spec.is_fallback:
            return spec.parse_fn(pdf_bytes, config=config, dpi=dpi)

    return CtmtExtractionResult(
        template="unknown",
        doc_id=doc_id_from_bytes(pdf_bytes),
        page_count=0,
        review_required=True,
        review_reasons=["no_registered_ctmt_parser"],
    )
