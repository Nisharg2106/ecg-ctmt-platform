"""Data schemas and contracts for Phase 11 Stage B ECG Digitization."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class CalibrationState(str, Enum):
    """Explicit multi-state calibration classification."""
    GROUND_TRUTH_KNOWN = "GROUND_TRUTH_KNOWN"
    DETECTED = "DETECTED"
    USER_SUPPLIED = "USER_SUPPLIED"
    UNKNOWN = "UNKNOWN"
    FAILED = "FAILED"


class LeadExtractionStatus(str, Enum):
    """Status of waveform extraction for an individual lead."""
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    OVERLAP_OR_CLIPPED = "OVERLAP_OR_CLIPPED"
    UNCALIBRATED = "UNCALIBRATED"
    FAILED = "FAILED"
    MISSING_LEAD = "MISSING_LEAD"
    UNSUPPORTED = "UNSUPPORTED"


class LayoutType(str, Enum):
    """ECG visual layout type."""
    LAYOUT_3X4_RHYTHM = "3x4_rhythm"
    LAYOUT_3X4_CLIPPED_LEFT = "3x4_clipped_left"
    LAYOUT_3X3_RHYTHM = "3x3_rhythm"
    LAYOUT_6X2 = "6x2"
    LAYOUT_12X1 = "12x1"
    COMPOSITE_2STRIP = "composite_2strip"
    UNKNOWN = "unknown"


@dataclass
class GridDetectionResult:
    """ECG plotting grid detection results."""
    has_grid: bool
    grid_style: str
    bbox: Tuple[int, int, int, int]  # (x_min, y_min, x_max, y_max)
    px_per_mm: Optional[float] = None
    confidence: float = 0.0
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class CalibrationResult:
    """ECG physical calibration detection results."""
    state: CalibrationState
    paper_speed_mm_s: Optional[float] = None
    voltage_gain_mm_mv: Optional[float] = None
    px_per_mm: Optional[float] = None
    confidence: float = 0.0
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_calibrated(self) -> bool:
        """Return True only if state represents valid physical units."""
        return self.state in {
            CalibrationState.GROUND_TRUTH_KNOWN,
            CalibrationState.DETECTED,
            CalibrationState.USER_SUPPLIED,
        } and (
            self.paper_speed_mm_s is not None
            and self.voltage_gain_mm_mv is not None
            and self.px_per_mm is not None
        )


@dataclass
class LeadWaveform:
    """Extracted waveform for a single ECG lead."""
    lead_name: str
    status: LeadExtractionStatus
    is_calibrated: bool
    time_seconds: Optional[List[float]] = None
    voltage_mv: Optional[List[float]] = None
    raw_x_pixels: List[int] = field(default_factory=list)
    raw_y_pixels: List[float] = field(default_factory=list)
    sample_count: int = 0
    missing_sample_count: int = 0
    sampling_rate_hz: Optional[float] = None
    duration_seconds: Optional[float] = None
    lead_box: Optional[Tuple[int, int, int, int]] = None
    baseline_y_px: Optional[float] = None
    label_verified: Optional[bool] = None
    detected_label: Optional[str] = None
    label_confidence: Optional[float] = None
    error_message: Optional[str] = None


@dataclass
class LeadValidationMetrics:
    """Validation metrics against numerical ground truth."""
    lead_name: str
    pearson_r: Optional[float]
    mae_mv: Optional[float]
    rmse_mv: Optional[float]
    amplitude_error_mv: Optional[float]
    time_offset_s: Optional[float]
    sample_count_diff: int
    meets_criteria: bool
    acceptance_status: str = "NOT_EVALUATED"
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DigitizationResult:
    """Complete serialization container for ECG PDF digitization."""
    source_file: str
    source_sha256: str
    page_index: int
    layout: LayoutType
    grid: GridDetectionResult
    calibration: CalibrationResult
    leads: Dict[str, LeadWaveform]
    validation: Optional[Dict[str, LeadValidationMetrics]] = None
    layout_evidence: Dict[str, Any] = field(default_factory=dict)
    processing_time_s: float = 0.0
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    review_reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Convert entire result container to serializable dictionary."""
        d = asdict(self)
        d["layout"] = self.layout.value
        d["calibration"]["state"] = self.calibration.state.value
        for lead_v in d["leads"].values():
            lead_v["status"] = lead_v["status"].value if isinstance(lead_v["status"], Enum) else str(lead_v["status"])
        return d
