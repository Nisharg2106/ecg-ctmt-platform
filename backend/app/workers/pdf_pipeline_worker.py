"""
PDF page-detection worker.

Runs app.pdfpipeline over one uploaded PDF, persists a page manifest, stores
page previews / routed page images, and hands pages that map onto the existing
document vocabulary to the legacy downstream chain (preprocessing -> OCR ->
digitization -> classification -> report -> clinician review). The clinician
approval gate is therefore unchanged. NO clinical prediction is produced here
(clinical_predictions_enabled stays False).

PHI: manifest rows hold derived signals only (no OCR text, no filenames).
Stored page images/previews ARE PHI and live in the uploads bucket.
"""
import asyncio
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.base import AsyncSessionLocal
from app.models.enums import (
    DocumentType,
    PdfExtractionStatus,
    PdfPageType,
    PdfProcessingStatus,
    PdfReviewStatus,
    PhaseName,
    UploadDocumentStatus,
)
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.stage_d_extractions import StageDExtractionTask
from app.models.uploads import UploadDocument
from app.pdfpipeline import DocumentManifest, ExtractionStatus, PipelineConfig, process_pdf_bytes
from app.pdfpipeline.legacy_mapping import to_legacy_document_type, to_legacy_phase_name
from app.pdfpipeline.pdf_io import PdfValidationError
from app.pdfpipeline.rules import is_waveform_bearing_ctmt_signals
from digitization.orientation import has_visual_ecg_waveform
from app.services.audit_service import write_audit_log
from app.services.extraction_persistence import (
    ArtifactWriter,
    StaleOperationError,
    StorageArtifactWriter,
    persist_stage_b_extraction,
    persist_stage_c_extraction,
)
from app.services.storage_service import get_object, put_object
from app.workers._support import request_finalize, run_async

logger = get_logger(__name__)


def _parse_bucket_key(storage_uri: str) -> tuple[str, str]:
    without_scheme = storage_uri.removeprefix("s3://")
    bucket, _, key = without_scheme.partition("/")
    return bucket, key


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _store_artifacts(
    bucket: str, upload_id: uuid.UUID, job_id: str, manifest: DocumentManifest, tmp: Path
) -> dict[int, dict[str, str]]:
    """Upload routed-page images and previews; returns {page_number: {"image": uri, "preview": uri}}."""
    uris: dict[int, dict[str, str]] = {}
    prefix = f"uploads/{upload_id}/pdf/{job_id}"
    for rec in manifest.pages:
        entry: dict[str, str] = {}
        if rec.image_file:
            entry["image"] = put_object(bucket, f"{prefix}/{rec.image_file}", (tmp / rec.image_file).read_bytes())
        if rec.preview_file:
            entry["preview"] = put_object(bucket, f"{prefix}/{rec.preview_file}", (tmp / rec.preview_file).read_bytes())
        uris[rec.page_number] = entry
    return uris


async def _mark_terminal(job_id: str, status: PdfProcessingStatus, error_code: str, audit_action: str) -> None:
    async with AsyncSessionLocal() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.id == uuid.UUID(job_id)))).scalar_one_or_none()
        if job is None:
            return
        job.status, job.error_code, job.completed_at = status, error_code, _now()
        await write_audit_log(
            db, actor_id=None, action=audit_action, resource_type="pdf_processing_job",
            resource_id=job_id, details={"error_code": error_code, "attempts": job.attempts},
        )
        await db.commit()


