"""Phase 12 acceptance tests: composite two-strip ECG scans and status distinction."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import cv2
import numpy as np
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from PIL import Image, ImageChops
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "ml" / "datasets") not in sys.path:
    sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_render as sr  # noqa: E402
from app.core.security import create_token, hash_password
from app.main import app
from app.models import Base
from app.models.base import get_db
from app.models.enums import UserRole
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.stage_d_extractions import StageBEcgExtraction, StageDExtractionTask
from app.models.users import User
from app.workers import pdf_pipeline_worker as worker
from digitization.composite import detect_two_strip_regions
from digitization.pipeline import digitize_ecg_pdf
from digitization.schema import LayoutType
from digitization.source_loader import load_ecg_page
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


def _render_sideways_strip(
    *,
    seed: int,
    speed_mm_s: float = 25.0,
    gain_mm_mv: float = 10.0,
    rotate_ccw_deg: int = 90,
) -> Image.Image:
    fix = generate_synthetic_ecg_fixture(
        EcgRenderConfig(
            layout="3x4_rhythm",
            dpi=150,
            paper_speed_mm_s=speed_mm_s,
            voltage_gain_mm_mv=gain_mm_mv,
        ),
        seed=seed,
    )
    rendered = load_ecg_page(fix.pdf_bytes, page_index=0, dpi=150)
    pil = Image.fromarray(cv2.cvtColor(rendered.bgr, cv2.COLOR_BGR2RGB))
    return pil.rotate(rotate_ccw_deg, expand=True) if rotate_ccw_deg else pil


def _compose_two_strips_pdf(
    strip_left: Image.Image,
    strip_right: Image.Image,
    *,
    gutter_px: int = 80,
    include_cover_page: bool = True,
) -> bytes:
    """Place two sideways ECG strips side-by-side on one canvas with a controlled gutter."""
    h = max(strip_left.height, strip_right.height) + 40
    if gutter_px >= 0:
        w = strip_left.width + gutter_px + strip_right.width + 40
        canvas = Image.new("RGB", (w, h), (255, 255, 255))
        canvas.paste(strip_left, (20, 20))
        canvas.paste(strip_right, (20 + strip_left.width + gutter_px, 20))
    else:
        # Unclear / overlapping boundary: composite ink with darker() so no white gutter remains
        overlap = abs(gutter_px)
        w = strip_left.width + strip_right.width - overlap + 40
        c1 = Image.new("RGB", (w, h), (255, 255, 255))
        c2 = Image.new("RGB", (w, h), (255, 255, 255))
        c1.paste(strip_left, (20, 20))
        c2.paste(strip_right, (20 + strip_left.width - overlap, 20))
        canvas = ImageChops.darker(c1, c2)

    pages: list[sr.PdfPage] = []
    if include_cover_page:
        cover = sr.Scene(width_mm=210.0, height_mm=297.0)
        cover.ops.append(sr.Text(14, 24, "SYNTHETIC COVER PAGE", size_mm=4.0, bold=True))
        pages.append(sr.scene_to_pdf_page(cover))
    pages.append(sr.raster_pdf_page(canvas, dpi=150))
    return sr.build_pdf(pages)


def test_two_clearly_separated_sideways_strips_verified_independently():
    left = _render_sideways_strip(seed=51, speed_mm_s=25.0, gain_mm_mv=10.0, rotate_ccw_deg=90)
    right = _render_sideways_strip(seed=52, speed_mm_s=25.0, gain_mm_mv=10.0, rotate_ccw_deg=270)
    pdf = _compose_two_strips_pdf(left, right, gutter_px=90, include_cover_page=True)

    res = digitize_ecg_pdf(pdf, page_index=1, dpi=150)
    assert res.page_index == 1
    assert res.layout == LayoutType.COMPOSITE_2STRIP
    strips = res.grid.details.get("composite_strips")
    assert isinstance(strips, list) and len(strips) == 2

    s0, s1 = strips
    # Original-page bounding boxes map back to unrotated page coordinates
    assert s0["original_page_bbox"][0] == 0
    assert s0["original_page_bbox"][2] == s1["original_page_bbox"][0]
    assert s0["detected_rotation_cw_deg"] == 90
    assert s1["detected_rotation_cw_deg"] == 270
    assert s0["layout"] == "3x4_rhythm"
    assert s1["layout"] == "3x4_rhythm"
    assert s0["paper_speed_mm_s"] == 25.0
    assert s1["paper_speed_mm_s"] == 25.0
    assert len(res.leads) == 13  # 12 leads + rhythm strip, never overwritten or concatenated


def test_strips_with_unclear_boundary_not_split_and_zero_leads():
    left = _render_sideways_strip(seed=61, rotate_ccw_deg=90)
    right = _render_sideways_strip(seed=62, rotate_ccw_deg=90)
    # Overlapping strips (overlap grids so there is no clear whitespace gutter)
    pdf = _compose_two_strips_pdf(left, right, gutter_px=-300, include_cover_page=False)

    rendered = load_ecg_page(pdf, page_index=0, dpi=150)
    assert detect_two_strip_regions(rendered.gray) == []

    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.layout == LayoutType.UNKNOWN
    assert res.leads == {}
    assert "no_verified_leads" in res.review_reasons


def test_ordinary_sideways_single_sheet_ecg_skips_composite_split():
    single = _render_sideways_strip(seed=71, rotate_ccw_deg=90)
    pdf = sr.build_pdf([sr.raster_pdf_page(single, dpi=150)])
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.layout == LayoutType.LAYOUT_3X4_RHYTHM
    assert res.grid.details.get("detected_rotation_cw_deg") == 90
    assert "composite_strips" not in res.grid.details


@pytest_asyncio.fixture()
async def p12_comp_env(monkeypatch):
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
            auth_provider_id=f"p12comp-{uuid.uuid4()}@example.com",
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
async def test_duplicate_leads_with_conflicting_calibration_flags_needs_review_and_preserves_distinct_status(
    p12_comp_env,
):
    factory, token, _ = p12_comp_env
    # Strip 0: 25 mm/s, Strip 1: 50 mm/s (both contain duplicate leads I..V6)
    s0 = _render_sideways_strip(seed=81, speed_mm_s=25.0, gain_mm_mv=10.0, rotate_ccw_deg=90)
    s1 = _render_sideways_strip(seed=82, speed_mm_s=50.0, gain_mm_mv=10.0, rotate_ccw_deg=90)
    pdf_bytes = _compose_two_strips_pdf(s0, s1, gutter_px=90, include_cover_page=False)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-P12-COMP-DUP"},
            files=[("files", ("composite_dup_cal.pdf", pdf_bytes, "application/pdf"))],
        )
    assert resp.status_code in (200, 201), resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    await worker._process_job(str(job.id))

    async with factory() as db:
        page = (await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id == job.id))).scalar_one()
        assert page.extraction_status.value == "extracted"
        task = (
            await db.execute(
                select(StageDExtractionTask).where(
                    StageDExtractionTask.upload_id == upload_id,
                    StageDExtractionTask.stage_kind == "stage_b",
                )
            )
        ).scalar_one()

    async with factory() as db:
        await worker.execute_stage_d_task(db, task.id)

    async with factory() as db:
        ext = (
            await db.execute(select(StageBEcgExtraction).where(StageBEcgExtraction.upload_id == upload_id))
        ).scalar_one()
        assert ext.layout_type == "composite_2strip"
        assert ext.extraction_status == "partial"
        assert ext.review_required is True
        assert "composite_duplicate_lead_labels" in ext.review_reasons
        assert "composite_conflicting_calibration" in ext.review_reasons

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        api_resp = await client.get(
            f"/api/v1/uploads/{upload_id}/extractions",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert api_resp.status_code == 200
    payload = api_resp.json()
    assert payload["ecg_status"] == "needs_review"


@pytest.mark.asyncio
async def test_zero_recovered_leads_shows_stage_b_failed_while_manifest_stays_extracted(p12_comp_env):
    factory, token, _ = p12_comp_env
    left = _render_sideways_strip(seed=91, rotate_ccw_deg=90)
    right = _render_sideways_strip(seed=92, rotate_ccw_deg=90)
    pdf_bytes = _compose_two_strips_pdf(left, right, gutter_px=-300, include_cover_page=False)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-P12-COMP-FAIL"},
            files=[("files", ("composite_unclear.pdf", pdf_bytes, "application/pdf"))],
        )
    assert resp.status_code in (200, 201), resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    await worker._process_job(str(job.id))

    async with factory() as db:
        page = (await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id == job.id))).scalar_one()
        assert page.extraction_status.value == "extracted"
        task = (
            await db.execute(
                select(StageDExtractionTask).where(
                    StageDExtractionTask.upload_id == upload_id,
                    StageDExtractionTask.stage_kind == "stage_b",
                )
            )
        ).scalar_one()

    async with factory() as db:
        await worker.execute_stage_d_task(db, task.id)

    async with factory() as db:
        ext = (
            await db.execute(select(StageBEcgExtraction).where(StageBEcgExtraction.upload_id == upload_id))
        ).scalar_one()
        assert ext.extraction_status == "failed"
        assert ext.review_required is True

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        api_resp = await client.get(
            f"/api/v1/uploads/{upload_id}/extractions",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert api_resp.status_code == 200
    assert api_resp.json()["ecg_status"] == "failed"
