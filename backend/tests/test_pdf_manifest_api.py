"""
Integration tests: PDF upload -> worker -> persisted manifest -> read API.

Requirements (same as the other DB tests): reachable PostgreSQL with pgvector (see conftest).
OCR-dependent tests also need the `tesseract` binary (installed in the backend Dockerfile).
Object storage and Celery are replaced by in-memory fakes so no MinIO/Redis is needed.
All PDFs are synthetic; no real patient data is used.
"""
import io
import shutil
import uuid
from types import SimpleNamespace

import pytest
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.audit_and_registry import AuditLog
from app.models.enums import DocumentType, FieldSource, PdfProcessingStatus, SourceFormat, UploadDocumentStatus
from app.models.findings import EcgFinding
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.pipeline import ExtractedField
from app.models.uploads import Upload, UploadDocument
from tests.conftest import auth_header
from tests.pdfpipeline.helpers import ECG_LINES, STAGE_LINES, XRAY_LINES, pages_to_pdf, text_page

needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
URL = "/api/v1/uploads"


@pytest.fixture
def fake_store(monkeypatch):
    store: dict[str, bytes] = {}

    def put(bucket, key, data):
        store[f"{bucket}/{key}"] = data
        return f"s3://{bucket}/{key}"

    def get(bucket, key):
        return store[f"{bucket}/{key}"]

    monkeypatch.setattr("app.services.ingestion_service.put_object", put)
    monkeypatch.setattr("app.workers.pdf_pipeline_worker.put_object", put)
    monkeypatch.setattr("app.workers.pdf_pipeline_worker.get_object", get)
    monkeypatch.setattr("app.api.v1.pdf_manifest.get_object", get)
    return store


@pytest.fixture
def enqueued(monkeypatch):
    """Capture Celery .delay() calls instead of talking to a broker."""
    calls = {"pdf": [], "downstream": []}
    from app.workers import pdf_pipeline_worker as w
    from app.workers import preprocessing_worker as p

    monkeypatch.setattr(w.process_pdf_job_task, "delay", lambda job_id: calls["pdf"].append(job_id))
    monkeypatch.setattr(p.preprocess_document_task, "delay", lambda doc_id: calls["downstream"].append(doc_id))
    return calls


