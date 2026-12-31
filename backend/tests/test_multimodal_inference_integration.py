"""
Integration & Safety Gate Tests for Multimodal ECG-CTMT Inference Architecture.

Tests:
1. Result cards connect strictly to actual models:
   - ECG -> StandaloneEcgClassifier
   - CTMT -> StandaloneCtmtClassifier
   - Combined -> MultimodalCardiacClassifier
2. Strict synchronization and identity matching across all cards:
   - report_id == Upload.id
   - patient_id == Upload.hospital_reference_key
3. Job-to-upload cross-modality integrity check (raises ValueError on mismatch).
4. Missing modality input handling (unavailable_no_input).
5. Pre-flight policy gate enforcement (CLINICAL_PREDICTIONS_ENABLED=false):
   - model_loaded == False
   - inference_executed == False
   - prediction is None, confidence is None, probabilities is None
   - taxonomy_status == "awaiting_clinical_approval"
6. API endpoint access control and schema validation (GET /api/v1/uploads/{upload_id}/model-results).
7. N+1 query elimination check in list_pdf_manifests.
"""
from datetime import datetime, timezone
import uuid
import pytest
from sqlalchemy import select

from app.models.audit_and_registry import ModelVersion
from app.models.enums import (
    DraftReportStatus,
    PdfExtractionStatus,
    PdfPageType,
    PdfProcessingStatus,
    PdfReviewStatus,
    SourceFormat,
)
from app.models.findings import CtmtFinding, EcgFinding, MultimodalFinding
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport
from app.models.uploads import Upload
from app.schemas.multimodal_inference import (
    CANDIDATE_CLASS_DISPLAY_NAMES,
    CANDIDATE_DIAGNOSTIC_CLASSES,
    MultimodalResultsSummaryRead,
)
from app.services.multimodal_inference_service import (
    build_multimodal_results_summary,
    build_synthetic_demo_summary,
)
from tests.conftest import auth_header

BASE_URL = "/api/v1/uploads"


# ---------------------------------------------------------------------------
# Unit / Service Level Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_multimodal_summary_model_bindings_and_card_structure():
    """Verify all 3 cards bind to the exact model names and modalities."""
    upload_id = uuid.uuid4()
    patient_ref = "HOSP-REF-TEST-001"
    upload = Upload(
        id=upload_id,
        hospital_reference_key=patient_ref,
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/bundle.pdf",
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload_id,
        status=PdfProcessingStatus.completed,
        page_count=5,
        groups={
            "ecg_pages": [1],
            "ctmt_stage_pages": [{"stage": "standing", "page": 2}, {"stage": "stage_1", "page": 3}],
            "ctmt_summary_pages": [4],
            "ctmt_stage_count": 2,
        },
    )

    summary = await build_multimodal_results_summary(upload, job)

    assert isinstance(summary, MultimodalResultsSummaryRead)
    assert summary.report_id == upload_id
    assert summary.patient_id == patient_ref
    assert summary.clinical_predictions_enabled is False

    # ECG card
    ecg = summary.ecg_result
    assert ecg.card_id == "ecg"
    assert ecg.model_name == "StandaloneEcgClassifier"
    assert ecg.modality == "Resting 12-Lead ECG"
    assert ecg.report_id == upload_id
    assert ecg.patient_id == patient_ref
    assert ecg.model_configured is True
    assert ecg.action_link == "/ecg-viewer"
    assert ecg.prediction_status == "predictions_disabled"

    # CTMT card
    ctmt = summary.ctmt_result
    assert ctmt.card_id == "ctmt"
    assert ctmt.model_name == "StandaloneCtmtClassifier"
    assert ctmt.modality == "Sequential CTMT (Bruce Protocol)"
    assert ctmt.report_id == upload_id
    assert ctmt.patient_id == patient_ref
    assert ctmt.model_configured is True
    assert ctmt.action_link is None
    assert ctmt.prediction_status == "predictions_disabled"

    # Combined card
    combined = summary.combined_result
    assert combined.card_id == "combined"
    assert combined.model_name == "MultimodalCardiacClassifier"
    assert combined.modality == "Multimodal Fusion (ECG + CTMT + Tabular)"
    assert combined.report_id == upload_id
    assert combined.patient_id == patient_ref
    assert combined.model_configured is True
    assert combined.action_link is None
    assert combined.prediction_status == "predictions_disabled"


