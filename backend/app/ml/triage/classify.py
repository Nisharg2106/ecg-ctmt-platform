"""
Document-type triage classifier — §7.0.

Per §7.0 point 1: "a small CNN or even a rule-based header/layout
heuristic is sufficient for Phase 1." This is the rule-based heuristic —
OCR the full page once, score it against keyword/pattern sets for each of
the four document types, and pick the best-scoring one. A CNN can later
replace `classify_document` without touching its call sites, since the
interface (raw grayscale image -> TriageResult) doesn't change.

Every decision returns a `matched_signals` list so the caller (and the
review UI, eventually) can see *why* a page was classified/rejected —
never a black-box "out_of_scope" with no explanation (§7.0 point 2 —
rejections must carry a specific reason).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pytesseract

from app.models.enums import DocumentType, PhaseName

# --- Keyword/pattern sets -----------------------------------------------

_CALIBRATION_STRING_PATTERN = re.compile(r"\d{1,3}\s*mm\s*/\s*s.*?\d{1,3}\s*mm\s*/\s*mV", re.IGNORECASE)

_LEAD_LABELS = ["I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"]
_LEAD_LABEL_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(lbl) for lbl in _LEAD_LABELS) + r")\b"
)

_ECG_KEYWORDS = [
    "ECG", "EKG", "ELECTROCARDIOGRAM", "RHYTHM STRIP", "SINUS RHYTHM", "12 LEAD ECG",
    "PRE TEST ECG",  # [EVIDENCE-2]: one vendor explicitly labels the resting ECG this way
]

_TMT_TABLE_KEYWORDS = [
    "STAGE", "SUPINE", "STANDING", "HYPERVENT", "PEAK EXERCISE", "TREADMILL",
    "BRUCE PROTOCOL", "EXERCISE DURATION", "METS", "RPP", "TARGET HEART RATE",
    "REASON FOR TERMINATION", "PROVOCABLE", "PVC",  # [EVIDENCE-2]: PVC column confirmed real
]

_MEDIAN_CAPTURE_KEYWORDS = [
    "MEDIAN", "LINKED MEDIAN", "ST DEVIATION", "ST-DEVIATION",
    # [EVIDENCE-2]: vendor-specific header terms seen across multiple real
    # median-capture layouts (RMS/AMMOL, Schiller CS-20, Schiller Spandan) —
    # these confirm the classifier needs multi-vendor keyword coverage, not
    # just one hospital's exact wording.
    "COMBINED MEDIANS", "TRGT HR", "ISO = R", "POST J", "BLC", "NOTCH",
    "ST LEVEL", "ST SLOPE",
]

_OUT_OF_SCOPE_KEYWORDS = [
    "X-RAY", "XRAY", "RADIOLOGY", "CHEST PA", "CBC", "HAEMOGRAM", "HEMOGRAM",
    "LIPID PROFILE", "BLOOD SUGAR", "USG", "ULTRASOUND", "MRI", "CT SCAN",
    "HISTOPATHOLOGY", "BIOPSY", "URINE", "STOOL",
]

_PHASE_NAME_ALIASES: dict[PhaseName, list[str]] = {
    PhaseName.supine: ["SUPINE", "PRETEST SUPINE"],
    PhaseName.standing: ["STANDING", "PRETEST STANDING"],
    PhaseName.hypervent: ["HYPERVENT", "HYPERVENTILATION", " HV "],  # [EVIDENCE-2]: "HV" abbreviation confirmed real
    PhaseName.peak_exercise: ["PEAK EXERCISE", "PEAK-EXERCISE", "MAX EXERCISE", "PEAKEX", "PEAK EX"],
}

# [EVIDENCE-2]: STAGE and RECOVERY ordinals are handled by regex, not
# substring aliases, because real vendor headers write them adjacent to
# punctuation in inconsistent ways — "Stage 1", "Stage:1", "BRUCE:Stage
# 1(3:00)", "Recovery(1)", "Recovery(1:00)", "Recovery : (00:03)". The
# last two are elapsed *time*, not an ordinal "recovery 1" — mistaking
# "Recovery(1:00)" for recovery_1 would be a silent misassignment (the
# real capture might be the 3rd or 4th recovery page). The regex below
# only accepts a bare ordinal digit NOT immediately followed by a
# colon+digits (which signals mm:ss elapsed time instead).
_STAGE_ORDINAL_PATTERN = re.compile(r"STAGE[\s:\-]*\(?\s*(\d)\s*\)?(?!\s*:\s*\d)")
_RECOVERY_ORDINAL_PATTERN = re.compile(r"RECOVERY[\s:\-]*\(?\s*(\d)\s*\)?(?!\s*:\s*\d)")

_STAGE_PHASES = {
    "1": PhaseName.stage_1, "2": PhaseName.stage_2, "3": PhaseName.stage_3, "4": PhaseName.stage_4,
}
_RECOVERY_PHASES = {
    "1": PhaseName.recovery_1, "2": PhaseName.recovery_2, "3": PhaseName.recovery_3,
    "4": PhaseName.recovery_4, "5": PhaseName.recovery_5, "6": PhaseName.recovery_6,
}

MIN_CONFIDENT_SCORE = 1  # at least one real signal required, else out_of_scope by default


@dataclass
class TriageResult:
    document_type: DocumentType
    phase_name: PhaseName | None
    confidence: float  # 0-1, heuristic — see note in classify_document
    matched_signals: list[str] = field(default_factory=list)
    rejection_reason: str | None = None


def _count_matches(text_upper: str, keywords: list[str]) -> list[str]:
    return [kw for kw in keywords if kw in text_upper]


def _detect_phase_name(text_upper: str) -> PhaseName | None:
    for phase, aliases in _PHASE_NAME_ALIASES.items():
        for alias in aliases:
            if alias in text_upper:
                return phase

    stage_match = _STAGE_ORDINAL_PATTERN.search(text_upper)
    if stage_match and stage_match.group(1) in _STAGE_PHASES:
        return _STAGE_PHASES[stage_match.group(1)]

    recovery_match = _RECOVERY_ORDINAL_PATTERN.search(text_upper)
    if recovery_match and recovery_match.group(1) in _RECOVERY_PHASES:
        return _RECOVERY_PHASES[recovery_match.group(1)]

    # [EVIDENCE-2]: bare "RECOVERY(5:12)" / "RECOVERY : (00:03)" style
    # elapsed-time labels carry no ordinal at all — correctly falls
    # through to None here (manual tagging), rather than being guessed.
    return None


def classify_document(gray_image: np.ndarray) -> TriageResult:
    """
    OCR the whole page once and score it against each document type's
    keyword/pattern set. Ties or near-zero signal fall through to
    `out_of_scope` — an unrecognized page must never be silently
    defaulted into a clinical category (§7.0 point 2/point 3).
    """
    raw_text = pytesseract.image_to_string(gray_image)
    text_upper = raw_text.upper()

    out_of_scope_hits = _count_matches(text_upper, _OUT_OF_SCOPE_KEYWORDS)
    ecg_hits = _count_matches(text_upper, _ECG_KEYWORDS)
    tmt_table_hits = _count_matches(text_upper, _TMT_TABLE_KEYWORDS)
    median_hits = _count_matches(text_upper, _MEDIAN_CAPTURE_KEYWORDS)
    lead_label_hits = _LEAD_LABEL_PATTERN.findall(raw_text)
    calibration_present = bool(_CALIBRATION_STRING_PATTERN.search(raw_text))
    phase = _detect_phase_name(text_upper)

    # tmt_stage_median_capture: a single phase name + multiple lead labels
    # (all 12 leads shown) + explicit "median"/"ST deviation" language, or
    # a grid+calibration string alongside a specific phase name (a rhythm
    # strip normally has no phase name at all).
    median_score = len(median_hits) * 2 + (1 if phase else 0) + (1 if len(set(lead_label_hits)) >= 6 else 0)

    # tmt_summary_table: multiple stage/phase keywords + no waveform grid
    # calibration string (it's a printed numeric table, not a trace).
    table_score = len(tmt_table_hits) - (1 if calibration_present else 0)

    # ecg_rhythm_strip: ECG keywords + calibration string + NO phase name
    # (a resting ECG is not tied to an exercise phase) + few/no lead labels
    # (a rhythm strip typically shows one or a few leads, not all 12).
    ecg_score = (
        len(ecg_hits) * 2
        + (1 if calibration_present else 0)
        - (2 if phase else 0)
        - (1 if len(set(lead_label_hits)) >= 6 else 0)
    )

    scores = {
        DocumentType.tmt_stage_median_capture: median_score,
        DocumentType.tmt_summary_table: table_score,
        DocumentType.ecg_rhythm_strip: ecg_score,
    }
    best_type, best_score = max(scores.items(), key=lambda kv: kv[1])

    if out_of_scope_hits and best_score < len(out_of_scope_hits):
        return TriageResult(
            document_type=DocumentType.out_of_scope,
            phase_name=None,
            confidence=min(0.6 + 0.1 * len(out_of_scope_hits), 0.95),
            matched_signals=out_of_scope_hits,
            rejection_reason=(
                "This appears to be an unrelated report "
                f"(matched: {', '.join(out_of_scope_hits[:3])}), not an ECG or CTMT report."
            ),
        )

    if best_score < MIN_CONFIDENT_SCORE:
        return TriageResult(
            document_type=DocumentType.out_of_scope,
            phase_name=None,
            confidence=0.5,
            matched_signals=[],
            rejection_reason="Could not identify this page as ECG or CTMT content.",
        )

    total_signal = sum(max(s, 0) for s in scores.values()) or 1
    confidence = round(min(max(best_score, 0) / total_signal, 0.98), 3)

    matched_signals = {
        DocumentType.tmt_stage_median_capture: median_hits + ([f"phase:{phase.value}"] if phase else []),
        DocumentType.tmt_summary_table: tmt_table_hits,
        DocumentType.ecg_rhythm_strip: ecg_hits,
    }[best_type]

    result_phase = phase if best_type == DocumentType.tmt_stage_median_capture else None
    return TriageResult(
        document_type=best_type,
        phase_name=result_phase,
        confidence=confidence,
        matched_signals=matched_signals,
        rejection_reason=None,
    )
