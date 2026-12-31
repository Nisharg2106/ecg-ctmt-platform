"""Phase 11 Stage E1 acceptance tests: worker extraction, recovery, and draft readiness."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_ctmt_report as ctmt_gen
import synthetic_ecg_report as ecg_gen
from app.core.config import Settings
from app.core.security import create_token, hash_password
from app.main import app
from app.models import Base
from app.models.base import get_db
from app.models.draft_context import DraftReportContext
from app.models.enums import PdfPageType, PdfReviewStatus, UserRole
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
    StageDExtractionTask,
)
from app.models.users import User
from app.services.extraction_persistence import (
    LocalDirectoryArtifactWriter,
    StaleOperationError,
    persist_stage_b_extraction,
)
from app.services.upload_finalizer import finalize_upload
from app.workers import pdf_pipeline_worker as worker
from digitization.schema import (
    CalibrationResult,
    CalibrationState,
    DigitizationResult,
    GridDetectionResult,
    LayoutType,
    LeadExtractionStatus,
    LeadWaveform,
)
from tests.fixtures.phase11.ecg_generator import EcgRenderConfig, generate_synthetic_ecg_fixture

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


@pytest_asyncio.fixture()
async def e1_env(monkeypatch):
    if not _pg_reachable():
        pytest.skip("PostgreSQL not reachable")

    engine = create_async_engine(PG_TEST_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: sc.execute(text("CREATE EXTENSION IF NOT EXISTS vector")))
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    # Patch worker's AsyncSessionLocal & in-memory object store
    monkeypatch.setattr(worker, "AsyncSessionLocal", factory)
    store: dict[str, bytes] = {}

    def fake_put_object(bucket: str, key: str, data: bytes) -> str:
        uri = f"s3://{bucket}/{key}"
        store[uri] = data
        return uri

    def fake_get_object(bucket: str, key: str) -> bytes:
        return store[f"s3://{bucket}/{key}"]

    import app.services.ingestion_service as ing_svc
    import app.services.storage_service as stor_svc
    import app.workers.preprocessing_worker as prep_worker

    monkeypatch.setattr(stor_svc, "put_object", fake_put_object)
    monkeypatch.setattr(stor_svc, "get_object", fake_get_object)
    monkeypatch.setattr(ing_svc, "put_object", fake_put_object)
    monkeypatch.setattr(worker, "put_object", fake_put_object)
    monkeypatch.setattr(worker, "get_object", fake_get_object)
    monkeypatch.setattr(worker, "request_finalize", lambda upload_id: None)
    monkeypatch.setattr(worker.process_pdf_job_task, "delay", lambda *a, **k: None)
    monkeypatch.setattr(prep_worker.preprocess_document_task, "delay", lambda *a, **k: None)

    async def override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    async with factory() as session:
        user = User(
            id=uuid.uuid4(),
            role=UserRole.clinician,
            auth_provider_id=f"e1-{uuid.uuid4()}@example.com",
            hashed_password=hash_password("irrelevant"),
        )
        session.add(user)
        await session.commit()
        token = create_token(user_id=user.id, role=user.role.value)
        yield factory, store, token

    app.dependency_overrides.clear()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


def _make_text_ecg_pdf() -> bytes:
    """Synthetic ECG PDF with embedded text header so classifier routes it as `ecg`."""
    import io
    import pypdfium2 as pdfium
    from PIL import Image, ImageDraw

    fix = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=42)
    # Render to PIL and write a 1-page PDF with embedded ECG header text via synthetic_render
    # Actually `synthetic_ecg_report` vector PDF has embedded text AND is fast:
    return fix.pdf_bytes


@pytest.mark.asyncio
async def test_e1_upload_ecg_and_alpha_ctmt_to_draft_and_artifacts(e1_env, monkeypatch):
    assert Settings().clinical_predictions_enabled is False
    factory, store, token = e1_env

    # Ensure broker dispatch does not require Celery/Redis
    monkeypatch.setattr(worker.process_pdf_job_task, "delay", lambda *a, **k: None)

    ecg_pdf = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=42).pdf_bytes
    ctmt_pdf = ctmt_gen.make_report(style="alpha", seed=7).pdf_bytes(vector=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-E1-001"},
            files=[
                ("files", ("ecg.pdf", ecg_pdf, "application/pdf")),
                ("files", ("ctmt.pdf", ctmt_pdf, "application/pdf")),
            ],
        )
    assert resp.status_code == 201, resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        jobs = (
            await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id).order_by(PdfProcessingJob.file_index))
        ).scalars().all()
        assert len(jobs) == 2

    # Run PDF page-detection worker for both PDFs
    all_task_ids: list[str] = []
    for j in jobs:
        _, tids = await worker._process_job(str(j.id))
        all_task_ids.extend(tids)

    async with factory() as db:
        tasks = (
            await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))
        ).scalars().all()
        assert {t.stage_kind for t in tasks} == {"stage_b", "stage_c"}
        assert all(t.status == "pending" for t in tasks)
        # Finalizer MUST NOT create draft while Stage D tasks are still pending
        assert await finalize_upload(db, upload_id) is None

    # Execute all scheduled Stage D tasks
    for t in tasks:
        async with factory() as db:
            st = await worker.execute_stage_d_task(db, t.id)
            assert st == "completed"

    # Now finalize_upload creates the DraftReport once legacy docs and Stage D tasks are settled
    async with factory() as db:
        from app.models.enums import UploadDocumentStatus
        from app.models.uploads import UploadDocument

        legacy_docs = (await db.execute(select(UploadDocument).where(UploadDocument.upload_id == upload_id))).scalars().all()
        for ld in legacy_docs:
            ld.status = UploadDocumentStatus.generating_report
        await db.commit()

        draft_id = await finalize_upload(db, upload_id)
        assert draft_id is not None

        b_run = (
            await db.execute(select(StageBEcgExtraction).where(StageBEcgExtraction.upload_id == upload_id, StageBEcgExtraction.is_current.is_(True)))
        ).scalar_one()
        c_run = (
            await db.execute(select(StageCCtmtExtraction).where(StageCCtmtExtraction.upload_id == upload_id, StageCCtmtExtraction.is_current.is_(True)))
        ).scalar_one()
        assert b_run.report_json_uri in store
        assert c_run.report_json_uri in store
        assert c_run.template_name == "alpha"

        meas = (
            await db.execute(select(StageCCtmtMeasurement).where(StageCCtmtMeasurement.extraction_id == c_run.id))
        ).scalars().all()
        assert len(meas) > 10

        ctx = (
            await db.execute(select(DraftReportContext).where(DraftReportContext.draft_report_id == draft_id))
        ).scalar_one()
        assert ctx.summary["stage_b_runs"] == 1
        assert ctx.summary["stage_c_runs"] == 1


@pytest.mark.asyncio
async def test_e1_recovery_after_dispatch_failure(e1_env, monkeypatch):
    factory, store, token = e1_env
    monkeypatch.setattr(worker.process_pdf_job_task, "delay", lambda *a, **k: None)

    ctmt_pdf = ctmt_gen.make_report(style="alpha", seed=3).pdf_bytes(vector=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-E1-REC"},
            files=[("files", ("ctmt.pdf", ctmt_pdf, "application/pdf"))],
        )
    upload_id = uuid.UUID(resp.json()["upload_id"])

    # Simulate Celery broker outage during Stage D dispatch
    def broken_delay(*a, **k):
        raise ConnectionError("broker down")

    monkeypatch.setattr(worker.extract_stage_d_task, "delay", broken_delay)

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    doc_ids, stage_d_task_ids = await worker._process_job(str(job.id))
    worker._dispatch_stage_d_tasks(stage_d_task_ids)

    async with factory() as db:
        from app.models.enums import UploadDocumentStatus
        from app.models.uploads import UploadDocument

        pending = (
            await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id, StageDExtractionTask.status == "pending"))
        ).scalars().all()
        assert len(pending) == 1
        orig_op = pending[0].operation_id
        assert await finalize_upload(db, upload_id) is None

        recovered = await worker.recover_pending_stage_d_tasks(db, upload_id=upload_id)
        assert recovered == [pending[0].id]

        legacy_docs = (await db.execute(select(UploadDocument).where(UploadDocument.upload_id == upload_id))).scalars().all()
        for ld in legacy_docs:
            ld.status = UploadDocumentStatus.generating_report
        await db.commit()

        c_run = (await db.execute(select(StageCCtmtExtraction).where(StageCCtmtExtraction.upload_id == upload_id))).scalar_one()
        assert c_run.operation_id == orig_op
        assert await finalize_upload(db, upload_id) is not None


@pytest.mark.asyncio
async def test_e1_delayed_retry_of_op_a_after_op_b_is_current(e1_env, tmp_path):
    factory, _, token = e1_env
    writer = LocalDirectoryArtifactWriter(tmp_path)

    ecg_pdf = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=9).pdf_bytes
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-E1-DELAY"},
            files=[("files", ("ecg.pdf", ecg_pdf, "application/pdf"))],
        )
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()
    await worker._process_job(str(job.id))

    res = DigitizationResult(
        source_file="doc_x",
        source_sha256="b" * 64,
        page_index=0,
        layout=LayoutType.LAYOUT_3X4_RHYTHM,
        grid=GridDetectionResult(has_grid=True, grid_style="pink", bbox=(0, 0, 10, 10)),
        calibration=CalibrationResult(state=CalibrationState.DETECTED, paper_speed_mm_s=25.0, voltage_gain_mm_mv=10.0, px_per_mm=6.0),
        leads={"I": LeadWaveform("I", LeadExtractionStatus.SUCCESS, True, sampling_rate_hz=500.0, duration_seconds=2.5)},
    )

    async with factory() as db:
        page = (await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id == job.id))).scalar_one()

        # 1. Completed op_A, superseded by op_B: delayed retry of op_A returns A's recorded row
        run_a = await persist_stage_b_extraction(db, pdf_manifest_page_id=page.id, result=res, artifact_writer=writer, operation_id="op_A")
        run_b = await persist_stage_b_extraction(db, pdf_manifest_page_id=page.id, result=res, artifact_writer=writer, operation_id="op_B", rerun=True)
        assert run_b.id != run_a.id and run_b.is_current is True

        retry_a = await persist_stage_b_extraction(db, pdf_manifest_page_id=page.id, result=res, artifact_writer=writer, operation_id="op_A", rerun=False)
        assert retry_a.id == run_a.id and retry_a.is_current is False

        # 2. Incomplete op_C arriving after op_B is current raises StaleOperationError
        with pytest.raises(StaleOperationError):
            await persist_stage_b_extraction(db, pdf_manifest_page_id=page.id, result=res, artifact_writer=writer, operation_id="op_C_never_completed", rerun=False)


@pytest.mark.asyncio
async def test_e1_uncertain_raster_ecg_and_unsupported_ctmt_flagged_for_review(e1_env):
    factory, _, token = e1_env

    # Low-header raster ECG is held as `uncertain` by the classifier; beta CTMT is `unsupported` by alpha_parser
    uncertain_ecg_pdf = ecg_gen.make_report(layout="3x4_rhythm", dpi=200, header_size_mm=3.2, draw_grid=False).pdf_bytes()
    beta_ctmt_pdf = ctmt_gen.make_report(style="beta", seed=1).pdf_bytes(vector=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-E1-REV"},
            files=[
                ("files", ("uncertain.pdf", uncertain_ecg_pdf, "application/pdf")),
                ("files", ("beta.pdf", beta_ctmt_pdf, "application/pdf")),
            ],
        )
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        jobs = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalars().all()
    for j in jobs:
        await worker._process_job(str(j.id))

    async with factory() as db:
        pages = (
            await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id.in_([j.id for j in jobs])))
        ).scalars().all()
        assert any(p.page_type == PdfPageType.uncertain and p.review_status == PdfReviewStatus.required for p in pages)
        # Uncertain ECG page does NOT get a Stage B task
        tasks = (await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))).scalars().all()
        assert all(t.stage_kind != "stage_b" for t in tasks)

    for t in tasks:
        async with factory() as db:
            await worker.execute_stage_d_task(db, t.id)

    async with factory() as db:
        from app.models.enums import UploadDocumentStatus
        from app.models.uploads import UploadDocument

        legacy_docs = (await db.execute(select(UploadDocument).where(UploadDocument.upload_id == upload_id))).scalars().all()
        for ld in legacy_docs:
            ld.status = UploadDocumentStatus.generating_report
        await db.commit()

        draft_id = await finalize_upload(db, upload_id)
        draft = (await db.execute(select(DraftReport).where(DraftReport.id == draft_id))).scalar_one()
        assert draft.requires_manual_review is True
        ctx = (await db.execute(select(DraftReportContext).where(DraftReportContext.draft_report_id == draft_id))).scalar_one()
        assert "stage_c_unsupported" in ctx.review_reasons
