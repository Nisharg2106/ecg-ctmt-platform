"""Shared worker helpers: retry-or-fail (spec 8.1) and the upload finalisation trigger."""
import asyncio
import uuid

from sqlalchemy import select

from app.core.logging import get_logger
from app.models.base import AsyncSessionLocal, engine
from app.models.enums import UploadDocumentStatus
from app.models.uploads import UploadDocument
from app.orchestration.state import DOC_FAILED, DOC_REJECTED, DOC_REPORTED
from app.services.audit_service import write_audit_log
from app.services.upload_finalizer import finalize_upload

logger = get_logger(__name__)
_FINAL = DOC_FAILED | DOC_REJECTED | DOC_REPORTED


async def _with_pool_cleanup(coro):
    try:
        return await coro
    finally:
        # asyncpg connections are bound to the event loop that opened them. Every Celery task gets its own loop
        # (asyncio.run), so pooled connections must be closed in THIS loop or the next task reuses a connection from a
        # dead loop ("Event loop is closed" / "attached to a different loop"), which made tasks fail and retry.
        await engine.dispose()


def run_async(coro):
    """Run one task's coroutine on a fresh loop and release its pooled DB connections before the loop closes."""
    return asyncio.run(_with_pool_cleanup(coro))


async def _mark_failed(document_id: str, stage: str, error_type: str) -> None:
    async with AsyncSessionLocal() as db:
        doc = (await db.execute(select(UploadDocument).where(UploadDocument.id == uuid.UUID(document_id)))).scalar_one_or_none()
        if doc is None:
            return
        upload_id = doc.upload_id
        if doc.status.value not in _FINAL:
            doc.status = UploadDocumentStatus.failed
            doc.rejection_reason = f"{stage}:{error_type}"[:200]          # stage + exception class only, never content
            await write_audit_log(
                db, actor_id=None, action="document.failed", resource_type="upload_document", resource_id=document_id,
                details={"stage": stage, "error_type": error_type},
            )
            await db.commit()
    async with AsyncSessionLocal() as db:                                    # a failed last page must still let the upload settle
        await finalize_upload(db, upload_id)


def fail_or_retry(task, document_id: str, stage: str, exc: Exception, *, retryable: bool = True) -> None:
    """Retry while attempts remain; afterwards transition the document to `failed` (retryable from that stage, not from scratch)."""
    if retryable and task.request.retries < task.max_retries:
        raise task.retry(exc=exc, countdown=30) from exc
    try:
        run_async(_mark_failed(document_id, stage, type(exc).__name__))
    except Exception as inner:  # never mask the original failure; the document stays visible as in-flight in the status API
        logger.error("document.mark_failed_error", document_id=document_id, error_type=type(inner).__name__)


def request_finalize(upload_id: uuid.UUID | str) -> None:
    from app.workers.upload_finalizer_worker import finalize_upload_task

    try:
        finalize_upload_task.delay(str(upload_id))
    except Exception as exc:  # broker outage: the next page/job event or a manual re-run will finalize
        logger.error("upload.finalize_enqueue_failed", upload_id=str(upload_id), error_type=type(exc).__name__)
