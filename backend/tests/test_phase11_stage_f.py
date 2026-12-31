"""Phase 11 Stage F acceptance tests: upload-detail extraction APIs, waveform plotting, auth, and snapshots."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import numpy as np
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_ctmt_report as ctmt_gen
from app.api.v1 import pdf_manifest as pdf_manifest_api
from app.core.config import Settings
from app.core.security import create_token, hash_password
from app.main import app
from app.models import Base
from app.models.base import get_db
from app.models.enums import (
    PdfExtractionStatus,
    PdfPageType,
    PdfProcessingStatus,
    PdfReviewStatus,
    SourceFormat,
    UploadDocumentStatus,
    UserRole,
)
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageCCtmtExtraction,
    StageDExtractionTask,
)
from app.models.uploads import Upload, UploadDocument
from app.models.users import User
from app.services.extraction_persistence import StorageArtifactWriter, persist_stage_b_extraction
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
async def f_env(monkeypatch):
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
        uri = f"s3://{bucket}/{key}"
        if uri not in store:
            raise FileNotFoundError(uri)
        return store[uri]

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
    monkeypatch.setattr(pdf_manifest_api, "get_object", fake_get_object)

    class _FakeSettings(Settings):
        clinical_predictions_enabled: bool = False

    monkeypatch.setattr("app.core.config.get_settings", lambda: _FakeSettings())
    monkeypatch.setattr(pdf_manifest_api, "get_settings", lambda: _FakeSettings())

    async def override_get_db():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    yield factory, store, engine
    app.dependency_overrides.clear()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


async def _seed_user(factory, role: UserRole) -> tuple[User, str]:
    async with factory() as s:
        u = User(
            id=uuid.uuid4(),
            auth_provider_id=f"{role.value}-{uuid.uuid4().hex[:6]}@test.local",
            hashed_password=hash_password("pass1234"),
            role=role,
        )
        s.add(u)
        await s.commit()
    token = create_token(user_id=u.id, role=u.role.value)
    return u, token


async def _run_upload_to_draft(
    factory,
    token: str,
    ecg_bytes: bytes,
    ctmt_bytes: bytes,
    ref_key: str,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": ref_key},
            files=[
                ("files", ("ecg.pdf", ecg_bytes, "application/pdf")),
                ("files", ("ctmt.pdf", ctmt_bytes, "application/pdf")),
            ],
        )
    assert resp.status_code == 201
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        jobs = (
            await db.execute(
                select(PdfProcessingJob)
                .where(PdfProcessingJob.upload_id == upload_id)
                .order_by(PdfProcessingJob.file_index)
            )
        ).scalars().all()
    for j in jobs:
        await worker._process_job(str(j.id))

    async with factory() as db:
        tasks = (
            await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))
        ).scalars().all()
    for t in tasks:
        async with factory() as db:
            await worker.execute_stage_d_task(db, t.id)

    async with factory() as db:
        for ld in (await db.execute(select(UploadDocument).where(UploadDocument.upload_id == upload_id))).scalars().all():
            ld.status = UploadDocumentStatus.generating_report
        await db.commit()
        draft_id = await finalize_upload(db, upload_id)
        assert draft_id is not None

    return upload_id, jobs[0].id, jobs[1].id, draft_id


@pytest.mark.asyncio
async def test_stage_f_upload_to_view_waveform_auth_and_snapshot_history(f_env):
    factory, store, _ = f_env
    _, clinician_token = await _seed_user(factory, UserRole.clinician)
    _, viewer_token = await _seed_user(factory, UserRole.viewer)

    ecg_bytes = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=42).pdf_bytes
    ctmt_bytes = ctmt_gen.make_report(style="alpha", seed=7).pdf_bytes(vector=True)

    upload_a, job_ecg_a, job_ctmt_a, draft_id = await _run_upload_to_draft(
        factory, clinician_token, ecg_bytes, ctmt_bytes, f"HOSP-{uuid.uuid4().hex[:8]}"
    )
    upload_b, _, _, _ = await _run_upload_to_draft(
        factory, clinician_token, ecg_bytes, ctmt_bytes, f"HOSP-{uuid.uuid4().hex[:8]}"
    )

    async with factory() as s:
        ext_b = (
            await s.execute(
                select(StageBEcgExtraction).where(
                    StageBEcgExtraction.upload_id == upload_a, StageBEcgExtraction.is_current.is_(True)
                )
            )
        ).scalar_one()
        ext_c = (
            await s.execute(
                select(StageCCtmtExtraction).where(
                    StageCCtmtExtraction.upload_id == upload_a, StageCCtmtExtraction.is_current.is_(True)
                )
            )
        ).scalar_one()
        draft = (await s.execute(select(DraftReport).where(DraftReport.upload_id == upload_a))).scalar_one()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Role enforcement: viewer role is rejected
        r_unauth = await client.get(
            f"/api/v1/uploads/{upload_a}/extractions",
            headers={"Authorization": f"Bearer {viewer_token}"},
        )
        assert r_unauth.status_code == 403

        # 2. Clinician fetches combined extractions (no s3:// URIs leaked)
        r_ext = await client.get(
            f"/api/v1/uploads/{upload_a}/extractions",
            headers={"Authorization": f"Bearer {clinician_token}"},
        )
        assert r_ext.status_code == 200
        body = r_ext.json()
        assert body["clinical_predictions_enabled"] is False
        assert "s3://" not in r_ext.text
        assert body["ecg_status"] in ("ready", "needs_review")
        assert body["ctmt_status"] in ("ready", "needs_review")
        assert len(body["ecg_extractions"]) >= 1
        assert len(body["ctmt_extractions"]) == 1

        ctmt_meas = body["ctmt_extractions"][0]["measurements"]
        recovery_rows = [m for m in ctmt_meas if m["scope"] == "stage" and m["phase"].startswith("recovery")]
        assert len(recovery_rows) > 0
        assert all(m["job_id"] == str(job_ctmt_a) for m in ctmt_meas)

        # 3. Fetch bounded waveform for selected lead II
        r_wf = await client.get(
            f"/api/v1/uploads/{upload_a}/extractions/ecg/{ext_b.id}/waveform",
            params={"lead_name": "II", "max_points": 120},
            headers={"Authorization": f"Bearer {clinician_token}"},
        )
        assert r_wf.status_code == 200
        wf = r_wf.json()
        assert wf["lead_name"] == "II"
        assert wf["returned_samples"] <= 120
        assert wf["x_unit"] == "s"
        assert wf["y_unit"] == "mV"

        # 4. Cross-upload isolation: upload_b cannot read upload_a's extraction or job preview
        r_cross_wf = await client.get(
            f"/api/v1/uploads/{upload_b}/extractions/ecg/{ext_b.id}/waveform",
            params={"lead_name": "II"},
            headers={"Authorization": f"Bearer {clinician_token}"},
        )
        assert r_cross_wf.status_code == 404

        r_cross_prev = await client.get(
            f"/api/v1/uploads/{upload_b}/pdf-manifests/{job_ctmt_a}/pages/1/preview",
            headers={"Authorization": f"Bearer {clinician_token}"},
        )
        assert r_cross_prev.status_code == 404

        # 5. Approve DraftReport for snapshot 1, then rerun Stage B and verify snapshot preservation
        r_app = await client.post(
            f"/api/v1/draft-reports/{draft.id}/review",
            json={
                "action": "approve",
                "expected_snapshot_id": draft.extraction_snapshot_id,
            },
            headers={"Authorization": f"Bearer {clinician_token}"},
        )
        assert r_app.status_code == 200

        # Persist a deliberate Stage B rerun on the same page
        async with factory() as s:
            page_row = (
                await s.execute(
                    select(PdfManifestPage).where(PdfManifestPage.id == ext_b.pdf_manifest_page_id)
                )
            ).scalar_one()
            rerun_result = DigitizationResult(
                source_file="synthetic",
                source_sha256="a" * 64,
                page_index=0,
                layout=LayoutType.LAYOUT_3X4_RHYTHM,
                grid=GridDetectionResult(has_grid=True, grid_style="standard", bbox=(0, 0, 100, 100), px_per_mm=10.0),
                calibration=CalibrationResult(
                    state=CalibrationState.DETECTED,
                    paper_speed_mm_s=25.0,
                    voltage_gain_mm_mv=10.0,
                    px_per_mm=10.0,
                ),
                leads={
                    "II": LeadWaveform(
                        lead_name="II",
                        status=LeadExtractionStatus.SUCCESS,
                        is_calibrated=True,
                        sampling_rate_hz=498.75,
                        duration_seconds=1.0,
                        time_seconds=np.linspace(0.0, 1.0, 500, dtype=np.float32),
                        voltage_mv=np.sin(np.linspace(0.0, 6.28, 500, dtype=np.float32)),
                    )
                },
            )
            new_ext_b = await persist_stage_b_extraction(
                s,
                pdf_manifest_page_id=page_row.id,
                result=rerun_result,
                artifact_writer=StorageArtifactWriter("test-bucket"),
                operation_id=f"rerun-{uuid.uuid4().hex[:8]}",
                rerun=True,
            )
            await s.commit()

        r_after = await client.get(
            f"/api/v1/uploads/{upload_a}/extractions",
            headers={"Authorization": f"Bearer {clinician_token}"},
        )
        assert r_after.status_code == 200
        after_body = r_after.json()
        assert after_body["ecg_extractions"][0]["extraction_id"] == str(new_ext_b.id)
        assert after_body["approved_snapshot"]["draft_report_id"] == str(draft.id)
        assert after_body["approved_snapshot"]["is_superseded"] is True
        assert str(ext_b.id) in after_body["approved_snapshot"]["stage_b_extraction_ids"]
        assert str(ext_c.id) in after_body["approved_snapshot"]["stage_c_extraction_ids"]


@pytest.mark.asyncio
async def test_stage_f_uncalibrated_trace_fractional_rate_and_waveform_gap(f_env):
    factory, store, _ = f_env
    clinician, clinician_token = await _seed_user(factory, UserRole.clinician)

    upload_id = uuid.uuid4()
    job_ecg_id = uuid.uuid4()
    page_id = uuid.uuid4()
    async with factory() as s:
        s.add(
            Upload(
                id=upload_id,
                uploaded_by=clinician.id,
                hospital_reference_key=f"HOSP-{uuid.uuid4().hex[:8]}",
                source_format=SourceFormat.pdf,
                storage_uri=f"s3://test-bucket/raw/{upload_id}/ecg.pdf",
            )
        )
        await s.flush()
        s.add(
            PdfProcessingJob(
                id=job_ecg_id,
                upload_id=upload_id,
                file_index=0,
                source_storage_uri=f"s3://test-bucket/raw/{upload_id}/ecg.pdf",
                status=PdfProcessingStatus.completed,
            )
        )
        await s.flush()
        s.add(
            PdfManifestPage(
                id=page_id,
                job_id=job_ecg_id,
                page_number=1,
                page_type=PdfPageType.ecg,
                text_source="pdf_text",
                rule_score=0.95,
                extraction_status=PdfExtractionStatus.extracted,
                review_status=PdfReviewStatus.not_required,
            )
        )
        await s.flush()

        y_with_gap = np.array([10.0, 12.0, np.nan, np.nan, 14.0, 15.0], dtype=np.float32)
        uncal_result = DigitizationResult(
            source_file="synthetic",
            source_sha256="a" * 64,
            page_index=0,
            layout=LayoutType.LAYOUT_3X4_RHYTHM,
            grid=GridDetectionResult(has_grid=False, grid_style="none", bbox=(0, 0, 100, 100), px_per_mm=None),
            calibration=CalibrationResult(state=CalibrationState.UNKNOWN),
            leads={
                "V1": LeadWaveform(
                    lead_name="V1",
                    status=LeadExtractionStatus.UNCALIBRATED,
                    is_calibrated=False,
                    sampling_rate_hz=498.75,
                    duration_seconds=None,
                    raw_x_pixels=np.array([0, 1, 2, 3, 4, 5], dtype=np.int32),
                    raw_y_pixels=y_with_gap,
                ),
                "V2": LeadWaveform(
                    lead_name="V2",
                    status=LeadExtractionStatus.MISSING_LEAD,
                    is_calibrated=False,
                    error_message="Lead V2 not found",
                ),
            },
        )
        ext = await persist_stage_b_extraction(
            s,
            pdf_manifest_page_id=page_id,
            result=uncal_result,
            artifact_writer=StorageArtifactWriter("test-bucket"),
            operation_id=f"uncal-{uuid.uuid4().hex[:8]}",
        )
        await finalize_upload(s, upload_id)
        await s.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_ext = await client.get(
            f"/api/v1/uploads/{upload_id}/extractions",
            headers={"Authorization": f"Bearer {clinician_token}"},
        )
        assert r_ext.status_code == 200
        data = r_ext.json()
        assert data["ctmt_status"] == "unavailable"
        assert data["ecg_extractions"][0]["leads"][0]["sampling_rate_hz"] == pytest.approx(498.75)

        r_wf = await client.get(
            f"/api/v1/uploads/{upload_id}/extractions/ecg/{ext.id}/waveform",
            params={"lead_name": "V1"},
            headers={"Authorization": f"Bearer {clinician_token}"},
        )
        assert r_wf.status_code == 200
        wf = r_wf.json()
        assert wf["is_calibrated"] is False
        assert wf["x_unit"] == "px"
        assert wf["y_unit"] == "px"
        assert wf["sampling_rate_hz"] == pytest.approx(498.75)
        assert wf["y_values"][2] is None and wf["y_values"][3] is None
