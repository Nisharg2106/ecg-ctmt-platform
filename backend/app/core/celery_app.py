"""
Celery application instance.

Each pipeline stage (§3.1) is registered as an independent, retryable task
in app/workers/. A failure in one stage (e.g. digitization) must not lose
results already persisted by an earlier stage (e.g. OCR) — this is why
each worker task reads its input from the DB/object storage rather than
from an in-memory chain payload, and writes its own result before
returning.
"""
from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "ecg_ctmt_platform",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=[
        "app.workers.triage_worker",
        "app.workers.pdf_pipeline_worker",
        "app.workers.upload_finalizer_worker",
        "app.workers.preprocessing_worker",
        "app.workers.ocr_worker",
        "app.workers.digitization_worker",
        "app.workers.inference_worker",
        "app.workers.explainability_worker",
        "app.workers.report_generation_worker",
        "app.workers.health_worker",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Kolkata",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    # Per-task retry defaults; individual tasks may override.
    task_default_retry_delay=30,
    task_annotations={"*": {"max_retries": 3}},
    beat_schedule={
        "recover-pending-stage-d-every-60s": {
            "task": "pdf.recover_pending_stage_d",
            "schedule": 60.0,
        },
    },
)
