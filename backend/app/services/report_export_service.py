"""Snapshot-bound approved report export service (DEF-03).

Exports ONLY clinician-approved reports (`approved` or `edited_and_approved`)
and binds strictly to the approved `stage_b_extraction_ids` and
`stage_c_extraction_ids` snapshot rather than mutable `is_current` rows.
"""
from __future__ import annotations

import io
import textwrap
import uuid
from typing import Any

from fastapi import HTTPException, status
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.enums import DraftReportStatus
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport, ReviewActionRecord
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
)
from app.models.uploads import Upload


async def fetch_approved_draft_for_export(
    db: AsyncSession,
    draft_report_id: uuid.UUID,
) -> DraftReport:
    """Fetch a DraftReport only if it is approved; 404 if missing, 409 if unapproved."""
    approved_row = (
        await db.execute(
            select(DraftReport).where(
                DraftReport.id == draft_report_id,
                DraftReport.status.in_([DraftReportStatus.approved, DraftReportStatus.edited_and_approved]),
            )
        )
    ).scalar_one_or_none()
    if approved_row is not None:
        return approved_row

    exists = (
        await db.execute(select(DraftReport.id).where(DraftReport.id == draft_report_id))
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft report not found")
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Draft report is not approved; only clinician-approved reports can be exported.",
    )


