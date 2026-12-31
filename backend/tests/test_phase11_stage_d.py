"""Phase 11 Stage D acceptance tests (schema invariants, persistence, retries, review lock)."""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.models import Base
from app.models.enums import (
    PdfExtractionStatus,
    PdfPageType,
    PdfProcessingStatus,
    PdfReviewStatus,
    SourceFormat,
    UserRole,
)
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
)
from app.models.uploads import Upload
from app.models.users import User
from app.services.extraction_persistence import (
    LocalDirectoryArtifactWriter,
    ReviewedExtractionLockedError,
    assert_extraction_mutable,
    lock_extractions_for_review,
    persist_stage_b_extraction,
    persist_stage_c_extraction,
    stage_b_artifact_keys,
    stage_c_artifact_key,
)
from ctmt_extraction.schema import CtmtExtractionResult, ExtractedField
from digitization.schema import (
    CalibrationResult,
    CalibrationState,
    DigitizationResult,
    GridDetectionResult,
    LayoutType,
    LeadExtractionStatus,
    LeadWaveform,
)

BACKEND = Path(__file__).resolve().parents[1]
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


# ===========================================================================
# 1. Offline / Schema & Service Unit Tests (always run)
# ===========================================================================

def test_clinical_predictions_disabled_remains_false():
    assert Settings().clinical_predictions_enabled is False


def test_stage_d_models_registered_and_have_ownership_constraints():
    tables = Base.metadata.tables
    for name in (
        "stage_b_ecg_extractions",
        "stage_b_ecg_leads",
        "stage_c_ctmt_extractions",
        "stage_c_ctmt_measurements",
    ):
        assert name in tables

    job_uqs = {c.name for c in tables["pdf_processing_jobs"].constraints}
    page_uqs = {c.name for c in tables["pdf_manifest_pages"].constraints}
    ctmt_uqs = {c.name for c in tables["stage_c_ctmt_extractions"].constraints}
    assert "uq_pdf_job_id_upload" in job_uqs
    assert "uq_pdf_page_id_job" in page_uqs
    assert "uq_stage_c_extraction_id_job" in ctmt_uqs

    b_fks = {fk.name for fk in tables["stage_b_ecg_extractions"].foreign_key_constraints}
    c_fks = {fk.name for fk in tables["stage_c_ctmt_extractions"].foreign_key_constraints}
    m_fks = {fk.name for fk in tables["stage_c_ctmt_measurements"].foreign_key_constraints}
    assert {"fk_stage_b_job_upload", "fk_stage_b_page_job"} <= b_fks
    assert "fk_stage_c_job_upload" in c_fks
    assert {"fk_stage_c_meas_extraction_job", "fk_stage_c_meas_source_page_job"} <= m_fks

    assert StageBEcgLead.__table__.c.sampling_rate_hz.type.python_type is float


def test_artifact_keys_are_run_scoped_and_non_overwriting(tmp_path):
    writer = LocalDirectoryArtifactWriter(tmp_path)
    uid, pid, r1, r2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    k1_json, k1_npz = stage_b_artifact_keys(uid, pid, r1)
    k2_json, k2_npz = stage_b_artifact_keys(uid, pid, r2)
    assert k1_json != k2_json and k1_npz != k2_npz
    assert stage_c_artifact_key(uid, pid, r1) != stage_c_artifact_key(uid, pid, r2)

    writer.write_bytes(k1_json, b"run1")
    with pytest.raises(FileExistsError):
        writer.write_bytes(k1_json, b"overwrite")
    assert (tmp_path / k1_json).read_bytes() == b"run1"


def test_assert_extraction_mutable_blocks_reviewed_runs():
    locked = SimpleNamespace(id=uuid.uuid4(), locked_by_review_id=uuid.uuid4())
    with pytest.raises(ReviewedExtractionLockedError):
        assert_extraction_mutable(locked)


def test_alembic_0008_offline_sql_generation():
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "0007_merge_phase5_phase7b:0008_stage_d_extractions", "--sql"],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5435/db"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    assert "stage_b_ecg_extractions" in r.stdout
    assert "stage_c_ctmt_measurements" in r.stdout
    assert "uq_stage_c_extraction_id_job" in r.stdout


