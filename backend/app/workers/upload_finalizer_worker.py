"""Celery entry point for upload-level finalisation (see app/services/upload_finalizer.py)."""

from app.workers._support import run_async
import uuid

from app.core.celery_app import celery_app
from app.core.logging import get_logger
from app.models.base import AsyncSessionLocal
from app.services.upload_finalizer import finalize_upload

logger = get_logger(__name__)


async def _finalize(upload_id: str) -> None:
    async with AsyncSessionLocal() as db:
        await finalize_upload(db, uuid.UUID(upload_id))


@celery_app.task(name="upload.finalize", bind=True, max_retries=5)
def finalize_upload_task(self, upload_id: str) -> None:
    try:
        run_async(_finalize(upload_id))
    except Exception as exc:  # transient DB errors: retry; the operation is idempotent (row lock + draft-exists check)
        logger.error("upload.finalize_failed", upload_id=upload_id, error_type=type(exc).__name__)
        if self.request.retries >= self.max_retries:
            return
        raise self.retry(exc=exc, countdown=15) from exc
