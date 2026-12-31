"""Phase 12 Gemini A-DX CTMT parser and persistence tests (synthetic fixtures only)."""
from __future__ import annotations

import os
import shutil
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.security import create_token, hash_password
from app.main import app
from app.models import Base
from app.models.base import get_db
from app.models.enums import UserRole
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.stage_d_extractions import (
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
    StageDExtractionTask,
)
from app.models.users import User
from app.services.extraction_persistence import STAGE_C_GEMINI_ADX_EXTRACTOR_VERSION
from app.workers import pdf_pipeline_worker as worker
from ctmt_extraction import parse_ctmt_pdf
from ctmt_extraction.gemini_adx_parser import has_positive_gemini_adx_evidence, parse_gemini_adx_pdf
from tests.fixtures.phase12_gemini_adx import (
    GeminiAdxFixtureSpec,
    make_cross_page_allengers_pdf,
    make_gemini_adx_pdf,
    make_gemini_adx_unreadable_table_pdf,
    make_generic_non_gemini_ctmt_pdf,
    make_mixed_vendor_generic_ctmt_pdf,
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


def _tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def test_positive_evidence_only_routing():
    assert has_positive_gemini_adx_evidence("Gemini A-DX by Allengers") is True
    assert has_positive_gemini_adx_evidence("Exercise Duration 09:44 Max HR 154 PeakEx Recovery") is False

    generic_pdf = make_generic_non_gemini_ctmt_pdf()
    res = parse_ctmt_pdf(generic_pdf)
    assert res.template == "unknown"
    assert res.review_required is True
    assert res.summary == {}
    assert res.stages == {}


def test_gemini_adx_embedded_text_rotated_units_and_separation():
    pdf = make_gemini_adx_pdf(
        GeminiAdxFixtureSpec(
            include_cover_page=True,
            raster=False,
            rotate_deg=270,
            workload_unit=None,
            max_hr=154,
            max_bp="150/80",
            peak_bp="152/82",
            exercise_duration="09:44",
        )
    )
    res = parse_ctmt_pdf(pdf)
    assert res.template == "gemini_adx"
    assert res.source_pages_analyzed == [2]

    # Summary fields
    assert res.summary["exercise_duration"].value == "09:44"
    assert res.summary["exercise_duration"].source_page == 2
    assert res.summary["max_hr"].numeric == 154.0
    assert res.summary["max_hr"].unit == "bpm"
    assert res.summary["max_hr"].source_page == 2

    # Max WorkLoad without printed METs unit -> max_workload with unit=None
    assert "max_mets" not in res.summary
    assert res.summary["max_workload"].numeric == 11.0
    assert res.summary["max_workload"].unit is None
    assert res.summary["max_workload"].source_page == 2

    # Max BP kept separate from PeakEx BP
    assert res.summary["max_bp"].value == "150/80"
    assert res.summary["max_bp"].systolic == 150
    assert res.summary["max_bp"].diastolic == 80
    assert res.summary["max_bp"].source_page == 2

    # Stage & recovery rows preserved separately with 1-based source_page == 2
    assert "ex_start" in res.stages
    assert res.stages["ex_start"]["hr_bpm"].numeric == 102.0
    assert res.stages["ex_start"]["hr_bpm"].source_page == 2

    assert "peak_exercise" in res.stages
    assert res.stages["peak_exercise"]["bp"].value == "152/82"
    assert res.stages["peak_exercise"]["bp"].systolic == 152
    assert res.stages["peak_exercise"]["bp"].diastolic == 82
    assert res.stages["peak_exercise"]["bp"].source_page == 2

    for rec_key, expected_hr in (("recovery_1", 128.0), ("recovery_2", 108.0), ("recovery_3", 92.0)):
        assert rec_key in res.stages
        assert res.stages[rec_key]["hr_bpm"].numeric == expected_hr
        assert res.stages[rec_key]["hr_bpm"].source_page == 2


def test_gemini_adx_workload_with_mets_unit():
    pdf = make_gemini_adx_pdf(
        GeminiAdxFixtureSpec(
            include_cover_page=False,
            raster=False,
            rotate_deg=0,
            workload_unit="METs",
        )
    )
    res = parse_gemini_adx_pdf(pdf)
    assert res.template == "gemini_adx"
    assert "max_mets" in res.summary
    assert res.summary["max_mets"].numeric == 11.0
    assert res.summary["max_mets"].unit == "METs"
    assert res.summary["max_mets"].source_page == 1


@pytest.mark.skipif(not _tesseract_available(), reason="Tesseract OCR not installed")
def test_gemini_adx_scanned_rotated_ocr_preserves_page_two():
    pdf = make_gemini_adx_pdf(
        GeminiAdxFixtureSpec(
            include_cover_page=True,
            raster=True,
            rotate_deg=270,
            workload_unit=None,
            max_hr=154,
            max_bp="150/80",
            peak_bp="152/82",
            exercise_duration="09:44",
        )
    )
    res = parse_ctmt_pdf(pdf)
    assert res.template == "gemini_adx"
    assert res.source_pages_analyzed == [2]
    assert "local_ocr" in res.extraction_methods_used
    assert res.summary["exercise_duration"].value == "09:44"
    assert res.summary["exercise_duration"].source_page == 2
    assert res.summary["max_hr"].numeric == 154.0
    assert res.summary["max_hr"].source_page == 2
    assert res.summary["max_bp"].value == "150/80"
    assert res.summary["max_bp"].source_page == 2
    assert "max_workload" in res.summary
    assert res.summary["max_workload"].unit is None
    assert "ex_start" in res.stages
    assert "peak_exercise" in res.stages
    assert "recovery_1" in res.stages


def test_gemini_adx_unreadable_table_flags_review():
    pdf = make_gemini_adx_unreadable_table_pdf()
    res = parse_ctmt_pdf(pdf)
    assert res.template == "gemini_adx"
    assert res.stages == {}
    assert res.review_required is True
    assert "page_1_stage_table_empty" in res.review_reasons
    assert "stage_table:no_rows_extracted" in res.review_reasons
    assert "summary.max_bp:missing" in res.review_reasons
    assert "summary.max_workload:missing" in res.review_reasons


def test_gemini_adx_recovery_stray_prefix_preserves_order_and_page():
    pdf = make_gemini_adx_pdf(
        GeminiAdxFixtureSpec(
            include_cover_page=True,
            raster=False,
            rotate_deg=270,
            recovery3_label="_ Recovery",
        )
    )
    res = parse_ctmt_pdf(pdf)
    assert res.template == "gemini_adx"
    assert list(res.stages.keys())[-3:] == ["recovery_1", "recovery_2", "recovery_3"]
    assert res.stages["recovery_1"]["hr_bpm"].numeric == 128.0
    assert res.stages["recovery_2"]["hr_bpm"].numeric == 108.0
    assert res.stages["recovery_3"]["hr_bpm"].numeric == 92.0
    assert res.stages["recovery_3"]["hr_bpm"].source_page == 2


def test_cross_page_allengers_vendor_routes_and_preserves_page_three():
    assert STAGE_C_GEMINI_ADX_EXTRACTOR_VERSION == "stage_c_gemini_adx_v2"
    pdf = make_cross_page_allengers_pdf()
    res = parse_ctmt_pdf(pdf)
    assert res.template == "gemini_adx"
    assert res.source_pages_analyzed == [3]
    assert res.summary["exercise_duration"].value == "08:59"
    assert res.summary["exercise_duration"].source_page == 3
    assert res.summary["max_hr"].numeric == 159.0
    assert res.summary["max_bp"].value == "135/85"
    assert res.summary["max_workload"].numeric == 10.2
    assert "warm_up" in res.stages
    assert res.stages["warm_up"]["hr_bpm"].numeric == 78.0
    assert res.stages["warm_up"]["hr_bpm"].source_page == 3
    assert "stage_1" in res.stages
    assert res.stages["stage_1"]["hr_bpm"].numeric == 112.0
    assert "recovery_1" in res.stages
    assert res.stages["recovery_1"]["hr_bpm"].source_page == 3


def test_mixed_vendor_generic_ctmt_remains_unsupported_needs_review():
    pdf = make_mixed_vendor_generic_ctmt_pdf()
    res = parse_ctmt_pdf(pdf)
    assert res.template == "unknown"
    assert res.review_required is True
    assert res.summary == {}
    assert res.stages == {}


@pytest_asyncio.fixture()
async def p12_env(monkeypatch):
    if not _pg_reachable():
        pytest.skip("PostgreSQL not reachable")

    engine = create_async_engine(PG_TEST_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: sc.execute(text("CREATE EXTENSION IF NOT EXISTS vector")))
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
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

    monkeypatch.setattr(worker, "AsyncSessionLocal", factory)
    monkeypatch.setattr(stor_svc, "put_object", fake_put_object)
    monkeypatch.setattr(stor_svc, "get_object", fake_get_object)
    monkeypatch.setattr(ing_svc, "put_object", fake_put_object)
    monkeypatch.setattr(worker, "put_object", fake_put_object)
    monkeypatch.setattr(worker, "get_object", fake_get_object)
    monkeypatch.setattr(worker, "request_finalize", lambda upload_id: None)
    monkeypatch.setattr(worker.process_pdf_job_task, "delay", lambda *a, **k: None)
    monkeypatch.setattr(prep_worker.preprocess_document_task, "delay", lambda *a, **k: None)
    monkeypatch.setattr(worker.extract_stage_d_task, "delay", lambda *a, **k: None)

    async def override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    async with factory() as db:
        user = User(
            id=uuid.uuid4(),
            role=UserRole.clinician,
            auth_provider_id=f"p12-{uuid.uuid4()}@example.com",
            hashed_password=hash_password("pass1234"),
        )
        db.add(user)
        await db.commit()
        token = create_token(user_id=user.id, role=user.role.value)
        yield factory, token, store

    app.dependency_overrides.clear()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.mark.asyncio
async def test_gemini_adx_worker_and_persistence_integration(p12_env):
    factory, token, _ = p12_env
    gemini_pdf = make_gemini_adx_pdf(
        GeminiAdxFixtureSpec(
            include_cover_page=True,
            raster=False,
            rotate_deg=270,
            workload_unit=None,
            max_hr=154,
            max_bp="150/80",
            peak_bp="152/82",
            exercise_duration="09:44",
        )
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-P12-GEMINI"},
            files=[("files", ("synthetic_stress.pdf", gemini_pdf, "application/pdf"))],
        )
    assert resp.status_code in (200, 201), resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    _, stage_d_task_ids = await worker._process_job(str(job.id))
    assert len(stage_d_task_ids) >= 1

    async with factory() as db:
        tasks = (
            await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))
        ).scalars().all()
        stage_c_tasks = [t for t in tasks if t.stage_kind == "stage_c"]
        assert len(stage_c_tasks) == 1

    async with factory() as db:
        await worker.execute_stage_d_task(db, stage_c_tasks[0].id)

    async with factory() as db:
        ext = (
            await db.execute(select(StageCCtmtExtraction).where(StageCCtmtExtraction.upload_id == upload_id))
        ).scalar_one()
        assert ext.template_name == "gemini_adx"
        assert ext.extractor_version == STAGE_C_GEMINI_ADX_EXTRACTOR_VERSION
        assert ext.is_current is True

        pages = (
            await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id == job.id))
        ).scalars().all()
        page_by_num = {p.page_number: p.id for p in pages}

        rows = (
            await db.execute(
                select(StageCCtmtMeasurement).where(StageCCtmtMeasurement.extraction_id == ext.id)
            )
        ).scalars().all()

        by_key = {(r.scope, r.phase or "", r.field_name): r for r in rows}
        assert by_key[("summary", "", "max_workload")].numeric_value == 11.0
        assert by_key[("summary", "", "max_workload")].unit is None
        assert by_key[("summary", "", "max_workload")].source_page == 2
        assert by_key[("summary", "", "max_workload")].source_manifest_page_id == page_by_num[2]

        assert by_key[("summary", "", "max_bp")].value_text == "150/80"
        assert by_key[("summary", "", "max_bp")].source_page == 2

        assert by_key[("stage", "peak_exercise", "bp")].value_text == "152/82"
        assert by_key[("stage", "peak_exercise", "bp")].source_page == 2
        assert by_key[("stage", "ex_start", "hr_bpm")].numeric_value == 102.0
        assert by_key[("stage", "recovery_1", "hr_bpm")].numeric_value == 128.0
        assert by_key[("stage", "recovery_2", "hr_bpm")].numeric_value == 108.0
        assert by_key[("stage", "recovery_3", "hr_bpm")].numeric_value == 92.0


