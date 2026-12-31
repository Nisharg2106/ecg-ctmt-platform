"""Standalone Phase 11/12 Stage C CTMT PDF extraction package."""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

from app.pdfpipeline.config import PipelineConfig
from ctmt_extraction.alpha_parser import parse_alpha_ctmt_pdf
from ctmt_extraction.ge_cardiosoft_parser import parse_ge_cardiosoft_pdf
from ctmt_extraction.gemini_adx_parser import parse_gemini_adx_pdf
from ctmt_extraction.registry import TEMPLATE_REGISTRY, dispatch_ctmt_pdf
from ctmt_extraction.rms_vega_201_parser import parse_rms_vega_201_pdf
from ctmt_extraction.schema import CtmtExtractionResult, ExtractedField


def parse_ctmt_pdf(
    pdf_source: Union[bytes, bytearray, str, Path],
    *,
    config: Optional[PipelineConfig] = None,
    dpi: int = 200,
) -> CtmtExtractionResult:
    """Dispatch to registered CTMT template parsers on positive structural evidence."""
    if isinstance(pdf_source, (bytes, bytearray)):
        pdf_bytes = bytes(pdf_source)
    else:
        pdf_bytes = Path(pdf_source).read_bytes()

    return dispatch_ctmt_pdf(pdf_bytes, config=config, dpi=dpi)


__all__ = [
    "CtmtExtractionResult",
    "ExtractedField",
    "TEMPLATE_REGISTRY",
    "dispatch_ctmt_pdf",
    "parse_alpha_ctmt_pdf",
    "parse_ctmt_pdf",
    "parse_ge_cardiosoft_pdf",
    "parse_gemini_adx_pdf",
    "parse_rms_vega_201_pdf",
]
