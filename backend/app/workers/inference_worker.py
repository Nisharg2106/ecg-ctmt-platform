"""
Classification worker.

SAFETY: no clinical model is trained, validated or approved yet (the prediction
target and reference standard are undecided). This worker therefore does NOT
emit findings. It previously wrote a hardcoded "sinus_rhythm_normal" (p=0.97)
row for every document; that fabricated output has been removed.

Clinical inference is gated behind ``settings.clinical_predictions_enabled``
(default False). Enabling it without a registered, validated model raises, so
nothing can be silently faked. Real model wiring is Phase 4/6.
"""
import uuid

from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.logging import get_logger
from app.workers._support import fail_or_retry, run_async
from app.models.base import AsyncSessionLocal
from app.models.enums import UploadDocumentStatus
from app.models.uploads import UploadDocument

logger = get_logger(__name__)


async def _classify_document(document_id: str) -> None:
    if get_settings().clinical_predictions_enabled:
        raise NotImplementedError(
            "clinical_predictions_enabled=True but no validated model is registered; refusing to fabricate output"
        )

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UploadDocument).where(UploadDocument.id == uuid.UUID(document_id)))
        doc = result.scalar_one_or_none()
        if doc is None:
            return
        # Status is advanced so the rest of the pipeline (quality/explain/report/review) still runs,
        # but NO EcgFinding row is created: clinical predictions are unavailable.
        doc.status = UploadDocumentStatus.classified
        await db.commit()
        logger.info("classification.skipped_predictions_disabled", document_id=document_id)

    from app.workers.explainability_worker import explain_document_task

    explain_document_task.delay(document_id)


@celery_app.task(name="inference.classify_document", bind=True, max_retries=3)
def classify_document_task(self, document_id: str) -> None:
    try:
        run_async(_classify_document(document_id))
    except NotImplementedError as exc:  # configuration error: retrying cannot help, fail the page now
        logger.error("classification.misconfigured", document_id=document_id)
        fail_or_retry(self, document_id, "classification", exc, retryable=False)
    except Exception as exc:
        logger.error("classification.failed", document_id=document_id, error_type=type(exc).__name__)  # never log content
        fail_or_retry(self, document_id, "classification", exc)
