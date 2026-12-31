"""
Handwriting OCR path — §7.2 point 4.

`[EVIDENCE]`: the real ECG strip's clinical-impression line was
handwritten directly on the printout, not machine-printed — this is
standard practice at many Indian diagnostic centers, so this path is
mandatory, not a fallback.

TODO: fine-tune a TrOCR checkpoint (HuggingFace `transformers`,
`microsoft/trocr-base-handwritten` as a starting point) on short cardiac
clinical phrases and load it here. Not implemented in this scaffold pass
because it requires a labeled fine-tuning set this repo does not yet
have (see ml/datasets/ — a handwritten-impression fixture set should be
built alongside the real-format fixtures required by §15 item 2a).

Per §7.2 point 5: any handwritten-derived field must carry a distinctly
lower default confidence than printed text. `HANDWRITING_DEFAULT_CONFIDENCE`
encodes that until the real model supplies per-inference confidence.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

HANDWRITING_DEFAULT_CONFIDENCE = 0.55  # deliberately below field_confidence_review_threshold (0.85)


@dataclass
class HandwritingExtractionResult:
    field_name: str
    field_value: str
    confidence: float


def extract_handwritten_impression(region_image: np.ndarray) -> HandwritingExtractionResult | None:
    """
    Placeholder. Returns None until a fine-tuned TrOCR checkpoint is wired
    in — callers (ocr_worker) must treat None as "handwriting detected but
    not yet extractable" and flag the field for manual clinician entry
    rather than silently omitting it, per the requires_review contract in
    §7.2 point 5.
    """
    return None
