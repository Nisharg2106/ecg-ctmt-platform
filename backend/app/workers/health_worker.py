"""
Non-clinical worker health check task for safe integration verification.

Does not read, process, or persist any patient or clinical records.
"""
from app.core.celery_app import celery_app


@celery_app.task(name="health.ping", bind=True)
def ping_task(self, nonce: str) -> dict[str, str]:
    """Simple ping-pong task for worker liveness verification."""
    return {"status": "PONG", "nonce": nonce}
