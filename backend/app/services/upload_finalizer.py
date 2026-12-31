"""Turn the per-page pipeline into ONE draft report per upload (Phase 6 integration).

Called when a page finishes its chain, when a page fails, and when a PDF job reaches a terminal state. It takes a row
lock on the upload so concurrent "last page" tasks serialise: the loser sees the draft and does nothing. The draft is
always created as `pending_review`; the clinician hard gate (review_service) remains the only way to approve anything.
No clinical prediction is read or written here.
"""
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models.draft_context import DraftReportContext
from app.models.enums import DraftReportStatus, UploadDocumentStatus
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
    StageDExtractionTask,
)
from app.models.uploads import Upload, UploadDocument
from app.orchestration import state
from app.services.audit_service import write_audit_log
from app.services.extraction_persistence import compute_extraction_snapshot_id

logger = get_logger(__name__)

# Legacy image uploads have no page manifest; map the triaged document type onto the same page classes.
_LEGACY_PAGE = {
    "ecg_rhythm_strip": ("ecg", None),
    "tmt_summary_table": ("ctmt", "summary_table"),
    "tmt_stage_median_capture": ("ctmt", "stage_capture"),
    "out_of_scope": ("other", None),
}


def _legacy_rows(docs: list[UploadDocument]) -> list[dict]:
    rows = []
    for d in docs:
        ptype, sub = _LEGACY_PAGE.get(d.document_type.value if d.document_type else "", ("uncertain", None))
        st = d.status.value
        route = "extracted" if st in state.DOC_READY | state.DOC_REPORTED else "failed" if st in state.DOC_FAILED else "skipped"
        rows.append({"page_type": ptype, "ctmt_subtype": sub, "extraction_status": route,
                     "review_status": "required" if ptype == "uncertain" else "not_required"})
    return rows


