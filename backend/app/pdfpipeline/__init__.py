"""PDF page-detection pipeline (Phase 2).

Deliberately free of database / FastAPI / Celery imports so that it can be
unit-tested, run from the CLI, and reused by workers or offline evaluation.

Public entry points: ``process_pdf`` and ``process_pdf_bytes``.
"""
from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.pipeline import process_pdf, process_pdf_bytes
from app.pdfpipeline.schema import (
    CtmtSubtype,
    DocumentManifest,
    ExtractionStatus,
    PageRecord,
    PageType,
    ReviewStatus,
)

__all__ = [
    "CtmtSubtype",
    "DocumentManifest",
    "ExtractionStatus",
    "PageRecord",
    "PageType",
    "PipelineConfig",
    "ReviewStatus",
    "process_pdf",
    "process_pdf_bytes",
]