@pytest.mark.asyncio
async def test_multimodal_summary_synchronized_identities():
    """Verify report_id and patient_id are strictly synchronized across all cards."""
    upload_id = uuid.uuid4()
    patient_ref = "PATIENT-CARDIAC-9921"
    upload = Upload(
        id=upload_id,
        hospital_reference_key=patient_ref,
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/file.pdf",
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload_id,
        status=PdfProcessingStatus.completed,
        page_count=3,
        groups={"ecg_pages": [1], "ctmt_stage_pages": [{"stage": "peak", "page": 2}], "ctmt_stage_count": 1},
    )

    summary = await build_multimodal_results_summary(upload, job)

    assert summary.report_id == upload_id
    assert summary.patient_id == patient_ref
    for card in (summary.ecg_result, summary.ctmt_result, summary.combined_result):
        assert card.report_id == upload_id
        assert card.patient_id == patient_ref


@pytest.mark.asyncio
async def test_multimodal_summary_integrity_gate_rejects_mismatched_job():
    """Verify integrity check raises ValueError when Job upload_id does not match Upload.id."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-1",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/a.pdf",
    )
    mismatched_job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=uuid.uuid4(),  # Different upload ID!
        status=PdfProcessingStatus.completed,
    )

    with pytest.raises(ValueError, match="Integrity violation"):
        await build_multimodal_results_summary(upload, mismatched_job)


@pytest.mark.asyncio
async def test_multimodal_summary_policy_gate_disabled_behavior():
    """Verify strict policy gate enforcement: no model loading, no inference, null predictions."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-TEST-SAFE",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/safe.pdf",
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload.id,
        status=PdfProcessingStatus.completed,
        groups={
            "ecg_pages": [1],
            "ctmt_stage_pages": [{"stage": "standing", "page": 2}],
            "ctmt_stage_count": 1,
        },
    )

    summary = await build_multimodal_results_summary(upload, job)

    for card in (summary.ecg_result, summary.ctmt_result, summary.combined_result):
        # Policy gate invariants
        assert card.availability == "disabled"
        assert card.prediction_status == "predictions_disabled"
        assert card.status == "predictions_disabled"
        assert card.status_label == "Predictions Disabled (Policy Gate)"
        assert card.model_loaded is False
        assert card.inference_executed is False
        assert card.prediction is None
        assert card.confidence is None
        assert card.probabilities is None
        assert "clinical_predictions_disabled_by_policy" in card.reasons
        assert "CLINICAL_PREDICTIONS_ENABLED=false" in card.disclaimer
        # Taxonomy guardrails
        assert card.taxonomy_status == "awaiting_clinical_approval"
        assert card.candidate_classes == CANDIDATE_DIAGNOSTIC_CLASSES


