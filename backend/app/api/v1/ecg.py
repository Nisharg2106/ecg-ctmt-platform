"""
ECG 12-Lead Visualization & Validation API Endpoints.
Provides calibrated synthetic 12-lead waveforms, simulation scenarios,
and digital signal validation.

Strictly non-clinical research data only (§15).
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from app.schemas.ecg import (
    EcgScenarioInfo,
    EcgSignalResponse,
    EcgValidationRequest,
    EcgValidationResponse,
)
from app.services.ecg_service import (
    generate_synthetic_12lead_ecg,
    list_available_scenarios,
    validate_and_preprocess_uploaded_ecg,
)

router = APIRouter(prefix="/ecg", tags=["ecg-visualization"])


@router.get(
    "/scenarios",
    response_model=list[EcgScenarioInfo],
    summary="List available ECG simulation scenarios",
)
async def get_ecg_scenarios() -> list[EcgScenarioInfo]:
    """Returns metadata for all available synthetic cardiac rhythm scenarios."""
    return list_available_scenarios()


@router.get(
    "/synthetic",
    response_model=EcgSignalResponse,
    summary="Generate calibrated 12-lead synthetic ECG signal",
)
async def get_synthetic_ecg(
    scenario: str = Query(
        default="normal_sinus",
        description="Scenario ID (e.g. 'normal_sinus', 'sinus_bradycardia', 'sinus_tachycardia', 'st_depression_ischemia', 'artifact_tremor')",
    ),
    duration_seconds: float = Query(
        default=10.0,
        ge=1.0,
        le=30.0,
        description="Recording duration in seconds (1.0 to 30.0)",
    ),
    sampling_rate_hz: float = Query(
        default=500.0,
        ge=100.0,
        le=1000.0,
        description="Sampling frequency in Hz (standard is 500 Hz)",
    ),
    paper_speed_mm_s: float = Query(
        default=25.0,
        description="ECG paper speed in mm/s (standard: 25 mm/s, diagnostic: 50 mm/s)",
    ),
    gain_mm_per_mv: float = Query(
        default=10.0,
        description="Voltage sensitivity gain in mm/mV (standard: 10 mm/mV, options: 5, 10, 20)",
    ),
    normalizer_mode: str = Query(
        default="zscore",
        pattern="^(zscore|robust)$",
        description="Normalization mode ('zscore' or 'robust')",
    ),
) -> EcgSignalResponse:
    """
    Generates a calibrated 12-lead ECG waveform dataset with both raw millivolt
    and preprocessed (EcgWaveformNormalizer) time series.
    """
    try:
        return generate_synthetic_12lead_ecg(
            scenario_id=scenario,
            duration_s=duration_seconds,
            sampling_rate_hz=sampling_rate_hz,
            paper_speed_mm_s=paper_speed_mm_s,
            gain_mm_per_mv=gain_mm_per_mv,
            normalizer_mode=normalizer_mode,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate synthetic ECG waveform: {str(exc)}",
        ) from exc


@router.post(
    "/validate",
    response_model=EcgValidationResponse,
    summary="Validate and preprocess multi-lead digital ECG waveform",
)
async def validate_ecg(request: EcgValidationRequest) -> EcgValidationResponse:
    """
    Validates dimensions, sample counts, non-finite values, and flatlines
    for an input digital signal matrix, and returns normalized waveforms.
    """
    try:
        return validate_and_preprocess_uploaded_ecg(request)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"ECG validation failed: {str(exc)}",
        ) from exc
