"""ECG Digitization Feasibility Package.

Stage B component of the ECG-CTMT Multimodal Research Platform.
Provides deterministic, non-destructive digitization of ECG PDF reports
into calibrated numerical waveform arrays.
"""

from .schema import (
    CalibrationResult,
    CalibrationState,
    DigitizationResult,
    GridDetectionResult,
    LayoutType,
    LeadExtractionStatus,
    LeadValidationMetrics,
    LeadWaveform,
)

__all__ = [
    "CalibrationState",
    "LeadExtractionStatus",
    "LayoutType",
    "GridDetectionResult",
    "CalibrationResult",
    "LeadWaveform",
    "LeadValidationMetrics",
    "DigitizationResult",
]
