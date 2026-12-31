"""
Pydantic Schemas for Multimodal ECG-CTMT Inference Results.

Strictly distinguishes:
- Model Configuration & Weights Availability
- Model Memory Loading State
- Inference Execution State
- Policy Gate Status (CLINICAL_PREDICTIONS_ENABLED=false)
- 7-State Prediction Lifecycle:
  not_processed, processing, completed, failed, awaiting_clinician_review,
  predictions_disabled, model_unavailable
- Unapproved Candidate Taxonomy vs. Clinically Approved Outcomes
- Synthetic Demo Isolation vs. Patient Upload Findings
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field

# Unapproved candidate taxonomy awaiting hospital/clinical validation
CANDIDATE_DIAGNOSTIC_CLASSES: list[str] = [
    "normal_sinus_negative_stress",
    "provocable_myocardial_ischemia",
    "prior_infarction_fixed_defect",
    "conduction_chronotropic_impairment",
    "hypertensive_hypertrophic_response",
]

CANDIDATE_CLASS_DISPLAY_NAMES: dict[str, str] = {
    "normal_sinus_negative_stress": "Normal Sinus / Negative Stress",
    "provocable_myocardial_ischemia": "Provocable Myocardial Ischemia",
    "prior_infarction_fixed_defect": "Prior Infarction / Fixed Defect",
    "conduction_chronotropic_impairment": "Conduction / Chronotropic Impairment",
    "hypertensive_hypertrophic_response": "Hypertensive / Hypertrophic Response",
}

PredictionStatus = Literal[
    "not_processed",
    "processing",
    "completed",
    "failed",
    "awaiting_clinician_review",
    "predictions_disabled",
    "model_unavailable",
]


class ModelResultCardRead(BaseModel):
    card_id: str = Field(..., description="Unique card identifier: 'ecg', 'ctmt', or 'combined'")
    title: str = Field(..., description="Display title for UI card")
    model_name: str = Field(..., description="Configured PyTorch class name")
    model_version: str = Field(..., description="Model version tag or unversioned indicator")
    modality: str = Field(..., description="Clinical modality represented")
    report_id: uuid.UUID | None = Field(None, description="Authoritative report UUID; null in synthetic demo")
    patient_id: str | None = Field(None, description="Authoritative patient identifier; null in synthetic demo")

    # 7-State Prediction Lifecycle
    prediction_status: PredictionStatus = Field(
        ...,
        description="One of the seven explicit prediction lifecycle states",
    )
    status: str = Field(..., description="Backward-compatible status code")
    status_label: str = Field(..., description="Human-readable status label")
    status_explanation: str = Field(..., description="Clear clinical and operational rationale for status")
    availability: str = Field(..., description="Availability status ('disabled', 'unavailable_no_input', 'available')")

    # Model Configuration & Infrastructure State
    model_configured: bool = Field(True, description="True if architecture is configured in codebase")
    weights_available: bool = Field(False, description="True if model checkpoint weights exist on disk")
    registered_model_version: str | None = Field(None, description="Verified model version from database registry")
    model_loaded: bool = Field(False, description="True only if model was instantiated and loaded into memory")
    inference_executed: bool = Field(False, description="True only if inference was executed on patient report")

    # Outputs: strictly None when policy gate is disabled, processing, failed, or model unavailable
    prediction: str | None = Field(None, description="Leading candidate class name; None when disabled")
    confidence: float | None = Field(None, description="Model score [0.0, 1.0]; uncalibrated unless validated")
    probabilities: dict[str, float] | None = Field(None, description="Normalized model scores; None when disabled")
    predicted_at: datetime | None = Field(None, description="Timestamp of inference execution or finding creation")

    # Modality-specific metrics
    stages_processed: int | None = Field(None, description="Number of sequential CTMT stages processed")

    # Provenance, Input Verification & Demo Isolation
    input_evidence: dict[str, Any] = Field(default_factory=dict, description="Verified document page numbers and counts")
    reasons: list[str] = Field(default_factory=list, description="Reason codes for status")
    disclaimer: str = Field(..., description="Regulatory and clinical safety disclaimer")
    is_synthetic_demo: bool = Field(False, description="True only for isolated synthetic demonstration responses")

    # Taxonomy Governance
    taxonomy_status: str = Field(
        "awaiting_clinical_approval",
        description="Candidate taxonomy status; 'awaiting_clinical_approval' until authorized",
    )
    candidate_classes: list[str] = Field(
        default_factory=lambda: list(CANDIDATE_DIAGNOSTIC_CLASSES),
        description="Candidate classes for non-clinical research",
    )
    class_display_names: dict[str, str] = Field(
        default_factory=lambda: dict(CANDIDATE_CLASS_DISPLAY_NAMES),
        description="Human-readable display names for candidate classes",
    )
    action_link: str | None = Field(None, description="Optional UI navigation link")


class MultimodalResultsSummaryRead(BaseModel):
    report_id: uuid.UUID | None = Field(None, description="Upload/Report UUID; null in synthetic demo")
    patient_id: str | None = Field(None, description="Hospital reference key; null in synthetic demo")
    clinical_predictions_enabled: bool = Field(False, description="Active state of policy safety gate")
    is_synthetic_demo: bool = Field(False, description="True only for isolated synthetic demonstration responses")
    ecg_result: ModelResultCardRead
    ctmt_result: ModelResultCardRead
    combined_result: ModelResultCardRead
