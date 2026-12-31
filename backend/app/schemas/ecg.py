"""
Pydantic schemas for 12-lead ECG signal modeling, visualization, and validation.
Strictly non-clinical research data models.
"""
from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class EcgLeadData(BaseModel):
    """Calibrated ECG data for a single lead."""
    lead_name: str = Field(..., description="Standard lead name (e.g. 'I', 'II', 'V1')")
    samples_mv: list[float] = Field(..., description="Raw signal amplitudes in millivolts (mV)")
    samples_preprocessed: list[float] | None = Field(
        default=None,
        description="Normalized / preprocessed amplitude values (Z-score or Robust scale)",
    )
    sampling_rate_hz: float = Field(default=500.0, description="Sampling rate in Hertz")
    duration_seconds: float = Field(..., description="Signal duration in seconds")
    amplitude_min_mv: float = Field(..., description="Minimum recorded amplitude in mV")
    amplitude_max_mv: float = Field(..., description="Maximum recorded amplitude in mV")
    amplitude_peak_to_peak_mv: float = Field(..., description="Peak-to-peak amplitude in mV")
    snr_db: float = Field(..., description="Estimated signal-to-noise ratio in decibels (dB)")
    is_flatline: bool = Field(default=False, description="Flag indicating constant or near-zero variance signal")


class EcgScenarioInfo(BaseModel):
    """Metadata describing a synthetic cardiac rhythm scenario."""
    id: str = Field(..., description="Unique scenario identifier")
    name: str = Field(..., description="Human-readable scenario title")
    description: str = Field(..., description="Biomedical description of the rhythm characteristics")
    default_hr_bpm: int = Field(..., description="Baseline heart rate in beats per minute")
    has_ischemia: bool = Field(default=False, description="Whether the scenario models ischemic ST changes")
    has_noise: bool = Field(default=False, description="Whether physiological noise and baseline wander are added")


class EcgSignalResponse(BaseModel):
    """Complete 12-lead ECG recording response for research visualization."""
    scenario_id: str = Field(..., description="Scenario identifier")
    scenario_name: str = Field(..., description="Scenario title")
    sampling_rate_hz: float = Field(default=500.0, description="Sampling rate in Hz")
    duration_seconds: float = Field(default=10.0, description="Total duration in seconds")
    total_samples_per_lead: int = Field(default=5000, description="Number of samples per lead")
    paper_speed_mm_s: float = Field(default=25.0, description="ECG paper speed in mm/second (e.g. 25 or 50)")
    gain_mm_per_mv: float = Field(default=10.0, description="Voltage gain in mm/millivolt (e.g. 5, 10, or 20)")
    leads: list[EcgLeadData] = Field(..., description="List of 12 calibrated leads")
    heart_rate_bpm: int = Field(..., description="Estimated or simulated heart rate in beats per minute")
    is_synthetic: bool = Field(
        default=True,
        description="Explicit flag confirming signal is synthetic non-clinical research data",
    )
    synthetic_disclaimer: str = Field(
        default="SYNTHETIC RESEARCH DATA — NOT CLINICAL EVIDENCE. NOT FOR DIAGNOSTIC OR THERAPEUTIC USE.",
        description="Mandatory non-clinical disclaimer",
    )
    normalizer_mode: str = Field(default="zscore", description="Normalization mode used ('zscore' or 'robust')")
    normalizer_parameter_hash: str | None = Field(
        default=None,
        description="Deterministic SHA-256 hash of fitted normalizer parameters",
    )
    lead_order: list[str] = Field(
        default=[
            "I", "II", "III",
            "aVR", "aVL", "aVF",
            "V1", "V2", "V3",
            "V4", "V5", "V6",
        ],
        description="Ordered sequence of standard 12 leads",
    )


class EcgValidationRequest(BaseModel):
    """Payload for validating a raw 2D multi-lead digital ECG signal array."""
    signal_matrix: list[list[float]] = Field(
        ...,
        description="2D array of shape [n_leads, n_samples] in mV",
    )
    lead_names: list[str] | None = Field(
        default=None,
        description="Optional list of lead names. Defaults to standard 12 leads if 12 rows.",
    )
    sampling_rate_hz: float = Field(default=500.0, ge=1.0, le=10000.0, description="Sampling rate in Hz")
    normalizer_mode: str = Field(default="zscore", description="'zscore' or 'robust'")


class EcgValidationResponse(BaseModel):
    """Outcome of ECG signal validation and preprocessing."""
    valid: bool = Field(..., description="True if signal passed all shape, bound, and variance checks")
    n_leads: int = Field(..., description="Number of leads received")
    n_samples: int = Field(..., description="Number of samples per lead")
    duration_seconds: float = Field(..., description="Duration in seconds")
    sampling_rate_hz: float = Field(..., description="Sampling rate in Hz")
    anomalies: list[str] = Field(default_factory=list, description="List of detected anomalies or warnings")
    flatline_leads: list[str] = Field(default_factory=list, description="Leads detected as constant/flatline")
    snr_per_lead: dict[str, float] = Field(default_factory=dict, description="Estimated SNR (dB) for each lead")
    preprocessed_leads: list[EcgLeadData] | None = Field(
        default=None,
        description="Processed lead records if validation succeeded",
    )