@pytest.fixture
def worker_sessions(db_session, monkeypatch):
    """Point the workers' DB sessions at the same test database as the API."""
    factory = async_sessionmaker(db_session.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.workers.pdf_pipeline_worker.AsyncSessionLocal", factory)
    monkeypatch.setattr("app.workers.inference_worker.AsyncSessionLocal", factory)
    return factory


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("L", (50, 50), 255).save(buf, format="PNG")
    return buf.getvalue()


def _three_page_pdf() -> bytes:
    return pages_to_pdf([text_page(ECG_LINES), text_page(STAGE_LINES), text_page(XRAY_LINES)])


async def _upload(client, user, name, data, ctype="application/pdf"):
    return await client.post(
        URL,
        data={"hospital_reference_key": "REF-TEST-1"},
        files=[("files", (name, data, ctype))],
        headers=auth_header(user),
    )


# ------------------------------------------------------------------ upload API
async def test_pdf_upload_creates_queued_job_and_enqueues_after_commit(client, clinician_user, fake_store, enqueued):
    resp = await _upload(client, clinician_user, "patient-name.pdf", _three_page_pdf())
    assert resp.status_code == 201
    body = resp.json()
    assert body["pdf_jobs_enqueued"] == 1 and body["documents_enqueued"] == 0
    assert len(enqueued["pdf"]) == 1

    # the client-supplied filename must never reach storage keys
    assert fake_store and not any("patient-name" in k for k in fake_store)

    mf = (await client.get(f"{URL}/{body['upload_id']}/pdf-manifests", headers=auth_header(clinician_user))).json()
    assert len(mf) == 1 and mf[0]["status"] == "queued" and mf[0]["pages"] == []
    assert mf[0]["clinical_predictions_enabled"] is False


async def test_pdf_is_detected_by_content_not_filename(client, clinician_user, fake_store, enqueued):
    resp = await _upload(client, clinician_user, "looks-like-an-image.png", _three_page_pdf(), "image/png")
    assert resp.status_code == 201 and resp.json()["pdf_jobs_enqueued"] == 1


async def test_mixed_pdf_and_image_bundle_is_rejected(client, clinician_user, fake_store, enqueued):
    resp = await client.post(
        URL,
        data={"hospital_reference_key": "REF-TEST-1"},
        files=[("files", ("a.pdf", _three_page_pdf(), "application/pdf")), ("files", ("b.png", _png_bytes(), "image/png"))],
        headers=auth_header(clinician_user),
    )
    assert resp.status_code == 422 and not fake_store and not enqueued["pdf"]


async def test_oversize_pdf_is_rejected_before_storage(client, clinician_user, fake_store, enqueued, monkeypatch):
    monkeypatch.setattr("app.services.ingestion_service.settings.pdf_max_bytes", 10)
    resp = await _upload(client, clinician_user, "big.pdf", _three_page_pdf())
    assert resp.status_code == 422 and not fake_store and not enqueued["pdf"]


async def test_upload_requires_authentication(client):
    resp = await client.post(URL, data={"hospital_reference_key": "X"}, files=[("files", ("a.pdf", b"%PDF-1.4", "application/pdf"))])
    assert resp.status_code == 401


async def test_upload_is_audit_logged(client, db_session, clinician_user, fake_store, enqueued):
    resp = await _upload(client, clinician_user, "a.pdf", _three_page_pdf())
    rows = (await db_session.execute(select(AuditLog).where(AuditLog.action == "upload.create"))).scalars().all()
    assert len(rows) == 1 and rows[0].resource_id == resp.json()["upload_id"]
    assert rows[0].details["pdf_job_count"] == 1


# ------------------------------------------------------------------ worker + read API
@needs_tesseract
async def test_worker_persists_manifest_and_forwards_only_mappable_pages(
    client, db_session, clinician_user, fake_store, enqueued, worker_sessions
):
    from app.workers.pdf_pipeline_worker import _process_job

    up = (await _upload(client, clinician_user, "a.pdf", _three_page_pdf())).json()
    job_id = enqueued["pdf"][0]
    doc_ids = await _process_job(job_id)

    mf = (await client.get(f"{URL}/{up['upload_id']}/pdf-manifests", headers=auth_header(clinician_user))).json()[0]
    assert mf["status"] == "completed" and mf["page_count"] == 3
    pages = {p["page_number"]: p for p in mf["pages"]}
    assert sorted(pages) == [1, 2, 3]                      # original page numbers preserved
    assert pages[1]["page_type"] == "ecg"
    assert pages[2]["page_type"] == "ctmt" and pages[2]["phase_name"] == "standing"
    assert pages[3]["page_type"] == "other" and pages[3]["extraction_status"] == "skipped"
    assert all(p["confidence_calibrated"] is False and p["has_preview"] for p in pages.values())
    assert mf["groups"]["ecg_pages"] == [1]

    # only extracted + mappable pages enter the legacy chain (X-ray page does not)
    assert len(doc_ids) == 2
    docs = (await db_session.execute(select(UploadDocument).where(UploadDocument.upload_id == uuid.UUID(up["upload_id"])))).scalars().all()
    assert {d.document_type.value for d in docs} == {"ecg_rhythm_strip", "tmt_stage_median_capture"}
    assert all(d.status == UploadDocumentStatus.uploaded for d in docs)

    # audit row carries counts only
    audit = (await db_session.execute(select(AuditLog).where(AuditLog.action == "pdf.processing_completed"))).scalars().one()
    assert audit.details["page_count"] == 3 and audit.details["forwarded_downstream"] == 2
    assert not any(isinstance(v, str) and "Radiology" in v for v in audit.details.values())

    # no clinical prediction was fabricated
    assert (await db_session.execute(select(func.count()).select_from(EcgFinding))).scalar_one() == 0


@needs_tesseract
async def test_printed_ecg_measurements_are_readable_before_waveform_extraction(
    client, db_session, clinician_user, viewer_user, fake_store, enqueued, worker_sessions
):
    from app.workers.pdf_pipeline_worker import _process_job

    upload = await _upload(client, clinician_user, "printed.pdf", _three_page_pdf())
    upload_id = upload.json()["upload_id"]
    await _process_job(enqueued["pdf"][0])
    headers = auth_header(clinician_user)
    response = await client.get(f"{URL}/{upload_id}/extractions", headers=headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["ecg_extractions"] == []
    page = next(p for p in payload["printed_ecg_pages"] if p["page_number"] == 1)
    assert page["job_id"] == enqueued["pdf"][0]
    assert page["file_index"] == 0
    assert page["source"] == "ocr"
    assert page["fields"]["heart_rate_bpm"] == 72
    assert page["fields"]["pr_ms"] == 160
    assert all(p["page_number"] != 3 for p in payload["printed_ecg_pages"])

    manifests = await client.get(f"{URL}/{upload_id}/pdf-manifests", headers=headers)
    assert "printed_ecg" not in manifests.text
    viewer_response = await client.get(
        f"{URL}/{upload_id}/extractions", headers=auth_header(viewer_user)
    )
    assert viewer_response.status_code == 403

    # Simulate a report processed before this migration, with legacy OCR rows.
    old_page = (await db_session.execute(
        select(PdfManifestPage).where(
            PdfManifestPage.job_id == uuid.UUID(enqueued["pdf"][0]),
            PdfManifestPage.page_number == 1,
        )
    )).scalar_one()
    old_page.printed_ecg = None
    for field_name, value in [("heart_rate_bpm", "72"), ("gain_mm_per_mV", "10"), ("gain_mm_per_mV", "20")]:
        db_session.add(ExtractedField(
            upload_document_id=old_page.upload_document_id,
            field_name=field_name,
            field_value=value,
            confidence=0.75,
            requires_review=True,
            source=FieldSource.ocr,
        ))
    await db_session.commit()
    old_response = await client.get(f"{URL}/{upload_id}/extractions", headers=headers)
    old_page_data = next(p for p in old_response.json()["printed_ecg_pages"] if p["page_number"] == 1)
    assert old_page_data["fields"] == {"heart_rate_bpm": 72}


@needs_tesseract
async def test_worker_is_idempotent(client, db_session, clinician_user, fake_store, enqueued, worker_sessions):
    from app.models.stage_d_extractions import StageDExtractionTask
    from app.workers.pdf_pipeline_worker import _process_job

    await _upload(client, clinician_user, "a.pdf", _three_page_pdf())
    job_id = enqueued["pdf"][0]
    first_docs, first_tasks = await _process_job(job_id)
    assert first_docs and first_tasks
    assert await _process_job(job_id) == ([], [])  # duplicate delivery does nothing
    n = (await db_session.execute(select(func.count()).select_from(PdfManifestPage))).scalar_one()
    assert n == 3
    task_count = (await db_session.execute(select(func.count()).select_from(StageDExtractionTask))).scalar_one()
    assert task_count == len(first_tasks)


async def test_corrupt_pdf_is_rejected_terminally(client, db_session, clinician_user, fake_store, enqueued, worker_sessions):
    from app.models.stage_d_extractions import StageDExtractionTask
    from app.workers.pdf_pipeline_worker import _process_job

    up = (await _upload(client, clinician_user, "bad.pdf", b"%PDF-1.4\nnot really a pdf")).json()
    assert await _process_job(enqueued["pdf"][0]) == ([], [])
    mf = (await client.get(f"{URL}/{up['upload_id']}/pdf-manifests", headers=auth_header(clinician_user))).json()[0]
    assert mf["status"] == "rejected" and mf["error_code"] == "pdf_invalid_or_over_limit" and mf["pages"] == []
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "pdf.processing_rejected" in actions
    assert enqueued["downstream"] == []
    assert (await db_session.execute(select(func.count()).select_from(StageDExtractionTask))).scalar_one() == 0


async def test_page_limit_rejects_in_worker(client, clinician_user, fake_store, enqueued, worker_sessions, monkeypatch):
    from app.workers.pdf_pipeline_worker import _process_job

    monkeypatch.setattr("app.workers.pdf_pipeline_worker.get_settings", lambda: SimpleNamespace(pdf_max_pages=2, pdf_max_bytes=10**8))
    up = (await _upload(client, clinician_user, "a.pdf", _three_page_pdf())).json()
    await _process_job(enqueued["pdf"][0])
    mf = (await client.get(f"{URL}/{up['upload_id']}/pdf-manifests", headers=auth_header(clinician_user))).json()[0]
    assert mf["status"] == "rejected"


# ------------------------------------------------------------------ preview access control
@needs_tesseract
async def test_preview_requires_clinician_or_admin_and_is_audited(
    client, db_session, clinician_user, viewer_user, fake_store, enqueued, worker_sessions
):
    from app.workers.pdf_pipeline_worker import _process_job

    up = (await _upload(client, clinician_user, "a.pdf", _three_page_pdf())).json()
    job_id = enqueued["pdf"][0]
    await _process_job(job_id)
    url = f"{URL}/{up['upload_id']}/pdf-manifests/{job_id}/pages/1/preview"

    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=auth_header(viewer_user))).status_code == 403
    ok = await client.get(url, headers=auth_header(clinician_user))
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/jpeg" and ok.content[:2] == b"\xff\xd8"
    assert "no-store" in ok.headers["cache-control"]
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "pdf_page.preview_viewed" in actions

    # a job cannot be read through a different upload's id
    other = f"{URL}/{uuid.uuid4()}/pdf-manifests/{job_id}/pages/1/preview"
    assert (await client.get(other, headers=auth_header(clinician_user))).status_code == 404


