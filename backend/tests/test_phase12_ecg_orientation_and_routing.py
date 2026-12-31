"""Phase 12 acceptance tests: 90/270-deg ECG orientation and CTMT waveform Stage B routing."""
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
from PIL import Image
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
from app.models.enums import PdfPageType, PdfReviewStatus, UserRole
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.stage_d_extractions import StageBEcgExtraction, StageDExtractionTask
from app.models.users import User
from app.pdfpipeline.config import PipelineConfig
from app.pdfpipeline.rules import classify_text, is_waveform_bearing_ctmt_signals
from app.pdfpipeline.schema import CtmtSubtype, PageType
from app.workers import pdf_pipeline_worker as worker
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


def _make_rotated_ecg_pdf(rotate_image_ccw_deg: int, *, include_cover_page: bool = True) -> bytes:
    """Build a synthetic 12-lead ECG PDF rotated by 0, 90, or 270 deg."""
    fix = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=12)
    rendered = load_ecg_page(fix.pdf_bytes, page_index=0, dpi=150)
    img = Image.fromarray(cv2.cvtColor(rendered.bgr, cv2.COLOR_BGR2RGB))
    if rotate_image_ccw_deg:
        img = img.rotate(rotate_image_ccw_deg, expand=True)

    pages: list[sr.PdfPage] = []
    if include_cover_page:
        cover = sr.Scene(width_mm=210.0, height_mm=297.0)
        cover.ops.append(sr.Text(14, 24, "SYNTHETIC COVER PAGE", size_mm=4.0, bold=True))
        pages.append(sr.scene_to_pdf_page(cover))
    pages.append(sr.raster_pdf_page(img, dpi=150))
    return sr.build_pdf(pages)


def test_upright_and_sideways_ecg_orientation_correction():
    # 1. Upright (0 deg)
    up_pdf = _make_rotated_ecg_pdf(0, include_cover_page=False)
    up_res = digitize_ecg_pdf(up_pdf, page_index=0, dpi=150)
    assert up_res.page_index == 0
    assert up_res.layout == LayoutType.LAYOUT_3X4_RHYTHM
    assert up_res.grid.details.get("detected_rotation_cw_deg") == 0
    assert up_res.calibration.is_calibrated is True
    assert up_res.calibration.paper_speed_mm_s == 25.0
    assert up_res.calibration.voltage_gain_mm_mv == 10.0
    assert {"I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"}.issubset(up_res.leads)

    # 2. Rotated 90 deg CCW -> requires +90 deg CW correction; original page_index=1 preserved
    pdf_90 = _make_rotated_ecg_pdf(90, include_cover_page=True)
    res_90 = digitize_ecg_pdf(pdf_90, page_index=1, dpi=150)
    assert res_90.page_index == 1
    assert res_90.grid.details.get("detected_rotation_cw_deg") == 90
    assert res_90.grid.details.get("orientation_ambiguous") is False
    assert res_90.layout == LayoutType.LAYOUT_3X4_RHYTHM
    assert res_90.calibration.is_calibrated is True
    assert res_90.calibration.paper_speed_mm_s == 25.0
    assert res_90.calibration.voltage_gain_mm_mv == 10.0
    assert {"I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"}.issubset(res_90.leads)

    # 3. Rotated 270 deg CCW (90 deg CW) -> requires +270 deg CW correction; original page_index=1 preserved
    pdf_270 = _make_rotated_ecg_pdf(270, include_cover_page=True)
    res_270 = digitize_ecg_pdf(pdf_270, page_index=1, dpi=150)
    assert res_270.page_index == 1
    assert res_270.grid.details.get("detected_rotation_cw_deg") == 270
    assert res_270.grid.details.get("orientation_ambiguous") is False
    assert res_270.layout == LayoutType.LAYOUT_3X4_RHYTHM
    assert res_270.calibration.is_calibrated is True
    assert {"I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"}.issubset(res_270.leads)


def test_ambiguous_non_ecg_page_left_unrotated():
    # Vertical grid-like lines with no ECG leads -> ambiguous, left unrotated (0 deg)
    scene = sr.Scene(width_mm=210.0, height_mm=297.0)
    for x in range(20, 180, 10):
        scene.ops.append(sr.Line(pts=((float(x), 30.0), (float(x), 240.0)), color=(40, 40, 40), width_mm=0.4))
    pdf = sr.build_pdf([sr.scene_to_pdf_page(scene)])
    res = digitize_ecg_pdf(pdf, page_index=0, dpi=150)
    assert res.grid.details.get("detected_rotation_cw_deg") == 0
    assert res.layout == LayoutType.UNKNOWN


