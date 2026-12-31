"""
Isolated Synthetic Demonstration Endpoints.

Provides fixed synthetic mock fixtures for UI testing and layout verification.
Guarantees:
- Completely separate from patient upload endpoints.
- patient_id=None and report_id=None.
- Zero clinical database reads or writes.
- Zero PyTorch models initialized or invoked.
- Persistent label: SYNTHETIC DEMO ONLY — FOR UI TESTING.
"""
from fastapi import APIRouter, Depends

from app.core.security import CurrentUser, require_role
from app.schemas.multimodal_inference import MultimodalResultsSummaryRead
from app.services.multimodal_inference_service import build_synthetic_demo_summary

router = APIRouter(prefix="/demo", tags=["demo"])


@router.get("/multimodal-results", response_model=MultimodalResultsSummaryRead)
async def get_demo_multimodal_results(
    _: CurrentUser = Depends(require_role("clinician", "admin")),
) -> MultimodalResultsSummaryRead:
    """
    Returns an isolated synthetic demonstration summary for UI testing.
    Zero patient association (patient_id=null, report_id=null).
    Does not touch clinical databases or invoke ML models.
    """
    return build_synthetic_demo_summary()