# ------------------------------------------------------------------ clinical predictions stay off
async def test_classification_worker_emits_no_findings(db_session, clinician_user, worker_sessions, monkeypatch):
    from app.workers import explainability_worker, inference_worker

    upload = Upload(id=uuid.uuid4(), hospital_reference_key="R", source_format=SourceFormat.pdf,
                    storage_uri="s3://b/k", uploaded_by=clinician_user.id)
    doc = UploadDocument(id=uuid.uuid4(), upload_id=upload.id, page_index=0, storage_uri="s3://b/p",
                         document_type=DocumentType.ecg_rhythm_strip,  # NOT NULL column
                         status=UploadDocumentStatus.ocr_done)
    db_session.add_all([upload, doc])
    await db_session.commit()
    monkeypatch.setattr(explainability_worker.explain_document_task, "delay", lambda *_: None)

    await inference_worker._classify_document(str(doc.id))
    assert (await db_session.execute(select(func.count()).select_from(EcgFinding))).scalar_one() == 0
    await db_session.refresh(doc)
    assert doc.status == UploadDocumentStatus.classified


async def test_enabling_predictions_without_a_model_fails_loudly(monkeypatch):
    from app.workers import inference_worker

    monkeypatch.setattr(inference_worker, "get_settings", lambda: SimpleNamespace(clinical_predictions_enabled=True))
    with pytest.raises(NotImplementedError):
        await inference_worker._classify_document(str(uuid.uuid4()))


async def test_too_many_pdfs_rejected_before_storage(client, clinician_user, fake_store, enqueued, monkeypatch):
    monkeypatch.setattr("app.services.ingestion_service.settings.pdf_max_files", 2)
    files = [("files", (f"{i}.pdf", _three_page_pdf(), "application/pdf")) for i in range(3)]
    resp = await client.post(URL, data={"hospital_reference_key": "REF-TEST-1"}, files=files, headers=auth_header(clinician_user))
    assert resp.status_code == 422 and not fake_store and not enqueued["pdf"]


async def test_total_size_limit_rejected_before_storage(client, clinician_user, fake_store, enqueued, monkeypatch):
    one = len(_three_page_pdf())
    monkeypatch.setattr("app.services.ingestion_service.settings.pdf_max_total_bytes", one + 10)
    files = [("files", (f"{i}.pdf", _three_page_pdf(), "application/pdf")) for i in range(2)]
    resp = await client.post(URL, data={"hospital_reference_key": "REF-TEST-1"}, files=files, headers=auth_header(clinician_user))
    assert resp.status_code == 422 and not fake_store and not enqueued["pdf"]