def test_rules_distinguish_waveform_ctmt_summary_and_insurance_form():
    cfg = PipelineConfig()

    # 1. Eligible CTMT stage-capture waveform page
    c_wf = classify_text("TREADMILL SUPINE MEDIAN 25 mm/s 10 mm/mV I II III aVR aVL aVF V1 V2", cfg)
    assert c_wf.page_type == PageType.ctmt
    assert c_wf.ctmt_subtype == CtmtSubtype.stage_capture
    assert is_waveform_bearing_ctmt_signals(c_wf.signals) is True

    # 2. Stage-capture mention with only vendor + "ECG" + stage label (no calibration/limb_leads) -> NOT eligible
    c_no_wf = classify_text("Allengers TREADMILL SUPINE MEDIAN ECG", cfg)
    assert c_no_wf.page_type == PageType.ctmt
    assert is_waveform_bearing_ctmt_signals(c_no_wf.signals) is False

    # 3. CTMT summary/table page without waveform
    c_sum = classify_text("TREADMILL SUMMARY Supine Standing Stage 1 PeakEx Recovery METs BP RPP", cfg)
    assert c_sum.page_type == PageType.ctmt
    assert c_sum.ctmt_subtype == CtmtSubtype.summary_table
    assert is_waveform_bearing_ctmt_signals(c_sum.signals) is False

    # 4. Insurance form mentioning ECG and CTMT with no waveform
    c_form = classify_text("Proposal No: 12345 Life to be Assured Reports enclosed: ECG, CTMT", cfg)
    assert c_form.page_type == PageType.other
    assert is_waveform_bearing_ctmt_signals(c_form.signals) is False


def _make_mixed_ctmt_and_form_pdf() -> bytes:
    """Build a 4-page synthetic PDF testing CTMT waveform Stage B routing and exclusions."""
    # Page 1: CTMT stage-capture with embedded 12-lead ECG waveform + calibration/lead cues
    fix = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=21)
    rendered = load_ecg_page(fix.pdf_bytes, page_index=0, dpi=150)
    ecg_img = Image.fromarray(cv2.cvtColor(rendered.bgr, cv2.COLOR_BGR2RGB))

    # Build a vector+text page 1 with ECG waveform image? synthetic_render supports either scene or raster;
    # for embedded-text classification + digitization, draw a clean Scene with grid/text/leads OR overlay text on raster!
    # Wait: PdfPage supports both image AND text! Let's embed text onto p1 alongside the ECG raster.
    p1_raster = sr.raster_pdf_page(ecg_img, dpi=150)
    top_y = max(10, int(p1_raster.height_pt) - 12)
    p1_text = (
        f"\nBT /F2 8 Tf 20 {top_y} Td "
        "(TREADMILL STRESS TEST STAGE CAPTURE SUPINE MEDIAN 25 mm/s 10 mm/mV I II III aVR aVL aVF) Tj ET"
    ).encode("latin-1")
    p1 = sr.PdfPage(p1_raster.width_pt, p1_raster.height_pt, p1_raster.content + p1_text, p1_raster.image)

    # Page 2: CTMT summary/table page (no waveform)
    s2 = sr.Scene(width_mm=210.0, height_mm=297.0)
    for y, line in (
        (25.0, "TREADMILL STRESS TEST SUMMARY"),
        (35.0, "Supine  1.0 METs  80 bpm  120/80"),
        (42.0, "Standing 1.0 METs 82 bpm 120/80"),
        (49.0, "Stage 1  4.7 METs  112 bpm  130/80"),
        (56.0, "PeakEx   10.2 METs 156 bpm 150/80"),
        (63.0, "Recovery 1.0 METs  120 bpm 130/80"),
    ):
        s2.ops.append(sr.Text(14, y, line, size_mm=3.4))
    p2 = sr.scene_to_pdf_page(s2)

    # Page 3: Insurance form mentioning ECG and CTMT (no waveform)
    s3 = sr.Scene(width_mm=210.0, height_mm=297.0)
    for y, line in (
        (25.0, "IDENTIFICATION & DECLARATION FORMAT"),
        (35.0, "Proposal No: 99999"),
        (42.0, "Life to be Assured: Synthetic Test"),
        (49.0, "Reports enclosed: 1. ECG  2. CTMT"),
    ):
        s3.ops.append(sr.Text(14, y, line, size_mm=3.4))
    p3 = sr.scene_to_pdf_page(s3)

    # Page 4: CTMT stage-capture held for review (multiple conflicting phase labels -> review_status=required)
    s4 = sr.Scene(width_mm=210.0, height_mm=297.0)
    s4.ops.append(sr.Text(14, 25, "TREADMILL MEDIAN SUPINE STAGE 1 25 mm/s 10 mm/mV aVR aVL aVF", size_mm=3.4))
    p4 = sr.scene_to_pdf_page(s4)

    return sr.build_pdf([p1, p2, p3, p4])