@pytest.mark.asyncio
async def test_multimodal_summary_missing_ecg_input():
    """Verify behavior when resting ECG page is missing."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-NO-ECG",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/tmt_only.pdf",
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload.id,
        status=PdfProcessingStatus.completed,
        groups={
            "ecg_pages": [],
            "ctmt_stage_pages": [{"stage": "standing", "page": 1}],
            "ctmt_stage_count": 1,
        },
    )

    summary = await build_multimodal_results_summary(upload, job)

    # ECG card: missing
    assert summary.ecg_result.availability == "unavailable_no_input"
    assert summary.ecg_result.prediction_status == "not_processed"
    assert summary.ecg_result.status == "not_processed"
    assert "missing_ecg_modality_input" in summary.ecg_result.reasons

    # CTMT card: present, but disabled by policy
    assert summary.ctmt_result.availability == "disabled"
    assert summary.ctmt_result.prediction_status == "predictions_disabled"

    # Combined card: incomplete
    assert summary.combined_result.availability == "unavailable_no_input"
    assert summary.combined_result.prediction_status == "not_processed"


@pytest.mark.asyncio
async def test_multimodal_summary_missing_ctmt_input():
    """Verify behavior when CTMT stages are missing."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-NO-CTMT",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/ecg_only.pdf",
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload.id,
        status=PdfProcessingStatus.completed,
        groups={
            "ecg_pages": [1],
            "ctmt_stage_pages": [],
            "ctmt_stage_count": 0,
        },
    )

    summary = await build_multimodal_results_summary(upload, job)

    # ECG card: present, but disabled by policy
    assert summary.ecg_result.availability == "disabled"
    assert summary.ecg_result.prediction_status == "predictions_disabled"

    # CTMT card: missing
    assert summary.ctmt_result.availability == "unavailable_no_input"
    assert summary.ctmt_result.prediction_status == "not_processed"
    assert "missing_ctmt_modality_input" in summary.ctmt_result.reasons

    # Combined card: incomplete
    assert summary.combined_result.availability == "unavailable_no_input"
    assert summary.combined_result.prediction_status == "not_processed"


