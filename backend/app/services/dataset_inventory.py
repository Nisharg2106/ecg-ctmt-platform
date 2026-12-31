"""Phase 11 Stage G read-only, aggregate dataset inventory service.

Pure SELECT queries only. Excludes patient identifiers, filenames, storage URIs,
and raw report/OCR text from all returned structures.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.ctmt import TmtMedianCapture, TmtStageMeasurement
from app.models.enums import DataOrigin, DraftReportStatus, PdfPageType
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.pipeline import DigitizedSignal, ExtractedField
from app.models.review import DraftReport, ValidatedCase
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
    StageDExtractionTask,
)
from app.models.study_adjudication import ClinicalAdjudication, StudyVisit, StudyVisitUpload
from app.models.uploads import Upload, UploadDocument

_NON_SUCCESS_RUN_STATUSES = {"failed", "unsupported", "pending"}
_EXTRACTED_LEAD_STATUSES = {"SUCCESS", "PARTIAL", "UNCALIBRATED", "OVERLAP_OR_CLIPPED"}
_VALID_DATA_ORIGINS = {o.value for o in DataOrigin}
REQUIRED_CTMT_SUMMARY_FIELDS = frozenset(
    {"resting_hr", "max_hr", "resting_bp", "peak_bp", "exercise_duration", "max_mets"}
)


def normalize_data_origin(raw: str | None) -> str:
    """Return a valid DataOrigin value; unknown/unrecognized never defaults to real_clinical."""
    if raw in _VALID_DATA_ORIGINS:
        return str(raw)
    return DataOrigin.unknown.value


def classify_strict_ecg_run(run: StageBEcgExtraction, leads: list[StageBEcgLead]) -> str:
    """Classify a Stage B run strictly for modeling eligibility.

    Returns one of: 'successful', 'partial', 'uncalibrated', 'needs_review', 'failed'.
    """
    if run.extraction_status in _NON_SUCCESS_RUN_STATUSES or not leads:
        return "failed"
    if run.calibration_state != "DETECTED" or run.extraction_status == "uncalibrated":
        return "uncalibrated"
    if run.review_required or run.extraction_status == "needs_review":
        return "needs_review"
    if run.extraction_status == "partial":
        return "partial"

    for ld in leads:
        if (
            ld.status != "SUCCESS"
            or not ld.is_calibrated
            or ld.waveforms_npz_uri is None
            or ld.sampling_rate_hz is None
            or ld.sampling_rate_hz <= 0
            or ld.duration_s is None
            or ld.duration_s <= 0
        ):
            return "partial"

    if run.extraction_status in {"extracted", "completed"}:
        return "successful"
    return "partial"


def classify_strict_ctmt_run(
    run: StageCCtmtExtraction,
    measurements: list[StageCCtmtMeasurement],
) -> str:
    """Classify a Stage C run strictly for modeling eligibility.

    Returns one of: 'complete', 'partial', 'needs_review', 'failed'.
    """
    if run.extraction_status in _NON_SUCCESS_RUN_STATUSES:
        return "failed"
    if run.review_required or run.extraction_status == "needs_review":
        return "needs_review"

    extracted_summary = {
        m.field_name
        for m in measurements
        if m.scope == "summary" and m.status == "extracted"
    }
    has_bad_summary = any(
        m.scope == "summary" and m.status in {"missing", "ambiguous", "unreadable"}
        for m in measurements
    )
    if (
        run.extraction_status in {"extracted", "completed"}
        and REQUIRED_CTMT_SUMMARY_FIELDS.issubset(extracted_summary)
        and not has_bad_summary
    ):
        return "complete"
    return "partial"


def _is_extracted_ecg_run(run: StageBEcgExtraction, leads: list[StageBEcgLead]) -> bool:
    if run.extraction_status in _NON_SUCCESS_RUN_STATUSES:
        return False
    return any(
        ld.status in _EXTRACTED_LEAD_STATUSES and ld.waveforms_npz_uri is not None
        for ld in leads
    )


def _is_extracted_ctmt_run(
    run: StageCCtmtExtraction,
    measurements: list[StageCCtmtMeasurement],
) -> bool:
    if run.extraction_status in _NON_SUCCESS_RUN_STATUSES:
        return False
    return any(m.status == "extracted" for m in measurements)


async def build_dataset_inventory(db: AsyncSession) -> dict[str, Any]:
    """Compute a read-only, aggregate dataset inventory across visits, PDFs, extractions, and reviews."""
    upload_rows = list(
        (await db.execute(select(Upload.id, Upload.bundle_group_id, Upload.data_origin))).all()
    )
    upload_ids = [r.id for r in upload_rows]
    upload_origin: dict[uuid.UUID, str] = {r.id: normalize_data_origin(r.data_origin) for r in upload_rows}
    upload_episode: dict[uuid.UUID, str] = {
        r.id: (f"group:{r.bundle_group_id}" if r.bundle_group_id is not None else f"upload:{r.id}")
        for r in upload_rows
    }
    jobs = list((await db.execute(select(PdfProcessingJob.id, PdfProcessingJob.upload_id))).all())
    pages = list(
        (
            await db.execute(
                select(PdfManifestPage.id, PdfManifestPage.job_id, PdfManifestPage.page_type)
            )
        ).all()
    )

    job_to_upload: dict[uuid.UUID, uuid.UUID] = {j.id: j.upload_id for j in jobs}

    # Per-upload modality evidence and distinct PDF jobs
    ecg_evidence_uploads: set[uuid.UUID] = set()
    ctmt_evidence_uploads: set[uuid.UUID] = set()
    ecg_pdf_ids: set[uuid.UUID] = set()
    ctmt_pdf_ids: set[uuid.UUID] = set()
    pages_classified: dict[str, int] = {"ecg": 0, "ctmt": 0, "other": 0}
    pages_uncertain = 0

    for page in pages:
        uid = job_to_upload.get(page.job_id)
        if page.page_type == PdfPageType.ecg:
            pages_classified["ecg"] += 1
            ecg_pdf_ids.add(page.job_id)
            if uid is not None:
                ecg_evidence_uploads.add(uid)
        elif page.page_type == PdfPageType.ctmt:
            pages_classified["ctmt"] += 1
            ctmt_pdf_ids.add(page.job_id)
            if uid is not None:
                ctmt_evidence_uploads.add(uid)
        elif page.page_type == PdfPageType.other:
            pages_classified["other"] += 1
        elif page.page_type == PdfPageType.uncertain:
            pages_uncertain += 1

    # Current Stage B ECG runs & leads
    all_ecg_runs = list((await db.execute(select(StageBEcgExtraction))).scalars().all())
    current_ecg_runs = [r for r in all_ecg_runs if r.is_current]
    current_ecg_ids = [r.id for r in current_ecg_runs]
    ecg_leads = (
        list(
            (
                await db.execute(
                    select(StageBEcgLead).where(StageBEcgLead.extraction_id.in_(current_ecg_ids))
                )
            )
            .scalars()
            .all()
        )
        if current_ecg_ids
        else []
    )
    leads_by_ext: dict[uuid.UUID, list[StageBEcgLead]] = {}
    for ld in ecg_leads:
        leads_by_ext.setdefault(ld.extraction_id, []).append(ld)

    ecg_extracted_uploads: set[uuid.UUID] = set()
    strict_ecg_eligible_uploads: set[uuid.UUID] = set()
    strict_ecg_counts = {
        "successful_runs": 0,
        "partial_runs": 0,
        "uncalibrated_runs": 0,
        "needs_review_runs": 0,
        "failed_runs": 0,
    }
    current_ecg_ids_by_upload: dict[uuid.UUID, set[str]] = {}
    ecg_pages_with_extracted_traces = 0
    ecg_pages_with_calibrated_traces = 0
    ecg_pages_with_uncalibrated_traces = 0
    ecg_failed_or_unsupported_runs = 0
    leads_extracted = 0
    leads_calibrated = 0
    leads_uncalibrated = 0
    leads_missing_or_incomplete = 0

    for run in current_ecg_runs:
        ecg_evidence_uploads.add(run.upload_id)
        current_ecg_ids_by_upload.setdefault(run.upload_id, set()).add(str(run.id))
        run_leads = leads_by_ext.get(run.id, [])

        strict_cls = classify_strict_ecg_run(run, run_leads)
        strict_ecg_counts[f"{strict_cls}_runs"] += 1
        if strict_cls == "successful":
            strict_ecg_eligible_uploads.add(run.upload_id)

        if run.extraction_status in _NON_SUCCESS_RUN_STATUSES:
            ecg_failed_or_unsupported_runs += 1
            continue

        if _is_extracted_ecg_run(run, run_leads):
            ecg_extracted_uploads.add(run.upload_id)
            ecg_pages_with_extracted_traces += 1
            if any(ld.is_calibrated and ld.status in _EXTRACTED_LEAD_STATUSES for ld in run_leads):
                ecg_pages_with_calibrated_traces += 1
            else:
                ecg_pages_with_uncalibrated_traces += 1

        for ld in run_leads:
            if ld.status in _EXTRACTED_LEAD_STATUSES and ld.waveforms_npz_uri is not None:
                leads_extracted += 1
                if ld.is_calibrated:
                    leads_calibrated += 1
                else:
                    leads_uncalibrated += 1
            else:
                leads_missing_or_incomplete += 1

    # Current Stage C CTMT runs & measurements
    all_ctmt_runs = list((await db.execute(select(StageCCtmtExtraction))).scalars().all())
    current_ctmt_runs = [r for r in all_ctmt_runs if r.is_current]
    current_ctmt_ids = [r.id for r in current_ctmt_runs]
    ctmt_measurements = (
        list(
            (
                await db.execute(
                    select(StageCCtmtMeasurement).where(
                        StageCCtmtMeasurement.extraction_id.in_(current_ctmt_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
        if current_ctmt_ids
        else []
    )
    meas_by_ext: dict[uuid.UUID, list[StageCCtmtMeasurement]] = {}
    for m in ctmt_measurements:
        meas_by_ext.setdefault(m.extraction_id, []).append(m)

    ctmt_extracted_uploads: set[uuid.UUID] = set()
    strict_ctmt_eligible_uploads: set[uuid.UUID] = set()
    strict_ctmt_counts = {
        "complete_extractions": 0,
        "partial_extractions": 0,
        "needs_review_extractions": 0,
        "failed_extractions": 0,
    }
    current_ctmt_ids_by_upload: dict[uuid.UUID, set[str]] = {}
    ctmt_reports_with_extracted_measurements = 0
    ctmt_failed_or_unsupported_runs = 0
    fields_extracted = 0
    fields_missing = 0
    fields_not_applicable = 0
    fields_ambiguous = 0
    fields_unreadable = 0

    for run in current_ctmt_runs:
        ctmt_evidence_uploads.add(run.upload_id)
        current_ctmt_ids_by_upload.setdefault(run.upload_id, set()).add(str(run.id))
        run_meas = meas_by_ext.get(run.id, [])

        strict_c_cls = classify_strict_ctmt_run(run, run_meas)
        if strict_c_cls == "complete":
            strict_ctmt_counts["complete_extractions"] += 1
            strict_ctmt_eligible_uploads.add(run.upload_id)
        elif strict_c_cls == "partial":
            strict_ctmt_counts["partial_extractions"] += 1
        elif strict_c_cls == "needs_review":
            strict_ctmt_counts["needs_review_extractions"] += 1
        else:
            strict_ctmt_counts["failed_extractions"] += 1

        if run.extraction_status in _NON_SUCCESS_RUN_STATUSES:
            ctmt_failed_or_unsupported_runs += 1
            continue

        if _is_extracted_ctmt_run(run, run_meas):
            ctmt_extracted_uploads.add(run.upload_id)
            ctmt_reports_with_extracted_measurements += 1

        for m in run_meas:
            if m.status == "extracted":
                fields_extracted += 1
            elif m.status == "missing":
                fields_missing += 1
            elif m.status == "not_applicable":
                fields_not_applicable += 1
            elif m.status == "ambiguous":
                fields_ambiguous += 1
            elif m.status == "unreadable":
                fields_unreadable += 1

    # Pending tasks (kept out of successful totals)
    pending_tasks = len(
        (
            await db.execute(
                select(StageDExtractionTask.id).where(StageDExtractionTask.status == "pending")
            )
        )
        .scalars()
        .all()
    )

    # Visit-level classification (each upload counted at most once)
    paired_evidence_count = 0
    paired_extracted_count = 0
    ecg_only_count = 0
    ctmt_only_count = 0
    other_visit_count = 0

    origin_upload_counts = {o.value: 0 for o in DataOrigin}
    episode_buckets: dict[str, dict[str, Any]] = {}

    for uid in upload_ids:
        origin = upload_origin[uid]
        origin_upload_counts[origin] += 1
        ep_key = upload_episode[uid]
        ep = episode_buckets.setdefault(
            ep_key,
            {
                "origins": set(),
                "has_ecg_ev": False,
                "has_ctmt_ev": False,
                "has_ecg_ext": False,
                "has_ctmt_ext": False,
                "has_ecg_strict": False,
                "has_ctmt_strict": False,
            },
        )
        ep["origins"].add(origin)

        has_ecg = uid in ecg_evidence_uploads
        has_ctmt = uid in ctmt_evidence_uploads
        if has_ecg:
            ep["has_ecg_ev"] = True
        if has_ctmt:
            ep["has_ctmt_ev"] = True
        if uid in ecg_extracted_uploads:
            ep["has_ecg_ext"] = True
        if uid in ctmt_extracted_uploads:
            ep["has_ctmt_ext"] = True
        if uid in strict_ecg_eligible_uploads:
            ep["has_ecg_strict"] = True
        if uid in strict_ctmt_eligible_uploads:
            ep["has_ctmt_strict"] = True

        if has_ecg and has_ctmt:
            paired_evidence_count += 1
            if uid in ecg_extracted_uploads and uid in ctmt_extracted_uploads:
                paired_extracted_count += 1
        elif has_ecg:
            ecg_only_count += 1
        elif has_ctmt:
            ctmt_only_count += 1
        else:
            other_visit_count += 1

    # Episode-level & data-origin-separated counts
    origin_episode_counts = {o.value: 0 for o in DataOrigin}
    origin_episode_mixed = 0
    ecg_only_episodes = 0
    ctmt_only_episodes = 0
    paired_evidence_episodes = 0
    paired_extracted_episodes = 0
    modeling_eligible_paired_episodes_all_origins = 0
    modeling_eligible_paired_episodes = 0  # strictly real_clinical only

    for ep in episode_buckets.values():
        ep_origins = ep["origins"]
        if len(ep_origins) == 1:
            only_origin = next(iter(ep_origins))
            origin_episode_counts[only_origin] += 1
            is_real_clinical_ep = only_origin == DataOrigin.real_clinical.value
        else:
            origin_episode_mixed += 1
            is_real_clinical_ep = False

        if ep["has_ecg_ev"] and ep["has_ctmt_ev"]:
            paired_evidence_episodes += 1
            if ep["has_ecg_ext"] and ep["has_ctmt_ext"]:
                paired_extracted_episodes += 1
            if ep["has_ecg_strict"] and ep["has_ctmt_strict"]:
                modeling_eligible_paired_episodes_all_origins += 1
                if is_real_clinical_ep:
                    modeling_eligible_paired_episodes += 1
        elif ep["has_ecg_ev"]:
            ecg_only_episodes += 1
        elif ep["has_ctmt_ev"]:
            ctmt_only_episodes += 1

    strict_ecg_real_visits = sum(
        1 for uid in strict_ecg_eligible_uploads if upload_origin.get(uid) == DataOrigin.real_clinical.value
    )
    strict_ctmt_real_visits = sum(
        1 for uid in strict_ctmt_eligible_uploads if upload_origin.get(uid) == DataOrigin.real_clinical.value
    )

    # Legacy Phase 8 table counts (never mixed into Stage D modeling eligibility)
    job_upload_ids = {j.upload_id for j in jobs}
    legacy_doc_upload_ids = set(
        (await db.execute(select(UploadDocument.upload_id).distinct())).scalars().all()
    )
    legacy_upload_docs_count = int(
        (await db.execute(select(func.count()).select_from(UploadDocument))).scalar_one() or 0
    )
    legacy_digitized_signals_count = int(
        (await db.execute(select(func.count()).select_from(DigitizedSignal))).scalar_one() or 0
    )
    legacy_extracted_fields_count = int(
        (await db.execute(select(func.count()).select_from(ExtractedField))).scalar_one() or 0
    )
    legacy_tmt_stage_count = int(
        (await db.execute(select(func.count()).select_from(TmtStageMeasurement))).scalar_one() or 0
    )
    legacy_tmt_median_count = int(
        (await db.execute(select(func.count()).select_from(TmtMedianCapture))).scalar_one() or 0
    )

    # Draft reviews, approved snapshots, and RAG finding labels
    drafts = list(
        (await db.execute(select(DraftReport).order_by(DraftReport.created_at.desc()))).scalars().all()
    )
    validated_cases = list((await db.execute(select(ValidatedCase))).scalars().all())
    rag_report_ids_with_labels = {
        vc.source_report_id for vc in validated_cases if bool(vc.finding_labels)
    }

    drafts_by_upload: dict[uuid.UUID, list[DraftReport]] = {}
    for d in drafts:
        drafts_by_upload.setdefault(d.upload_id, []).append(d)

    awaiting_review_visits = 0
    approved_snapshot_visits = 0
    differs_from_approved_visits = 0
    visits_with_approved_draft = 0
    visits_with_rag_finding_labels = 0

    for uid in upload_ids:
        u_drafts = drafts_by_upload.get(uid, [])
        approved_draft = next(
            (
                d
                for d in u_drafts
                if d.status in (DraftReportStatus.approved, DraftReportStatus.edited_and_approved)
            ),
            None,
        )
        if approved_draft is not None:
            visits_with_approved_draft += 1
            if approved_draft.extraction_snapshot_id is not None:
                approved_snapshot_visits += 1
                app_b = {str(x) for x in (approved_draft.stage_b_extraction_ids or [])}
                app_c = {str(x) for x in (approved_draft.stage_c_extraction_ids or [])}
                cur_b = current_ecg_ids_by_upload.get(uid, set())
                cur_c = current_ctmt_ids_by_upload.get(uid, set())
                if app_b != cur_b or app_c != cur_c:
                    differs_from_approved_visits += 1
            if approved_draft.id in rag_report_ids_with_labels:
                visits_with_rag_finding_labels += 1
        elif any(d.status == DraftReportStatus.pending_review for d in u_drafts):
            awaiting_review_visits += 1

    return {
        "clinical_predictions_enabled": get_settings().clinical_predictions_enabled,
        "counting_unit": "upload_visit",
        "visits": {
            "total": len(upload_ids),
            "paired_evidence": paired_evidence_count,
            "paired_extracted": paired_extracted_count,
            "ecg_only": ecg_only_count,
            "ctmt_only": ctmt_only_count,
            "other_or_unclassified": other_visit_count,
        },
        "pdfs_and_pages": {
            "total_pdf_jobs": len(jobs),
            "ecg_pdfs": len(ecg_pdf_ids),
            "ctmt_pdfs": len(ctmt_pdf_ids),
            "pages_classified": pages_classified,
            "pages_uncertain": pages_uncertain,
        },
        "ecg_extractions": {
            "current_runs": len(current_ecg_runs),
            "total_runs_including_reruns": len(all_ecg_runs),
            "pages_with_extracted_traces": ecg_pages_with_extracted_traces,
            "pages_with_calibrated_traces": ecg_pages_with_calibrated_traces,
            "pages_with_uncalibrated_traces": ecg_pages_with_uncalibrated_traces,
            "failed_or_unsupported_runs": ecg_failed_or_unsupported_runs,
            "leads_extracted": leads_extracted,
            "leads_calibrated": leads_calibrated,
            "leads_uncalibrated": leads_uncalibrated,
            "leads_missing_or_incomplete": leads_missing_or_incomplete,
        },
        "ctmt_extractions": {
            "current_runs": len(current_ctmt_runs),
            "total_runs_including_reruns": len(all_ctmt_runs),
            "reports_with_extracted_measurements": ctmt_reports_with_extracted_measurements,
            "failed_or_unsupported_runs": ctmt_failed_or_unsupported_runs,
            "fields_extracted": fields_extracted,
            "fields_missing": fields_missing,
            "fields_not_applicable": fields_not_applicable,
            "fields_ambiguous": fields_ambiguous,
            "fields_unreadable": fields_unreadable,
        },
        "pending_extraction_tasks": pending_tasks,
        "review_and_snapshots": {
            "current_results_awaiting_review": awaiting_review_visits,
            "approved_extraction_snapshots": approved_snapshot_visits,
            "visits_current_differs_from_approved_snapshot": differs_from_approved_visits,
        },
        "labels": {
            "availability": {
                "visits_with_approved_draft": visits_with_approved_draft,
                "visits_with_rag_finding_labels": visits_with_rag_finding_labels,
            },
            "confirmation": {
                "status": "not_assessed",
                "confirmed_clinical_labels": None,
                "reason": (
                    "No authoritative clinical outcome/ground-truth label source exists in the schema; "
                    "draft approvals, RAG finding_labels, and PDF conclusions are not counted as confirmed clinical labels."
                ),
            },
        },
        "data_origins": {
            "uploads": origin_upload_counts,
            "episodes": {**origin_episode_counts, "mixed": origin_episode_mixed},
            "clinical_training_eligible": {
                "origin_required": DataOrigin.real_clinical.value,
                "ecg_visits": strict_ecg_real_visits,
                "ctmt_visits": strict_ctmt_real_visits,
                "paired_episodes": modeling_eligible_paired_episodes,
            },
        },
        "strict_ecg": {
            "extraction_attempts": len(current_ecg_runs),
            "total_runs_including_reruns": len(all_ecg_runs),
            **strict_ecg_counts,
            "modeling_eligible_visits": strict_ecg_real_visits,
            "modeling_eligible_visits_all_origins": len(strict_ecg_eligible_uploads),
        },
        "strict_ctmt": {
            "extraction_attempts": len(current_ctmt_runs),
            "total_runs_including_reruns": len(all_ctmt_runs),
            **strict_ctmt_counts,
            "modeling_eligible_visits": strict_ctmt_real_visits,
            "modeling_eligible_visits_all_origins": len(strict_ctmt_eligible_uploads),
        },
        "episodes": {
            "upload_visits": len(upload_ids),
            "distinct_episodes": len(episode_buckets),
            "ecg_only_episodes": ecg_only_episodes,
            "ctmt_only_episodes": ctmt_only_episodes,
            "paired_evidence_episodes": paired_evidence_episodes,
            "paired_extracted_episodes": paired_extracted_episodes,
            "modeling_eligible_paired_episodes": modeling_eligible_paired_episodes,
            "modeling_eligible_paired_episodes_all_origins": modeling_eligible_paired_episodes_all_origins,
        },
        "legacy_phase8": {
            "upload_documents": legacy_upload_docs_count,
            "digitized_signals": legacy_digitized_signals_count,
            "extracted_fields": legacy_extracted_fields_count,
            "tmt_stage_measurements": legacy_tmt_stage_count,
            "tmt_median_captures": legacy_tmt_median_count,
            "legacy_only_uploads": len(legacy_doc_upload_ids - job_upload_ids),
        },
        "clinical_adjudication": await _compute_clinical_adjudication_summary(
            db,
            current_ecg_runs=current_ecg_runs,
            leads_by_ext=leads_by_ext,
            current_ctmt_runs=current_ctmt_runs,
            meas_by_ext=meas_by_ext,
        ),
    }


async def _compute_clinical_adjudication_summary(
    db: AsyncSession,
    *,
    current_ecg_runs: list[StageBEcgExtraction],
    leads_by_ext: dict[uuid.UUID, list[StageBEcgLead]],
    current_ctmt_runs: list[StageCCtmtExtraction],
    meas_by_ext: dict[uuid.UUID, list[StageCCtmtMeasurement]],
) -> dict[str, Any]:
    """Read-only summary of real_clinical StudyVisits and blinded ClinicalAdjudications."""
    visits = list(
        (
            await db.execute(
                select(StudyVisit).where(
                    StudyVisit.is_active.is_(True),
                    StudyVisit.data_origin == DataOrigin.real_clinical.value,
                )
            )
        )
        .scalars()
        .all()
    )
    links = list(
        (await db.execute(select(StudyVisitUpload).where(StudyVisitUpload.is_active.is_(True)))).scalars().all()
    )
    current_adjs = list(
        (await db.execute(select(ClinicalAdjudication).where(ClinicalAdjudication.is_current.is_(True)))).scalars().all()
    )

    uploads_by_visit: dict[uuid.UUID, list[uuid.UUID]] = {}
    for lk in links:
        uploads_by_visit.setdefault(lk.study_visit_pk, []).append(lk.upload_id)

    adj_by_visit: dict[uuid.UUID, ClinicalAdjudication] = {}
    for adj in current_adjs:
        adj_by_visit[adj.study_visit_pk] = adj

    ecg_by_upload: dict[uuid.UUID, list[StageBEcgExtraction]] = {}
    for r in current_ecg_runs:
        ecg_by_upload.setdefault(r.upload_id, []).append(r)

    ctmt_by_upload: dict[uuid.UUID, list[StageCCtmtExtraction]] = {}
    for r in current_ctmt_runs:
        ctmt_by_upload.setdefault(r.upload_id, []).append(r)

    pending = 0
    insufficient_evidence = 0
    completed_total = 0
    outcomes = {"positive": 0, "negative": 0, "indeterminate": 0}
    modeling_eligible_labeled_visits = 0

    for v in visits:
        adj = adj_by_visit.get(v.id)
        wf = adj.workflow_status if adj is not None else "pending"
        if wf == "pending":
            pending += 1
        elif wf == "insufficient_evidence":
            insufficient_evidence += 1
        elif wf == "completed" and adj is not None:
            completed_total += 1
            if adj.clinical_outcome in outcomes:
                outcomes[adj.clinical_outcome] += 1
            if (
                adj.clinical_outcome in ("positive", "negative")
                and v.earliest_eligible_prediction_time is not None
            ):
                linked_ups = uploads_by_visit.get(v.id, [])
                cutoff = v.earliest_eligible_prediction_time
                has_ecg = any(
                    r.created_at <= cutoff and classify_strict_ecg_run(r, leads_by_ext.get(r.id, [])) == "successful"
                    for uid in linked_ups
                    for r in ecg_by_upload.get(uid, [])
                )
                has_ctmt = any(
                    r.created_at <= cutoff and classify_strict_ctmt_run(r, meas_by_ext.get(r.id, [])) == "complete"
                    for uid in linked_ups
                    for r in ctmt_by_upload.get(uid, [])
                )
                if has_ecg and has_ctmt:
                    modeling_eligible_labeled_visits += 1

    return {
        "linked_visits": len(visits),
        "pending": pending,
        "insufficient_evidence": insufficient_evidence,
        "completed_total": completed_total,
        "outcomes": outcomes,
        "modeling_eligible_labeled_visits": modeling_eligible_labeled_visits,
    }


def format_inventory_text(report: dict[str, Any]) -> str:
    """Format the aggregate dataset inventory as a concise, PII-free text summary."""
    v = report["visits"]
    p = report["pdfs_and_pages"]
    e = report["ecg_extractions"]
    c = report["ctmt_extractions"]
    r = report["review_and_snapshots"]
    l_avail = report["labels"]["availability"]
    l_conf = report["labels"]["confirmation"]
    se = report["strict_ecg"]
    sc = report["strict_ctmt"]
    ep = report["episodes"]
    orig = report["data_origins"]
    leg = report["legacy_phase8"]
    cadj = report["clinical_adjudication"]

    lines = [
        f"Dataset Inventory (unit={report['counting_unit']}, clinical_predictions_enabled={report['clinical_predictions_enabled']})",
        f"Visits: total={v['total']}, paired_evidence={v['paired_evidence']}, paired_extracted={v['paired_extracted']}, ecg_only={v['ecg_only']}, ctmt_only={v['ctmt_only']}, other={v['other_or_unclassified']}",
        f"Episodes: upload_visits={ep['upload_visits']}, distinct={ep['distinct_episodes']}, ecg_only={ep['ecg_only_episodes']}, ctmt_only={ep['ctmt_only_episodes']}, paired_evidence={ep['paired_evidence_episodes']}, paired_extracted={ep['paired_extracted_episodes']}, modeling_eligible_paired={ep['modeling_eligible_paired_episodes']}",
        f"Data Origins (uploads): {orig['uploads']} | Clinical Training Eligible: {orig['clinical_training_eligible']}",
        f"Strict ECG: attempts={se['extraction_attempts']}, successful={se['successful_runs']}, partial={se['partial_runs']}, uncalibrated={se['uncalibrated_runs']}, needs_review={se['needs_review_runs']}, failed={se['failed_runs']}, modeling_eligible_visits={se['modeling_eligible_visits']}",
        f"Strict CTMT: attempts={sc['extraction_attempts']}, complete={sc['complete_extractions']}, partial={sc['partial_extractions']}, needs_review={sc['needs_review_extractions']}, failed={sc['failed_extractions']}, modeling_eligible_visits={sc['modeling_eligible_visits']}",
        f"PDFs & Pages: pdf_jobs={p['total_pdf_jobs']}, ecg_pdfs={p['ecg_pdfs']}, ctmt_pdfs={p['ctmt_pdfs']}, pages_classified={p['pages_classified']}, pages_uncertain={p['pages_uncertain']}",
        f"ECG Extractions (current={e['current_runs']}, total_runs={e['total_runs_including_reruns']}): extracted_pages={e['pages_with_extracted_traces']} (calibrated={e['pages_with_calibrated_traces']}, uncalibrated={e['pages_with_uncalibrated_traces']}), failed_or_unsupported={e['failed_or_unsupported_runs']}, leads_extracted={e['leads_extracted']} (calibrated={e['leads_calibrated']}, uncalibrated={e['leads_uncalibrated']}), leads_missing_or_incomplete={e['leads_missing_or_incomplete']}",
        f"CTMT Extractions (current={c['current_runs']}, total_runs={c['total_runs_including_reruns']}): extracted_reports={c['reports_with_extracted_measurements']}, failed_or_unsupported={c['failed_or_unsupported_runs']}, fields_extracted={c['fields_extracted']}, missing={c['fields_missing']}, not_applicable={c['fields_not_applicable']}, ambiguous={c['fields_ambiguous']}, unreadable={c['fields_unreadable']}",
        f"Legacy Phase 8: upload_documents={leg['upload_documents']}, digitized_signals={leg['digitized_signals']}, extracted_fields={leg['extracted_fields']}, tmt_stage_measurements={leg['tmt_stage_measurements']}, tmt_median_captures={leg['tmt_median_captures']}, legacy_only_uploads={leg['legacy_only_uploads']}",
        f"Pending Tasks: {report['pending_extraction_tasks']}",
        f"Reviews & Snapshots: awaiting_review={r['current_results_awaiting_review']}, approved_snapshots={r['approved_extraction_snapshots']}, current_differs_from_approved={r['visits_current_differs_from_approved_snapshot']}",
        f"Label Availability: approved_draft_visits={l_avail['visits_with_approved_draft']}, rag_finding_label_visits={l_avail['visits_with_rag_finding_labels']}",
        f"Label Confirmation: status={l_conf['status']} ({l_conf['reason']})",
        f"Clinical Adjudication (real_clinical): linked_visits={cadj['linked_visits']}, pending={cadj['pending']}, insufficient_evidence={cadj['insufficient_evidence']}, completed={cadj['completed_total']}, outcomes={cadj['outcomes']}, modeling_eligible_labeled={cadj['modeling_eligible_labeled_visits']}",
    ]
    return "\n".join(lines)