@pytest_asyncio.fixture()
async def p12_ecg_env(monkeypatch):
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
            auth_provider_id=f"p12ecg-{uuid.uuid4()}@example.com",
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
async def test_ctmt_waveform_page_routes_to_stage_b_and_retry_is_idempotent(p12_ecg_env):
    factory, token, _ = p12_ecg_env
    pdf_bytes = _make_mixed_ctmt_and_form_pdf()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-P12-CTMT-WF"},
            files=[("files", ("mixed_ctmt.pdf", pdf_bytes, "application/pdf"))],
        )
    assert resp.status_code in (200, 201), resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    await worker._process_job(str(job.id))
    # Retry _process_job: must create zero duplicate manifest pages or StageDExtractionTask rows
    await worker._process_job(str(job.id))

    async with factory() as db:
        pages = (
            await db.execute(
                select(PdfManifestPage).where(PdfManifestPage.job_id == job.id).order_by(PdfManifestPage.page_number)
            )
        ).scalars().all()
        assert len(pages) == 4
        p1, p2, p3, p4 = pages
        assert p1.page_type == PdfPageType.ctmt and p1.ctmt_subtype == "stage_capture"
        assert p2.page_type == PdfPageType.ctmt and p2.ctmt_subtype == "summary_table"
        assert p3.page_type == PdfPageType.other
        assert p4.page_type == PdfPageType.ctmt and p4.review_status == PdfReviewStatus.required

        tasks = (
            await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))
        ).scalars().all()
        stage_b_tasks = [t for t in tasks if t.stage_kind == "stage_b"]
        stage_c_tasks = [t for t in tasks if t.stage_kind == "stage_c"]
        assert len(stage_c_tasks) == 1
        assert len(stage_b_tasks) == 1
        assert stage_b_tasks[0].pdf_manifest_page_id == p1.id

    # Execute the Stage B task and verify StageBEcgExtraction links to page 1
    async with factory() as db:
        await worker.execute_stage_d_task(db, stage_b_tasks[0].id)

    async with factory() as db:
        ext = (
            await db.execute(select(StageBEcgExtraction).where(StageBEcgExtraction.upload_id == upload_id))
        ).scalar_one()
        assert ext.pdf_manifest_page_id == p1.id
        assert ext.page_index == 0
        assert ext.calibration_state == "DETECTED"
        assert ext.paper_speed_mm_s == 25.0
        assert ext.voltage_gain_mm_mv == 10.0


@pytest.mark.asyncio
async def test_ctmt_text_only_labels_and_calibration_without_waveform_queues_zero_stage_b(p12_ecg_env):
    """A CTMT stage-capture page with printed lead labels & calibration text but NO waveform must queue 0 Stage B tasks."""
    factory, token, _ = p12_ecg_env
    s = sr.Scene(width_mm=210.0, height_mm=297.0)
    for y, line in (
        (25.0, "TREADMILL STRESS TEST STAGE CAPTURE"),
        (35.0, "SUPINE MEDIAN  25 mm/s  10 mm/mV"),
        (45.0, "Leads: I II III aVR aVL aVF V1 V2 V3 V4 V5 V6"),
        (55.0, "No waveform trace printed on this summary sheet."),
    ):
        s.ops.append(sr.Text(14, y, line, size_mm=3.4))
    pdf_bytes = sr.build_pdf([sr.scene_to_pdf_page(s)])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-P12-NO-WF"},
            files=[("files", ("ctmt_text_only_no_wf.pdf", pdf_bytes, "application/pdf"))],
        )
    assert resp.status_code in (200, 201), resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    await worker._process_job(str(job.id))

    async with factory() as db:
        page = (await db.execute(select(PdfManifestPage).where(PdfManifestPage.job_id == job.id))).scalar_one()
        tasks = (
            await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))
        ).scalars().all()
        stage_b_tasks = [t for t in tasks if t.stage_kind == "stage_b"]
        assert len(stage_b_tasks) == 0, (
            f"Expected 0 Stage B tasks for waveform-less page, got {len(stage_b_tasks)}; "
            f"page_type={page.page_type.value}, ctmt_subtype={page.ctmt_subtype}, signals={page.signals}"
        )