async def _process_job(job_id: str) -> tuple[list[str], list[str]]:
    """Returns (UploadDocument ids, StageDExtractionTask ids) to dispatch AFTER commit."""
    settings = get_settings()
    async with AsyncSessionLocal() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.id == uuid.UUID(job_id)))).scalar_one_or_none()
        if job is None:
            logger.warning("pdf.job_not_found", job_id=job_id)
            return [], []
        if job.status in (PdfProcessingStatus.completed, PdfProcessingStatus.rejected):
            return [], []  # idempotent: a duplicate delivery must not create duplicate pages
        job.status = PdfProcessingStatus.processing
        job.attempts = (job.attempts or 0) + 1
        job.started_at, job.error_code = _now(), None
        upload_id, source_uri, file_index = job.upload_id, job.source_storage_uri, job.file_index
        await db.commit()

    bucket, key = _parse_bucket_key(source_uri)
    data = get_object(bucket, key)
    cfg = PipelineConfig(max_pages=settings.pdf_max_pages, max_pdf_bytes=settings.pdf_max_bytes)

    printed_ecg: dict[int, dict[str, float]] = {}

    def _run() -> tuple[DocumentManifest, dict[int, dict[str, str]]]:
        with tempfile.TemporaryDirectory(prefix="pdfpipe_") as tmp:  # PHI images: removed on exit
            manifest = process_pdf_bytes(data, cfg, tmp, printed_ecg=printed_ecg)
            return manifest, _store_artifacts(bucket, upload_id, job_id, manifest, Path(tmp))

    try:
        manifest, uris = await asyncio.to_thread(_run)
    except PdfValidationError:
        # Terminal: corrupt / encrypted / over the page limit. Retrying cannot help.
        await _mark_terminal(job_id, PdfProcessingStatus.rejected, "pdf_invalid_or_over_limit", "pdf.processing_rejected")
        request_finalize(upload_id)
        logger.info("pdf.job_rejected", job_id=job_id)
        return [], []

    doc_ids: list[str] = []
    stage_d_task_ids: list[str] = []
    counts: dict[str, int] = {}
    async with AsyncSessionLocal() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.id == uuid.UUID(job_id)))).scalar_one()
        page_rows: list[PdfManifestPage] = []
        has_ctmt_page = False
        for rec in manifest.pages:
            counts[rec.page_type.value] = counts.get(rec.page_type.value, 0) + 1
            if rec.page_type.value == "ctmt":
                has_ctmt_page = True
            page_uris = uris.get(rec.page_number, {})
            legacy_type = to_legacy_document_type(rec.page_type, rec.ctmt_subtype)
            doc_id: uuid.UUID | None = None
            if rec.extraction_status == ExtractionStatus.extracted and legacy_type and "image" in page_uris:
                legacy_phase = to_legacy_phase_name(rec.phase_name)
                doc_id = uuid.uuid4()
                db.add(
                    UploadDocument(
                        id=doc_id,
                        upload_id=upload_id,
                        page_index=file_index * 1000 + rec.page_number - 1,  # max_pages < 1000
                        storage_uri=page_uris["image"],
                        document_type=DocumentType[legacy_type],
                        phase_name=PhaseName[legacy_phase] if legacy_phase else None,
                        status=UploadDocumentStatus.uploaded,
                    )
                )
                doc_ids.append(str(doc_id))
            page_id = uuid.uuid4()
            page_rows.append(
                PdfManifestPage(
                    id=page_id,
                    job_id=job.id,
                    page_number=rec.page_number,
                    page_type=PdfPageType(rec.page_type.value),
                    ctmt_subtype=rec.ctmt_subtype.value if rec.ctmt_subtype else None,
                    phase_name=rec.phase_name,
                    phase_order=rec.phase_order,
                    rule_score=rec.score,
                    confidence_calibrated=rec.confidence_calibrated,
                    text_source=rec.text_source.value,
                    rotation_cw_deg=rec.rotation_cw_deg,
                    orientation_reliable=rec.orientation_reliable,
                    extraction_status=PdfExtractionStatus(rec.extraction_status.value),
                    review_status=PdfReviewStatus(rec.review_status.value),
                    review_reasons=list(rec.review_reasons),
                    signals=list(rec.signals),
                    quality=dict(rec.quality),
                    printed_ecg=printed_ecg.get(rec.page_number, {}),
                    image_uri=page_uris.get("image"),
                    preview_uri=page_uris.get("preview"),
                    upload_document_id=doc_id,
                )
            )
        # PdfManifestPage.upload_document_id references upload_documents.id, and StageDExtractionTask
        # references pdf_manifest_pages.id — flush each tier in order before inserting the next.
        await db.flush()
        db.add_all(page_rows)
        await db.flush()

        for p_row in page_rows:
            eligible_ecg = (
                p_row.page_type == PdfPageType.ecg
                and p_row.extraction_status == PdfExtractionStatus.extracted
                and p_row.review_status != PdfReviewStatus.required
            )
            eligible_ctmt_candidate = (
                p_row.page_type == PdfPageType.ctmt
                and p_row.ctmt_subtype == "stage_capture"
                and p_row.extraction_status == PdfExtractionStatus.extracted
                and p_row.review_status != PdfReviewStatus.required
                and is_waveform_bearing_ctmt_signals(p_row.signals)
            )
            eligible_ctmt_waveform = eligible_ctmt_candidate and has_visual_ecg_waveform(
                data, p_row.page_number - 1
            )
            if eligible_ecg or eligible_ctmt_waveform:
                t_id = uuid.uuid4()
                db.add(
                    StageDExtractionTask(
                        id=t_id,
                        upload_id=upload_id,
                        job_id=job.id,
                        pdf_manifest_page_id=p_row.id,
                        stage_kind="stage_b",
                        operation_id=f"op_{uuid.uuid4().hex}",
                        status="pending",
                    )
                )
                stage_d_task_ids.append(str(t_id))

        if has_ctmt_page:
            t_id = uuid.uuid4()
            db.add(
                StageDExtractionTask(
                    id=t_id,
                    upload_id=upload_id,
                    job_id=job.id,
                    pdf_manifest_page_id=None,
                    stage_kind="stage_c",
                    operation_id=f"op_{uuid.uuid4().hex}",
                    status="pending",
                )
            )
            stage_d_task_ids.append(str(t_id))

        job.status = PdfProcessingStatus.completed
        job.page_count = manifest.page_count
        job.source_doc_id = manifest.source_doc_id
        job.pipeline_version = manifest.pipeline_version
        job.document_flags = list(manifest.document_flags)
        job.groups = manifest.groups
        job.config_snapshot = manifest.config
        job.completed_at = _now()
        await write_audit_log(
            db, actor_id=None, action="pdf.processing_completed", resource_type="pdf_processing_job",
            resource_id=job_id,
            details={  # counts and enum values only (§20.3)
                "page_count": manifest.page_count,
                "pages_by_type": counts,
                "review_required": sum(1 for r in manifest.pages if r.review_status.value == "required"),
                "forwarded_downstream": len(doc_ids),
                "stage_d_tasks_scheduled": len(stage_d_task_ids),
                "document_flags": list(manifest.document_flags),
            },
        )
        await db.commit()
    logger.info(
        "pdf.job_completed",
        job_id=job_id,
        pages=manifest.page_count,
        forwarded=len(doc_ids),
        stage_d_tasks=len(stage_d_task_ids),
    )
    if not doc_ids and not stage_d_task_ids:
        request_finalize(upload_id)
    return doc_ids, stage_d_task_ids