def test_alembic_0015_source_region_offline_sql_generation():
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "0014_study_adjudication:0015_stage_c_source_region", "--sql"],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5435/db"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    assert "ALTER TABLE stage_c_ctmt_measurements ADD COLUMN source_region JSONB" in r.stdout


async def test_persist_stage_c_preserves_source_region_and_handles_missing(tmp_path):
    job_id = uuid.uuid4()
    upload_id = uuid.uuid4()
    page_id = uuid.uuid4()
    job_row = SimpleNamespace(id=job_id, upload_id=upload_id)
    page_row = SimpleNamespace(id=page_id, job_id=job_id, page_number=1)

    class _ScalarResult:
        def __init__(self, scalar=None, scalars_list=None):
            self._scalar = scalar
            self._scalars_list = scalars_list or []

        def scalar_one_or_none(self):
            return self._scalar

        def scalar_one(self):
            return self._scalar

        def scalars(self):
            return SimpleNamespace(all=lambda: list(self._scalars_list))

    class _FakeSession:
        def __init__(self):
            self.added = []
            self._calls = 0

        async def execute(self, _stmt):
            self._calls += 1
            if self._calls == 1:
                return _ScalarResult(scalar=job_row)
            if self._calls == 2:
                return _ScalarResult(scalar=upload_id)
            if self._calls == 3:
                return _ScalarResult(scalar=job_row)
            if self._calls == 4:
                return _ScalarResult(scalar=None)
            return _ScalarResult(scalars_list=[page_row])

        def add(self, obj):
            self.added.append(obj)

        async def flush(self):
            return None

    session = _FakeSession()
    result = CtmtExtractionResult(
        template="rms_vega_201",
        doc_id="doc1",
        page_count=1,
        source_pages_analyzed=[1],
        extraction_methods_used=["embedded_text"],
        summary={
            "max_hr": ExtractedField(
                name="max_hr", phase=None, value="152", numeric=152.0, unit="bpm",
                source_page=1, original_text="Max HR 152", extraction_method="embedded_text",
                status="extracted", source_region=[0.123456, 0.2, 0.5, 0.4],
            ),
            "mets": ExtractedField(
                name="mets", phase=None, value=None, numeric=None, unit="METs",
                source_page=1, original_text=None, extraction_method="none",
                status="missing", source_region=None,
            ),
        },
        stages={
            "stage_1": {
                "hr": ExtractedField(
                    name="hr", phase="stage_1", value="110", numeric=110.0, unit="bpm",
                    source_page=1, original_text="110", extraction_method="embedded_text",
                    status="extracted", source_region=[0.1, 0.3, 0.8, 0.6],
                ),
            }
        },
    )

    await persist_stage_c_extraction(
        session,  # type: ignore[arg-type]
        job_id=job_id,
        result=result,
        artifact_writer=LocalDirectoryArtifactWriter(tmp_path),
    )

    meas = [obj for obj in session.added if isinstance(obj, StageCCtmtMeasurement)]
    by_key = {(m.scope, m.phase, m.field_name): m for m in meas}
    assert by_key[("summary", "", "max_hr")].source_region == [0.12346, 0.2, 0.5, 0.4]
    assert by_key[("summary", "", "max_hr")].source_page == 1
    assert by_key[("summary", "", "mets")].source_region is None
    assert by_key[("stage", "stage_1", "hr")].source_region == [0.1, 0.3, 0.8, 0.6]