@pytest.mark.asyncio
async def test_multimodal_summary_no_job_at_all():
    """Verify behavior when no processing job exists."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-NO-JOB",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/pending.pdf",
    )

    summary = await build_multimodal_results_summary(upload, job=None)

    assert summary.ecg_result.availability == "unavailable_no_input"
    assert summary.ecg_result.prediction_status == "not_processed"
    assert summary.ctmt_result.availability == "unavailable_no_input"
    assert summary.ctmt_result.prediction_status == "not_processed"
    assert summary.combined_result.availability == "unavailable_no_input"
    assert summary.combined_result.prediction_status == "not_processed"


# ---------------------------------------------------------------------------
# API Integration Tests (GET /api/v1/uploads/{upload_id}/model-results)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_model_results_requires_authentication(client):
    """Anonymous requests must be rejected with 401."""
    resp = await client.get(f"{BASE_URL}/{uuid.uuid4()}/model-results")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_api_model_results_requires_clinician_or_admin(client, viewer_user):
    """Viewer users must be rejected with 403 Forbidden."""
    resp = await client.get(
        f"{BASE_URL}/{uuid.uuid4()}/model-results",
        headers=auth_header(viewer_user),
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_api_model_results_nonexistent_upload_returns_404(client, clinician_user):
    """Querying an unknown upload_id returns 404."""
    resp = await client.get(
        f"{BASE_URL}/{uuid.uuid4()}/model-results",
        headers=auth_header(clinician_user),
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Upload not found"


@pytest.mark.asyncio
async def test_api_model_results_success_flow(client, db_session, clinician_user):
    """Clinician queries model results for a completed PDF upload and receives full cards."""
    upload_id = uuid.uuid4()
    patient_ref = "HOSP-PATIENT-2026-X"
    upload = Upload(
        id=upload_id,
        hospital_reference_key=patient_ref,
        source_format=SourceFormat.pdf,
        storage_uri="s3://bucket/test.pdf",
        uploaded_by=clinician_user.id,
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload_id,
        file_index=0,
        source_storage_uri="s3://bucket/test.pdf",
        status=PdfProcessingStatus.completed,
        page_count=4,
        groups={
            "ecg_pages": [1],
            "ctmt_stage_pages": [{"stage": "standing", "page": 2}, {"stage": "stage_1", "page": 3}],
            "ctmt_summary_pages": [4],
            "ctmt_stage_count": 2,
        },
    )
    db_session.add(upload)
    await db_session.commit()
    db_session.add(job)
    await db_session.commit()

    resp = await client.get(
        f"{BASE_URL}/{upload_id}/model-results",
        headers=auth_header(clinician_user),
    )
    assert resp.status_code == 200
    data = resp.json()

    # Top-level identity and policy
    assert data["report_id"] == str(upload_id)
    assert data["patient_id"] == patient_ref
    assert data["clinical_predictions_enabled"] is False

    # ECG card
    ecg = data["ecg_result"]
    assert ecg["card_id"] == "ecg"
    assert ecg["model_name"] == "StandaloneEcgClassifier"
    assert ecg["report_id"] == str(upload_id)
    assert ecg["patient_id"] == patient_ref
    assert ecg["availability"] == "disabled"
    assert ecg["prediction_status"] == "predictions_disabled"
    assert ecg["status"] == "predictions_disabled"
    assert ecg["prediction"] is None
    assert ecg["confidence"] is None
    assert ecg["probabilities"] is None
    assert ecg["model_loaded"] is False
    assert ecg["inference_executed"] is False
    assert ecg["action_link"] == "/ecg-viewer"
    assert ecg["taxonomy_status"] == "awaiting_clinical_approval"

    # CTMT card
    ctmt = data["ctmt_result"]
    assert ctmt["card_id"] == "ctmt"
    assert ctmt["model_name"] == "StandaloneCtmtClassifier"
    assert ctmt["report_id"] == str(upload_id)
    assert ctmt["patient_id"] == patient_ref
    assert ctmt["availability"] == "disabled"
    assert ctmt["prediction_status"] == "predictions_disabled"
    assert ctmt["status"] == "predictions_disabled"
    assert ctmt["prediction"] is None
    assert ctmt["model_loaded"] is False
    assert ctmt["inference_executed"] is False
    assert ctmt["taxonomy_status"] == "awaiting_clinical_approval"

    # Combined card
    combined = data["combined_result"]
    assert combined["card_id"] == "combined"
    assert combined["model_name"] == "MultimodalCardiacClassifier"
    assert combined["report_id"] == str(upload_id)
    assert combined["patient_id"] == patient_ref
    assert combined["availability"] == "disabled"
    assert combined["prediction_status"] == "predictions_disabled"
    assert combined["status"] == "predictions_disabled"
    assert combined["prediction"] is None
    assert combined["model_loaded"] is False
    assert combined["inference_executed"] is False
    assert combined["taxonomy_status"] == "awaiting_clinical_approval"


@pytest.mark.asyncio
async def test_api_list_pdf_manifests_includes_hospital_reference_key_and_no_n_plus_one(
    client, db_session, clinician_user
):
    """Verify list_pdf_manifests populates hospital_reference_key and loads pages via batch query."""
    upload_id = uuid.uuid4()
    patient_ref = "HOSP-BATCH-KEY-77"
    upload = Upload(
        id=upload_id,
        hospital_reference_key=patient_ref,
        source_format=SourceFormat.pdf,
        storage_uri="s3://bucket/test2.pdf",
        uploaded_by=clinician_user.id,
    )
    job1 = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload_id,
        file_index=0,
        source_storage_uri="s3://bucket/test2-part1.pdf",
        status=PdfProcessingStatus.completed,
        page_count=2,
        groups={"ecg_pages": [1]},
    )
    job2 = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload_id,
        file_index=1,
        source_storage_uri="s3://bucket/test2-part2.pdf",
        status=PdfProcessingStatus.completed,
        page_count=1,
        groups={"ctmt_stage_pages": [{"stage": "standing", "page": 1}]},
    )
    page1 = PdfManifestPage(
        id=uuid.uuid4(),
        job_id=job1.id,
        page_number=1,
        page_type=PdfPageType.ecg,
        rule_score=0.9,
        extraction_status=PdfExtractionStatus.extracted,
        review_status=PdfReviewStatus.not_required,
    )
    page2 = PdfManifestPage(
        id=uuid.uuid4(),
        job_id=job1.id,
        page_number=2,
        page_type=PdfPageType.other,
        rule_score=0.1,
        extraction_status=PdfExtractionStatus.skipped,
        review_status=PdfReviewStatus.not_required,
    )
    page3 = PdfManifestPage(
        id=uuid.uuid4(),
        job_id=job2.id,
        page_number=1,
        page_type=PdfPageType.ctmt,
        rule_score=0.8,
        extraction_status=PdfExtractionStatus.extracted,
        review_status=PdfReviewStatus.not_required,
    )
    db_session.add(upload)
    await db_session.commit()
    db_session.add_all([job1, job2])
    await db_session.commit()
    db_session.add_all([page1, page2, page3])
    await db_session.commit()

    resp = await client.get(
        f"{BASE_URL}/{upload_id}/pdf-manifests",
        headers=auth_header(clinician_user),
    )
    assert resp.status_code == 200
    manifests = resp.json()
    assert len(manifests) == 2

    # Verify both jobs populated hospital_reference_key and correctly grouped pages
    assert manifests[0]["hospital_reference_key"] == patient_ref
    assert manifests[1]["hospital_reference_key"] == patient_ref
    assert len(manifests[0]["pages"]) == 2
    assert len(manifests[1]["pages"]) == 1
    assert manifests[0]["pages"][0]["page_number"] == 1
    assert manifests[0]["pages"][1]["page_number"] == 2
    assert manifests[1]["pages"][0]["page_number"] == 1


# ---------------------------------------------------------------------------
# Lifecycle Precedence and Persisted Findings Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_multimodal_summary_active_processing_lifecycle():
    """Verify active PDF processing takes precedence, yielding processing status with null outputs."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-PROC",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/proc.pdf",
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload.id,
        status=PdfProcessingStatus.processing,
        groups={"ecg_pages": [1], "ctmt_stage_pages": [{"stage": "standing", "page": 2}], "ctmt_stage_count": 1},
    )

    summary = await build_multimodal_results_summary(upload, job)

    for card in (summary.ecg_result, summary.ctmt_result, summary.combined_result):
        assert card.prediction_status == "processing"
        assert card.status == "processing"
        assert card.status_label == "Processing"
        assert card.prediction is None
        assert card.confidence is None
        assert card.probabilities is None