async def _finalize_after_failure(job_id: str) -> None:
    async with AsyncSessionLocal() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.id == uuid.UUID(job_id)))).scalar_one_or_none()
        upload_id = job.upload_id if job else None
    if upload_id is not None:
        request_finalize(upload_id)


def _dispatch_downstream(doc_ids: list[str]) -> None:
    from app.workers.preprocessing_worker import preprocess_document_task

    for doc_id in doc_ids:
        try:
            preprocess_document_task.delay(doc_id)
        except Exception as exc:  # row stays 'uploaded'; visible in the documents API
            logger.error("pdf.downstream_enqueue_failed", document_id=doc_id, error_type=type(exc).__name__)


def _stage_d_enqueued_key(task_id: str) -> str:
    return f"stage_d:enqueued:{task_id}"


def _mark_stage_d_enqueued_sync(task_id: str, ttl_seconds: int = 240) -> None:
    try:
        import redis

        client = redis.from_url(str(get_settings().redis_url), socket_connect_timeout=1.0, socket_timeout=1.0)
        try:
            client.set(_stage_d_enqueued_key(task_id), "1", ex=ttl_seconds)
        finally:
            client.close()
    except Exception:  # noqa: BLE001
        pass


async def _is_stage_d_enqueued_async(task_id: str) -> bool:
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(str(get_settings().redis_url), socket_connect_timeout=1.0, socket_timeout=1.0)
        try:
            return bool(await client.exists(_stage_d_enqueued_key(task_id)))
        finally:
            await client.aclose()
    except Exception:  # noqa: BLE001
        return False


async def _queued_stage_d_task_ids_in_broker_async(max_scan: int = 5000) -> set[str] | None:
    """Return Stage D task IDs currently waiting in the Celery Redis list, or None if unreadable/too large."""
    try:
        import base64
        import json
        import redis.asyncio as aioredis

        client = aioredis.from_url(str(get_settings().celery_broker_url), socket_connect_timeout=1.0, socket_timeout=1.0)
        try:
            qlen = await client.llen("celery")
            if qlen == 0:
                return set()
            if qlen > max_scan:
                return None
            raw_items = await client.lrange("celery", 0, -1)
        finally:
            await client.aclose()

        queued: set[str] = set()
        for raw in raw_items:
            try:
                msg = json.loads(raw)
                headers = msg.get("headers") or {}
                if headers.get("task") != "pdf.extract_stage_d":
                    continue
                body_b64 = msg.get("body")
                if body_b64:
                    decoded = json.loads(base64.b64decode(body_b64).decode("utf-8"))
                    if isinstance(decoded, list) and decoded and isinstance(decoded[0], list) and decoded[0]:
                        queued.add(str(decoded[0][0]))
                        continue
                argsrepr = str(headers.get("argsrepr") or "")
                for token in argsrepr.strip("()[]").split(","):
                    cleaned = token.strip().strip("'\"")
                    if cleaned:
                        queued.add(cleaned)
                        break
            except Exception:  # noqa: BLE001
                continue
        return queued
    except Exception:  # noqa: BLE001
        return None