async def test_persist_stage_c_rejects_invalid_source_region(tmp_path):
    job_id = uuid.uuid4()
    upload_id = uuid.uuid4()
    page_id = uuid.uuid4()
    job_row = SimpleNamespace(id=job_id, upload_id=upload_id)
    page_row = SimpleNamespace(id=page_id, job_id=job_id, page_number=1)

    class _ScalarResult:
        def __init__(self, scalar=None, scalars_list=None):
            self._scalar = scalar
            self._scalars_list = scalars_list or []

        def scalar_one_or_none(self):
            return self._scalar

        def scalar_one(self):
            return self._scalar

        def scalars(self):
            return SimpleNamespace(all=lambda: list(self._scalars_list))

    class _FakeSession:
        def __init__(self):
            self._calls = 0

        async def execute(self, _stmt):
            self._calls += 1
            if self._calls == 1:
                return _ScalarResult(scalar=job_row)
            if self._calls == 2:
                return _ScalarResult(scalar=upload_id)
            if self._calls == 3:
                return _ScalarResult(scalar=job_row)
            if self._calls == 4:
                return _ScalarResult(scalar=None)
            return _ScalarResult(scalars_list=[page_row])

        def add(self, _obj):
            return None

        async def flush(self):
            return None

    bad_field = SimpleNamespace(
        value="150", numeric=150.0, systolic=None, diastolic=None, unit="bpm",
        source_page=1, original_text="HR 150", extraction_method="embedded_text",
        status="extracted", source_region=[0.8, 0.2, 0.3, 0.9],
    )
    bad_result = SimpleNamespace(
        template="alpha",
        extraction_methods_used=["embedded_text"],
        review_required=False,
        review_reasons=[],
        warnings=[],
        errors=[],
        summary={"max_hr": bad_field},
        stages={},
        to_dict=lambda: {"template": "alpha"},
    )

    with pytest.raises(ValueError, match="source_region"):
        await persist_stage_c_extraction(
            _FakeSession(),  # type: ignore[arg-type]
            job_id=job_id,
            result=bad_result,
            artifact_writer=LocalDirectoryArtifactWriter(tmp_path),
        )


async def test_api_exposes_ctmt_source_region_and_null_for_legacy_rows():
    from datetime import datetime, timezone
    from httpx import ASGITransport, AsyncClient
    from app.core.security import create_token
    from app.main import app
    from app.models.base import get_db
    from app.models.enums import DraftReportStatus

    now = datetime.now(timezone.utc)
    upload_id = uuid.uuid4()
    job_id = uuid.uuid4()
    page_id = uuid.uuid4()
    ext_id = uuid.uuid4()
    draft_id = uuid.uuid4()
    meas_with_region = SimpleNamespace(
        id=uuid.uuid4(), extraction_id=ext_id, job_id=job_id, scope="summary", phase="",
        field_name="max_hr", value_text="152", numeric_value=152.0, systolic=None, diastolic=None,
        unit="bpm", source_manifest_page_id=page_id, source_page=1,
        source_region=[0.1, 0.2, 0.3, 0.4], original_text="152",
        extraction_method="embedded_text", status="extracted",
    )
    meas_legacy = SimpleNamespace(
        id=uuid.uuid4(), extraction_id=ext_id, job_id=job_id, scope="summary", phase="",
        field_name="mets", value_text="9.5", numeric_value=9.5, systolic=None, diastolic=None,
        unit="METs", source_manifest_page_id=page_id, source_page=1,
        source_region=None, original_text="9.5",
        extraction_method="embedded_text", status="extracted",
    )
    upload_row = SimpleNamespace(id=upload_id, hospital_reference_key="REF-SR")
    job_row = SimpleNamespace(id=job_id, upload_id=upload_id, file_index=0, status=PdfProcessingStatus.completed)
    page_row = SimpleNamespace(
        id=page_id, job_id=job_id, page_number=1, page_type=PdfPageType.ctmt,
        review_status=PdfReviewStatus.not_required, printed_ecg=None, upload_document_id=None,
    )
    ctmt_ext = SimpleNamespace(
        id=ext_id, upload_id=upload_id, job_id=job_id, template_name="rms_vega_201",
        extraction_methods_used=["embedded_text"], extraction_status="extracted",
        review_required=False, review_reasons=[], warnings=[], errors=[],
        is_current=True, locked_by_review_id=None, created_at=now,
    )
    draft_row = SimpleNamespace(
        id=draft_id, upload_id=upload_id, status=DraftReportStatus.pending_review,
        narrative_text="summary", requires_manual_review=False, created_at=now,
        approved_by=None, approved_at=None, stage_b_extraction_ids=[], stage_c_extraction_ids=[str(ext_id)],
        extraction_snapshot_id=None,
    )
    ctx_row = SimpleNamespace(review_reasons=[], summary={})

    class _QueryRes:
        def __init__(self, *, scalar=None, scalars_list=None, first_row=None):
            self._scalar = scalar
            self._scalars_list = scalars_list or []
            self._first_row = first_row

        def scalar_one_or_none(self):
            return self._scalar

        def first(self):
            return self._first_row

        def scalars(self):
            return SimpleNamespace(all=lambda: list(self._scalars_list))

    class _ApiFakeSession:
        def __init__(self, responses):
            self._responses = list(responses)

        async def execute(self, _stmt):
            return self._responses.pop(0)

    user_id = uuid.uuid4()
    user_row = SimpleNamespace(id=user_id, role=UserRole.clinician)
    token = create_token(user_id, "clinician", "access")
    headers = {"Authorization": f"Bearer {token}"}

    ext_session = _ApiFakeSession([
        _QueryRes(scalar=user_row),
        _QueryRes(scalar=upload_row),
        _QueryRes(scalars_list=[job_row]),
        _QueryRes(scalars_list=[page_row]),
        _QueryRes(scalars_list=[]),
        _QueryRes(scalars_list=[]),
        _QueryRes(scalars_list=[ctmt_ext]),
        _QueryRes(scalars_list=[meas_with_region, meas_legacy]),
        _QueryRes(scalars_list=[]),
    ])

    async def _override_ext():
        yield ext_session

    app.dependency_overrides[get_db] = _override_ext
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r1 = await ac.get(f"/api/v1/uploads/{upload_id}/extractions", headers=headers)
        assert r1.status_code == 200, r1.text
        meas_out = {m["field_name"]: m for m in r1.json()["ctmt_extractions"][0]["measurements"]}
        assert meas_out["max_hr"]["source_region"] == [0.1, 0.2, 0.3, 0.4]
        assert meas_out["max_hr"]["source_page"] == 1
        assert meas_out["mets"]["source_region"] is None

        draft_session = _ApiFakeSession([
            _QueryRes(scalar=user_row),
            _QueryRes(first_row=(draft_row, ctx_row)),
            _QueryRes(scalars_list=[]),
            _QueryRes(scalars_list=[ctmt_ext]),
            _QueryRes(scalars_list=[meas_with_region, meas_legacy]),
        ])

        async def _override_draft():
            yield draft_session

        app.dependency_overrides[get_db] = _override_draft
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r2 = await ac.get(f"/api/v1/draft-reports/{draft_id}", headers=headers)
        assert r2.status_code == 200, r2.text
        summary_meas = r2.json()["extraction_runs"][0]["summary_measurements"]
        assert summary_meas["max_hr"]["source_region"] == [0.1, 0.2, 0.3, 0.4]
        assert summary_meas["mets"]["source_region"] is None
    finally:
        app.dependency_overrides.clear()


