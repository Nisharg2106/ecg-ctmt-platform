"""
Document triage worker — §7.0.

Wires app/ml/triage/classify.py in. Out-of-scope pages are rejected
individually with a specific reason (§7.0 point 2) and the pipeline stops
for that page — only accepted pages chain to preprocessing (point 3).
tmt_stage_median_capture pages get a phase_name from the classifier's
header-text detection where possible; if illegible, phase_name stays
null and the page is left for manual clinician tagging in the review UI
(§7.0 point 4) rather than being silently misassigned.
"""
import uuid

import cv2
import numpy as np
from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.logging import get_logger
from app.workers._support import fail_or_retry, request_finalize, run_async
from app.ml.triage.classify import classify_document
from app.models.base import AsyncSessionLocal
from app.models.enums import DocumentType, UploadDocumentStatus
from app.models.uploads import UploadDocument
from app.services.audit_service import write_audit_log
from app.services.storage_service import get_object

logger = get_logger(__name__)


def _parse_bucket_key(storage_uri: str) -> tuple[str, str]:
    without_scheme = storage_uri.removeprefix("s3://")
    bucket, _, key = without_scheme.partition("/")
    return bucket, key


async def _triage_document(document_id: str) -> None:
    accepted = False
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UploadDocument).where(UploadDocument.id == uuid.UUID(document_id)))
        doc = result.scalar_one_or_none()
        if doc is None:
            logger.warning("triage.document_not_found", document_id=document_id)
            return

        doc.status = UploadDocumentStatus.preprocessing

        bucket, key = _parse_bucket_key(doc.storage_uri)
        raw_bytes = get_object(bucket, key)
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)

        triage_result = None
        if gray is None:
            doc.document_type = DocumentType.out_of_scope
            doc.status = UploadDocumentStatus.rejected
            doc.rejection_reason = "Could not decode this page as an image."
        else:
            triage_result = classify_document(gray)
            doc.document_type = triage_result.document_type
            doc.phase_name = triage_result.phase_name

            if triage_result.document_type == DocumentType.out_of_scope:
                doc.status = UploadDocumentStatus.rejected
                doc.rejection_reason = triage_result.rejection_reason
            else:
                accepted = True

        upload_id = doc.upload_id
        await write_audit_log(
            db,
            actor_id=None,
            action="triage.classified",
            resource_type="upload_document",
            resource_id=str(doc.id),
            details={
                "document_type": doc.document_type.value if doc.document_type else None,
                "phase_name": doc.phase_name.value if doc.phase_name else None,
                "confidence": triage_result.confidence if triage_result else 0.0,
                "accepted": accepted,
            },
        )
        await db.commit()

        logger.info(
            "triage.completed",
            document_id=document_id,
            document_type=doc.document_type.value if doc.document_type else None,
            accepted=accepted,
        )

    if accepted:
        from app.workers.preprocessing_worker import preprocess_document_task

        preprocess_document_task.delay(document_id)
    else:
        request_finalize(upload_id)  # rejected page: it will never trigger the upload-level decision itself


@celery_app.task(name="triage.triage_document", bind=True, max_retries=3)
def triage_document_task(self, document_id: str) -> None:
    try:
        run_async(_triage_document(document_id))
    except Exception as exc:
        logger.error("triage.failed", document_id=document_id, error_type=type(exc).__name__)  # never log content
        fail_or_retry(self, document_id, "triage", exc)