def _extract_stage_d_ids_from_worker_tasks(worker_map: dict | None) -> set[str]:
    ids: set[str] = set()
    if not worker_map:
        return ids
    for tasks in worker_map.values():
        if not tasks:
            continue
        for t in tasks:
            if t.get("name") != "pdf.extract_stage_d":
                continue
            args = t.get("args")
            if isinstance(args, (list, tuple)) and args:
                ids.add(str(args[0]))
            elif isinstance(args, str):
                for token in args.strip("()[]").split(","):
                    cleaned = token.strip().strip("'\"")
                    if cleaned:
                        ids.add(cleaned)
                        break
    return ids


async def _in_flight_stage_d_task_ids_on_workers_async() -> set[str] | None:
    """Return Stage D task IDs currently active or reserved on Celery workers, or None if inspect fails."""
    import asyncio

    def _inspect() -> set[str] | None:
        try:
            insp = celery_app.control.inspect(timeout=1.5)
            active = insp.active()
            reserved = insp.reserved()
            if active is None and reserved is None:
                return None
            return _extract_stage_d_ids_from_worker_tasks(active) | _extract_stage_d_ids_from_worker_tasks(reserved)
        except Exception:  # noqa: BLE001
            return None

    return await asyncio.to_thread(_inspect)


async def _mark_stage_d_enqueued_async(task_id: str, ttl_seconds: int = 240) -> None:
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(str(get_settings().redis_url), socket_connect_timeout=1.0, socket_timeout=1.0)
        try:
            await client.set(_stage_d_enqueued_key(task_id), "1", ex=ttl_seconds)
        finally:
            await client.aclose()
    except Exception:  # noqa: BLE001
        pass


def _clear_stage_d_enqueued_sync(task_id: str) -> None:
    try:
        import redis

        client = redis.from_url(str(get_settings().redis_url), socket_connect_timeout=1.0, socket_timeout=1.0)
        try:
            client.delete(_stage_d_enqueued_key(task_id))
        finally:
            client.close()
    except Exception:  # noqa: BLE001
        pass


def _dispatch_stage_d_tasks(task_ids: list[str]) -> None:
    for tid in task_ids:
        try:
            extract_stage_d_task.delay(tid)
            _mark_stage_d_enqueued_sync(tid)
        except Exception as exc:  # broker outage: task stays 'pending' in PostgreSQL for recovery
            logger.error("pdf.stage_d_enqueue_failed", task_id=tid, error_type=type(exc).__name__)


async def execute_stage_d_task(
    db,
    task_id: uuid.UUID,
    *,
    artifact_writer: ArtifactWriter | None = None,
    rerun: bool = False,
) -> str:
    """Execute one durable Stage B or Stage C extraction task."""
    settings = get_settings()
    task = (
        await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.id == task_id).with_for_update())
    ).scalar_one_or_none()
    if task is None:
        return "missing"
    if task.status in ("completed", "skipped") and not rerun:
        return task.status

    if rerun:
        task.operation_id = f"op_{uuid.uuid4().hex}"
    task.attempts = (task.attempts or 0) + 1
    task.error_code = None

    job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.id == task.job_id))).scalar_one()
    bucket, key = _parse_bucket_key(job.source_storage_uri)
    pdf_bytes = get_object(bucket, key)
    writer = artifact_writer or StorageArtifactWriter(settings.s3_bucket_uploads)

    try:
        if task.stage_kind == "stage_b":
            from digitization.pipeline import digitize_ecg_pdf

            if task.pdf_manifest_page_id is None:
                raise ValueError("Stage B task requires pdf_manifest_page_id")
            page = (
                await db.execute(select(PdfManifestPage).where(PdfManifestPage.id == task.pdf_manifest_page_id))
            ).scalar_one()
            res = digitize_ecg_pdf(pdf_bytes, page_index=page.page_number - 1, dpi=150)
            await persist_stage_b_extraction(
                db,
                pdf_manifest_page_id=page.id,
                result=res,
                artifact_writer=writer,
                operation_id=task.operation_id,
                rerun=rerun,
                preview_rotation_cw_deg=int(page.rotation_cw_deg or 0),
            )
        elif task.stage_kind == "stage_c":
            from ctmt_extraction import parse_ctmt_pdf

            res = parse_ctmt_pdf(pdf_bytes)
            await persist_stage_c_extraction(
                db,
                job_id=job.id,
                result=res,
                artifact_writer=writer,
                operation_id=task.operation_id,
                rerun=rerun,
            )
        else:
            raise ValueError(f"Unknown stage_kind: {task.stage_kind}")
        task.status = "completed"
    except StaleOperationError:
        task.status = "skipped"
        task.error_code = "stale_operation"
    except Exception as exc:
        task.status = "failed"
        task.error_code = type(exc).__name__[:64]

    await db.commit()
    return task.status


