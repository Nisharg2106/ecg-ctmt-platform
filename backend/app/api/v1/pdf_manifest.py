"""Read API for persisted PDF page manifests (auth required; audit-logged image access)."""
import io
import math
import re
import uuid
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import CurrentUser, require_role
from app.models.base import get_db
from app.models.enums import DraftReportStatus, FieldSource, PdfPageType, PdfProcessingStatus, PdfReviewStatus
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.pipeline import ExtractedField
from app.models.review import DraftReport
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
    StageDExtractionTask,
)
from app.models.uploads import Upload, UploadDocument
from app.pdfpipeline.printed_ecg import LEGACY_ECG_FIELDS
from app.schemas.pdf_manifest import (
    ApprovedSnapshotSummaryRead,
    EcgWaveformRead,
    PdfManifestRead,
    PdfManifestSummary,
    PdfPageRead,
    PrintedEcgPageRead,
    StageBEcgExtractionRead,
    StageBLeadSummaryRead,
    StageCCtmtExtractionRead,
    StageCCtmtMeasurementRead,
    UploadExtractionsRead,
)
from app.services.audit_service import write_audit_log
from app.services.storage_service import get_object

router = APIRouter(prefix="/uploads", tags=["pdf-manifest"])


from app.schemas.multimodal_inference import MultimodalResultsSummaryRead
from app.services.multimodal_inference_service import build_multimodal_results_summary


def _page_read(p: PdfManifestPage) -> PdfPageRead:
    return PdfPageRead(
        page_number=p.page_number, page_type=p.page_type, ctmt_subtype=p.ctmt_subtype,
        phase_name=p.phase_name, phase_order=p.phase_order, rule_score=p.rule_score,
        confidence_calibrated=p.confidence_calibrated, text_source=p.text_source,
        rotation_cw_deg=p.rotation_cw_deg, orientation_reliable=p.orientation_reliable,
        extraction_status=p.extraction_status, review_status=p.review_status,
        review_reasons=list(p.review_reasons or []), signals=list(p.signals or []),
        quality={k: float(v) for k, v in (p.quality or {}).items()},
        has_preview=p.preview_uri is not None, forwarded_to_pipeline=p.upload_document_id is not None,
    )


def _manifest_read(
    job: PdfProcessingJob,
    pages: list[PdfManifestPage],
    hospital_reference_key: str | None = None,
) -> PdfManifestRead:
    by_type: dict[str, int] = {}
    by_route: dict[str, int] = {}
    for p in pages:
        by_type[p.page_type.value] = by_type.get(p.page_type.value, 0) + 1
        by_route[p.extraction_status.value] = by_route.get(p.extraction_status.value, 0) + 1
    return PdfManifestRead(
        job_id=job.id, upload_id=job.upload_id, hospital_reference_key=hospital_reference_key,
        file_index=job.file_index, status=job.status,
        attempts=job.attempts or 0, page_count=job.page_count, pipeline_version=job.pipeline_version,
        error_code=job.error_code, document_flags=list(job.document_flags or []), groups=job.groups,
        summary=PdfManifestSummary(
            pages_by_type=by_type, pages_by_routing=by_route,
            review_required=sum(1 for p in pages if p.review_status == PdfReviewStatus.required),
        ),
        created_at=job.created_at, started_at=job.started_at, completed_at=job.completed_at,
        clinical_predictions_enabled=get_settings().clinical_predictions_enabled,
        pages=[_page_read(p) for p in sorted(pages, key=lambda x: x.page_number)],
    )


@router.get("/{upload_id}/pdf-manifests", response_model=list[PdfManifestRead])
async def list_pdf_manifests(
    upload_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(require_role("clinician", "admin"))
):
    """One manifest per PDF in the upload. Optimized batch fetch avoids N+1 queries."""
    upload = (await db.execute(select(Upload).where(Upload.id == upload_id))).scalar_one_or_none()
    if upload is None:
        raise HTTPException(status_code=404, detail="Upload not found")
    jobs = (
        await db.execute(
            select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id).order_by(PdfProcessingJob.file_index)
        )
    ).scalars().all()
    if not jobs:
        return []

    # Batch fetch all pages across all jobs in a single query (avoids N+1)
    job_ids = [j.id for j in jobs]
    all_pages = (
        await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id.in_(job_ids)))
    ).scalars().all()
    pages_by_job: dict[uuid.UUID, list[PdfManifestPage]] = {}
    for p in all_pages:
        pages_by_job.setdefault(p.job_id, []).append(p)

    return [
        _manifest_read(job, pages_by_job.get(job.id, []), hospital_reference_key=upload.hospital_reference_key)
        for job in jobs
    ]