# ===========================================================================
# 2. PostgreSQL Integration & Ownership Tests (require reachable Postgres)
# ===========================================================================

@pytest_asyncio.fixture()
async def pg_session():
    if not _pg_reachable():
        pytest.skip("PostgreSQL not reachable")
    engine = create_async_engine(PG_TEST_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: sc.execute(text("CREATE EXTENSION IF NOT EXISTS vector")))
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


async def _seed_upload_job_page(session: AsyncSession, ref_key: str, file_index: int = 0, page_numbers=(1,)):
    user = User(id=uuid.uuid4(), role=UserRole.clinician, auth_provider_id=f"{uuid.uuid4()}@ex.com", hashed_password="x")
    session.add(user)
    await session.flush()
    upload = Upload(id=uuid.uuid4(), hospital_reference_key=ref_key, source_format=SourceFormat.pdf, storage_uri="s3://b/x.pdf", uploaded_by=user.id)
    session.add(upload)
    await session.flush()
    job = PdfProcessingJob(id=uuid.uuid4(), upload_id=upload.id, file_index=file_index, source_storage_uri="s3://b/x.pdf", status=PdfProcessingStatus.completed)
    session.add(job)
    await session.flush()
    pages = []
    for pn in page_numbers:
        p = PdfManifestPage(id=uuid.uuid4(), job_id=job.id, page_number=pn, page_type=PdfPageType.ecg, extraction_status=PdfExtractionStatus.extracted, review_status=PdfReviewStatus.not_required)
        session.add(p)
        pages.append(p)
    await session.flush()
    return user, upload, job, pages


