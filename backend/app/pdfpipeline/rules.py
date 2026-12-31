"""Transparent keyword/pattern page classifier (baseline).

Pure function of OCR/embedded text + a few visual features. It records the
*names* of matched signals (never the text itself) so every decision is
explainable and PHI never reaches the manifest.

The score is a heuristic evidence ratio, NOT a calibrated probability.
A visual classifier (EfficientNet-B0 etc.) may later replace/augment this,
but only after it is trained and evaluated on labelled pages.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.schema import CtmtSubtype, PageType

# ---- evidence tables: (signal name, regex, weight) -------------------------
_I = re.IGNORECASE

_OTHER_SIGNALS = [
    ("x_ray", r"X-?\s?RAY|RADIOLOG", 3.0),
    ("chest_pa", r"CHEST\s+PA|CHEST\s+P\.?A", 2.0),
    ("lab_panel", r"HAEMO(GRAM|GLOBIN)|HEMOGLOBIN|\bCBC\b|LIPID\s+PROFILE|BLOOD\s+SUGAR|HBA1C|CREATININE|THYROID", 3.0),
    ("imaging_other", r"ULTRASOUND|\bUSG\b|\bMRI\b|CT\s+SCAN|HISTOPATH|BIOPSY", 3.0),
    ("urine_stool", r"\bURINE\b|\bSTOOL\b", 2.0),
    (
        "insurance_form",
        r"PROPOSAL\s+NO|LIFE\s+TO\s+BE\s+ASSURED|REPORTS\s+ENCLOSED|MEDICAL\s+EXAMINER|DECLARATION\s+FORMAT|POLICY\s+NO",
        3.5,
    ),
]

_CTMT_SIGNALS = [
    ("treadmill_term", r"TREADMILL|\bC?TMT\b|STRESS\s+TEST|EXERCISE\s+TEST", 2.0),
    ("bruce_protocol", r"\bBRUCE\b|PROTOCOL", 1.5),
    ("stage_word", r"\bSTAGE\b", 1.5),
    ("phase_supine", r"SUPINE", 2.0),
    ("phase_standing", r"STANDING", 2.0),
    ("phase_hypervent", r"HYPERV|\bHV\b", 2.0),
    ("phase_peak", r"PEAK\s*-?\s*EX|MAX\s*EX", 2.0),
    ("phase_post_ex", r"POST\s*-?\s*EX", 2.0),
    ("phase_recovery", r"RECOVER", 2.0),
    ("median", r"MEDIAN", 2.0),
    ("target_hr", r"\bMPHR\b|TARGET\s+H\.?R|TRGT\s+HR|\bMETS?\b", 1.0),
    ("st_terms", r"ST\s+(LEVEL|SLOPE|DEV)", 1.0),
]

_ECG_SIGNALS = [
    ("ecg_word", r"\bE\.?C\.?G\b|\bEKG\b|ELECTROCARDIO", 2.0),
    ("calibration", r"\d+\s*mm\s*/\s*s|mm\s*/\s*mV", 1.5),
    ("limb_leads", r"\baV[RLF]\b", 1.0),
    ("intervals", r"\bQRS\b|\bQT\b|\bPR\b|\bQTc\b", 1.0),
    ("rate_label", r"\bRATE\b|\bBPM\b", 1.0),
    ("speed_filter", r"\bSPEED\b|\bFILTER\b", 0.5),
]

# Sub-type cues
_SUMMARY_CUES = [
    ("summary_word", r"SUMMARY", 2.0),
    ("table_cols", r"\bRPP\b|\bB\.?P\.?\b|\bMETS?\b", 1.0),
]
_ST_TABLE_CUES = [
    ("average_word", r"\bAVERAGE\b", 2.0),
    ("st_summary", r"ST\s+SUMMARY|ST\s+(LEVEL|SLOPE|DEV)", 2.0),
]

# ---- phase detection --------------------------------------------------------
# "Recovery(1:00)" / "Stage 3 (3:00)" use mm:ss elapsed time, not an ordinal:
# the negative lookahead refuses to read the minutes as an ordinal.
_STAGE_ORD = re.compile(r"\bSTAGE[\s:\-]*\(?\s*(\d)\s*\)?(?!\s*:\s*\d)", _I)
_RECOV_ORD = re.compile(r"\bRECOVERY[\s:\-]*\(?\s*(\d)\s*\)?(?!\s*:\s*\d)", _I)
_RECOV_TIME = re.compile(r"\bRECOVERY\s*\(?\s*(\d{1,2})\s*:\s*(\d{2})", _I)
_NAMED_PHASES = [
    ("supine", re.compile(r"SUPINE", _I), 1),
    ("standing", re.compile(r"STANDING", _I), 2),
    ("hypervent", re.compile(r"HYPERV|\bHV\b", _I), 3),
    ("peak_exercise", re.compile(r"PEAK\s*-?\s*EX|MAX\s*EX", _I), 30),
    ("post_exercise", re.compile(r"POST\s*-?\s*EX", _I), 31),
]


def phase_order(name: str) -> int | None:
    if name in {n for n, _, _ in _NAMED_PHASES}:
        return {n: o for n, _, o in _NAMED_PHASES}[name]
    if name.startswith("stage_"):
        return 10 + int(name.split("_")[1])
    if name == "recovery":
        return 100
    if name.startswith("recovery_t"):          # timed recovery, e.g. Recovery(2:00) -> recovery_t120 -> 220
        return 100 + int(name[len("recovery_t"):])
    if name.startswith("recovery_"):          # ordinal recovery in minutes: recovery_1 = 60s -> 160, recovery_4 = 240s -> 340
        return 100 + int(name.split("_")[1]) * 60
    return None


def detect_phases(text: str) -> set[str]:
    found: set[str] = set()
    for name, rx, _ in _NAMED_PHASES:
        if rx.search(text):
            found.add(name)
    for m in _STAGE_ORD.finditer(text):
        if m.group(1) != "0":
            found.add(f"stage_{m.group(1)}")
    for m in _RECOV_ORD.finditer(text):
        if m.group(1) != "0":
            found.add(f"recovery_{m.group(1)}")
    for m in _RECOV_TIME.finditer(text):
        found.add(f"recovery_t{int(m.group(1)) * 60 + int(m.group(2))}")
    if re.search(r"RECOVER", text, _I) and not any(f.startswith("recovery_") for f in found):
        found.add("recovery")
    return found


@dataclass
class Classification:
    page_type: PageType
    ctmt_subtype: CtmtSubtype | None = None
    phase_name: str | None = None
    score: float = 0.0
    signals: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)


def _evidence(text: str, table: list[tuple[str, str, float]]) -> tuple[float, list[str]]:
    total, names = 0.0, []
    for name, pattern, weight in table:
        if re.search(pattern, text, _I):
            total += weight
            names.append(name)
    return total, names


def _ratio(e: float) -> float:
    return round(e / (e + 2.0), 3)  # 2 evidence points -> 0.5, 6 -> 0.75


def classify_text(text: str, cfg: PipelineConfig, *, is_blank: bool = False) -> Classification:
    if is_blank:
        return Classification(PageType.other, score=0.9, signals=["blank_page"])

    other_e, other_s = _evidence(text, _OTHER_SIGNALS)
    ctmt_e, ctmt_s = _evidence(text, _CTMT_SIGNALS)
    ecg_e, ecg_s = _evidence(text, _ECG_SIGNALS)

    # An unrelated report wins only when it clearly out-scores cardiac evidence.
    if other_e >= 3.0 and other_e > max(ctmt_e, ecg_e):
        return Classification(PageType.other, score=_ratio(other_e), signals=other_s)

    # CTMT before ECG: stage-capture pages also print ECG calibration/lead labels,
    # which must not turn them into "resting ECG" pages.
    if ctmt_e >= 3.0 and ctmt_e >= ecg_e * 0.6 or ctmt_e >= 4.0:
        sub_sum, sum_s = _evidence(text, _SUMMARY_CUES)
        sub_st, st_s = _evidence(text, _ST_TABLE_CUES)
        has_median = "median" in ctmt_s
        phases = detect_phases(text)
        if len(phases) >= 4:
            # A single-stage capture never names four different phases; a table does.
            subtype = CtmtSubtype.summary_table
        elif has_median or (len(phases) >= 1 and not sub_sum >= 2.0 and not sub_st >= 2.0):
            subtype = CtmtSubtype.stage_capture
        elif sub_sum >= 2.0 and sub_sum >= sub_st:
            subtype = CtmtSubtype.summary_table
        elif sub_st >= 2.0:
            subtype = CtmtSubtype.st_table_or_average
        else:
            subtype = CtmtSubtype.unspecified

        reasons: list[str] = []
        phase_name: str | None = None
        if subtype == CtmtSubtype.stage_capture:
            if len(phases) == 1:
                phase_name = next(iter(phases))
            elif len(phases) > 1:
                reasons.append("multiple_phase_labels")
            else:
                reasons.append("phase_label_not_found")
        # conflict with unrelated-report evidence -> do not trust
        if other_e >= 2.0:
            reasons.append("conflicting_non_cardiac_signals")
        wf_signals = [f"ecg_wf:{s}" for s in ecg_s if s in ("calibration", "limb_leads", "intervals")]
        return Classification(
            PageType.ctmt, subtype, phase_name, _ratio(ctmt_e),
            ctmt_s + [f"sub:{subtype.value}"] + (["phase:" + phase_name] if phase_name else []) + wf_signals, reasons,
        )

    if ecg_e >= 2.5 and ctmt_e < 3.0:
        return Classification(PageType.ecg, score=_ratio(ecg_e), signals=ecg_s)

    # Weak / conflicting evidence: never guess.
    weak = sorted({*ctmt_s, *ecg_s, *other_s})
    return Classification(PageType.uncertain, score=0.0, signals=weak, review_reasons=["insufficient_text_evidence"])


def is_waveform_bearing_ctmt_signals(signals: list[str] | tuple[str, ...]) -> bool:
    """Return True only when a CTMT stage-capture page carries positive waveform/calibration evidence."""
    sig_set = set(signals or ())
    if "sub:stage_capture" not in sig_set:
        return False
    return bool({"ecg_wf:calibration", "ecg_wf:limb_leads"} & sig_set)