async def build_approved_report_export(
    db: AsyncSession,
    draft: DraftReport,
) -> dict[str, Any]:
    """Assemble the exact approved snapshot payload (handles legacy empty snapshots safely)."""
    upload = (
        await db.execute(select(Upload).where(Upload.id == draft.upload_id))
    ).scalar_one_or_none()

    actions = list(
        (
            await db.execute(
                select(ReviewActionRecord)
                .where(ReviewActionRecord.draft_report_id == draft.id)
                .order_by(ReviewActionRecord.timestamp.asc())
            )
        )
        .scalars()
        .all()
    )

    jobs = list(
        (
            await db.execute(
                select(PdfProcessingJob)
                .where(PdfProcessingJob.upload_id == draft.upload_id)
                .order_by(PdfProcessingJob.file_index.asc())
            )
        )
        .scalars()
        .all()
    )
    job_ids = [j.id for j in jobs]
    pages = (
        list(
            (
                await db.execute(
                    select(PdfManifestPage)
                    .where(PdfManifestPage.job_id.in_(job_ids))
                    .order_by(PdfManifestPage.page_number.asc())
                )
            )
            .scalars()
            .all()
        )
        if job_ids
        else []
    )
    page_num_by_id = {p.id: p.page_number for p in pages}

    b_uuids = [uuid.UUID(str(x)) for x in (draft.stage_b_extraction_ids or [])]
    c_uuids = [uuid.UUID(str(x)) for x in (draft.stage_c_extraction_ids or [])]

    b_runs = (
        list(
            (
                await db.execute(
                    select(StageBEcgExtraction)
                    .where(StageBEcgExtraction.id.in_(b_uuids))
                    .order_by(StageBEcgExtraction.page_index.asc())
                )
            )
            .scalars()
            .all()
        )
        if b_uuids
        else []
    )
    b_leads = (
        list(
            (
                await db.execute(
                    select(StageBEcgLead)
                    .where(StageBEcgLead.extraction_id.in_([b.id for b in b_runs]))
                    .order_by(StageBEcgLead.lead_name.asc())
                )
            )
            .scalars()
            .all()
        )
        if b_runs
        else []
    )
    leads_by_b: dict[uuid.UUID, list[StageBEcgLead]] = {}
    for ld in b_leads:
        leads_by_b.setdefault(ld.extraction_id, []).append(ld)

    c_runs = (
        list(
            (
                await db.execute(
                    select(StageCCtmtExtraction)
                    .where(StageCCtmtExtraction.id.in_(c_uuids))
                    .order_by(StageCCtmtExtraction.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        if c_uuids
        else []
    )
    c_meas = (
        list(
            (
                await db.execute(
                    select(StageCCtmtMeasurement)
                    .where(StageCCtmtMeasurement.extraction_id.in_([c.id for c in c_runs]))
                    .order_by(
                        StageCCtmtMeasurement.scope.asc(),
                        StageCCtmtMeasurement.phase.asc(),
                        StageCCtmtMeasurement.field_name.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        if c_runs
        else []
    )
    meas_by_c: dict[uuid.UUID, list[StageCCtmtMeasurement]] = {}
    for m in c_meas:
        meas_by_c.setdefault(m.extraction_id, []).append(m)

    printed_ecg_pages = [
        {
            "page_number": p.page_number,
            "source": "embedded" if getattr(p.text_source, "value", p.text_source) == "embedded" else "ocr",
            "fields": dict(p.printed_ecg),
        }
        for p in pages
        if p.printed_ecg
    ]

    return {
        "draft_report_id": str(draft.id),
        "upload_id": str(draft.upload_id),
        "hospital_reference_key": upload.hospital_reference_key if upload is not None else None,
        "status": draft.status.value if hasattr(draft.status, "value") else str(draft.status),
        "narrative_text": draft.narrative_text,
        "clinician_edits": draft.clinician_edits,
        "requires_manual_review": bool(draft.requires_manual_review),
        "extraction_snapshot_id": draft.extraction_snapshot_id,
        "stage_b_extraction_ids": [str(x) for x in (draft.stage_b_extraction_ids or [])],
        "stage_c_extraction_ids": [str(x) for x in (draft.stage_c_extraction_ids or [])],
        "created_at": draft.created_at.isoformat() if draft.created_at else None,
        "approved_by": str(draft.approved_by) if draft.approved_by else None,
        "approved_at": draft.approved_at.isoformat() if draft.approved_at else None,
        "clinical_predictions_enabled": get_settings().clinical_predictions_enabled,
        "review_actions": [
            {
                "action": a.action.value if hasattr(a.action, "value") else str(a.action),
                "reviewer_id": str(a.reviewer_id),
                "timestamp": a.timestamp.isoformat() if a.timestamp else None,
                "comment": a.comment,
            }
            for a in actions
        ],
        "printed_ecg_pages": printed_ecg_pages,
        "ecg_extractions": [
            {
                "extraction_id": str(b.id),
                "page_index": b.page_index,
                "page_number": page_num_by_id.get(b.pdf_manifest_page_id, b.page_index + 1),
                "layout_type": b.layout_type,
                "calibration_state": b.calibration_state,
                "paper_speed_mm_s": b.paper_speed_mm_s,
                "voltage_gain_mm_mv": b.voltage_gain_mm_mv,
                "extraction_status": b.extraction_status,
                "leads": [
                    {
                        "lead_name": ld.lead_name,
                        "status": ld.status,
                        "is_calibrated": ld.is_calibrated,
                        "sampling_rate_hz": ld.sampling_rate_hz,
                        "duration_s": ld.duration_s,
                        "signal_quality_snr": ld.signal_quality_snr,
                        "source_page_box": ld.source_page_box,
                    }
                    for ld in leads_by_b.get(b.id, [])
                ],
            }
            for b in b_runs
        ],
        "ctmt_extractions": [
            {
                "extraction_id": str(c.id),
                "template_name": c.template_name,
                "extraction_methods_used": list(c.extraction_methods_used or []),
                "extraction_status": c.extraction_status,
                "measurements": [
                    {
                        "scope": m.scope,
                        "phase": m.phase,
                        "field_name": m.field_name,
                        "value_text": m.value_text,
                        "numeric_value": m.numeric_value,
                        "systolic": m.systolic,
                        "diastolic": m.diastolic,
                        "unit": m.unit,
                        "status": m.status,
                        "source_page": m.source_page,
                        "source_region": list(m.source_region) if m.source_region is not None else None,
                        "extraction_method": m.extraction_method,
                    }
                    for m in meas_by_c.get(c.id, [])
                ],
            }
            for c in c_runs
        ],
    }


def _format_meas_value(m: dict[str, Any]) -> str:
    st = m.get("status")
    if st in ("missing", "not_applicable", "ambiguous", "unreadable"):
        return str(st)
    if m.get("value_text"):
        val = str(m["value_text"])
    elif m.get("systolic") is not None and m.get("diastolic") is not None:
        val = f"{m['systolic']}/{m['diastolic']}"
    elif m.get("numeric_value") is not None:
        val = str(m["numeric_value"])
    else:
        val = "—"
    unit = m.get("unit")
    return f"{val} {unit}" if unit else val


def render_approved_report_pdf(payload: dict[str, Any]) -> bytes:
    """Render a deterministic, multi-page PDF summary of an approved report."""
    lines: list[str] = [
        "ECG & CTMT APPROVED REPORT SUMMARY",
        "CLINICAL PREDICTIONS DISABLED — CLINICIAN-REVIEWED SUMMARY ONLY",
        "=" * 78,
        f"Report ID:       {payload.get('draft_report_id')}",
        f"Upload ID:       {payload.get('upload_id')}",
        f"Reference Key:   {payload.get('hospital_reference_key') or 'N/A'}",
        f"Status:          {payload.get('status')}",
        f"Snapshot ID:     {payload.get('extraction_snapshot_id') or 'legacy (none)'}",
        f"Approved By:     {payload.get('approved_by') or 'N/A'}",
        f"Approved At:     {payload.get('approved_at') or 'N/A'}",
        "",
        "APPROVED NARRATIVE",
        "-" * 78,
    ]
    for raw_line in (payload.get("narrative_text") or "").splitlines():
        wrapped = textwrap.wrap(raw_line, width=88) or [""]
        lines.extend(wrapped)

    lines.append("")
    lines.append("ECG EXTRACTIONS")
    lines.append("-" * 78)
    for pe in payload.get("printed_ecg_pages") or []:
        fields_str = ", ".join(f"{k}={v}" for k, v in sorted((pe.get("fields") or {}).items()))
        lines.extend(textwrap.wrap(f"Printed ECG (page {pe.get('page_number')}): {fields_str}", width=88))
    ecg_list = payload.get("ecg_extractions") or []
    if not ecg_list and not payload.get("printed_ecg_pages"):
        lines.append("No ECG extractions in approved snapshot.")
    for b in ecg_list:
        leads = b.get("leads") or []
        ok_leads = sum(1 for ld in leads if ld.get("status") in ("SUCCESS", "extracted"))
        lines.append(
            f"Page {b.get('page_number')}: layout={b.get('layout_type')}, "
            f"calibration={b.get('calibration_state')}, status={b.get('extraction_status')}, "
            f"leads={ok_leads}/{len(leads)}"
        )

    lines.append("")
    lines.append("CTMT EXTRACTIONS")
    lines.append("-" * 78)
    ctmt_list = payload.get("ctmt_extractions") or []
    if not ctmt_list:
        lines.append("No CTMT extractions in approved snapshot.")
    for c in ctmt_list:
        lines.append(f"Template: {c.get('template_name')} (status={c.get('extraction_status')})")
        for m in c.get("measurements") or []:
            phase_part = f"[{m['phase']}] " if m.get("phase") else ""
            page_part = f" [p.{m['source_page']}]" if m.get("source_page") is not None else ""
            reg_part = f" region={m['source_region']}" if m.get("source_region") is not None else ""
            row_txt = f"  - {m.get('scope')} {phase_part}{m.get('field_name')}: {_format_meas_value(m)}{page_part}{reg_part}"
            lines.extend(textwrap.wrap(row_txt, width=88))

    page_w, page_h = 1240, 1754  # 150 DPI A4
    margin_x, margin_y = 72, 72
    line_h = 26
    max_lines_per_page = (page_h - 2 * margin_y) // line_h
    font = ImageFont.load_default()

    pages_img: list[Image.Image] = []
    for start in range(0, max(1, len(lines)), max_lines_per_page):
        img = Image.new("RGB", (page_w, page_h), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        y = margin_y
        for line in lines[start : start + max_lines_per_page]:
            draw.text((margin_x, y), line, fill=(20, 24, 31), font=font)
            y += line_h
        pages_img.append(img)

    buf = io.BytesIO()
    pages_img[0].save(buf, format="PDF", save_all=True, append_images=pages_img[1:], resolution=150.0)
    return buf.getvalue()