def _make_stage_b_result(*, calibrated: bool = True, fs: float = 250.5, duration_seconds: float | None = 2.5) -> DigitizationResult:
    cal = (
        CalibrationResult(state=CalibrationState.DETECTED, paper_speed_mm_s=25.0, voltage_gain_mm_mv=10.0, px_per_mm=6.0)
        if calibrated
        else CalibrationResult(state=CalibrationState.UNKNOWN)
    )
    lead = LeadWaveform(
        lead_name="I",
        status=LeadExtractionStatus.SUCCESS,
        sampling_rate_hz=fs,
        duration_seconds=duration_seconds,
        is_calibrated=calibrated,
        time_seconds=[0.0, 0.1] if calibrated else None,
        voltage_mv=[0.0, 0.5] if calibrated else None,
        raw_x_pixels=[0, 1],
        raw_y_pixels=[10.0, 20.0],
    )
    return DigitizationResult(
        source_file="doc_abc",
        source_sha256="a" * 64,
        page_index=0,
        layout=LayoutType.LAYOUT_3X4_RHYTHM,
        grid=GridDetectionResult(has_grid=True, grid_style="pink", bbox=(0, 0, 100, 100), px_per_mm=6.0),
        calibration=cal,
        leads={"I": lead},
    )


@pytest.mark.asyncio
async def test_cross_upload_and_cross_job_ownership_rejected_at_db_and_service(pg_session: AsyncSession, tmp_path):
    _, up_a, job_a, pages_a = await _seed_upload_job_page(pg_session, "VISIT-A", page_numbers=(1, 2))
    _, up_b, job_b, pages_b = await _seed_upload_job_page(pg_session, "VISIT-B", page_numbers=(1,))

    writer = LocalDirectoryArtifactWriter(tmp_path)
    with pytest.raises(ValueError, match="expected_upload_id"):
        await persist_stage_b_extraction(
            pg_session,
            pdf_manifest_page_id=pages_b[0].id,
            result=_make_stage_b_result(),
            artifact_writer=writer,
            expected_upload_id=up_a.id,
        )

    # Direct DB insert pairing upload A with page from upload B must fail composite FK
    pg_session.add(
        StageBEcgExtraction(
            id=uuid.uuid4(),
            upload_id=up_a.id,
            job_id=job_b.id,
            pdf_manifest_page_id=pages_b[0].id,
            source_sha256="a" * 64,
            page_index=0,
            extractor_version="v1",
            layout_type="3x4_rhythm",
            calibration_state="DETECTED",
            extraction_status="extracted",
        )
    )
    with pytest.raises(IntegrityError):
        await pg_session.flush()
    await pg_session.rollback()

    # Same upload, two PDFs (job_a vs job_c): measurement under extraction A cannot carry job_c or page of job_c
    _, up_same, job_1, pages_1 = await _seed_upload_job_page(pg_session, "VISIT-SAME", file_index=0, page_numbers=(1,))
    job_2 = PdfProcessingJob(id=uuid.uuid4(), upload_id=up_same.id, file_index=1, source_storage_uri="s3://b/y.pdf", status=PdfProcessingStatus.completed)
    pg_session.add(job_2)
    await pg_session.flush()
    page_2 = PdfManifestPage(id=uuid.uuid4(), job_id=job_2.id, page_number=1, page_type=PdfPageType.ctmt, extraction_status=PdfExtractionStatus.extracted, review_status=PdfReviewStatus.not_required)
    pg_session.add(page_2)
    ext_1 = StageCCtmtExtraction(id=uuid.uuid4(), upload_id=up_same.id, job_id=job_1.id, template_name="alpha", extractor_version="v1", extraction_status="extracted")
    pg_session.add(ext_1)
    await pg_session.flush()

    pg_session.add(
        StageCCtmtMeasurement(
            id=uuid.uuid4(),
            extraction_id=ext_1.id,
            job_id=job_1.id,
            scope="summary",
            phase="",
            field_name="resting_hr",
            source_manifest_page_id=page_2.id,
            source_page=1,
            extraction_method="embedded_text",
            status="extracted",
        )
    )
    with pytest.raises(IntegrityError):
        await pg_session.flush()
    await pg_session.rollback()


