"""
Explainability worker (spec 12) - NOT IMPLEMENTED, and deliberately inert.

No model produces findings (clinical predictions are disabled), so there is nothing to explain: this step produces NO
Grad-CAM/SHAP artifact and the UI must not show one. It only advances the page's state (generating_report) so the upload
can settle. When a validated model exists, real attribution (captum / shap) belongs here and the artifact URI should be
stored on the finding row.
"""
import uuid

from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.logging import get_logger
from app.workers._support import fail_or_retry, run_async
from app.models.base import AsyncSessionLocal
from app.models.enums import UploadDocumentStatus
from app.models.uploads import UploadDocument

logger = get_logger(__name__)


async def _explain_document(document_id: str) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UploadDocument).where(UploadDocument.id == uuid.UUID(document_id)))
        doc = result.scalar_one_or_none()
        if doc is None:
            return

        # No explainability artifact is generated (see module docstring).
        doc.status = UploadDocumentStatus.generating_report
        await db.commit()
        logger.info("explainability.completed", document_id=document_id)

    from app.workers.report_generation_worker import generate_report_task

    generate_report_task.delay(document_id)


@celery_app.task(name="explainability.explain_document", bind=True, max_retries=3)
def explain_document_task(self, document_id: str) -> None:
    try:
        run_async(_explain_document(document_id))
    except Exception as exc:
        logger.error("explainability.failed", document_id=document_id, error_type=type(exc).__name__)  # never log content
        fail_or_retry(self, document_id, "explainability", exc)