async def finalize_upload(db: AsyncSession, upload_id: uuid.UUID) -> uuid.UUID | None:
    """Create the upload's single draft report if (and only if) everything has settled. Returns its id, else None."""
    locked = (await db.execute(select(Upload.id).where(Upload.id == upload_id).with_for_update())).scalar_one_or_none()
    if locked is None:
        return None
    docs = list((await db.execute(select(UploadDocument).where(UploadDocument.upload_id == upload_id))).scalars().all())
    jobs = list((await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalars().all())
    stage_d_tasks = list(
        (await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))).scalars().all()
    )
    exists = (await db.execute(select(DraftReport.id).where(DraftReport.upload_id == upload_id).limit(1))).scalar_one_or_none()
    doc_statuses, job_statuses = [d.status.value for d in docs], [j.status.value for j in jobs]
    has_pending_stage_d = any(t.status == "pending" for t in stage_d_tasks)
    if has_pending_stage_d or not state.should_create_draft(doc_statuses, job_statuses, exists is not None):
        # Nothing was written: end the transaction to release the row lock. commit() (not rollback()) because this function
        # already owns the transaction (it commits on the success path) and rollback() would expire every ORM instance the
        # caller still holds, making their next attribute access fail with MissingGreenlet under asyncio.
        await db.commit()
        return None

    if jobs:
        manifest_rows = (await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id.in_([j.id for j in jobs])))).scalars().all()
        rows = [{"page_type": p.page_type.value, "ctmt_subtype": p.ctmt_subtype, "extraction_status": p.extraction_status.value,
                 "review_status": p.review_status.value} for p in manifest_rows]
    else:
        manifest_rows = []
        rows = _legacy_rows(docs)
    flags = {f for j in jobs for f in (j.document_flags or [])}
    facts = state.build_facts(state.aggregate_pages(rows), doc_statuses, job_statuses, flags)
    reasons = list(state.review_reasons(facts))

    stage_b_runs = list(
        (
            await db.execute(
                select(StageBEcgExtraction).where(
                    StageBEcgExtraction.upload_id == upload_id,
                    StageBEcgExtraction.is_current.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    stage_c_runs = list(
        (
            await db.execute(
                select(StageCCtmtExtraction).where(
                    StageCCtmtExtraction.upload_id == upload_id,
                    StageCCtmtExtraction.is_current.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    for t in stage_d_tasks:
        if t.status == "failed":
            reasons.append(f"{t.stage_kind}_extraction_failed")
    for sb in stage_b_runs:
        if sb.extraction_status != "extracted" or sb.review_required:
            reasons.append(f"stage_b_{sb.extraction_status}")
    for sc in stage_c_runs:
        if sc.extraction_status != "extracted" or sc.review_required:
            reasons.append(f"stage_c_{sc.extraction_status}")
    reasons = sorted(set(reasons))

    stage_b_ids = [str(r.id) for r in stage_b_runs]
    stage_c_ids = [str(r.id) for r in stage_c_runs]
    snapshot_id = compute_extraction_snapshot_id(stage_b_ids, stage_c_ids)

    page_num_by_id = {p.id: p.page_number for p in manifest_rows}
    printed_ecg_summaries = tuple(
        state.PrintedEcgSummary(
            page_number=p.page_number,
            fields=tuple((k, float(v)) for k, v in sorted(p.printed_ecg.items())),
        )
        for p in sorted(manifest_rows, key=lambda x: x.page_number)
        if p.printed_ecg
    )

    leads_by_ext: dict[uuid.UUID, list[StageBEcgLead]] = {}
    if stage_b_runs:
        lead_rows = (
            await db.execute(
                select(StageBEcgLead).where(StageBEcgLead.extraction_id.in_([r.id for r in stage_b_runs]))
            )
        ).scalars().all()
        for ld in lead_rows:
            leads_by_ext.setdefault(ld.extraction_id, []).append(ld)

    ecg_summaries = tuple(
        state.EcgExtractionSummary(
            page_number=page_num_by_id.get(sb.pdf_manifest_page_id, sb.page_index + 1),
            layout_type=sb.layout_type,
            calibration_state=sb.calibration_state,
            extraction_status=sb.extraction_status,
            leads_total=len(leads_by_ext.get(sb.id, [])),
            leads_extracted=sum(
                1 for ld in leads_by_ext.get(sb.id, []) if ld.status in ("SUCCESS", "extracted")
            ),
        )
        for sb in stage_b_runs
    )

    meas_by_ext: dict[uuid.UUID, list[StageCCtmtMeasurement]] = {}
    if stage_c_runs:
        meas_rows = (
            await db.execute(
                select(StageCCtmtMeasurement).where(
                    StageCCtmtMeasurement.extraction_id.in_([r.id for r in stage_c_runs])
                )
            )
        ).scalars().all()
        for m in meas_rows:
            meas_by_ext.setdefault(m.extraction_id, []).append(m)

    ctmt_summaries = tuple(
        state.CtmtExtractionSummary(
            template_name=sc.template_name,
            extraction_status=sc.extraction_status,
            measurements=tuple(
                state.CtmtMeasurementSummary(
                    scope=m.scope,
                    phase=m.phase,
                    field_name=m.field_name,
                    value_text=m.value_text,
                    numeric_value=m.numeric_value,
                    systolic=m.systolic,
                    diastolic=m.diastolic,
                    unit=m.unit,
                    source_page=m.source_page,
                    status=m.status,
                )
                for m in meas_by_ext.get(sc.id, [])
            ),
        )
        for sc in stage_c_runs
    )

    evidence = state.NarrativeEvidence(
        printed_ecg=printed_ecg_summaries,
        ecg_extractions=ecg_summaries,
        ctmt_extractions=ctmt_summaries,
    )

    draft = DraftReport(
        upload_id=upload_id, narrative_text=state.compose_narrative(facts, reasons, evidence=evidence),
        status=DraftReportStatus.pending_review,            # never anything else: approval belongs to the hard gate
        requires_manual_review=bool(reasons),
        extraction_snapshot_id=snapshot_id,
        stage_b_extraction_ids=stage_b_ids,
        stage_c_extraction_ids=stage_c_ids,
    )
    db.add(draft)
    await db.flush()                                        # the context row needs draft.id (no ORM relationship orders inserts)
    db.add(DraftReportContext(
        draft_report_id=draft.id, upload_id=upload_id, review_reasons=reasons,
        summary={"pages_total": facts.pages_total, "pages_ecg": facts.pages_ecg, "pages_ctmt": facts.pages_ctmt,
                 "pages_other": facts.pages_other, "pages_uncertain": facts.pages_uncertain,
                 "pages_review_required": facts.pages_review_required, "ctmt_stage_pages": facts.ctmt_stage_pages,
                 "documents_forwarded": len(docs), "documents_failed": facts.docs_failed, "documents_rejected": facts.docs_rejected,
                 "stage_b_runs": len(stage_b_runs), "stage_c_runs": len(stage_c_runs),
                 "manifest_flags": sorted(flags), "notices": list(state.NOTICES)},
    ))
    for d in docs:
        if d.status.value in state.DOC_READY:
            d.status = UploadDocumentStatus.pending_review
    await write_audit_log(
        db, actor_id=None, action="draft_report.generated", resource_type="draft_report", resource_id=str(draft.id),
        details={"pages_total": facts.pages_total, "requires_manual_review": bool(reasons), "review_reasons": reasons},
    )
    await db.commit()
    logger.info("upload.draft_created", upload_id=str(upload_id), draft_report_id=str(draft.id), manual_review=bool(reasons))
    return draft.id
