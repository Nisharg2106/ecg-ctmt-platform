"""Group classified pages, order CTMT stages, and run document-level sanity checks."""
from __future__ import annotations

from typing import Any

from app.pdfpipeline.schema import CtmtSubtype, PageRecord, PageType, ReviewStatus


def _add_review(rec: PageRecord, reason: str) -> None:
    if reason not in rec.review_reasons:
        rec.review_reasons.append(reason)
    rec.review_status = ReviewStatus.required


def build_groups(pages: list[PageRecord]) -> tuple[dict[str, Any], list[str]]:
    flags: list[str] = []
    ecg = [p for p in pages if p.page_type == PageType.ecg]
    ctmt = [p for p in pages if p.page_type == PageType.ctmt]
    stage = [p for p in ctmt if p.ctmt_subtype == CtmtSubtype.stage_capture]
    summary = [p for p in ctmt if p.ctmt_subtype == CtmtSubtype.summary_table]
    st_tbl = [p for p in ctmt if p.ctmt_subtype == CtmtSubtype.st_table_or_average]

    # Context check: a lone "ECG" page sandwiched between stage captures is more
    # likely a mis-read stage page than a resting ECG. Flag, don't re-label.
    stage_nums = {p.page_number for p in stage}
    for p in ecg:
        if (p.page_number - 1) in stage_nums and (p.page_number + 1) in stage_nums:
            _add_review(p, "ecg_between_stage_captures")
            flags.append("ecg_between_stage_captures")

    labelled = [p for p in stage if p.phase_order is not None]
    if not stage:
        order_source = "none"
        ordered = []
    elif len(labelled) == len(stage) and len({p.phase_name for p in labelled}) == len(labelled):
        order_source = "phase_labels"
        ordered = sorted(stage, key=lambda p: p.phase_order)  # type: ignore[arg-type,return-value]
        if [p.page_number for p in ordered] != sorted(p.page_number for p in stage):
            flags.append("stage_order_differs_from_page_order")
            for p in ordered:
                _add_review(p, "stage_order_differs_from_page_order")
    else:
        order_source = "page_order"
        ordered = sorted(stage, key=lambda p: p.page_number)
        flags.append("stage_order_unverified")
        names = [p.phase_name for p in labelled]
        if len(names) != len(set(names)):
            flags.append("duplicate_phase_labels")

    if not ecg:
        flags.append("no_ecg_pages_detected")
    if not ctmt:
        flags.append("no_ctmt_pages_detected")
    if stage and not summary:
        flags.append("no_ctmt_summary_table_detected")

    groups = {
        "ecg_pages": [p.page_number for p in ecg],
        "ctmt_summary_pages": [p.page_number for p in summary],
        "ctmt_st_table_pages": [p.page_number for p in st_tbl],
        "ctmt_stage_pages": [
            {"page": p.page_number, "phase": p.phase_name, "phase_order": p.phase_order} for p in ordered
        ],
        "ctmt_stage_order_source": order_source,
        "ctmt_stage_count": len(stage),
        "other_pages": [p.page_number for p in pages if p.page_type == PageType.other],
        "uncertain_pages": [p.page_number for p in pages if p.page_type == PageType.uncertain],
    }
    return groups, sorted(set(flags))