async def recover_pending_stage_d_tasks(
    db,
    *,
    upload_id: uuid.UUID | None = None,
    artifact_writer: ArtifactWriter | None = None,
    older_than_seconds: int = 0,
    enqueue_only: bool = False,
) -> list[uuid.UUID]:
    """Recover durable 'pending' Stage D tasks (e.g. after a broker outage).

    Uses SKIP LOCKED and an age filter + updated_at bump so repeated Beat sweeps
    cannot flood the queue with duplicate tasks while work is in flight.
    """
    from datetime import timedelta

    stmt = (
        select(StageDExtractionTask)
        .where(StageDExtractionTask.status == "pending")
        .with_for_update(skip_locked=True)
        .order_by(StageDExtractionTask.created_at)
    )
    if upload_id is not None:
        stmt = stmt.where(StageDExtractionTask.upload_id == upload_id)
    if older_than_seconds > 0:
        cutoff = _now() - timedelta(seconds=older_than_seconds)
        stmt = stmt.where(StageDExtractionTask.updated_at <= cutoff)

    tasks = list((await db.execute(stmt)).scalars().all())
    if not tasks:
        await db.commit()
        return []

    if enqueue_only:
        dispatched: list[uuid.UUID] = []
        now = _now()
        queued_in_broker = await _queued_stage_d_task_ids_in_broker_async()
        in_flight_on_workers = await _in_flight_stage_d_task_ids_on_workers_async()
        for t in tasks:
            tid_str = str(t.id)
            if queued_in_broker is not None and tid_str in queued_in_broker:
                continue
            if in_flight_on_workers is not None and tid_str in in_flight_on_workers:
                continue
            if await _is_stage_d_enqueued_async(tid_str):
                # Recover only if we positively verified the task is neither queued nor reserved/active on workers.
                if queued_in_broker is None or in_flight_on_workers is None or tid_str in queued_in_broker:
                    continue
            try:
                extract_stage_d_task.delay(tid_str)
                await _mark_stage_d_enqueued_async(tid_str)
                t.updated_at = now
                dispatched.append(t.id)
            except Exception as exc:
                logger.error("pdf.stage_d_recovery_enqueue_failed", task_id=tid_str, error_type=type(exc).__name__)
        await db.commit()
        return dispatched

    task_ids = [t.id for t in tasks]
    await db.commit()
    for tid in task_ids:
        await execute_stage_d_task(db, tid, artifact_writer=artifact_writer, rerun=False)
    return task_ids


@celery_app.task(name="pdf.recover_pending_stage_d")
def recover_pending_stage_d_task() -> int:
    async def _sweep() -> int:
        async with AsyncSessionLocal() as db:
            ids = await recover_pending_stage_d_tasks(db, older_than_seconds=300, enqueue_only=True)
            return len(ids)

    return run_async(_sweep())


@celery_app.task(name="pdf.extract_stage_d", bind=True, max_retries=3)
def extract_stage_d_task(self, task_id: str) -> None:
    _clear_stage_d_enqueued_sync(task_id)
    async def _run_task() -> uuid.UUID | None:
        async with AsyncSessionLocal() as db:
            tid = uuid.UUID(task_id)
            await execute_stage_d_task(db, tid)
            row = (await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.id == tid))).scalar_one_or_none()
            return row.upload_id if row else None

    upload_id = run_async(_run_task())
    if upload_id is not None:
        request_finalize(upload_id)


@celery_app.task(name="pdf.process_job", bind=True, max_retries=3)
def process_pdf_job_task(self, job_id: str) -> None:
    try:
        doc_ids, stage_d_task_ids = run_async(_process_job(job_id))
    except Exception as exc:
        logger.error("pdf.job_error", job_id=job_id, error_type=type(exc).__name__)  # never log file content
        if self.request.retries >= self.max_retries:
            run_async(_mark_terminal(job_id, PdfProcessingStatus.failed, "processing_error", "pdf.processing_failed"))
            run_async(_finalize_after_failure(job_id))
            return
        raise self.retry(exc=exc, countdown=30) from exc
    _dispatch_downstream(doc_ids)
    _dispatch_stage_d_tasks(stage_d_task_ids)