@pytest.mark.asyncio
async def test_failed_write_and_review_immutability_and_missing_source_page(pg_session: AsyncSession, tmp_path):
    user, upload, job, pages = await _seed_upload_job_page(pg_session, "VISIT-1", page_numbers=(1, 2))
    writer = LocalDirectoryArtifactWriter(tmp_path)

    # 1. Stage B uncalibrated fractional fs + retry reuse + failed write preservation
    res_uncal = _make_stage_b_result(calibrated=False, fs=250.5)
    run1 = await persist_stage_b_extraction(pg_session, pdf_manifest_page_id=pages[0].id, result=res_uncal, artifact_writer=writer)
    run1_retry = await persist_stage_b_extraction(pg_session, pdf_manifest_page_id=pages[0].id, result=res_uncal, artifact_writer=writer, rerun=False)
    assert run1_retry.id == run1.id

    class FailingWriter:
        def write_bytes(self, key: str, data: bytes) -> str:
            raise OSError("disk full")

    with pytest.raises(OSError):
        await persist_stage_b_extraction(pg_session, pdf_manifest_page_id=pages[0].id, result=_make_stage_b_result(), artifact_writer=FailingWriter(), rerun=True)

    still_cur = (await pg_session.execute(select(StageBEcgExtraction).where(StageBEcgExtraction.id == run1.id))).scalar_one()
    assert still_cur.is_current is True

    # 2. Lock run1 for clinician review, then deliberate rerun preserves run1 & original artifact bytes
    draft = DraftReport(id=uuid.uuid4(), upload_id=upload.id, narrative_text="ok", approved_by=user.id)
    pg_session.add(draft)
    await pg_session.flush()
    await lock_extractions_for_review(pg_session, draft_report_id=draft.id, stage_b_extraction_ids=[run1.id])

    orig_bytes = Path(run1.report_json_uri).read_bytes()
    run2 = await persist_stage_b_extraction(pg_session, pdf_manifest_page_id=pages[0].id, result=_make_stage_b_result(calibrated=True), artifact_writer=writer, rerun=True)
    assert run2.id != run1.id and run2.is_current is True
    assert Path(run1.report_json_uri).read_bytes() == orig_bytes

    # 3. Stage C multi-page + missing field with source_page=None
    ctmt_res = CtmtExtractionResult(
        template="alpha",
        doc_id="doc_123",
        page_count=2,
        source_pages_analyzed=[1, 2],
        extraction_methods_used=["embedded_text"],
        summary={
            "resting_hr": ExtractedField("resting_hr", None, "72", 72.0, "bpm", 2, "Resting HR: 72 bpm", "embedded_text", "extracted"),
            "peak_bp": ExtractedField("peak_bp", None, None, None, "mmHg", None, None, "embedded_text", "missing"),
        },
        stages={},
        review_required=True,
        review_reasons=["missing_fields:peak_bp"],
    )
    c_run = await persist_stage_c_extraction(pg_session, job_id=job.id, result=ctmt_res, artifact_writer=writer)
    meas = (await pg_session.execute(select(StageCCtmtMeasurement).where(StageCCtmtMeasurement.extraction_id == c_run.id))).scalars().all()
    by_name = {m.field_name: m for m in meas}
    assert by_name["resting_hr"].source_manifest_page_id == pages[1].id and by_name["resting_hr"].source_page == 2
    assert by_name["peak_bp"].source_manifest_page_id is None and by_name["peak_bp"].source_page is None


@pytest.mark.asyncio
async def test_stage_b_duration_seconds_persisted_and_read_back(pg_session: AsyncSession, tmp_path):
    _, _, _, pages = await _seed_upload_job_page(pg_session, "VISIT-DUR", page_numbers=(1,))
    writer = LocalDirectoryArtifactWriter(tmp_path)
    res = _make_stage_b_result(calibrated=True, fs=250.5, duration_seconds=2.5)
    run = await persist_stage_b_extraction(pg_session, pdf_manifest_page_id=pages[0].id, result=res, artifact_writer=writer)

    lead_row = (
        await pg_session.execute(
            select(StageBEcgLead).where(StageBEcgLead.extraction_id == run.id, StageBEcgLead.lead_name == "I")
        )
    ).scalar_one()
    assert lead_row.duration_s == pytest.approx(2.5)
    assert lead_row.sampling_rate_hz == pytest.approx(250.5)