@router.get("/{upload_id}/model-results", response_model=MultimodalResultsSummaryRead)
async def get_multimodal_model_results(
    upload_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_role("clinician", "admin")),
):
    """
    Returns the multimodal model inference results and policy gate status
    for the ECG result, CTMT result, and Combined result cards.
    Evaluates policy gates before model loading; refuses unauthorized execution.
    """
    upload = (await db.execute(select(Upload).where(Upload.id == upload_id))).scalar_one_or_none()
    if upload is None:
        raise HTTPException(status_code=404, detail="Upload not found")

    job = (
        await db.execute(
            select(PdfProcessingJob)
            .where(PdfProcessingJob.upload_id == upload_id)
            .order_by(PdfProcessingJob.file_index)
        )
    ).scalars().first()

    return await build_multimodal_results_summary(upload, job, db=db)


@router.get("/{upload_id}/pdf-manifests/{job_id}/pages/{page_number}/preview")
async def get_page_preview(
    upload_id: uuid.UUID,
    job_id: uuid.UUID,
    page_number: int,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_role("clinician", "admin")),  # page images are PHI
):
    """Low-resolution upright preview of one original page (PHI). Access is audit-logged."""
    row = (
        await db.execute(
            select(PdfManifestPage, PdfProcessingJob)
            .join(PdfProcessingJob, PdfProcessingJob.id == PdfManifestPage.job_id)
            .where(
                PdfProcessingJob.id == job_id,
                PdfProcessingJob.upload_id == upload_id,  # prevents reading a job through the wrong upload
                PdfManifestPage.page_number == page_number,
            )
        )
    ).first()
    if row is None or row[0].preview_uri is None:
        raise HTTPException(status_code=404, detail="Preview not available")
    page = row[0]
    bucket, _, key = page.preview_uri.removeprefix("s3://").partition("/")
    data = get_object(bucket, key)
    await write_audit_log(
        db, actor_id=user.id, action="pdf_page.preview_viewed", resource_type="pdf_manifest_page",
        resource_id=str(page.id), details={"page_number": page_number},
    )
    await db.commit()
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


def _compute_modality_status(
    *,
    jobs: list[PdfProcessingJob],
    tasks: list[StageDExtractionTask],
    extractions: list[StageBEcgExtraction] | list[StageCCtmtExtraction],
    held_pages: list[PdfManifestPage],
) -> str:
    if any(j.status in (PdfProcessingStatus.queued, PdfProcessingStatus.processing) for j in jobs):
        return "processing"
    if any(t.status == "pending" for t in tasks):
        return "processing"
    if extractions:
        if all(e.extraction_status == "failed" for e in extractions) or any(
            e.extraction_status == "failed" for e in extractions
        ):
            return "failed"
        if any(
            e.review_required
            or e.extraction_status in ("partial", "needs_review", "uncalibrated", "unsupported")
            for e in extractions
        ):
            return "needs_review"
        return "ready"
    if any(t.status == "failed" for t in tasks):
        return "failed"
    if held_pages:
        return "needs_review"
    return "unavailable"


async def _read_printed_ecg_pages(
    db: AsyncSession,
    upload_id: uuid.UUID,
    pages: list[PdfManifestPage],
    file_order: dict[uuid.UUID, int],
) -> list[PrintedEcgPageRead]:
    legacy_ids = {
        p.upload_document_id for p in pages
        if p.printed_ecg is None and p.page_type == PdfPageType.ecg and p.upload_document_id is not None
    }
    legacy: dict[uuid.UUID, dict[str, set[float]]] = {}
    if legacy_ids:
        legacy_rows = await db.execute(
            select(ExtractedField)
            .join(UploadDocument, ExtractedField.upload_document_id == UploadDocument.id)
            .where(
                UploadDocument.upload_id == upload_id,
                ExtractedField.upload_document_id.in_(legacy_ids),
                ExtractedField.source == FieldSource.ocr,
                ExtractedField.field_name.in_(LEGACY_ECG_FIELDS),
            )
        )
        for field in legacy_rows.scalars():
            value = field.field_value.strip()
            if re.fullmatch(r"[0-9]{1,3}(?:[.,][0-9]{1,2})?", value):
                legacy.setdefault(field.upload_document_id, {}).setdefault(field.field_name, set()).add(
                    float(value.replace(",", "."))
                )

    results: list[PrintedEcgPageRead] = []
    for page in sorted(pages, key=lambda p: (file_order[p.job_id], p.page_number)):
        source: Literal["embedded", "ocr"]
        if page.printed_ecg is not None:
            fields = page.printed_ecg
            source = "embedded" if page.text_source == "embedded" else "ocr"
        else:
            fields = {
                name: next(iter(values))
                for name, values in legacy.get(page.upload_document_id, {}).items()
                if len(values) == 1
            }
            source = "ocr"
        if fields:
            results.append(PrintedEcgPageRead(
                job_id=page.job_id, file_index=file_order[page.job_id],
                page_number=page.page_number, source=source, fields=fields,
            ))
    return results