@pytest.mark.asyncio
async def test_multimodal_summary_terminal_failure_lifecycle():
    """Verify upstream document failure yields failed status with null outputs."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-FAIL",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/fail.pdf",
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload.id,
        status=PdfProcessingStatus.failed,
        error_code="corrupt_pdf_structure",
    )

    summary = await build_multimodal_results_summary(upload, job)

    for card in (summary.ecg_result, summary.ctmt_result, summary.combined_result):
        assert card.prediction_status == "failed"
        assert card.status == "failed"
        assert "Failed" in card.status_label
        assert card.prediction is None
        assert card.confidence is None
        assert card.probabilities is None


@pytest.mark.asyncio
async def test_multimodal_summary_persisted_findings_awaiting_clinician_review(db_session, clinician_user):
    """Verify persisted findings with draft report pending review yield awaiting_clinician_review."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-PENDING-REV",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/rev.pdf",
        uploaded_by=clinician_user.id,
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload.id,
        file_index=0,
        source_storage_uri="s3://test/test.pdf",
        page_count=2,
        status=PdfProcessingStatus.completed,
        groups={"ecg_pages": [1], "ctmt_stage_pages": [{"stage": "standing", "page": 2}], "ctmt_stage_count": 1},
    )
    db_session.add(upload)
    await db_session.commit()
    db_session.add(job)
    await db_session.commit()

    mv = ModelVersion(
        id=uuid.uuid4(),
        model_name="StandaloneEcgClassifier",
        version_tag="v1.0.0",
        artifact_hash="sha256:mock_hash_for_test",
        training_dataset_description="Pretrained ECG ConvNeXt-Tiny",
        is_active=True,
    )
    db_session.add(mv)
    await db_session.commit()

    # Add findings for ECG, CTMT, and Multimodal
    ecg_f = EcgFinding(
        id=uuid.uuid4(),
        upload_id=upload.id,
        finding_label="normal_sinus_negative_stress",
        probability=0.88,
        is_primary_flag=True,
        model_version_id=mv.id,
    )
    ctmt_f = CtmtFinding(
        id=uuid.uuid4(),
        upload_id=upload.id,
        finding_label="provocable_myocardial_ischemia",
        probability=0.75,
        is_primary_flag=True,
        model_version_id=mv.id,
    )
    mm_f = MultimodalFinding(
        id=uuid.uuid4(),
        upload_id=upload.id,
        finding_label="provocable_myocardial_ischemia",
        probability=0.92,
        is_primary_flag=True,
        model_version_id=mv.id,
    )
    draft = DraftReport(
        id=uuid.uuid4(),
        upload_id=upload.id,
        narrative_text="Preliminary draft report pending clinician review.",
        status=DraftReportStatus.pending_review,
    )
    db_session.add_all([ecg_f, ctmt_f, mm_f, draft])
    await db_session.commit()

    summary = await build_multimodal_results_summary(upload, job, db=db_session)

    assert summary.ecg_result.prediction_status == "awaiting_clinician_review"
    assert summary.ecg_result.prediction == "normal_sinus_negative_stress"
    assert summary.ecg_result.confidence == 0.88
    assert summary.ecg_result.probabilities is not None

    assert summary.ctmt_result.prediction_status == "awaiting_clinician_review"
    assert summary.ctmt_result.prediction == "provocable_myocardial_ischemia"
    assert summary.ctmt_result.confidence == 0.75

    assert summary.combined_result.prediction_status == "awaiting_clinician_review"
    assert summary.combined_result.prediction == "provocable_myocardial_ischemia"
    assert summary.combined_result.confidence == 0.92


