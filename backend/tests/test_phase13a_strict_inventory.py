"""Phase 13A regression tests: strict ECG/CTMT eligibility, data-origin separation, and episode grouping."""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.security import hash_password
from app.models import Base
from app.models.enums import (
    DataOrigin,
    DocumentType,
    PdfExtractionStatus,
    PdfPageType,
    PdfProcessingStatus,
    PdfReviewStatus,
    SourceFormat,
    UploadDocumentStatus,
    UserRole,
)
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
)
from app.models.uploads import Upload, UploadDocument
from app.models.users import User
from app.services.dataset_inventory import (
    REQUIRED_CTMT_SUMMARY_FIELDS,
    build_dataset_inventory,
    classify_strict_ctmt_run,
    classify_strict_ecg_run,
    format_inventory_text,
    normalize_data_origin,
)

PG_SYNC_URL = os.environ.get(
    "MIGRATION_TEST_ADMIN_URL",
    "postgresql+psycopg2://ecg_app:ecg_app_dev_password@localhost:5435/postgres",
)
PG_TEST_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test",
)


def _pg_reachable() -> bool:
    try:
        with create_engine(PG_SYNC_URL).connect():
            return True
    except Exception:
        return False


def _ecg_run(**overrides):
    base = dict(
        extraction_status="extracted",
        calibration_state="DETECTED",
        review_required=False,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _ecg_lead(**overrides):
    base = dict(
        status="SUCCESS",
        is_calibrated=True,
        waveforms_npz_uri="s3://bucket/w.npz",
        sampling_rate_hz=150.0,
        duration_s=10.0,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _ctmt_run(**overrides):
    base = dict(extraction_status="extracted", review_required=False)
    base.update(overrides)
    return SimpleNamespace(**base)


def _ctmt_meas(field_name: str, status: str = "extracted", scope: str = "summary"):
    return SimpleNamespace(field_name=field_name, status=status, scope=scope)


# ---- Pure unit tests (run without PostgreSQL) ----


def test_data_origin_never_defaults_unknown_to_real_clinical():
    assert normalize_data_origin(None) == "unknown"
    assert normalize_data_origin("") == "unknown"
    assert normalize_data_origin("patient_name_hint") == "unknown"
    assert normalize_data_origin("real_clinical") == "real_clinical"
    assert normalize_data_origin("synthetic") == "synthetic"
    assert normalize_data_origin("public_research") == "public_research"
    assert normalize_data_origin("unknown") == "unknown"


def test_strict_ecg_classifier_excludes_partial_uncalibrated_clipped_and_needs_review():
    # Valid clean run
    assert classify_strict_ecg_run(_ecg_run(), [_ecg_lead()]) == "successful"
    # Partial lead or clipped lead
    assert classify_strict_ecg_run(_ecg_run(), [_ecg_lead(), _ecg_lead(status="PARTIAL")]) == "partial"
    assert classify_strict_ecg_run(_ecg_run(), [_ecg_lead(), _ecg_lead(status="OVERLAP_OR_CLIPPED")]) == "partial"
    # Missing waveform or sampling metadata
    assert classify_strict_ecg_run(_ecg_run(), [_ecg_lead(sampling_rate_hz=None)]) == "partial"
    assert classify_strict_ecg_run(_ecg_run(), [_ecg_lead(duration_s=0.0)]) == "partial"
    assert classify_strict_ecg_run(_ecg_run(), [_ecg_lead(waveforms_npz_uri=None)]) == "partial"
    # Uncalibrated
    assert classify_strict_ecg_run(_ecg_run(calibration_state="UNKNOWN"), [_ecg_lead()]) == "uncalibrated"
    assert classify_strict_ecg_run(_ecg_run(extraction_status="uncalibrated"), [_ecg_lead()]) == "uncalibrated"
    # Needs review
    assert classify_strict_ecg_run(_ecg_run(review_required=True), [_ecg_lead()]) == "needs_review"
    assert classify_strict_ecg_run(_ecg_run(extraction_status="needs_review"), [_ecg_lead()]) == "needs_review"
    # Failed
    assert classify_strict_ecg_run(_ecg_run(extraction_status="failed"), [_ecg_lead()]) == "failed"
    assert classify_strict_ecg_run(_ecg_run(), []) == "failed"


def test_strict_ctmt_classifier_excludes_incomplete_and_needs_review():
    full_meas = [_ctmt_meas(k, "extracted") for k in sorted(REQUIRED_CTMT_SUMMARY_FIELDS)]
    assert classify_strict_ctmt_run(_ctmt_run(), full_meas) == "complete"

    # Single extracted field must NOT be complete
    assert classify_strict_ctmt_run(_ctmt_run(), [_ctmt_meas("max_hr", "extracted")]) == "partial"
    # Missing or ambiguous summary field
    with_missing = full_meas[:-1] + [_ctmt_meas("max_mets", "missing")]
    assert classify_strict_ctmt_run(_ctmt_run(), with_missing) == "partial"
    # Needs review
    assert classify_strict_ctmt_run(_ctmt_run(review_required=True), full_meas) == "needs_review"
    assert classify_strict_ctmt_run(_ctmt_run(extraction_status="needs_review"), full_meas) == "needs_review"
    # Failed / unsupported
    assert classify_strict_ctmt_run(_ctmt_run(extraction_status="unsupported"), full_meas) == "failed"


@pytest.mark.asyncio
async def test_build_dataset_inventory_in_memory_strict_episodes_and_origins(monkeypatch):
    """End-to-end verification of build_dataset_inventory without requiring a live Postgres server."""

    class _FakeSettings(Settings):
        clinical_predictions_enabled: bool = False

    monkeypatch.setattr("app.services.dataset_inventory.get_settings", lambda: _FakeSettings())

    grp_real = uuid.uuid4()
    u_real_ecg = uuid.uuid4()
    u_real_ctmt = uuid.uuid4()
    u_syn = uuid.uuid4()
    u_unk = uuid.uuid4()
    u_pub = uuid.uuid4()
    u_bad = uuid.uuid4()
    u_leg = uuid.uuid4()

    j_real_ecg, j_real_ctmt = uuid.uuid4(), uuid.uuid4()
    j_syn_ecg, j_syn_ctmt = uuid.uuid4(), uuid.uuid4()
    j_unk_ecg, j_unk_ctmt = uuid.uuid4(), uuid.uuid4()
    j_pub = uuid.uuid4()
    j_bad_ecg, j_bad_ctmt = uuid.uuid4(), uuid.uuid4()

    ext_b_real_old, ext_b_real = uuid.uuid4(), uuid.uuid4()
    ext_b_syn, ext_b_unk, ext_b_pub, ext_b_bad = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ext_c_real, ext_c_syn, ext_c_unk, ext_c_bad = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    upload_rows = [
        SimpleNamespace(id=u_real_ecg, bundle_group_id=grp_real, data_origin="real_clinical"),
        SimpleNamespace(id=u_real_ctmt, bundle_group_id=grp_real, data_origin="real_clinical"),
        SimpleNamespace(id=u_syn, bundle_group_id=None, data_origin="synthetic"),
        SimpleNamespace(id=u_unk, bundle_group_id=None, data_origin="unknown"),
        SimpleNamespace(id=u_pub, bundle_group_id=None, data_origin="public_research"),
        SimpleNamespace(id=u_bad, bundle_group_id=None, data_origin="real_clinical"),
        SimpleNamespace(id=u_leg, bundle_group_id=None, data_origin="real_clinical"),
    ]
    jobs = [
        SimpleNamespace(id=j_real_ecg, upload_id=u_real_ecg),
        SimpleNamespace(id=j_real_ctmt, upload_id=u_real_ctmt),
        SimpleNamespace(id=j_syn_ecg, upload_id=u_syn),
        SimpleNamespace(id=j_syn_ctmt, upload_id=u_syn),
        SimpleNamespace(id=j_unk_ecg, upload_id=u_unk),
        SimpleNamespace(id=j_unk_ctmt, upload_id=u_unk),
        SimpleNamespace(id=j_pub, upload_id=u_pub),
        SimpleNamespace(id=j_bad_ecg, upload_id=u_bad),
        SimpleNamespace(id=j_bad_ctmt, upload_id=u_bad),
    ]
    pages = [
        SimpleNamespace(id=uuid.uuid4(), job_id=j_real_ecg, page_type=PdfPageType.ecg),
        SimpleNamespace(id=uuid.uuid4(), job_id=j_real_ctmt, page_type=PdfPageType.ctmt),
        SimpleNamespace(id=uuid.uuid4(), job_id=j_syn_ecg, page_type=PdfPageType.ecg),
        SimpleNamespace(id=uuid.uuid4(), job_id=j_syn_ctmt, page_type=PdfPageType.ctmt),
        SimpleNamespace(id=uuid.uuid4(), job_id=j_unk_ecg, page_type=PdfPageType.ecg),
        SimpleNamespace(id=uuid.uuid4(), job_id=j_unk_ctmt, page_type=PdfPageType.ctmt),
        SimpleNamespace(id=uuid.uuid4(), job_id=j_pub, page_type=PdfPageType.ecg),
        SimpleNamespace(id=uuid.uuid4(), job_id=j_bad_ecg, page_type=PdfPageType.ecg),
        SimpleNamespace(id=uuid.uuid4(), job_id=j_bad_ctmt, page_type=PdfPageType.ctmt),
    ]
    ecg_runs = [
        SimpleNamespace(id=ext_b_real_old, upload_id=u_real_ecg, is_current=False, extraction_status="failed", calibration_state="UNKNOWN", review_required=True),
        SimpleNamespace(id=ext_b_real, upload_id=u_real_ecg, is_current=True, extraction_status="extracted", calibration_state="DETECTED", review_required=False),
        SimpleNamespace(id=ext_b_syn, upload_id=u_syn, is_current=True, extraction_status="extracted", calibration_state="DETECTED", review_required=False),
        SimpleNamespace(id=ext_b_unk, upload_id=u_unk, is_current=True, extraction_status="extracted", calibration_state="DETECTED", review_required=False),
        SimpleNamespace(id=ext_b_pub, upload_id=u_pub, is_current=True, extraction_status="extracted", calibration_state="DETECTED", review_required=False),
        SimpleNamespace(id=ext_b_bad, upload_id=u_bad, is_current=True, extraction_status="extracted", calibration_state="DETECTED", review_required=False),
    ]
    ecg_leads = [
        SimpleNamespace(extraction_id=ext_b_real, status="SUCCESS", is_calibrated=True, waveforms_npz_uri="s3://b/1.npz", sampling_rate_hz=150.0, duration_s=10.0),
        SimpleNamespace(extraction_id=ext_b_syn, status="SUCCESS", is_calibrated=True, waveforms_npz_uri="s3://b/2.npz", sampling_rate_hz=150.0, duration_s=10.0),
        SimpleNamespace(extraction_id=ext_b_unk, status="SUCCESS", is_calibrated=True, waveforms_npz_uri="s3://b/3.npz", sampling_rate_hz=150.0, duration_s=10.0),
        SimpleNamespace(extraction_id=ext_b_pub, status="SUCCESS", is_calibrated=True, waveforms_npz_uri="s3://b/4.npz", sampling_rate_hz=150.0, duration_s=10.0),
        SimpleNamespace(extraction_id=ext_b_bad, status="PARTIAL", is_calibrated=True, waveforms_npz_uri="s3://b/5.npz", sampling_rate_hz=150.0, duration_s=10.0),
    ]
    ctmt_runs = [
        SimpleNamespace(id=ext_c_real, upload_id=u_real_ctmt, is_current=True, extraction_status="extracted", review_required=False),
        SimpleNamespace(id=ext_c_syn, upload_id=u_syn, is_current=True, extraction_status="extracted", review_required=False),
        SimpleNamespace(id=ext_c_unk, upload_id=u_unk, is_current=True, extraction_status="extracted", review_required=False),
        SimpleNamespace(id=ext_c_bad, upload_id=u_bad, is_current=True, extraction_status="extracted", review_required=False),
    ]
    ctmt_meas = (
        [SimpleNamespace(extraction_id=ext_c_real, scope="summary", field_name=k, status="extracted") for k in REQUIRED_CTMT_SUMMARY_FIELDS]
        + [SimpleNamespace(extraction_id=ext_c_syn, scope="summary", field_name=k, status="extracted") for k in REQUIRED_CTMT_SUMMARY_FIELDS]
        + [SimpleNamespace(extraction_id=ext_c_unk, scope="summary", field_name=k, status="extracted") for k in REQUIRED_CTMT_SUMMARY_FIELDS]
        + [SimpleNamespace(extraction_id=ext_c_bad, scope="summary", field_name="max_hr", status="extracted")]
    )

    class _FakeResult:
        def __init__(self, rows=None, scalar=None):
            self._rows = rows or []
            self._scalar = scalar

        def all(self):
            return self._rows

        def scalars(self):
            return self

        def scalar_one(self):
            return self._scalar

    # Sequence matches build_dataset_inventory's exact 16 queries
    responses = [
        _FakeResult(rows=upload_rows),
        _FakeResult(rows=jobs),
        _FakeResult(rows=pages),
        _FakeResult(rows=ecg_runs),
        _FakeResult(rows=ecg_leads),
        _FakeResult(rows=ctmt_runs),
        _FakeResult(rows=ctmt_meas),
        _FakeResult(rows=[]),  # pending StageDExtractionTask
        _FakeResult(rows=[u_leg]),  # distinct UploadDocument.upload_id
        _FakeResult(scalar=1),  # count(UploadDocument)
        _FakeResult(scalar=2),  # count(DigitizedSignal)
        _FakeResult(scalar=3),  # count(ExtractedField)
        _FakeResult(scalar=4),  # count(TmtStageMeasurement)
        _FakeResult(scalar=5),  # count(TmtMedianCapture)
        _FakeResult(rows=[]),  # DraftReport
        _FakeResult(rows=[]),  # ValidatedCase
        _FakeResult(rows=[]),  # StudyVisit
        _FakeResult(rows=[]),  # StudyVisitUpload
        _FakeResult(rows=[]),  # ClinicalAdjudication
    ]

    class _FakeSession:
        def __init__(self):
            self._i = 0

        async def execute(self, _stmt):
            res = responses[self._i]
            self._i += 1
            return res

    report = await build_dataset_inventory(_FakeSession())  # type: ignore[arg-type]

    assert report["clinical_predictions_enabled"] is False
    # Historical compatibility keys
    assert report["visits"]["total"] == 7
    assert report["visits"]["paired_extracted"] == 3  # legacy permissive count (syn, unk, bad)
    # Strict Phase 13A counts
    assert report["data_origins"]["uploads"] == {
        "real_clinical": 4,
        "synthetic": 1,
        "public_research": 1,
        "unknown": 1,
    }
    assert report["data_origins"]["clinical_training_eligible"] == {
        "origin_required": "real_clinical",
        "ecg_visits": 1,
        "ctmt_visits": 1,
        "paired_episodes": 1,
    }
    assert report["episodes"]["upload_visits"] == 7
    assert report["episodes"]["distinct_episodes"] == 6
    assert report["episodes"]["paired_evidence_episodes"] == 4
    assert report["episodes"]["modeling_eligible_paired_episodes"] == 1
    assert report["episodes"]["modeling_eligible_paired_episodes_all_origins"] == 3
    assert report["strict_ecg"]["extraction_attempts"] == 5
    assert report["strict_ecg"]["total_runs_including_reruns"] == 6
    assert report["strict_ecg"]["successful_runs"] == 4
    assert report["strict_ecg"]["partial_runs"] == 1
    assert report["strict_ecg"]["modeling_eligible_visits"] == 1
    assert report["strict_ctmt"]["complete_extractions"] == 3
    assert report["strict_ctmt"]["partial_extractions"] == 1
    assert report["strict_ctmt"]["modeling_eligible_visits"] == 1
    assert report["legacy_phase8"] == {
        "upload_documents": 1,
        "digitized_signals": 2,
        "extracted_fields": 3,
        "tmt_stage_measurements": 4,
        "tmt_median_captures": 5,
        "legacy_only_uploads": 1,
    }
    txt = format_inventory_text(report)
    assert "Strict ECG:" in txt and "Strict CTMT:" in txt and "Legacy Phase 8:" in txt


# ---- PostgreSQL integration tests ----


@pytest_asyncio.fixture()
async def p13a_env(monkeypatch):
    if not _pg_reachable():
        pytest.skip("PostgreSQL not reachable")

    engine = create_async_engine(PG_TEST_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: sc.execute(text("CREATE EXTENSION IF NOT EXISTS vector")))
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    class _FakeSettings(Settings):
        clinical_predictions_enabled: bool = False

    monkeypatch.setattr("app.services.dataset_inventory.get_settings", lambda: _FakeSettings())
    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.mark.asyncio
async def test_phase13a_strict_inventory_origins_and_episodes(p13a_env):
    factory = p13a_env
    async with factory() as s:
        user = User(
            id=uuid.uuid4(),
            role=UserRole.clinician,
            auth_provider_id="clinician-p13a@test.local",
            hashed_password=hash_password("irrelevant"),
        )
        s.add(user)
        await s.flush()

        def add_upload(origin: str, bundle_group_id: uuid.UUID | None = None) -> Upload:
            u = Upload(
                id=uuid.uuid4(),
                uploaded_by=user.id,
                hospital_reference_key=f"REF-{uuid.uuid4().hex[:8]}",
                source_format=SourceFormat.pdf,
                storage_uri="s3://b/f.pdf",
                bundle_group_id=bundle_group_id,
                data_origin=origin,
            )
            s.add(u)
            return u

        async def add_ecg_job(u: Upload, *, status: str, cal: str, rev: bool, lead_statuses: list[str], rerun: bool = False):
            j = PdfProcessingJob(
                id=uuid.uuid4(), upload_id=u.id, file_index=0 if not rerun else 1,
                source_storage_uri="s3://b/e.pdf", status=PdfProcessingStatus.completed,
            )
            s.add(j)
            await s.flush()
            p = PdfManifestPage(
                id=uuid.uuid4(), job_id=j.id, page_number=1, page_type=PdfPageType.ecg,
                text_source="pdf_text", rule_score=0.9,
                extraction_status=PdfExtractionStatus.extracted,
                review_status=PdfReviewStatus.not_required,
            )
            s.add(p)
            await s.flush()
            if rerun:
                s.add(
                    StageBEcgExtraction(
                        id=uuid.uuid4(), upload_id=u.id, job_id=j.id, pdf_manifest_page_id=p.id,
                        source_sha256="a" * 64, page_index=0, extractor_version="stage_b_v1",
                        layout_type="12x1", calibration_state="UNKNOWN", extraction_status="failed",
                        is_current=False,
                    )
                )
            ext = StageBEcgExtraction(
                id=uuid.uuid4(), upload_id=u.id, job_id=j.id, pdf_manifest_page_id=p.id,
                source_sha256="a" * 64, page_index=0, extractor_version="stage_b_v1",
                layout_type="12x1", calibration_state=cal, extraction_status=status,
                review_required=rev, is_current=True,
            )
            s.add(ext)
            await s.flush()
            for idx, lst in enumerate(lead_statuses):
                s.add(
                    StageBEcgLead(
                        id=uuid.uuid4(), extraction_id=ext.id, lead_name=f"L{idx}",
                        status=lst, is_calibrated=(cal == "DETECTED"),
                        sampling_rate_hz=150.0, duration_s=10.0,
                        waveforms_npz_uri="s3://b/w.npz" if lst != "MISSING_LEAD" else None,
                    )
                )

        async def add_ctmt_job(u: Upload, *, status: str, rev: bool, field_names: list[str], file_idx: int = 0):
            j = PdfProcessingJob(
                id=uuid.uuid4(), upload_id=u.id, file_index=file_idx,
                source_storage_uri="s3://b/c.pdf", status=PdfProcessingStatus.completed,
            )
            s.add(j)
            await s.flush()
            p = PdfManifestPage(
                id=uuid.uuid4(), job_id=j.id, page_number=1, page_type=PdfPageType.ctmt,
                text_source="pdf_text", rule_score=0.9,
                extraction_status=PdfExtractionStatus.extracted,
                review_status=PdfReviewStatus.not_required,
            )
            s.add(p)
            await s.flush()
            ext = StageCCtmtExtraction(
                id=uuid.uuid4(), upload_id=u.id, job_id=j.id, template_name="alpha",
                extractor_version="stage_c_alpha_v1", extraction_methods_used=["embedded_text"],
                extraction_status=status, review_required=rev, is_current=True,
            )
            s.add(ext)
            await s.flush()
            for fname in field_names:
                s.add(
                    StageCCtmtMeasurement(
                        id=uuid.uuid4(), extraction_id=ext.id, job_id=j.id, scope="summary",
                        phase="", field_name=fname, value_text="100", numeric_value=100.0,
                        extraction_method="embedded_text", status="extracted",
                    )
                )

        # 1. Real clinical paired episode via bundle_group_id (2 uploads -> 1 eligible paired episode)
        grp_real = uuid.uuid4()
        u_real_ecg = add_upload(DataOrigin.real_clinical.value, bundle_group_id=grp_real)
        u_real_ctmt = add_upload(DataOrigin.real_clinical.value, bundle_group_id=grp_real)
        await s.flush()
        await add_ecg_job(u_real_ecg, status="extracted", cal="DETECTED", rev=False, lead_statuses=["SUCCESS", "SUCCESS"], rerun=True)
        await add_ctmt_job(u_real_ctmt, status="extracted", rev=False, field_names=sorted(REQUIRED_CTMT_SUMMARY_FIELDS))

        # 2. Synthetic paired upload (clean extractions, MUST be excluded from clinical training eligibility)
        u_syn = add_upload(DataOrigin.synthetic.value)
        await s.flush()
        await add_ecg_job(u_syn, status="extracted", cal="DETECTED", rev=False, lead_statuses=["SUCCESS"])
        await add_ctmt_job(u_syn, status="extracted", rev=False, field_names=sorted(REQUIRED_CTMT_SUMMARY_FIELDS), file_idx=1)

        # 3. Unknown-origin paired upload (MUST NOT be promoted to real_clinical)
        u_unk = add_upload(DataOrigin.unknown.value)
        await s.flush()
        await add_ecg_job(u_unk, status="extracted", cal="DETECTED", rev=False, lead_statuses=["SUCCESS"])
        await add_ctmt_job(u_unk, status="extracted", rev=False, field_names=sorted(REQUIRED_CTMT_SUMMARY_FIELDS), file_idx=1)

        # 4. Public research ECG-only upload
        u_pub = add_upload(DataOrigin.public_research.value)
        await s.flush()
        await add_ecg_job(u_pub, status="extracted", cal="DETECTED", rev=False, lead_statuses=["SUCCESS"])

        # 5. Real clinical ECG partial + CTMT incomplete (must fail strict eligibility)
        u_real_bad = add_upload(DataOrigin.real_clinical.value)
        await s.flush()
        await add_ecg_job(u_real_bad, status="extracted", cal="DETECTED", rev=False, lead_statuses=["SUCCESS", "PARTIAL"])
        await add_ctmt_job(u_real_bad, status="extracted", rev=False, field_names=["max_hr"], file_idx=1)

        # 6. Legacy Phase 8 upload (tracked in legacy_phase8, never in Stage D modeling eligibility)
        u_leg = add_upload(DataOrigin.real_clinical.value)
        await s.flush()
        s.add(
            UploadDocument(
                id=uuid.uuid4(), upload_id=u_leg.id, page_index=0, storage_uri="s3://b/leg.png",
                document_type=DocumentType.ecg_rhythm_strip, status=UploadDocumentStatus.digitized,
            )
        )
        await s.commit()

    async with factory() as s:
        report = await build_dataset_inventory(s)

    assert report["clinical_predictions_enabled"] is False
    # Historical compatibility keys still present
    assert "visits" in report and "ecg_extractions" in report and "ctmt_extractions" in report
    assert report["data_origins"]["uploads"] == {
        "real_clinical": 4,
        "synthetic": 1,
        "public_research": 1,
        "unknown": 1,
    }
    assert report["data_origins"]["clinical_training_eligible"] == {
        "origin_required": "real_clinical",
        "ecg_visits": 1,
        "ctmt_visits": 1,
        "paired_episodes": 1,
    }
    assert report["episodes"]["upload_visits"] == 7
    assert report["episodes"]["distinct_episodes"] == 6
    assert report["episodes"]["modeling_eligible_paired_episodes"] == 1
    assert report["episodes"]["modeling_eligible_paired_episodes_all_origins"] == 3
    assert report["strict_ecg"]["successful_runs"] == 4
    assert report["strict_ecg"]["partial_runs"] == 1
    assert report["strict_ecg"]["modeling_eligible_visits"] == 1
    assert report["strict_ctmt"]["complete_extractions"] == 3
    assert report["strict_ctmt"]["partial_extractions"] == 1
    assert report["strict_ctmt"]["modeling_eligible_visits"] == 1
    assert report["legacy_phase8"]["upload_documents"] == 1
    assert report["legacy_phase8"]["legacy_only_uploads"] == 1
    assert "Strict ECG:" in format_inventory_text(report)