@router.get("/{upload_id}/extractions", response_model=UploadExtractionsRead)
async def get_upload_extractions(
    upload_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_role("clinician", "admin")),
):
    """Return latest Stage B ECG and Stage C CTMT extractions plus approved snapshot metadata."""
    upload = (await db.execute(select(Upload).where(Upload.id == upload_id))).scalar_one_or_none()
    if upload is None:
        raise HTTPException(status_code=404, detail="Upload not found")

    jobs = (
        await db.execute(
            select(PdfProcessingJob)
            .where(PdfProcessingJob.upload_id == upload_id)
            .order_by(PdfProcessingJob.file_index)
        )
    ).scalars().all()
    job_ids = [j.id for j in jobs]
    pages = (
        (await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id.in_(job_ids)))).scalars().all()
        if job_ids
        else []
    )
    page_by_id = {p.id: p for p in pages}

    tasks = (
        await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))
    ).scalars().all()

    ecg_runs = (
        await db.execute(
            select(StageBEcgExtraction)
            .where(StageBEcgExtraction.upload_id == upload_id, StageBEcgExtraction.is_current.is_(True))
            .order_by(StageBEcgExtraction.page_index, StageBEcgExtraction.created_at)
        )
    ).scalars().all()
    ecg_ids = [e.id for e in ecg_runs]
    ecg_leads = (
        (
            await db.execute(
                select(StageBEcgLead).where(StageBEcgLead.extraction_id.in_(ecg_ids)).order_by(StageBEcgLead.lead_name)
            )
        )
        .scalars()
        .all()
        if ecg_ids
        else []
    )
    leads_by_ext: dict[uuid.UUID, list[StageBEcgLead]] = {}
    for ld in ecg_leads:
        leads_by_ext.setdefault(ld.extraction_id, []).append(ld)

    ctmt_runs = (
        await db.execute(
            select(StageCCtmtExtraction)
            .where(StageCCtmtExtraction.upload_id == upload_id, StageCCtmtExtraction.is_current.is_(True))
            .order_by(StageCCtmtExtraction.created_at)
        )
    ).scalars().all()
    ctmt_ids = [c.id for c in ctmt_runs]
    ctmt_meas = (
        (
            await db.execute(
                select(StageCCtmtMeasurement).where(StageCCtmtMeasurement.extraction_id.in_(ctmt_ids))
            )
        )
        .scalars()
        .all()
        if ctmt_ids
        else []
    )
    meas_by_ext: dict[uuid.UUID, list[StageCCtmtMeasurement]] = {}
    for m in ctmt_meas:
        meas_by_ext.setdefault(m.extraction_id, []).append(m)

    drafts = (
        await db.execute(
            select(DraftReport).where(DraftReport.upload_id == upload_id).order_by(DraftReport.created_at.desc())
        )
    ).scalars().all()

    latest_draft_report_id = drafts[0].id if drafts else None
    approved_draft = next(
        (d for d in drafts if d.status in (DraftReportStatus.approved, DraftReportStatus.edited_and_approved)),
        None,
    )
    approved_snapshot: ApprovedSnapshotSummaryRead | None = None
    if approved_draft is not None:
        app_b = [str(x) for x in (approved_draft.stage_b_extraction_ids or [])]
        app_c = [str(x) for x in (approved_draft.stage_c_extraction_ids or [])]
        cur_b = {str(x) for x in ecg_ids}
        cur_c = {str(x) for x in ctmt_ids}
        is_superseded = (bool(app_b) or bool(app_c)) and (set(app_b) != cur_b or set(app_c) != cur_c)
        approved_snapshot = ApprovedSnapshotSummaryRead(
            draft_report_id=approved_draft.id,
            status=approved_draft.status.value,
            extraction_snapshot_id=approved_draft.extraction_snapshot_id,
            stage_b_extraction_ids=app_b,
            stage_c_extraction_ids=app_c,
            reviewed_at=approved_draft.approved_at,
            is_superseded=is_superseded,
        )

    ecg_held = [
        p
        for p in pages
        if p.review_status == PdfReviewStatus.required and p.page_type in (PdfPageType.ecg, PdfPageType.uncertain)
    ]
    ctmt_held = [
        p
        for p in pages
        if p.review_status == PdfReviewStatus.required and p.page_type == PdfPageType.ctmt
    ]

    ecg_status = _compute_modality_status(
        jobs=jobs,
        tasks=[t for t in tasks if t.stage_kind == "stage_b"],
        extractions=ecg_runs,
        held_pages=ecg_held,
    )
    ctmt_status = _compute_modality_status(
        jobs=jobs,
        tasks=[t for t in tasks if t.stage_kind == "stage_c"],
        extractions=ctmt_runs,
        held_pages=ctmt_held,
    )

    ecg_reads = [
        StageBEcgExtractionRead(
            extraction_id=e.id,
            job_id=e.job_id,
            pdf_manifest_page_id=e.pdf_manifest_page_id,
            page_number=page_by_id[e.pdf_manifest_page_id].page_number
            if e.pdf_manifest_page_id in page_by_id
            else e.page_index + 1,
            page_index=e.page_index,
            layout_type=e.layout_type,
            calibration_state=e.calibration_state,
            paper_speed_mm_s=e.paper_speed_mm_s,
            voltage_gain_mm_mv=e.voltage_gain_mm_mv,
            px_per_mm=e.px_per_mm,
            extraction_status=e.extraction_status,
            review_required=e.review_required,
            review_reasons=list(e.review_reasons or []),
            warnings=list(e.warnings or []),
            errors=list(e.errors or []),
            is_current=e.is_current,
            locked_by_review_id=e.locked_by_review_id,
            created_at=e.created_at,
            leads=[
                StageBLeadSummaryRead(
                    lead_name=ld.lead_name,
                    status=ld.status,
                    is_calibrated=ld.is_calibrated,
                    sampling_rate_hz=ld.sampling_rate_hz,
                    duration_s=ld.duration_s,
                    signal_quality_snr=ld.signal_quality_snr,
                    confidence=ld.confidence,
                    has_waveform=ld.waveforms_npz_uri is not None,
                    source_page_box=ld.source_page_box,
                    error_message=ld.error_message,
                )
                for ld in leads_by_ext.get(e.id, [])
            ],
        )
        for e in ecg_runs
    ]

    ctmt_reads = [
        StageCCtmtExtractionRead(
            extraction_id=c.id,
            job_id=c.job_id,
            template_name=c.template_name,
            extraction_methods_used=list(c.extraction_methods_used or []),
            extraction_status=c.extraction_status,
            review_required=c.review_required,
            review_reasons=list(c.review_reasons or []),
            warnings=list(c.warnings or []),
            errors=list(c.errors or []),
            is_current=c.is_current,
            locked_by_review_id=c.locked_by_review_id,
            created_at=c.created_at,
            measurements=[
                StageCCtmtMeasurementRead(
                    id=m.id,
                    job_id=m.job_id,
                    scope=m.scope,
                    phase=m.phase,
                    field_name=m.field_name,
                    value_text=m.value_text,
                    numeric_value=m.numeric_value,
                    systolic=m.systolic,
                    diastolic=m.diastolic,
                    unit=m.unit,
                    source_manifest_page_id=m.source_manifest_page_id,
                    source_page=m.source_page,
                    source_region=list(m.source_region) if m.source_region is not None else None,
                    original_text=m.original_text,
                    extraction_method=m.extraction_method,
                    status=m.status,
                )
                for m in meas_by_ext.get(c.id, [])
            ],
        )
        for c in ctmt_runs
    ]

    return UploadExtractionsRead(
        upload_id=upload_id,
        clinical_predictions_enabled=get_settings().clinical_predictions_enabled,
        ecg_status=ecg_status,
        ctmt_status=ctmt_status,
        ecg_extractions=ecg_reads,
        ctmt_extractions=ctmt_reads,
        approved_snapshot=approved_snapshot,
        latest_draft_report_id=latest_draft_report_id,
        printed_ecg_pages=await _read_printed_ecg_pages(db, upload_id, pages, {j.id: j.file_index for j in jobs}),
    )


