"""Pure (ORM-free, string-based) decisions that turn many per-page tasks into ONE reviewable report per upload.

Why this exists: the per-document Celery chain used to create a DraftReport per *page*, so a 13-page PDF produced 13
pending reports, and a document whose task exhausted its retries stayed "in flight" forever (nothing set `failed`).
Everything here is deterministic and testable without a database. Statuses are the string values of
`UploadDocumentStatus` / `PdfProcessingStatus` / `DraftReportStatus` (a test keeps them in sync with enums.py).

SAFETY: nothing here can approve a report. A generated draft is always `pending_review`; only the review service
(hard gate, spec 8.3) may change that. Narratives contain counts only (no OCR text, identifiers or diagnostic words).
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

# ----- per-document statuses (spec 8.1) ---------------------------------------------------------------------------------
DOC_IN_FLIGHT = frozenset({"uploaded", "preprocessing", "preprocessed", "ocr_in_progress", "ocr_done", "digitizing",
                           "digitized", "classifying", "classified"})
DOC_READY = frozenset({"generating_report"})        # finished the per-document chain; waits for the upload-level report
DOC_REPORTED = frozenset({"pending_review", "approved", "edited_and_approved", "rejected_review", "pushed_to_emr"})
DOC_REJECTED = frozenset({"rejected"})              # refused at preprocessing (e.g. unreadable page)
DOC_FAILED = frozenset({"failed"})
ALL_DOC_STATUSES = DOC_IN_FLIGHT | DOC_READY | DOC_REPORTED | DOC_REJECTED | DOC_FAILED

JOB_ACTIVE = frozenset({"queued", "processing"})
JOB_TERMINAL = frozenset({"completed", "failed", "rejected"})

# Conditions that make a human look harder (spec 8.2). All are data-quality/ambiguity conditions.
REASON_TEXT = {
    "pages_held_for_review": "Some pages were held back from analysis and need human review.",
    "uncertain_pages": "Some pages could not be classified with enough evidence.",
    "page_processing_error": "Some pages failed during page analysis.",
    "documents_failed": "Some forwarded pages failed during processing and were not analysed.",
    "documents_rejected": "Some pages were rejected as unreadable at preprocessing.",
    "pdf_job_failed": "At least one PDF failed processing.",
    "pdf_job_rejected": "At least one PDF was rejected (damaged, protected or over the page limit).",
    "no_ecg_pages_detected": "No ECG page was detected (provisional: the page classifier has low ECG recall).",
    "no_ctmt_pages_detected": "No CTMT page was detected.",
    "stage_order_unverified": "CTMT stage order is based on page order, not verified phase labels.",
    "stage_order_differs_from_page_order": "CTMT stage phases are not in page order.",
    "duplicate_phase_labels": "Two or more pages carry the same CTMT phase label.",
    "ecg_between_stage_captures": "A page classified as ECG sits between CTMT stage captures.",
}
_MANIFEST_FLAG_REASONS = ("no_ecg_pages_detected", "no_ctmt_pages_detected", "stage_order_unverified",
                          "stage_order_differs_from_page_order", "duplicate_phase_labels", "ecg_between_stage_captures")
# Shown to every reviewer; NOT triage flags (they would be true for every draft and carry no information).
NOTICES = ("clinical_predictions_disabled", "templated_narrative_not_llm")
TEMPLATE_LABEL = "[Templated draft - not LLM-generated. No automated clinical findings: clinical predictions are disabled.]"


def barrier_open(doc_statuses: Sequence[str], job_statuses: Sequence[str]) -> bool:
    """True when nothing for this upload is still queued or running."""
    if not doc_statuses and not job_statuses:
        return False                                  # nothing registered yet: do not decide anything
    if any(s in JOB_ACTIVE for s in job_statuses):
        return False                                  # a PDF is still being split into pages
    return not any(s in DOC_IN_FLIGHT for s in doc_statuses)


def should_create_draft(doc_statuses: Sequence[str], job_statuses: Sequence[str], draft_exists: bool) -> bool:
    """Create exactly one draft, once everything settled and at least one page completed the chain."""
    if draft_exists or not barrier_open(doc_statuses, job_statuses):
        return False
    return any(s in DOC_READY for s in doc_statuses)


def overall_state(doc_statuses: Sequence[str], job_statuses: Sequence[str], draft_status: str | None) -> str:
    """Single user-facing state for an upload."""
    if draft_status == "pending_review":
        return "awaiting_clinician_review"
    if draft_status in ("approved", "edited_and_approved"):
        return "approved"
    if draft_status == "rejected":
        return "rejected_by_clinician"
    if not doc_statuses and not job_statuses:
        return "queued"
    if not barrier_open(doc_statuses, job_statuses):
        if job_statuses and all(s == "queued" for s in job_statuses) and not doc_statuses:
            return "queued"
        return "processing"
    # settled, no draft
    if any(s in DOC_READY for s in doc_statuses):
        return "processing"                            # finalizer has not run yet (draft is about to be created)
    if job_statuses and all(s == "rejected" for s in job_statuses):
        return "rejected"
    if job_statuses and all(s in ("failed", "rejected") for s in job_statuses):
        return "failed"
    return "no_reviewable_content"


@dataclass(frozen=True)
class UploadFacts:
    pages_total: int = 0
    pages_ecg: int = 0
    pages_ctmt: int = 0
    pages_other: int = 0
    pages_uncertain: int = 0
    pages_failed: int = 0
    pages_held: int = 0
    pages_review_required: int = 0
    ctmt_stage_pages: int = 0
    docs_ready: int = 0
    docs_failed: int = 0
    docs_rejected: int = 0
    jobs_failed: int = 0
    jobs_rejected: int = 0
    manifest_flags: tuple[str, ...] = field(default_factory=tuple)


def aggregate_pages(pages: Iterable[dict]) -> dict[str, int]:
    """Count manifest page rows (dicts with page_type / extraction_status / review_status / ctmt_subtype)."""
    c: Counter = Counter()
    for p in pages:
        c["total"] += 1
        c[f"type:{p['page_type']}"] += 1
        c[f"route:{p['extraction_status']}"] += 1
        if p["review_status"] == "required":
            c["review_required"] += 1
        if p["page_type"] == "ctmt" and p.get("ctmt_subtype") == "stage_capture":
            c["stage"] += 1
    return dict(c)


def build_facts(page_counts: dict[str, int], doc_statuses: Sequence[str], job_statuses: Sequence[str],
                manifest_flags: Iterable[str]) -> UploadFacts:
    return UploadFacts(
        pages_total=page_counts.get("total", 0), pages_ecg=page_counts.get("type:ecg", 0), pages_ctmt=page_counts.get("type:ctmt", 0),
        pages_other=page_counts.get("type:other", 0), pages_uncertain=page_counts.get("type:uncertain", 0),
        pages_failed=page_counts.get("route:failed", 0), pages_held=page_counts.get("route:held_for_review", 0),
        pages_review_required=page_counts.get("review_required", 0), ctmt_stage_pages=page_counts.get("stage", 0),
        docs_ready=sum(s in DOC_READY | DOC_REPORTED for s in doc_statuses), docs_failed=sum(s in DOC_FAILED for s in doc_statuses),
        docs_rejected=sum(s in DOC_REJECTED for s in doc_statuses), jobs_failed=sum(s == "failed" for s in job_statuses),
        jobs_rejected=sum(s == "rejected" for s in job_statuses), manifest_flags=tuple(sorted(set(manifest_flags))),
    )


def review_reasons(f: UploadFacts) -> list[str]:
    """Reason codes that force `requires_manual_review` (spec 8.2). Empty list == no data-quality concern detected."""
    r: list[str] = []
    if f.pages_held:
        r.append("pages_held_for_review")
    if f.pages_uncertain:
        r.append("uncertain_pages")
    if f.pages_failed:
        r.append("page_processing_error")
    if f.docs_failed:
        r.append("documents_failed")
    if f.docs_rejected:
        r.append("documents_rejected")
    if f.jobs_failed:
        r.append("pdf_job_failed")
    if f.jobs_rejected:
        r.append("pdf_job_rejected")
    r += [x for x in _MANIFEST_FLAG_REASONS if x in f.manifest_flags]
    return r


@dataclass(frozen=True)
class PrintedEcgSummary:
    page_number: int
    fields: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class EcgExtractionSummary:
    page_number: int
    layout_type: str
    calibration_state: str
    extraction_status: str
    leads_total: int
    leads_extracted: int


@dataclass(frozen=True)
class CtmtMeasurementSummary:
    scope: str
    phase: str
    field_name: str
    value_text: str | None = None
    numeric_value: float | None = None
    systolic: float | None = None
    diastolic: float | None = None
    unit: str | None = None
    source_page: int | None = None
    status: str = "extracted"


@dataclass(frozen=True)
class CtmtExtractionSummary:
    template_name: str
    extraction_status: str
    measurements: tuple[CtmtMeasurementSummary, ...] = ()


@dataclass(frozen=True)
class NarrativeEvidence:
    printed_ecg: tuple[PrintedEcgSummary, ...] = ()
    ecg_extractions: tuple[EcgExtractionSummary, ...] = ()
    ctmt_extractions: tuple[CtmtExtractionSummary, ...] = ()


_PRINTED_ECG_LABELS: tuple[tuple[str, str, str], ...] = (
    ("heart_rate_bpm", "HR", "bpm"),
    ("pr_ms", "PR", "ms"),
    ("qrs_ms", "QRS", "ms"),
    ("qt_ms", "QT", "ms"),
    ("qtc_ms", "QTc", "ms"),
    ("paper_speed_mm_per_s", "Paper speed", "mm/s"),
    ("gain_mm_per_mV", "Gain", "mm/mV"),
)


def _format_num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def _format_ctmt_measurement(m: CtmtMeasurementSummary) -> str:
    label = m.field_name.replace("_", " ")
    page_ref = f" [p.{m.source_page}]" if m.source_page is not None else ""
    if m.status == "missing":
        return f"{label}: missing"
    if m.status == "not_applicable":
        return f"{label}: not applicable"
    if m.status == "ambiguous":
        return f"{label}: ambiguous (verification required){page_ref}"
    if m.status == "unreadable":
        return f"{label}: unreadable{page_ref}"
    if m.value_text is not None and m.value_text.strip() != "":
        val = m.value_text.strip()
    elif m.systolic is not None and m.diastolic is not None:
        val = f"{_format_num(m.systolic)}/{_format_num(m.diastolic)}"
    elif m.numeric_value is not None:
        val = _format_num(m.numeric_value)
    else:
        return f"{label}: missing"
    unit_suffix = f" {m.unit}" if m.unit else ""
    return f"{label}: {val}{unit_suffix}{page_ref}"


def _compose_evidence_lines(evidence: NarrativeEvidence) -> list[str]:
    lines: list[str] = []

    if evidence.printed_ecg or evidence.ecg_extractions:
        lines.append("ECG extracted summary:")
        for pe in sorted(evidence.printed_ecg, key=lambda x: x.page_number):
            field_map = dict(pe.fields)
            parts = [
                f"{label} {_format_num(field_map[key])} {unit}"
                for key, label, unit in _PRINTED_ECG_LABELS
                if key in field_map
            ]
            if parts:
                lines.append(f"- Printed ECG (page {pe.page_number}): {', '.join(parts)}")
        for ecg in sorted(evidence.ecg_extractions, key=lambda x: x.page_number):
            lines.append(
                f"- Digitized ECG (page {ecg.page_number}): layout={ecg.layout_type}, "
                f"calibration={ecg.calibration_state}, status={ecg.extraction_status}, "
                f"leads={ecg.leads_extracted}/{ecg.leads_total} extracted"
            )
    else:
        lines.append("ECG extracted summary: none extracted.")

    if evidence.ctmt_extractions:
        lines.append("CTMT extracted summary:")
        for ctmt in evidence.ctmt_extractions:
            lines.append(f"- Template {ctmt.template_name} (status={ctmt.extraction_status}):")
            summary_meas = sorted(
                (m for m in ctmt.measurements if m.scope == "summary"),
                key=lambda m: m.field_name,
            )
            if summary_meas:
                lines.append("  Summary: " + "; ".join(_format_ctmt_measurement(m) for m in summary_meas))
            phases: dict[str, list[CtmtMeasurementSummary]] = {}
            for m in ctmt.measurements:
                if m.scope == "stage":
                    phases.setdefault(m.phase or "unspecified", []).append(m)
            for phase_name in sorted(phases):
                stage_items = sorted(phases[phase_name], key=lambda m: m.field_name)
                lines.append(f"  Stage {phase_name}: " + "; ".join(_format_ctmt_measurement(m) for m in stage_items))
            if not summary_meas and not phases:
                lines.append("  No CTMT measurements extracted.")
    else:
        lines.append("CTMT extracted summary: none extracted.")

    return lines


def compose_narrative(
    f: UploadFacts,
    reasons: Sequence[str],
    evidence: NarrativeEvidence | None = None,
) -> str:
    """Deterministic, non-diagnostic template. Never states a finding, a normal/abnormal result, or advice."""
    lines = [TEMPLATE_LABEL,
             f"Pages analysed: {f.pages_total} ({f.pages_ecg} ECG, {f.pages_ctmt} CTMT, {f.pages_other} unrelated, "
             f"{f.pages_uncertain} uncertain). {f.pages_review_required} page(s) need human review.",
             f"CTMT stage pages detected: {f.ctmt_stage_pages}."]
    if evidence is not None:
        lines.extend(_compose_evidence_lines(evidence))
    if reasons:
        lines.append("Items needing attention:")
        lines += [f"- {REASON_TEXT.get(x, x)}" for x in reasons]
    lines.append("A qualified clinician must review the original pages before this draft is used for anything.")
    return "\n".join(lines)
