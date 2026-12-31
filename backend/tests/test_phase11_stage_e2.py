"""Phase 11 Stage E2 acceptance tests: clinician approval binding, races, and Beat recovery."""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_ctmt_report as ctmt_gen
from app.core.celery_app import celery_app
from app.core.config import Settings
from app.core.security import create_token, hash_password
from app.main import app
from app.models import Base
from app.models.base import get_db
from app.models.enums import DraftReportStatus, SourceFormat, UploadDocumentStatus, UserRole
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageCCtmtExtraction,
    StageDExtractionTask,
)
from app.models.uploads import Upload, UploadDocument
from app.models.users import User
from app.services.extraction_persistence import (
    StorageArtifactWriter,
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
async def e2_env(monkeypatch):
    if not _pg_reachable():
        pytest.skip("PostgreSQL not reachable")

    engine = create_async_engine(PG_TEST_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: sc.execute(text("CREATE EXTENSION IF NOT EXISTS vector")))
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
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
            auth_provider_id=f"e2-{uuid.uuid4()}@example.com",
            hashed_password=hash_password("irrelevant"),
        )
        session.add(user)
        await session.commit()
        token = create_token(user_id=user.id, role=user.role.value)
        yield factory, store, token, user.id

    app.dependency_overrides.clear()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


async def _run_upload_to_draft(factory, token: str, ref_key: str) -> tuple[uuid.UUID, uuid.UUID]:
    ecg_pdf = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=42).pdf_bytes
    ctmt_pdf = ctmt_gen.make_report(style="alpha", seed=7).pdf_bytes(vector=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": ref_key},
            files=[
                ("files", ("ecg.pdf", ecg_pdf, "application/pdf")),
                ("files", ("ctmt.pdf", ctmt_pdf, "application/pdf")),
            ],
        )
    assert resp.status_code == 201
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        jobs = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalars().all()
    for j in jobs:
        await worker._process_job(str(j.id))

    async with factory() as db:
        tasks = (await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))).scalars().all()
    for t in tasks:
        async with factory() as db:
            await worker.execute_stage_d_task(db, t.id)

    async with factory() as db:
        for ld in (await db.execute(select(UploadDocument).where(UploadDocument.upload_id == upload_id))).scalars().all():
            ld.status = UploadDocumentStatus.generating_report
        await db.commit()
        draft_id = await finalize_upload(db, upload_id)
        assert draft_id is not None
    return upload_id, draft_id


def test_beat_schedule_and_compose_embedded_beat_configured():
    assert "recover-pending-stage-d-every-60s" in celery_app.conf.beat_schedule
    compose = (ROOT / "infra" / "docker-compose.yml").read_text(encoding="utf-8")
    assert '"-B"' in compose


@pytest.mark.asyncio
async def test_e2_automatic_recovery_sweep_avoids_duplicate_flooding(e2_env, monkeypatch):
    factory, _, token, _ = e2_env
    ctmt_pdf = ctmt_gen.make_report(style="alpha", seed=3).pdf_bytes(vector=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-E2-SWEEP"},
            files=[("files", ("ctmt.pdf", ctmt_pdf, "application/pdf"))],
        )
    upload_id = uuid.UUID(resp.json()["upload_id"])
    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()
    await worker._process_job(str(job.id))

    enqueued: list[str] = []
    monkeypatch.setattr(worker.extract_stage_d_task, "delay", lambda tid: enqueued.append(tid))

    async with factory() as db:
        t = (await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))).scalar_one()
        t.updated_at = datetime.now(timezone.utc) - timedelta(seconds=60)
        await db.commit()

    async with factory() as db:
        ids1 = await worker.recover_pending_stage_d_tasks(db, older_than_seconds=30, enqueue_only=True)
        assert len(ids1) == 1
    assert len(enqueued) == 1

    # Immediate second sweep must NOT flood the queue with duplicate tasks
    async with factory() as db:
        ids2 = await worker.recover_pending_stage_d_tasks(db, older_than_seconds=30, enqueue_only=True)
        assert ids2 == []
    assert len(enqueued) == 1


