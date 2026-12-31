"""
OCR / field extraction — §7.2.

Implements the printed-text path via Tesseract (point 2), structured field
parsing including the printed calibration metadata string (point 3), and
per-field confidence scoring (point 5). The handwriting path (point 4,
TrOCR fine-tuned for short clinical phrases) is intentionally NOT included
here — see `app/ml/ocr/handwriting.py` TODO — because it requires a
fine-tuned checkpoint this scaffold does not ship with; wiring the
printed-text path first lets the rest of the pipeline (digitization,
classification) be built and tested end-to-end sooner.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import pytesseract
from pytesseract import Output

# `[EVIDENCE]` §7.2 point 3 — real machines print e.g. "25 mm/s 10 mm/mV
# ~0.5-40Hz". Never assume a fixed calibration; always OCR this string and
# feed it into the digitization step (§7.3) as a cross-check.
_CALIBRATION_PATTERN = re.compile(
    r"(?P<speed>\d{1,3})\s*mm\s*/\s*s.*?(?P<gain>\d{1,3})\s*mm\s*/\s*mV(?:.*?(?P<lo>[\d.]+)\s*[-–~]\s*(?P<hi>\d{1,4})\s*Hz)?",
    re.IGNORECASE,
)

_HEART_RATE_PATTERN = re.compile(r"(?:HR|Heart\s*Rate)[:\s]*([\d]{2,3})", re.IGNORECASE)
_BP_PATTERN = re.compile(r"\b(\d{2,3})\s*/\s*(\d{2,3})\b")


@dataclass
class ExtractedFieldResult:
    field_name: str
    field_value: str
    confidence: float  # 0-1


def _tesseract_confidence(data: dict, matched_words: list[str]) -> float:
    """Average Tesseract per-word confidence for the tokens that produced
    a match, normalized to 0-1. Falls back to a conservative default if
    the words can't be located in the OCR token stream."""
    confidences = []
    for word, conf in zip(data.get("text", []), data.get("conf", [])):
        if word.strip() and word.strip() in matched_words and str(conf) not in ("-1",):
            try:
                confidences.append(float(conf))
            except ValueError:
                continue
    if not confidences:
        return 0.75  # conservative default when word-level confidence can't be resolved
    return round(min(sum(confidences) / len(confidences) / 100.0, 1.0), 3)


def extract_header_fields(gray_image: np.ndarray) -> list[ExtractedFieldResult]:
    """
    Run Tesseract over the header/metadata region and parse structured
    fields (§7.2 points 1-3). Callers pass the *already preprocessed*
    grayscale header-region crop; region detection (separating header from
    waveform) is a TODO — this scaffold OCRs the whole image, which is
    adequate for the printed-header fixture layout used in tests.
    """
    raw_text = pytesseract.image_to_string(gray_image)
    data = pytesseract.image_to_data(gray_image, output_type=Output.DICT)

    results: list[ExtractedFieldResult] = []

    cal_match = _CALIBRATION_PATTERN.search(raw_text)
    if cal_match:
        cal_string = cal_match.group(0)
        results.append(
            ExtractedFieldResult(
                field_name="calibration_string",
                field_value=cal_string.strip(),
                confidence=_tesseract_confidence(data, cal_string.split()),
            )
        )
        results.append(
            ExtractedFieldResult(
                field_name="paper_speed_mm_per_s",
                field_value=cal_match.group("speed"),
                confidence=_tesseract_confidence(data, [cal_match.group("speed")]),
            )
        )
        results.append(
            ExtractedFieldResult(
                field_name="gain_mm_per_mV",
                field_value=cal_match.group("gain"),
                confidence=_tesseract_confidence(data, [cal_match.group("gain")]),
            )
        )

    hr_match = _HEART_RATE_PATTERN.search(raw_text)
    if hr_match:
        results.append(
            ExtractedFieldResult(
                field_name="heart_rate_bpm",
                field_value=hr_match.group(1),
                confidence=_tesseract_confidence(data, [hr_match.group(1)]),
            )
        )

    bp_match = _BP_PATTERN.search(raw_text)
    if bp_match:
        results.append(
            ExtractedFieldResult(
                field_name="blood_pressure",
                field_value=f"{bp_match.group(1)}/{bp_match.group(2)}",
                confidence=_tesseract_confidence(data, [bp_match.group(1), bp_match.group(2)]),
            )
        )

    return results
