"""A. PDF page classifier contract. The rule/OCR baseline stays; a visual classifier plugs in via an adapter."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from app.ml_contracts.common import Availability, ContractError, ModelInfo
from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.rules import classify_text
from app.pdfpipeline.schema import CtmtSubtype, PageType

BASELINE_INFO = ModelInfo(name="rule_ocr_baseline", version="1", license="project-internal",
                          input_contract="page text (in-memory only) + quality metrics", output_dim=None)


@dataclass(frozen=True)
class PageInput:
    page_number: int                              # 1-based original page number (traceability)
    image: np.ndarray | None = None               # upright grayscale page, HxW uint8
    text: str | None = field(default=None, repr=False)   # OCR text: PHI, in-memory only, never serialised
    quality: dict[str, float] = field(default_factory=dict)
    orientation_reliable: bool = True

    def __post_init__(self) -> None:
        if self.page_number < 1:
            raise ContractError("page_number is 1-based")
        if self.image is not None and (self.image.ndim != 2 or self.image.size == 0):
            raise ContractError("image must be a non-empty 2-D grayscale array")


@dataclass(frozen=True)
class PageOutput:
    page_number: int
    availability: Availability
    page_type: PageType = PageType.uncertain
    ctmt_subtype: CtmtSubtype | None = None
    phase_name: str | None = None
    score: float = 0.0
    score_is_calibrated: bool = False            # True only after calibration on human-verified data
    review_required: bool = True
    review_reasons: tuple[str, ...] = ()
    model: ModelInfo | None = None

    def to_dict(self) -> dict:                   # contains no text and no image data
        return {"page_number": self.page_number, "availability": self.availability.value, "page_type": self.page_type.value,
                "ctmt_subtype": self.ctmt_subtype.value if self.ctmt_subtype else None, "phase_name": self.phase_name,
                "score": self.score, "score_is_calibrated": self.score_is_calibrated, "review_required": self.review_required,
                "review_reasons": list(self.review_reasons), "model": self.model.name if self.model else None,
                "model_version": self.model.version if self.model else None}


class PageClassifier(Protocol):
    info: ModelInfo

    def classify(self, page: PageInput) -> PageOutput: ...


class RuleBaselineClassifier:
    """Adapter over the existing transparent rule classifier (kept as the default and as the comparison baseline)."""
    info = BASELINE_INFO

    def __init__(self, cfg: PipelineConfig | None = None) -> None:
        self._cfg = cfg or PipelineConfig()

    def classify(self, page: PageInput) -> PageOutput:
        if page.text is None:
            return PageOutput(page.page_number, Availability.unavailable_no_input, review_reasons=("no_text",), model=self.info)
        c = classify_text(page.text, self._cfg)
        reasons = list(c.review_reasons) + ([] if page.orientation_reliable else ["orientation_unreliable"])
        review = c.page_type in (PageType.uncertain,) or bool(reasons)
        return PageOutput(page.page_number, Availability.available, c.page_type, c.ctmt_subtype, c.phase_name, c.score,
                          False, review, tuple(reasons), self.info)


class VisualClassifierAdapter:
    """Slot for an image classifier (e.g. an ImageNet-pretrained EfficientNet-B0 + small head).

    No such model is trained or shipped. With no backend it reports `unavailable_no_model`; with one it must return
    a class in `PageType` and is never described as accurate until evaluated on human-verified pages.
    """

    def __init__(self, info: ModelInfo | None = None, backend=None) -> None:  # backend: callable(np.ndarray)->(PageType, float)
        self.info = info or ModelInfo(name="visual_page_classifier", version="none", input_contract="upright grayscale page image")
        self._backend = backend

    def classify(self, page: PageInput) -> PageOutput:
        if self._backend is None:
            return PageOutput(page.page_number, Availability.unavailable_no_model, review_reasons=("visual_model_not_available",), model=self.info)
        if page.image is None:
            return PageOutput(page.page_number, Availability.unavailable_no_input, review_reasons=("no_image",), model=self.info)
        page_type, score = self._backend(page.image)
        if not isinstance(page_type, PageType) or not (0.0 <= float(score) <= 1.0):
            raise ContractError("visual backend must return (PageType, score in [0,1])")
        return PageOutput(page.page_number, Availability.available, page_type, None, None, float(score), False,
                          page_type == PageType.uncertain, (), self.info)
