"""Preprocessing worker — §7.1. Denoise/deskew/perspective-correct + quality gate."""
import uuid

from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.logging import get_logger
from app.workers._support import fail_or_retry, request_finalize, run_async
from app.ml.preprocessing.preprocess import preprocess_image
from app.models.base import AsyncSessionLocal
from app.models.enums import UploadDocumentStatus
from app.models.pipeline import PreprocessingResult
from app.models.uploads import UploadDocument
from app.services.storage_service import get_object, put_object

logger = get_logger(__name__)
settings = get_settings()


def _parse_bucket_key(storage_uri: str) -> tuple[str, str]:
    # storage_uri format: s3://<bucket>/<key>
    without_scheme = storage_uri.removeprefix("s3://")
    bucket, _, key = without_scheme.partition("/")
    return bucket, key


async def _preprocess_document(document_id: str) -> None:
    gate_passed = False
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UploadDocument).where(UploadDocument.id == uuid.UUID(document_id)))
        doc = result.scalar_one_or_none()
        if doc is None:
            return

        bucket, key = _parse_bucket_key(doc.storage_uri)
        raw_bytes = get_object(bucket, key)
        outcome = preprocess_image(raw_bytes)
        gate_passed = outcome.quality_gate_passed

        # Persist the corrected image alongside the original so downstream
        # OCR/digitization stages read the cleaned-up version.
        import cv2

        success, encoded = cv2.imencode(".png", outcome.image)
        if success:
            processed_key = f"uploads/{doc.upload_id}/processed/{doc.id}.png"
            processed_uri = put_object(bucket, processed_key, encoded.tobytes())
        else:
            processed_uri = doc.storage_uri

        db.add(
            PreprocessingResult(
                upload_document_id=doc.id,
                denoise_applied=outcome.denoise_applied,
                deskew_angle_deg=outcome.deskew_angle_deg,
                perspective_corrected=outcome.perspective_corrected,
                quality_score=outcome.quality_score,
                quality_gate_passed=outcome.quality_gate_passed,
            )
        )
        if gate_passed:
            doc.storage_uri = processed_uri  # working copy now points at the cleaned image
            doc.status = UploadDocumentStatus.preprocessed
        else:
            doc.status = UploadDocumentStatus.rejected
            doc.rejection_reason = outcome.rejection_reason or "Image quality below threshold — see F2."
        upload_id = doc.upload_id
        await db.commit()
        logger.info(
            "preprocessing.completed",
            document_id=document_id,
            gate_passed=gate_passed,
            quality_score=outcome.quality_score,
        )

    if gate_passed:
        from app.workers.ocr_worker import ocr_document_task

        ocr_document_task.delay(document_id)
    else:
        request_finalize(upload_id)  # rejected page: it will never trigger the upload-level decision itself


@celery_app.task(name="preprocessing.preprocess_document", bind=True, max_retries=3)
def preprocess_document_task(self, document_id: str) -> None:
    try:
        run_async(_preprocess_document(document_id))
    except Exception as exc:
        logger.error("preprocessing.failed", document_id=document_id, error_type=type(exc).__name__)  # never log content
        fail_or_retry(self, document_id, "preprocessing", exc)

