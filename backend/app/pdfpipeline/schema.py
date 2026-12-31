"""Data contracts for the PDF page pipeline.

The manifest intentionally stores NO OCR text and NO patient identifiers —
only derived, non-identifying signals (matched keyword names, scores,
quality metrics). OCR text is treated as PHI and never leaves the process.
"""
from __future__ import annotations

import enum
from dataclasses import asdict, dataclass, field
from typing import Any

MANIFEST_SCHEMA_VERSION = "1.0"


class PageType(str, enum.Enum):
    ecg = "ecg"
    ctmt = "ctmt"
    other = "other"          # positively identified as non-ECG/CTMT (e.g. X-ray, lab report) or blank
    uncertain = "uncertain"  # could not decide -> human review, never sent to a medical model


class CtmtSubtype(str, enum.Enum):
    stage_capture = "stage_capture"      # 12-lead / median capture for one exercise phase
    summary_table = "summary_table"      # numeric stage-by-stage summary (HR, BP, METs ...)
    st_table_or_average = "st_table_or_average"  # ST-level tables / averaged-beat pages
    unspecified = "unspecified"


class ExtractionStatus(str, enum.Enum):
    extracted = "extracted"        # page image written, will be forwarded to a branch
    skipped = "skipped"            # classified as other/blank: intentionally not forwarded
    held_for_review = "held_for_review"  # uncertain / low quality: not forwarded until reviewed
    failed = "failed"              # render/OCR error


class ReviewStatus(str, enum.Enum):
    not_required = "not_required"
    required = "required"


class TextSource(str, enum.Enum):
    embedded = "embedded"
    ocr = "ocr"
    none = "none"


@dataclass
class PageRecord:
    source_doc_id: str                 # sha256-prefix of file bytes; NOT the filename
    page_number: int                   # 1-based, original position in the uploaded PDF
    page_type: PageType = PageType.uncertain
    ctmt_subtype: CtmtSubtype | None = None
    phase_name: str | None = None      # e.g. "supine", "stage_2", "recovery_1" when detectable
    phase_order: int | None = None     # canonical position when phase_name is known
    # Heuristic rule score in [0,1]. NOT a calibrated probability.
    score: float = 0.0
    confidence_calibrated: bool = False
    text_source: TextSource = TextSource.none
    rotation_cw_deg: int = 0           # clockwise rotation applied to make the page upright
    orientation_reliable: bool = False
    signals: list[str] = field(default_factory=list)
    quality: dict[str, float] = field(default_factory=dict)
    extraction_status: ExtractionStatus = ExtractionStatus.held_for_review
    review_status: ReviewStatus = ReviewStatus.required
    review_reasons: list[str] = field(default_factory=list)
    image_file: str | None = None      # relative path of extracted, upright page image (routed pages only)
    preview_file: str | None = None    # relative path of low-res upright preview (every page, for review UI)


@dataclass
class DocumentManifest:
    source_doc_id: str
    page_count: int
    pipeline_version: str
    config: dict[str, Any]
    pages: list[PageRecord] = field(default_factory=list)
    groups: dict[str, Any] = field(default_factory=dict)
    document_flags: list[str] = field(default_factory=list)
    schema_version: str = MANIFEST_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
