"""
OCR / field extraction worker — §7.2.

Wires the printed-text Tesseract path (app/ml/ocr/extract.py) in. The
handwriting path (§7.2 point 4) is still a documented TODO — see
app/ml/ocr/handwriting.py — pending a fine-tuned TrOCR checkpoint.
"""
import uuid

import cv2
import numpy as np
from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.logging import get_logger
from app.workers._support import fail_or_retry, run_async
from app.ml.ocr.extract import extract_header_fields
from app.ml.ocr.handwriting import HANDWRITING_DEFAULT_CONFIDENCE
from app.models.base import AsyncSessionLocal
from app.models.enums import FieldSource, UploadDocumentStatus
from app.models.pipeline import ExtractedField
from app.models.uploads import UploadDocument
from app.services.storage_service import get_object

logger = get_logger(__name__)
settings = get_settings()


def _parse_bucket_key(storage_uri: str) -> tuple[str, str]:
    without_scheme = storage_uri.removeprefix("s3://")
    bucket, _, key = without_scheme.partition("/")
    return bucket, key


async def _ocr_document(document_id: str) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UploadDocument).where(UploadDocument.id == uuid.UUID(document_id)))
        doc = result.scalar_one_or_none()
        if doc is None:
            return

        doc.status = UploadDocumentStatus.ocr_in_progress
        await db.flush()

        bucket, key = _parse_bucket_key(doc.storage_uri)
        raw_bytes = get_object(bucket, key)
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)

        fields = extract_header_fields(gray) if gray is not None else []
        if not fields:
            logger.warning("ocr.no_fields_extracted", document_id=document_id)

        for f in fields:
            db.add(
                ExtractedField(
                    upload_document_id=doc.id,
                    field_name=f.field_name,
                    field_value=f.field_value,
                    confidence=f.confidence,
                    requires_review=f.confidence < settings.field_confidence_review_threshold,
                    source=FieldSource.ocr,
                )
            )

        # §7.2 point 4: handwriting path is mandatory, not optional — even
        # though the model isn't wired in yet, we record that a
        # handwritten-impression field is *expected* and unresolved, so the
        # review UI surfaces it rather than silently omitting it.
        db.add(
            ExtractedField(
                upload_document_id=doc.id,
                field_name="clinical_impression_handwritten",
                field_value="",
                confidence=HANDWRITING_DEFAULT_CONFIDENCE,
                requires_review=True,
                source=FieldSource.ocr,
            )
        )

        doc.status = UploadDocumentStatus.ocr_done
        await db.commit()
        logger.info("ocr.completed", document_id=document_id, field_count=len(fields) + 1)

    from app.workers.digitization_worker import digitize_document_task

    digitize_document_task.delay(document_id)


@celery_app.task(name="ocr.ocr_document", bind=True, max_retries=3)
def ocr_document_task(self, document_id: str) -> None:
    try:
        run_async(_ocr_document(document_id))
    except Exception as exc:
        logger.error("ocr.failed", document_id=document_id, error_type=type(exc).__name__)  # never log content
        fail_or_retry(self, document_id, "ocr", exc)