@pytest.mark.asyncio
async def test_gemini_adx_unreadable_table_persists_needs_review_to_upload_panel(p12_env):
    factory, token, _ = p12_env
    pdf = make_gemini_adx_unreadable_table_pdf()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-P12-UNREADABLE"},
            files=[("files", ("synthetic_unreadable_table.pdf", pdf, "application/pdf"))],
        )
    assert resp.status_code in (200, 201), resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    await worker._process_job(str(job.id))
    async with factory() as db:
        stage_c_task = (
            await db.execute(
                select(StageDExtractionTask).where(
                    StageDExtractionTask.upload_id == upload_id,
                    StageDExtractionTask.stage_kind == "stage_c",
                )
            )
        ).scalar_one()

    async with factory() as db:
        await worker.execute_stage_d_task(db, stage_c_task.id)

    async with factory() as db:
        ext = (
            await db.execute(select(StageCCtmtExtraction).where(StageCCtmtExtraction.upload_id == upload_id))
        ).scalar_one()
        assert ext.template_name == "gemini_adx"
        assert ext.extraction_status == "needs_review"
        assert ext.review_required is True
        assert "stage_table:no_rows_extracted" in ext.review_reasons
        assert "page_1_stage_table_empty" in ext.review_reasons

    # Verify the upload-detail extractions API exposes Needs review to the upload panel
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ext_resp = await client.get(
            f"/api/v1/uploads/{upload_id}/extractions",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert ext_resp.status_code == 200, ext_resp.text
    payload = ext_resp.json()
    assert payload["ctmt_status"] == "needs_review"
    assert len(payload["ctmt_extractions"]) == 1
    assert payload["ctmt_extractions"][0]["extraction_status"] == "needs_review"
    assert payload["ctmt_extractions"][0]["review_required"] is True
    assert "stage_table:no_rows_extracted" in payload["ctmt_extractions"][0]["review_reasons"]