@router.get("/{upload_id}/extractions/ecg/{extraction_id}/waveform", response_model=EcgWaveformRead)
async def get_ecg_lead_waveform(
    upload_id: uuid.UUID,
    extraction_id: uuid.UUID,
    lead_name: str = Query(..., min_length=1, max_length=16),
    max_points: int = Query(default=2500, ge=100, le=5000),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(require_role("clinician", "admin")),
):
    """Fetch bounded waveform coordinates for a single selected lead of an ECG extraction."""
    extraction = (
        await db.execute(
            select(StageBEcgExtraction).where(
                StageBEcgExtraction.id == extraction_id,
                StageBEcgExtraction.upload_id == upload_id,
            )
        )
    ).scalar_one_or_none()
    if extraction is None:
        raise HTTPException(status_code=404, detail="ECG extraction not found")

    lead = (
        await db.execute(
            select(StageBEcgLead).where(
                StageBEcgLead.extraction_id == extraction_id,
                StageBEcgLead.lead_name == lead_name,
            )
        )
    ).scalar_one_or_none()
    if lead is None or not lead.waveforms_npz_uri:
        raise HTTPException(status_code=404, detail="Lead waveform not available")

    page = (
        await db.execute(select(PdfManifestPage).where(PdfManifestPage.id == extraction.pdf_manifest_page_id))
    ).scalar_one_or_none()
    page_number = page.page_number if page is not None else extraction.page_index + 1

    bucket, _, key = lead.waveforms_npz_uri.removeprefix("s3://").partition("/")
    npz_bytes = get_object(bucket, key)
    with np.load(io.BytesIO(npz_bytes), allow_pickle=False) as npz:
        time_key = f"{lead_name}_time_s"
        volt_key = f"{lead_name}_voltage_mv"
        raw_x_key = f"{lead_name}_raw_x_px"
        raw_y_key = f"{lead_name}_raw_y_px"
        if lead.is_calibrated and time_key in npz and volt_key in npz:
            x_arr = npz[time_key]
            y_arr = npz[volt_key]
            x_unit = "s"
            y_unit = "mV"
        elif raw_x_key in npz and raw_y_key in npz:
            x_arr = npz[raw_x_key]
            y_arr = npz[raw_y_key]
            x_unit = "px"
            y_unit = "px"
        else:
            raise HTTPException(status_code=404, detail="Lead waveform arrays missing")

    total_samples = int(len(x_arr))
    downsampled = False
    if total_samples > max_points:
        step = math.ceil(total_samples / max_points)
        x_arr = x_arr[::step]
        y_arr = y_arr[::step]
        downsampled = True

    x_values = [float(v) for v in x_arr]
    y_values: list[float | None] = [float(v) if math.isfinite(float(v)) else None for v in y_arr]

    await write_audit_log(
        db,
        actor_id=user.id,
        action="ecg_waveform.viewed",
        resource_type="stage_b_ecg_extraction",
        resource_id=str(extraction.id),
        details={"lead_name": lead_name, "returned_samples": len(y_values), "downsampled": downsampled},
    )
    await db.commit()

    return EcgWaveformRead(
        extraction_id=extraction.id,
        upload_id=extraction.upload_id,
        job_id=extraction.job_id,
        page_number=page_number,
        lead_name=lead.lead_name,
        status=lead.status,
        is_calibrated=lead.is_calibrated,
        sampling_rate_hz=lead.sampling_rate_hz,
        duration_s=lead.duration_s,
        paper_speed_mm_s=extraction.paper_speed_mm_s,
        voltage_gain_mm_mv=extraction.voltage_gain_mm_mv,
        signal_quality_snr=lead.signal_quality_snr,
        confidence=lead.confidence,
        x_unit=x_unit,
        y_unit=y_unit,
        x_values=x_values,
        y_values=y_values,
        total_samples=total_samples,
        returned_samples=len(y_values),
        downsampled=downsampled,
    )
