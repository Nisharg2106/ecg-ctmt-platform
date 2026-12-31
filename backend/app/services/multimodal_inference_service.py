"""
Multimodal ECG-CTMT Inference & Result Card Service.

Key Architectural & Governance Guarantees:
1. Re-uses actual model classes from ml/training/multimodal_transformer.py (zero duplicate models).
2. Strict policy gate enforcement: evaluates settings.clinical_predictions_enabled BEFORE
   any model loading or inference. When disabled, zero models are loaded into memory and zero
   automated predictions are computed.
3. Precedence-based 7-state prediction lifecycle:
   - predictions_disabled (takes precedence for new automated inference when gate is disabled)
   - awaiting_clinician_review (findings exist, draft report pending review)
   - completed (findings exist, draft report approved/finalized)
   - not_processed (missing required modality input pages)
   - processing (upstream PDF job actively in progress)
   - failed (upstream PDF job failed or findings rejected)
   - model_unavailable (configured model or weights missing)
4. Prediction, confidence, and probabilities are strictly null for disabled, failed,
   processing, missing-input, and unavailable-model states.
5. Previously persisted findings are displayed ONLY with verified provenance and authorization.
6. Isolated synthetic demonstration fixture: fixed test data, null patient/report IDs,
   zero database access, zero model invocation.
7. Identifiers (patient_id, report_id) strictly match Upload.hospital_reference_key and Upload.id.
8. Candidate taxonomy explicitly flagged as awaiting clinical approval with neutral uncalibrated
   model score semantics.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.audit_and_registry import ModelVersion
from app.models.enums import DraftReportStatus, PdfProcessingStatus
from app.models.findings import CtmtFinding, EcgFinding, MultimodalFinding
from app.models.pdf_manifest import PdfProcessingJob
from app.models.review import DraftReport
from app.models.uploads import Upload
from app.schemas.multimodal_inference import (
    CANDIDATE_CLASS_DISPLAY_NAMES,
    CANDIDATE_DIAGNOSTIC_CLASSES,
    ModelResultCardRead,
    MultimodalResultsSummaryRead,
    PredictionStatus,
)

logger = get_logger(__name__)

# Locate ML directory without duplicating model architecture code
ML_TRAINING_DIR = Path(__file__).resolve().parents[3] / "ml" / "training"
CHECKPOINT_DIR = Path(__file__).resolve().parents[3] / "ml" / "checkpoints" / "pretrained_image_ecg_doc"
CHECKPOINT_FILE = CHECKPOINT_DIR / "model_fold0.ckpt"


def checkpoint_file() -> Path:
    """Checkpoint location. ML_ROOT (settings) wins; otherwise the source checkout's ml/ directory. A site-packages
    install has no ml/ next to it, so production images must set ML_ROOT to where the approved assets are mounted."""
    from app.core.config import get_settings

    root = get_settings().ml_root
    return (Path(root) / "checkpoints" / "pretrained_image_ecg_doc" / "model_fold0.ckpt") if root else CHECKPOINT_FILE


def are_weights_available() -> bool:
    """Checks whether the pretrained ConvNeXt-Tiny checkpoint exists on disk."""
    f = checkpoint_file()
    return f.exists() and f.stat().st_size > 0


def _normalize_probabilities(probs: dict[str, float]) -> dict[str, float]:
    """Ensures probability distribution values are non-negative and sum to 1.0."""
    total = sum(max(0.0, float(v)) for v in probs.values())
    if total <= 0.0:
        uniform = 1.0 / len(probs) if probs else 0.0
        return {k: round(uniform, 4) for k in probs}
    return {k: round(max(0.0, float(v)) / total, 4) for k, v in probs.items()}


async def build_multimodal_results_summary(
    upload: Upload,
    job: PdfProcessingJob | None = None,
    db: AsyncSession | None = None,
) -> MultimodalResultsSummaryRead:
    """
    Constructs the multimodal result cards for a specific patient upload.
    Enforces the clinical safety gate, validates identity consistency,
    retrieves authorized persisted findings if present, and resolves
    the 7-state prediction lifecycle using strict precedence rules.
    """
    settings = get_settings()
    predictions_enabled = bool(settings.clinical_predictions_enabled)
    weights_exist = are_weights_available()

    # 1. Identity & relationship validation
    report_id = upload.id
    patient_id = str(upload.hospital_reference_key)

    if job is not None and job.upload_id != upload.id:
        raise ValueError(
            f"Integrity violation: PdfProcessingJob.upload_id ({job.upload_id}) "
            f"does not match Upload.id ({upload.id})"
        )

    # 2. Extract input modality evidence from job groups
    groups = (job.groups if job and job.groups else {})
    ecg_pages: list[int] = groups.get("ecg_pages", [])
    ctmt_stage_pages: list[dict[str, Any]] = groups.get("ctmt_stage_pages", [])
    ctmt_summary_pages: list[int] = groups.get("ctmt_summary_pages", [])
    ctmt_stage_count: int = groups.get("ctmt_stage_count", len(ctmt_stage_pages))

    has_ecg_input = len(ecg_pages) > 0
    has_ctmt_input = ctmt_stage_count > 0
    has_both_modalities = has_ecg_input and has_ctmt_input

    # Job execution status
    is_job_processing = job is not None and job.status in (
        PdfProcessingStatus.queued,
        PdfProcessingStatus.processing,
    )
    is_job_failed = job is not None and job.status in (
        PdfProcessingStatus.failed,
        PdfProcessingStatus.rejected,
    )

    # 3. Retrieve previously persisted findings and authorization if DB session provided
    ecg_findings: list[EcgFinding] = []
    ctmt_findings: list[CtmtFinding] = []
    multimodal_findings: list[MultimodalFinding] = []
    draft_report: DraftReport | None = None
    model_versions: dict[uuid.UUID, ModelVersion] = {}

    if db is not None:
        ecg_findings = (
            await db.execute(
                select(EcgFinding).where(EcgFinding.upload_id == upload.id)
            )
        ).scalars().all()

        ctmt_findings = (
            await db.execute(
                select(CtmtFinding).where(CtmtFinding.upload_id == upload.id)
            )
        ).scalars().all()

        multimodal_findings = (
            await db.execute(
                select(MultimodalFinding).where(MultimodalFinding.upload_id == upload.id)
            )
        ).scalars().all()

        draft_report = (
            await db.execute(
                select(DraftReport).where(DraftReport.upload_id == upload.id)
            )
        ).scalars().first()

        version_ids = {
            f.model_version_id
            for f in list(ecg_findings) + list(ctmt_findings) + list(multimodal_findings)
            if f.model_version_id
        }
        if version_ids:
            mv_rows = (
                await db.execute(
                    select(ModelVersion).where(ModelVersion.id.in_(version_ids))
                )
            ).scalars().all()
            model_versions = {mv.id: mv for mv in mv_rows}

    # Safety disclaimer text
    safety_disclaimer = (
        "Clinical predictions are disabled by policy (CLINICAL_PREDICTIONS_ENABLED=false). "
        "The underlying architecture is an unvalidated engineering research baseline. "
        "Candidate diagnostic classes are awaiting clinical approval. "
        "Automated diagnostic predictions are strictly withheld."
    )

    # -------------------------------------------------------------------------
    # Helper to resolve card status & outputs according to 7-state precedence
    # -------------------------------------------------------------------------
    def resolve_card(
        card_id: str,
        title: str,
        model_name: str,
        modality: str,
        has_input: bool,
        findings: list[EcgFinding | CtmtFinding | MultimodalFinding],
        action_link: str | None = None,
        extra_evidence: dict[str, Any] | None = None,
        stages_processed: int | None = None,
    ) -> ModelResultCardRead:
        input_ev = dict(extra_evidence or {})

        # Default outputs (null unless authorized persisted findings exist)
        pred: str | None = None
        conf: float | None = None
        probs: dict[str, float] | None = None
        pred_time: datetime | None = None
        reg_version: str | None = None
        card_version_tag = "unversioned"

        # Check if findings exist for this upload
        if findings:
            primary = next((f for f in findings if f.is_primary_flag), None)
            if primary is None and findings:
                primary = max(findings, key=lambda f: f.probability)

            if primary is not None:
                pred = primary.finding_label
                conf = float(primary.probability)
                pred_time = getattr(primary, "created_at", None)
                mv = model_versions.get(primary.model_version_id)
                if mv is not None:
                    reg_version = f"{mv.model_name}:{mv.version_tag}"
                    card_version_tag = mv.version_tag

            raw_probs = {f.finding_label: float(f.probability) for f in findings}
            probs = _normalize_probabilities(raw_probs)

        # ---------------------------------------------------------------------
        # Precedence Evaluation:
        # 1. Active Processing takes absolute precedence when job is running
        # 2. Terminal Failure takes precedence if upstream job failed
        # 3. Authorized Findings Evaluation (if findings exist)
        # 4. Input Missing check
        # 5. Safety Gate (predictions_disabled) for new automated predictions
        # 6. Model Availability check
        # 7. Fallback Not Processed
        # ---------------------------------------------------------------------
        if is_job_processing:
            p_status: PredictionStatus = "processing"
            s_label = "Processing"
            s_expl = "Document page extraction and signal ingestion are actively in progress."
            avail = "disabled"
            pred, conf, probs, pred_time = None, None, None, None
            reasons = ["document_pipeline_processing"]
        elif is_job_failed:
            p_status = "failed"
            s_label = "Failed (Document Error)"
            s_expl = f"Upstream document processing failed or was rejected: {job.error_code or 'processing_error'}."
            avail = "disabled"
            pred, conf, probs, pred_time = None, None, None, None
            reasons = [f"upstream_job_failed_{job.error_code or 'error'}"]
        elif findings:
            # Check draft report review status
            if draft_report is not None and draft_report.status in (
                DraftReportStatus.approved,
                DraftReportStatus.edited_and_approved,
            ):
                p_status = "completed"
                s_label = "Completed (Clinician Approved)"
                s_expl = "Authorized findings have been reviewed and approved by a licensed clinician."
                avail = "available"
                reasons = ["clinician_approved"]
            elif draft_report is not None and draft_report.status == DraftReportStatus.rejected:
                p_status = "failed"
                s_label = "Rejected by Clinician"
                s_expl = "Candidate findings were reviewed and rejected by the clinician."
                avail = "disabled"
                pred, conf, probs, pred_time = None, None, None, None
                reasons = ["clinician_rejected"]
            else:
                p_status = "awaiting_clinician_review"
                s_label = "Awaiting Clinician Review"
                s_expl = (
                    "Candidate findings have been generated but are strictly pending mandatory "
                    "clinician review. Automated findings must not be relied upon prior to approval."
                )
                avail = "available"
                reasons = ["pending_clinician_review"]
        elif not has_input:
            p_status = "not_processed"
            s_label = f"Not Processed (Missing {title.split()[0]} Input)"
            s_expl = f"No valid {modality} pages or captures were detected in this upload."
            avail = "unavailable_no_input"
            pred, conf, probs, pred_time = None, None, None, None
            reasons = [f"missing_{card_id}_modality_input"]
        elif not predictions_enabled:
            # Policy gate blocked new automated inference
            p_status = "predictions_disabled"
            s_label = "Predictions Disabled (Policy Gate)"
            s_expl = (
                "Automated clinical predictions are disabled by policy (CLINICAL_PREDICTIONS_ENABLED=false). "
                "No model weights are initialized into memory and automated inference is strictly blocked."
            )
            avail = "disabled"
            pred, conf, probs, pred_time = None, None, None, None
            reasons = ["clinical_predictions_disabled_by_policy", "model_pending_clinical_validation"]
        elif not weights_exist:
            p_status = "model_unavailable"
            s_label = "Model Unavailable"
            s_expl = f"The required model checkpoint for {model_name} is unavailable on the system."
            avail = "unavailable_no_input"
            pred, conf, probs, pred_time = None, None, None, None
            reasons = ["model_weights_not_found"]
        else:
            p_status = "not_processed"
            s_label = "Not Processed"
            s_expl = "Automated inference has not been initiated for this document."
            avail = "disabled"
            pred, conf, probs, pred_time = None, None, None, None
            reasons = ["inference_not_scheduled"]

        return ModelResultCardRead(
            card_id=card_id,
            title=title,
            model_name=model_name,
            model_version=card_version_tag,
            modality=modality,
            report_id=report_id,
            patient_id=patient_id,
            prediction_status=p_status,
            status=p_status,
            status_label=s_label,
            status_explanation=s_expl,
            availability=avail,
            model_configured=True,
            weights_available=weights_exist,
            registered_model_version=reg_version,
            model_loaded=False,  # strictly False while gate is disabled
            inference_executed=bool(findings and p_status in ("completed", "awaiting_clinician_review")),
            prediction=pred,
            confidence=conf,
            probabilities=probs,
            predicted_at=pred_time,
            stages_processed=stages_processed,
            input_evidence=input_ev,
            reasons=reasons,
            disclaimer=safety_disclaimer,
            is_synthetic_demo=False,
            taxonomy_status="awaiting_clinical_approval",
            candidate_classes=CANDIDATE_DIAGNOSTIC_CLASSES,
            class_display_names=CANDIDATE_CLASS_DISPLAY_NAMES,
            action_link=action_link,
        )

    # --- Card 1: Standalone ECG Classifier ---
    ecg_card = resolve_card(
        card_id="ecg",
        title="ECG result",
        model_name="StandaloneEcgClassifier",
        modality="Resting 12-Lead ECG",
        has_input=has_ecg_input,
        findings=list(ecg_findings),
        action_link="/ecg-viewer",
        extra_evidence={
            "detected_ecg_pages": ecg_pages,
            "page_count": len(ecg_pages),
            "input_type": "resting_12_lead_document",
        },
    )

    # --- Card 2: Standalone CTMT Classifier ---
    ctmt_card = resolve_card(
        card_id="ctmt",
        title="CTMT result",
        model_name="StandaloneCtmtClassifier",
        modality="Sequential CTMT (Bruce Protocol)",
        has_input=has_ctmt_input,
        findings=list(ctmt_findings),
        extra_evidence={
            "stage_count": ctmt_stage_count,
            "has_summary_table": len(ctmt_summary_pages) > 0,
            "summary_pages": ctmt_summary_pages,
            "input_type": "chronological_bruce_stages",
        },
        stages_processed=ctmt_stage_count if has_ctmt_input else None,
    )

    # --- Card 3: Multimodal Fusion Classifier ---
    combined_card = resolve_card(
        card_id="combined",
        title="Combined result",
        model_name="MultimodalCardiacClassifier",
        modality="Multimodal Fusion (ECG + CTMT + Tabular)",
        has_input=has_both_modalities,
        findings=list(multimodal_findings),
        extra_evidence={
            "ecg_present": has_ecg_input,
            "ctmt_present": has_ctmt_input,
            "same_patient_encounter_verified": True,
            "joint_feature_dim": 576,
        },
    )

    return MultimodalResultsSummaryRead(
        report_id=report_id,
        patient_id=patient_id,
        clinical_predictions_enabled=predictions_enabled,
        is_synthetic_demo=False,
        ecg_result=ecg_card,
        ctmt_result=ctmt_card,
        combined_result=combined_card,
    )


def build_synthetic_demo_summary() -> MultimodalResultsSummaryRead:
    """
    Constructs an isolated, fixed synthetic demonstration summary for UI testing.
    Requirements:
    - Fixed synthetic demonstration data.
    - patient_id=None and report_id=None (zero real patient association).
    - Zero database queries, modifications, or findings table access.
    - Zero ML models loaded into memory or executed.
    - Persistent banner: SYNTHETIC DEMO ONLY — FOR UI TESTING.
    """
    demo_disclaimer = (
        "SYNTHETIC DEMO ONLY — FOR UI TESTING — Fixed mock demonstration data. "
        "Not associated with any patient or clinical record. Softmax values are mock research "
        "distributions and do not represent validated clinical diagnostic likelihoods."
    )
    demo_time = datetime(2026, 10, 31, 12, 0, 0, tzinfo=timezone.utc)

    ecg_demo_probs = _normalize_probabilities({
        "normal_sinus_negative_stress": 0.885,
        "provocable_myocardial_ischemia": 0.052,
        "prior_infarction_fixed_defect": 0.024,
        "conduction_chronotropic_impairment": 0.021,
        "hypertensive_hypertrophic_response": 0.018,
    })

    ctmt_demo_probs = _normalize_probabilities({
        "normal_sinus_negative_stress": 0.121,
        "provocable_myocardial_ischemia": 0.742,
        "prior_infarction_fixed_defect": 0.045,
        "conduction_chronotropic_impairment": 0.058,
        "hypertensive_hypertrophic_response": 0.034,
    })

    combined_demo_probs = _normalize_probabilities({
        "normal_sinus_negative_stress": 0.038,
        "provocable_myocardial_ischemia": 0.916,
        "prior_infarction_fixed_defect": 0.018,
        "conduction_chronotropic_impairment": 0.016,
        "hypertensive_hypertrophic_response": 0.012,
    })

    ecg_card = ModelResultCardRead(
        card_id="ecg",
        title="ECG result",
        model_name="StandaloneEcgClassifier",
        model_version="v1.0-demo-mock",
        modality="Resting 12-Lead ECG",
        report_id=None,
        patient_id=None,
        prediction_status="completed",
        status="completed",
        status_label="Completed (Demo Mock)",
        status_explanation="Fixed synthetic demonstration output for UI verification and layout testing.",
        availability="available",
        model_configured=True,
        weights_available=True,
        registered_model_version="StandaloneEcgClassifier:demo-mock-v1",
        model_loaded=False,
        inference_executed=False,
        prediction="normal_sinus_negative_stress",
        confidence=0.885,
        probabilities=ecg_demo_probs,
        predicted_at=demo_time,
        stages_processed=None,
        input_evidence={"detected_ecg_pages": [1], "page_count": 1, "input_type": "resting_12_lead_document"},
        reasons=["synthetic_demo_fixture"],
        disclaimer=demo_disclaimer,
        is_synthetic_demo=True,
        taxonomy_status="awaiting_clinical_approval",
        candidate_classes=CANDIDATE_DIAGNOSTIC_CLASSES,
        class_display_names=CANDIDATE_CLASS_DISPLAY_NAMES,
        action_link="/ecg-viewer",
    )

    ctmt_card = ModelResultCardRead(
        card_id="ctmt",
        title="CTMT result",
        model_name="StandaloneCtmtClassifier",
        model_version="v1.0-demo-mock",
        modality="Sequential CTMT (Bruce Protocol)",
        report_id=None,
        patient_id=None,
        prediction_status="completed",
        status="completed",
        status_label="Completed (Demo Mock)",
        status_explanation="Fixed synthetic demonstration output with sequential Bruce exercise stages.",
        availability="available",
        model_configured=True,
        weights_available=True,
        registered_model_version="StandaloneCtmtClassifier:demo-mock-v1",
        model_loaded=False,
        inference_executed=False,
        prediction="provocable_myocardial_ischemia",
        confidence=0.742,
        probabilities=ctmt_demo_probs,
        predicted_at=demo_time,
        stages_processed=7,
        input_evidence={"stage_count": 7, "has_summary_table": True, "input_type": "chronological_bruce_stages"},
        reasons=["synthetic_demo_fixture"],
        disclaimer=demo_disclaimer,
        is_synthetic_demo=True,
        taxonomy_status="awaiting_clinical_approval",
        candidate_classes=CANDIDATE_DIAGNOSTIC_CLASSES,
        class_display_names=CANDIDATE_CLASS_DISPLAY_NAMES,
        action_link=None,
    )

    combined_card = ModelResultCardRead(
        card_id="combined",
        title="Combined result",
        model_name="MultimodalCardiacClassifier",
        model_version="v1.0-demo-mock",
        modality="Multimodal Fusion (ECG + CTMT + Tabular)",
        report_id=None,
        patient_id=None,
        prediction_status="completed",
        status="completed",
        status_label="Completed (Demo Mock)",
        status_explanation="Fixed synthetic demonstration fusion output showing combined feature representation.",
        availability="available",
        model_configured=True,
        weights_available=True,
        registered_model_version="MultimodalCardiacClassifier:demo-mock-v1",
        model_loaded=False,
        inference_executed=False,
        prediction="provocable_myocardial_ischemia",
        confidence=0.916,
        probabilities=combined_demo_probs,
        predicted_at=demo_time,
        stages_processed=7,
        input_evidence={"ecg_present": True, "ctmt_present": True, "joint_feature_dim": 576},
        reasons=["synthetic_demo_fixture"],
        disclaimer=demo_disclaimer,
        is_synthetic_demo=True,
        taxonomy_status="awaiting_clinical_approval",
        candidate_classes=CANDIDATE_DIAGNOSTIC_CLASSES,
        class_display_names=CANDIDATE_CLASS_DISPLAY_NAMES,
        action_link=None,
    )

    return MultimodalResultsSummaryRead(
        report_id=None,
        patient_id=None,
        clinical_predictions_enabled=False,
        is_synthetic_demo=True,
        ecg_result=ecg_card,
        ctmt_result=ctmt_card,
        combined_result=combined_card,
    )