@pytest.mark.asyncio
async def test_e2_approval_binds_runs_preserves_history_and_races(e2_env):
    assert Settings().clinical_predictions_enabled is False
    factory, store, token, _ = e2_env
    upload_id, draft_id = await _run_upload_to_draft(factory, token, "SYN-E2-APPROVE")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        d_resp = await client.get(f"/api/v1/draft-reports/{draft_id}", headers={"Authorization": f"Bearer {token}"})
        assert d_resp.status_code == 200
        detail = d_resp.json()
        snap1 = detail["extraction_snapshot_id"]
        assert snap1 is not None and len(detail["stage_b_extraction_ids"]) == 1 and len(detail["stage_c_extraction_ids"]) == 1
        assert len(detail["extraction_runs"]) == 2

        # Rerun Stage B BEFORE approval (Order 1: rerun commits first)
        async with factory() as db:
            page = (
                await db.execute(
                    select(PdfManifestPage)
                    .join(PdfProcessingJob, PdfManifestPage.job_id == PdfProcessingJob.id)
                    .where(PdfProcessingJob.upload_id == upload_id, PdfManifestPage.id == StageBEcgExtraction.pdf_manifest_page_id)
                )
            ).scalar_one()
            t_b = (
                await db.execute(
                    select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id, StageDExtractionTask.stage_kind == "stage_b")
                )
            ).scalar_one()
            await worker.execute_stage_d_task(db, t_b.id, rerun=True)

        # Old snapshot snap1 must return HTTP 409 Conflict
        stale_resp = await client.post(
            f"/api/v1/draft-reports/{draft_id}/review",
            headers={"Authorization": f"Bearer {token}"},
            json={"action": "approve", "expected_snapshot_id": snap1},
        )
        assert stale_resp.status_code == 409

        # Reload draft -> sees new snapshot snap2, then approve succeeds and locks runs
        d2 = (await client.get(f"/api/v1/draft-reports/{draft_id}", headers={"Authorization": f"Bearer {token}"})).json()
        snap2 = d2["extraction_snapshot_id"]
        assert snap2 != snap1

        ok_resp = await client.post(
            f"/api/v1/draft-reports/{draft_id}/review",
            headers={"Authorization": f"Bearer {token}"},
            json={"action": "approve", "expected_snapshot_id": snap2},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["status"] == "approved"

    # Order 2: Rerun AFTER approval creates new run while approved run + original artifact bytes stay intact
    async with factory() as db:
        locked_b = (await db.execute(select(StageBEcgExtraction).where(StageBEcgExtraction.id == uuid.UUID(d2["stage_b_extraction_ids"][0])))).scalar_one()
        assert locked_b.locked_by_review_id == draft_id
        orig_bytes = store[locked_b.report_json_uri]

        t_b = (
            await db.execute(
                select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id, StageDExtractionTask.stage_kind == "stage_b")
            )
        ).scalar_one()
        await worker.execute_stage_d_task(db, t_b.id, rerun=True)
        assert store[locked_b.report_json_uri] == orig_bytes

    # Approved draft detail STILL returns the saved approved snapshot & run IDs (history preserved!)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        after_detail = (await client.get(f"/api/v1/draft-reports/{draft_id}", headers={"Authorization": f"Bearer {token}"})).json()
        assert after_detail["extraction_snapshot_id"] == snap2
        assert after_detail["stage_b_extraction_ids"] == d2["stage_b_extraction_ids"]


@pytest.mark.asyncio
async def test_e2_cross_upload_rejection_and_legacy_draft_approval(e2_env):
    factory, _, token, user_id = e2_env
    up1, draft1 = await _run_upload_to_draft(factory, token, "SYN-E2-UP1")
    up2, _ = await _run_upload_to_draft(factory, token, "SYN-E2-UP2")

    async with factory() as db:
        other_b = (await db.execute(select(StageBEcgExtraction.id).where(StageBEcgExtraction.upload_id == up2))).scalar_one()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        d1 = (await client.get(f"/api/v1/draft-reports/{draft1}", headers={"Authorization": f"Bearer {token}"})).json()
        bad = await client.post(
            f"/api/v1/draft-reports/{draft1}/review",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "action": "approve",
                "expected_snapshot_id": d1["extraction_snapshot_id"],
                "expected_stage_b_extraction_ids": [str(other_b)],
            },
        )
        assert bad.status_code == 409

    # Legacy draft with no Stage B/C results approves normally without expected_snapshot_id
    async with factory() as db:
        leg_up = Upload(id=uuid.uuid4(), hospital_reference_key="LEGACY-E2", source_format=SourceFormat.scan, storage_uri="s3://b/leg.png", uploaded_by=user_id)
        db.add(leg_up)
        await db.flush()
        leg_draft = DraftReport(id=uuid.uuid4(), upload_id=leg_up.id, narrative_text="Legacy draft", status=DraftReportStatus.pending_review)
        db.add(leg_draft)
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        leg_ok = await client.post(
            f"/api/v1/draft-reports/{leg_draft.id}/review",
            headers={"Authorization": f"Bearer {token}"},
            json={"action": "approve"},
        )
        assert leg_ok.status_code == 200
        assert leg_ok.json()["status"] == "approved"