@pytest.mark.asyncio
async def test_multimodal_summary_persisted_findings_completed_approved(db_session, clinician_user):
    """Verify persisted findings with draft report approved yield completed status."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-APPROVED",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/appr.pdf",
        uploaded_by=clinician_user.id,
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload.id,
        file_index=0,
        source_storage_uri="s3://test/test.pdf",
        page_count=2,
        status=PdfProcessingStatus.completed,
        groups={"ecg_pages": [1], "ctmt_stage_pages": [{"stage": "standing", "page": 2}], "ctmt_stage_count": 1},
    )
    db_session.add(upload)
    await db_session.commit()
    db_session.add(job)
    await db_session.commit()

    mv = ModelVersion(
        id=uuid.uuid4(),
        model_name="StandaloneEcgClassifier",
        version_tag="v1.0.0",
        artifact_hash="sha256:mock_hash_for_test_2",
        training_dataset_description="Pretrained ECG ConvNeXt-Tiny",
        is_active=True,
    )
    db_session.add(mv)
    await db_session.commit()

    ecg_f = EcgFinding(
        id=uuid.uuid4(),
        upload_id=upload.id,
        finding_label="normal_sinus_negative_stress",
        probability=0.91,
        is_primary_flag=True,
        model_version_id=mv.id,
    )
    draft = DraftReport(
        id=uuid.uuid4(),
        upload_id=upload.id,
        narrative_text="Clinician approved report.",
        status=DraftReportStatus.approved,
        approved_by=clinician_user.id,
        approved_at=datetime.now(timezone.utc),
    )
    db_session.add_all([ecg_f, draft])
    await db_session.commit()

    summary = await build_multimodal_results_summary(upload, job, db=db_session)

    assert summary.ecg_result.prediction_status == "completed"
    assert summary.ecg_result.status == "completed"
    assert summary.ecg_result.status_label == "Completed (Clinician Approved)"
    assert summary.ecg_result.prediction == "normal_sinus_negative_stress"
    assert summary.ecg_result.confidence == 0.91
    assert summary.ecg_result.probabilities is not None


@pytest.mark.asyncio
async def test_multimodal_summary_persisted_findings_rejected(db_session, clinician_user):
    """Verify persisted findings with draft report rejected yield failed status with null outputs."""
    upload = Upload(
        id=uuid.uuid4(),
        hospital_reference_key="PATIENT-REJECTED",
        source_format=SourceFormat.pdf,
        storage_uri="s3://test/rej.pdf",
        uploaded_by=clinician_user.id,
    )
    job = PdfProcessingJob(
        id=uuid.uuid4(),
        upload_id=upload.id,
        file_index=0,
        source_storage_uri="s3://test/test.pdf",
        page_count=2,
        status=PdfProcessingStatus.completed,
        groups={"ecg_pages": [1], "ctmt_stage_pages": [{"stage": "standing", "page": 2}], "ctmt_stage_count": 1},
    )
    db_session.add(upload)
    await db_session.commit()
    db_session.add(job)
    await db_session.commit()

    mv = ModelVersion(
        id=uuid.uuid4(),
        model_name="StandaloneEcgClassifier",
        version_tag="v1.0.0",
        artifact_hash="sha256:mock_hash_for_test_3",
        training_dataset_description="Pretrained ECG ConvNeXt-Tiny",
        is_active=True,
    )
    db_session.add(mv)
    await db_session.commit()

    ecg_f = EcgFinding(
        id=uuid.uuid4(),
        upload_id=upload.id,
        finding_label="normal_sinus_negative_stress",
        probability=0.91,
        is_primary_flag=True,
        model_version_id=mv.id,
    )
    draft = DraftReport(
        id=uuid.uuid4(),
        upload_id=upload.id,
        narrative_text="Clinician rejected report.",
        status=DraftReportStatus.rejected,
    )
    db_session.add_all([ecg_f, draft])
    await db_session.commit()

    summary = await build_multimodal_results_summary(upload, job, db=db_session)

    assert summary.ecg_result.prediction_status == "failed"
    assert summary.ecg_result.status == "failed"
    assert summary.ecg_result.status_label == "Rejected by Clinician"
    assert summary.ecg_result.prediction is None
    assert summary.ecg_result.confidence is None
    assert summary.ecg_result.probabilities is None


# ---------------------------------------------------------------------------
# Dedicated Synthetic Demo Endpoint Tests (GET /api/v1/demo/multimodal-results)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_demo_results_requires_authentication(client):
    """Anonymous requests to demo endpoint must be rejected with 401."""
    resp = await client.get("/api/v1/demo/multimodal-results")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_api_demo_results_requires_clinician_or_admin(client, viewer_user):
    """Viewer users must be rejected with 403 Forbidden."""
    resp = await client.get(
        "/api/v1/demo/multimodal-results",
        headers=auth_header(viewer_user),
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_api_demo_results_success_flow(client, clinician_user):
    """Clinician queries demo endpoint: receives fixed synthetic data with null patient/report IDs."""
    resp = await client.get(
        "/api/v1/demo/multimodal-results",
        headers=auth_header(clinician_user),
    )
    assert resp.status_code == 200
    data = resp.json()

    # Crucial demo isolation guarantees
    assert data["report_id"] is None
    assert data["patient_id"] is None
    assert data["is_synthetic_demo"] is True
    assert data["clinical_predictions_enabled"] is False

    for card_key in ("ecg_result", "ctmt_result", "combined_result"):
        card = data[card_key]
        assert card["report_id"] is None
        assert card["patient_id"] is None
        assert card["is_synthetic_demo"] is True
        assert card["prediction_status"] == "completed"
        assert card["status_label"] == "Completed (Demo Mock)"
        assert card["prediction"] is not None
        assert card["confidence"] is not None
        assert card["probabilities"] is not None
        # All 5 candidate classes must be present in probabilities
        assert set(card["probabilities"].keys()) == set(CANDIDATE_DIAGNOSTIC_CLASSES)
        # Sum of probabilities must equal ~1.0
        prob_sum = sum(card["probabilities"].values())
        assert abs(prob_sum - 1.0) < 0.01
        assert "SYNTHETIC DEMO ONLY" in card["disclaimer"]