@pytest.mark.asyncio
async def test_ctmt_blank_grid_and_table_only_queue_zero_stage_b(p12_ecg_env):
    """A CTMT stage-capture page with a blank grid or 4-row table borders (no ECG traces) must queue 0 Stage B tasks."""
    factory, token, _ = p12_ecg_env
    s = sr.Scene(width_mm=210.0, height_mm=297.0)
    s.ops.append(sr.Text(14, 18, "TREADMILL STRESS TEST STAGE CAPTURE SUPINE MEDIAN 25 mm/s 10 mm/mV aVR aVL aVF", size_mm=3.2))
    # Draw a blank millimeter-style grid + 4-row table borders (no waveforms)
    for x in range(15, 195, 5):
        s.ops.append(sr.Line(pts=((float(x), 40.0), (float(x), 140.0)), color=(220, 180, 180), width_mm=0.2))
    for y in range(40, 145, 25):
        s.ops.append(sr.Line(pts=((15.0, float(y)), (195.0, float(y))), color=(60, 60, 60), width_mm=0.4))
    pdf_bytes = sr.build_pdf([sr.scene_to_pdf_page(s)])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-P12-GRID-TABLE"},
            files=[("files", ("ctmt_grid_table_only.pdf", pdf_bytes, "application/pdf"))],
        )
    assert resp.status_code in (200, 201), resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    await worker._process_job(str(job.id))

    async with factory() as db:
        tasks = (
            await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))
        ).scalars().all()
        assert [t for t in tasks if t.stage_kind == "stage_b"] == []
        assert len([t for t in tasks if t.stage_kind == "stage_c"]) == 1


@pytest.mark.asyncio
async def test_sideways_ctmt_waveform_page_queues_one_stage_b_and_retry_is_idempotent(p12_ecg_env):
    """A genuine 90-deg sideways CTMT stage-capture waveform page queues exactly 1 Stage B task (and 0 duplicates on retry)."""
    factory, token, _ = p12_ecg_env
    fix = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=33)
    rendered = load_ecg_page(fix.pdf_bytes, page_index=0, dpi=150)
    from PIL import ImageDraw, ImageFont
    base_img = Image.fromarray(cv2.cvtColor(rendered.bgr, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(base_img)
    font = ImageFont.load_default(size=22)
    draw.text((24, 10), "TREADMILL STRESS TEST SUPINE MEDIAN 25 mm/s 10 mm/mV aVR aVL aVF", fill=(0, 0, 0), font=font)
    rot_img = base_img.rotate(90, expand=True)
    p1 = sr.raster_pdf_page(rot_img, dpi=150)
    pdf_bytes = sr.build_pdf([p1])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/uploads",
            headers={"Authorization": f"Bearer {token}"},
            data={"hospital_reference_key": "SYN-VISIT-P12-SIDEWAYS-CTMT"},
            files=[("files", ("sideways_ctmt_wf.pdf", pdf_bytes, "application/pdf"))],
        )
    assert resp.status_code in (200, 201), resp.text
    upload_id = uuid.UUID(resp.json()["upload_id"])

    async with factory() as db:
        job = (await db.execute(select(PdfProcessingJob).where(PdfProcessingJob.upload_id == upload_id))).scalar_one()

    await worker._process_job(str(job.id))
    await worker._process_job(str(job.id))

    async with factory() as db:
        tasks = (
            await db.execute(select(StageDExtractionTask).where(StageDExtractionTask.upload_id == upload_id))
        ).scalars().all()
        stage_b_tasks = [t for t in tasks if t.stage_kind == "stage_b"]
        stage_c_tasks = [t for t in tasks if t.stage_kind == "stage_c"]
        assert len(stage_b_tasks) == 1
        assert len(stage_c_tasks) == 1

    async with factory() as db:
        await worker.execute_stage_d_task(db, stage_b_tasks[0].id)

    async with factory() as db:
        ext = (
            await db.execute(select(StageBEcgExtraction).where(StageBEcgExtraction.upload_id == upload_id))
        ).scalar_one()
        assert ext.layout_type == "3x4_rhythm"
        assert ext.calibration_state == "DETECTED"
