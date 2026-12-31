"""Phase 11 Stage H local verification tests: PDF-only upload enforcement and Dockerfile packaging."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_ctmt_report as ctmt_gen
from app.core.security import create_token, hash_password
from app.main import app
from app.models import Base
from app.models.base import get_db
from app.models.enums import UserRole
from app.models.pdf_manifest import PdfProcessingJob
from app.models.uploads import Upload, UploadDocument
from app.models.users import User
from app.workers import pdf_pipeline_worker as worker
from tests.fixtures.phase11.ecg_generator import EcgRenderConfig, generate_synthetic_ecg_fixture

PG_SYNC_URL = os.environ.get(
    "MIGRATION_TEST_ADMIN_URL",
    "postgresql+psycopg2://ecg_app:ecg_app_dev_password@localhost:5435/postgres",
)
PG_TEST_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test",
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


def _pg_reachable() -> bool:
    try:
        with create_engine(PG_SYNC_URL).connect():
            return True
    except Exception:
        return False


@pytest_asyncio.fixture()
async def h_env(monkeypatch):
    if not _pg_reachable():
        pytest.skip("PostgreSQL not reachable")

    engine = create_async_engine(PG_TEST_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: sc.execute(text("CREATE EXTENSION IF NOT EXISTS vector")))
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    store: dict[str, bytes] = {}

    def fake_put_object(bucket: str, key: str, data: bytes) -> str:
        uri = f"s3://{bucket}/{key}"
        store[uri] = data
        return uri

    import app.services.ingestion_service as ing_svc
    import app.services.storage_service as stor_svc

    monkeypatch.setattr(stor_svc, "put_object", fake_put_object)
    monkeypatch.setattr(ing_svc, "put_object", fake_put_object)
    monkeypatch.setattr(worker.process_pdf_job_task, "delay", lambda *a, **k: None)

    async def override_get_db():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db

    async with factory() as s:
        user = User(
            id=uuid.uuid4(),
            role=UserRole.clinician,
            auth_provider_id=f"stage-h-{uuid.uuid4()}@test.local",
            hashed_password=hash_password("irrelevant"),
        )
        s.add(user)
        await s.commit()
        token = create_token(user_id=user.id, role=user.role.value)

    yield factory, store, token

    app.dependency_overrides.clear()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


def test_dockerfile_copies_digitization_and_ctmt_before_install():
    df = (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    copy_app_idx = df.index("COPY app ./app")
    copy_dig_idx = df.index("COPY digitization ./digitization")
    copy_ctmt_idx = df.index("COPY ctmt_extraction ./ctmt_extraction")
    pip_install_idx = df.index("pip install --no-cache-dir .")
    assert copy_app_idx < pip_install_idx
    assert copy_dig_idx < pip_install_idx
    assert copy_ctmt_idx < pip_install_idx


@pytest.mark.asyncio
async def test_stage_h_pdf_only_upload_enforcement(h_env):
    factory, store, token = h_env
    ecg_pdf = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=42).pdf_bytes
    ctmt_pdf = ctmt_gen.make_report(style="alpha", seed=7).pdf_bytes(vector=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Image-only upload -> 422, no DB rows, no stored objects
        r_img = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "STAGE-H-IMG"},
            files=[("files", ("scan.png", PNG_BYTES, "image/png"))],
        )
        assert r_img.status_code == 422

        # 2. Mixed PDF + image upload -> 422, no DB rows, no stored objects
        r_mix = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "STAGE-H-MIX"},
            files=[
                ("files", ("ecg.pdf", ecg_pdf, "application/pdf")),
                ("files", ("scan.png", PNG_BYTES, "image/png")),
            ],
        )
        assert r_mix.status_code == 422

        # 3. Image renamed to .pdf -> 422 (content-sniffed), no DB rows, no stored objects
        r_spoof = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "STAGE-H-SPOOF"},
            files=[("files", ("fake.pdf", PNG_BYTES, "application/pdf"))],
        )
        assert r_spoof.status_code == 422

        async with factory() as s:
            assert (await s.execute(select(func.count()).select_from(Upload))).scalar_one() == 0
            assert (await s.execute(select(func.count()).select_from(UploadDocument))).scalar_one() == 0
            assert (await s.execute(select(func.count()).select_from(PdfProcessingJob))).scalar_one() == 0
        assert len(store) == 0

        # 4. Corrupt PDF still enters existing PDF validation path (accepted by ingest_pdf_upload, queued for worker validation)
        corrupt_pdf = b"%PDF-1.4\n%%corrupt-body-without-xref\n"
        r_corrupt = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "STAGE-H-CORRUPT"},
            files=[("files", ("corrupt.pdf", corrupt_pdf, "application/pdf"))],
        )
        assert r_corrupt.status_code == 201
        assert r_corrupt.json()["pdf_jobs_enqueued"] == 1

        # 5. Valid synthetic ECG + CTMT PDF upload -> 201
        r_ok = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "STAGE-H-VALID"},
            files=[
                ("files", ("ecg.pdf", ecg_pdf, "application/pdf")),
                ("files", ("ctmt.pdf", ctmt_pdf, "application/pdf")),
            ],
        )
        assert r_ok.status_code == 201
        assert r_ok.json()["pdf_jobs_enqueued"] == 2
        assert r_ok.json()["documents_enqueued"] == 0
