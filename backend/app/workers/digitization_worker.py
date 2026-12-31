"""
ECG digitization worker — §7.3.

Wires in app/ml/digitization/digitize.py (grid detection + calibration +
trace extraction + SNR). Reads the OCR'd paper-speed/gain fields (§7.2
point 3) as a cross-check input rather than assuming fixed values.
"""
import uuid

import cv2
import numpy as np
from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.logging import get_logger
from app.workers._support import fail_or_retry, run_async
from app.ml.digitization.digitize import digitize_lead
from app.models.base import AsyncSessionLocal
from app.models.enums import CalibrationSource, UploadDocumentStatus
from app.models.pipeline import DigitizedSignal, ExtractedField
from app.models.uploads import UploadDocument
from app.services.storage_service import get_object, put_object

logger = get_logger(__name__)


def _parse_bucket_key(storage_uri: str) -> tuple[str, str]:
    without_scheme = storage_uri.removeprefix("s3://")
    bucket, _, key = without_scheme.partition("/")
    return bucket, key


async def _digitize_document(document_id: str) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UploadDocument).where(UploadDocument.id == uuid.UUID(document_id)))
        doc = result.scalar_one_or_none()
        if doc is None:
            return

        doc.status = UploadDocumentStatus.digitizing
        await db.flush()

        fields_result = await db.execute(
            select(ExtractedField).where(ExtractedField.upload_document_id == doc.id)
        )
        fields = {f.field_name: f.field_value for f in fields_result.scalars().all()}
        ocr_speed = float(fields["paper_speed_mm_per_s"]) if "paper_speed_mm_per_s" in fields else None
        ocr_gain = float(fields["gain_mm_per_mV"]) if "gain_mm_per_mV" in fields else None

        bucket, key = _parse_bucket_key(doc.storage_uri)
        raw_bytes = get_object(bucket, key)
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)

        if gray is not None:
            result_dig = digitize_lead(gray, ocr_paper_speed_mm_s=ocr_speed, ocr_gain_mm_per_mV=ocr_gain)
            signal_key = f"uploads/{doc.upload_id}/signals/{doc.id}_lead_II.npy"
            buf = result_dig.signal.astype(np.float32).tobytes()
            signal_uri = put_object(bucket, signal_key, buf)

            db.add(
                DigitizedSignal(
                    upload_document_id=doc.id,
                    lead_name="II",
                    sampling_rate_hz=result_dig.sampling_rate_hz,
                    calibration_mv_per_pixel=result_dig.calibration_mv_per_pixel,
                    calibration_ms_per_pixel=result_dig.calibration_ms_per_pixel,
                    calibration_source=(
                        CalibrationSource.measured_from_grid
                        if result_dig.grid_detected
                        else CalibrationSource.ocr_extracted
                    ),
                    signal_data_uri=signal_uri,
                    signal_quality_snr=result_dig.snr,
                )
            )
        else:
            logger.warning("digitization.image_decode_failed", document_id=document_id)

        doc.status = UploadDocumentStatus.digitized
        await db.commit()
        logger.info("digitization.completed", document_id=document_id)

    from app.workers.inference_worker import classify_document_task

    classify_document_task.delay(document_id)


@celery_app.task(name="digitization.digitize_document", bind=True, max_retries=3)
def digitize_document_task(self, document_id: str) -> None:
    try:
        run_async(_digitize_document(document_id))
    except Exception as exc:
        logger.error("digitization.failed", document_id=document_id, error_type=type(exc).__name__)  # never log content
        fail_or_retry(self, document_id, "digitization", exc)
