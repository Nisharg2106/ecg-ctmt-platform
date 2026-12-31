"""Structured output schema for Phase 11 Stage C CTMT extraction."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class ExtractedField:
    name: str
    phase: Optional[str]
    value: Optional[str]
    numeric: Optional[float]
    unit: Optional[str]
    source_page: Optional[int]          # 1-based page number when read from a page
    original_text: Optional[str]        # relevant measurement line or cell only
    extraction_method: str              # "embedded_text" | "local_ocr" | "none"
    status: str                         # "extracted" | "missing" | "not_applicable" | "ambiguous" | "unreadable"
    systolic: Optional[float] = None
    diastolic: Optional[float] = None
    source_region: Optional[list[float]] = None

    def __post_init__(self) -> None:
        if self.source_region is not None:
            if len(self.source_region) != 4:
                raise ValueError("source_region must have exactly 4 coordinates [x0, y0, x1, y1]")
            x0, y0, x1, y1 = [float(v) for v in self.source_region]
            if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
                raise ValueError(f"source_region out of [0, 1] bounds or inverted: {self.source_region}")
            self.source_region = [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]


@dataclass
class CtmtExtractionResult:
    template: str                       # "alpha" | "unknown"
    doc_id: str
    page_count: int
    source_pages_analyzed: list[int] = field(default_factory=list)
    extraction_methods_used: list[str] = field(default_factory=list)
    summary: dict[str, ExtractedField] = field(default_factory=dict)
    stages: dict[str, dict[str, ExtractedField]] = field(default_factory=dict)
    review_required: bool = False
    review_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
