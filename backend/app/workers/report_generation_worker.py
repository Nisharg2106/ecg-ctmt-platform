"""
Report generation worker (spec 13, Phase 1 templated variant).

CHANGED in Phase 6: this task used to create one DraftReport per PAGE, so a 13-page PDF produced 13 pending reports.
It now only signals "this page has finished its chain" and asks the finalizer to create the upload's SINGLE draft once
every page has settled (see app/services/upload_finalizer.py). The draft is always `pending_review`; only
app/services/review_service.py (the hard gate, spec 8.3) can move it further. The narrative is a counts-only template that
states clinical predictions are disabled; it is not LLM-generated and contains no findings.
"""
import uuid

from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.logging import get_logger
from app.models.base import AsyncSessionLocal
from app.models.uploads import UploadDocument
from app.services.upload_finalizer import finalize_upload
from app.workers._support import fail_or_retry, run_async

logger = get_logger(__name__)


async def _generate_report(document_id: str) -> None:
    async with AsyncSessionLocal() as db:
        doc = (await db.execute(select(UploadDocument).where(UploadDocument.id == uuid.UUID(document_id)))).scalar_one_or_none()
        if doc is None:
            return
        upload_id = doc.upload_id
    async with AsyncSessionLocal() as db:
        draft_id = await finalize_upload(db, upload_id)
    logger.info("report_generation.page_done", document_id=document_id, draft_created=draft_id is not None)


@celery_app.task(name="report_generation.generate_report", bind=True, max_retries=3)
def generate_report_task(self, document_id: str) -> None:
    try:
        run_async(_generate_report(document_id))
    except Exception as exc:
        logger.error("report_generation.failed", document_id=document_id, error_type=type(exc).__name__)
        fail_or_retry(self, document_id, "report_generation", exc)
