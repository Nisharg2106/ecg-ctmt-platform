"""
Phase 6 integration tests: one reviewable draft per upload, failure handling, processing status, review queue,
dashboard and audit-log APIs, with RBAC and the clinician hard gate left intact.

Needs PostgreSQL (same as the other DB tests). Celery/storage are not involved. Synthetic rows only.
"""
import asyncio
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.audit_and_registry import AuditLog
from app.models.draft_context import DraftReportContext
from app.models.enums import (
    DocumentType, DraftReportStatus, PdfExtractionStatus, PdfPageType, PdfProcessingStatus, PdfReviewStatus, SourceFormat,
    UploadDocumentStatus,
)
from app.models.findings import EcgFinding
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport
from app.models.uploads import Upload, UploadDocument
from app.services.audit_service import write_audit_log
from app.services.upload_finalizer import finalize_upload
from tests.conftest import auth_header

API = "/api/v1"
DS = UploadDocumentStatus


# ----------------------------------------------------------------------------- builders
async def make_upload(db, user, source=SourceFormat.pdf) -> Upload:
    up = Upload(hospital_reference_key=f"REF-{uuid.uuid4().hex[:8]}", source_format=source, storage_uri="s3://b/orig.pdf", uploaded_by=user.id)
    db.add(up)
    await db.flush()
    return up


def add_doc(db, up, status, idx=0, dtype=DocumentType.ecg_rhythm_strip) -> UploadDocument:
    d = UploadDocument(upload_id=up.id, page_index=idx, storage_uri=f"s3://b/p{idx}.png", document_type=dtype, status=status)
    db.add(d)
    return d


async def add_job(db, up, status=PdfProcessingStatus.completed, flags=None, pages=()) -> PdfProcessingJob:
    job = PdfProcessingJob(upload_id=up.id, file_index=0, source_storage_uri="s3://b/orig.pdf", status=status, attempts=1,
                           page_count=len(pages) or None, document_flags=list(flags or []))
    db.add(job)
    await db.flush()                                    # job must exist before pages (no ORM relationship orders inserts)
    for i, (ptype, route, review) in enumerate(pages, start=1):
        db.add(PdfManifestPage(job_id=job.id, page_number=i, page_type=PdfPageType(ptype), extraction_status=PdfExtractionStatus(route),
                               review_status=PdfReviewStatus(review)))
    await db.flush()
    return job


CLEAN = ("ctmt", "extracted", "not_required")


async def drafts_of(db, upload_id) -> list[DraftReport]:
    return list((await db.execute(select(DraftReport).where(DraftReport.upload_id == upload_id))).scalars().all())


@pytest.fixture
def worker_sessions(db_session, monkeypatch):
    factory = async_sessionmaker(db_session.bind, class_=AsyncSession, expire_on_commit=False)
    for mod in ("app.workers._support", "app.workers.report_generation_worker", "app.workers.upload_finalizer_worker"):
        monkeypatch.setattr(f"{mod}.AsyncSessionLocal", factory)
    return factory


# ----------------------------------------------------------------------------- one draft per upload
async def test_many_pages_produce_exactly_one_draft(db_session, clinician_user):
    up = await make_upload(db_session, clinician_user)
    docs = [add_doc(db_session, up, DS.generating_report, i) for i in range(13)]
    await add_job(db_session, up, pages=[CLEAN] * 13)
    await db_session.commit()

    created = [await finalize_upload(db_session, up.id) for _ in docs]       # every page's task calls the finalizer
    assert len([c for c in created if c]) == 1
    drafts = await drafts_of(db_session, up.id)
    assert len(drafts) == 1 and drafts[0].status == DraftReportStatus.pending_review and drafts[0].requires_manual_review is False
    ctx = await db_session.get(DraftReportContext, drafts[0].id)
    assert ctx.review_reasons == [] and ctx.summary["pages_total"] == 13 and "clinical_predictions_disabled" in ctx.summary["notices"]
    statuses = (await db_session.execute(select(UploadDocument.status).where(UploadDocument.upload_id == up.id))).scalars().all()
    assert set(statuses) == {DS.pending_review}


async def test_waits_for_the_last_page(db_session, clinician_user):
    up = await make_upload(db_session, clinician_user)
    add_doc(db_session, up, DS.generating_report, 0)
    late = add_doc(db_session, up, DS.classifying, 1)
    await add_job(db_session, up, pages=[CLEAN, CLEAN])
    await db_session.commit()
    assert await finalize_upload(db_session, up.id) is None and not await drafts_of(db_session, up.id)
    late.status = DS.generating_report
    await db_session.commit()
    assert await finalize_upload(db_session, up.id) is not None


async def test_waits_while_the_pdf_job_is_still_running(db_session, clinician_user):
    up = await make_upload(db_session, clinician_user)
    add_doc(db_session, up, DS.generating_report, 0)
    await add_job(db_session, up, status=PdfProcessingStatus.processing)
    await db_session.commit()
    assert await finalize_upload(db_session, up.id) is None


async def test_concurrent_finalizers_cannot_create_two_drafts(db_session, clinician_user, worker_sessions):
    up = await make_upload(db_session, clinician_user)
    for i in range(4):
        add_doc(db_session, up, DS.generating_report, i)
    await add_job(db_session, up, pages=[CLEAN] * 4)
    await db_session.commit()

    async def run():
        async with worker_sessions() as s:
            return await finalize_upload(s, up.id)

    results = await asyncio.gather(*[run() for _ in range(6)])                # real row-lock race on PostgreSQL
    assert len([r for r in results if r]) == 1
    assert len(await drafts_of(db_session, up.id)) == 1


async def test_no_second_draft_after_a_clinician_decision(db_session, clinician_user):
    up = await make_upload(db_session, clinician_user)
    add_doc(db_session, up, DS.generating_report)
    await add_job(db_session, up, pages=[CLEAN])
    await db_session.commit()
    draft_id = await finalize_upload(db_session, up.id)
    draft = await db_session.get(DraftReport, draft_id)
    draft.status, draft.approved_by, draft.approved_at = DraftReportStatus.rejected, None, None
    await db_session.commit()
    assert await finalize_upload(db_session, up.id) is None and len(await drafts_of(db_session, up.id)) == 1


# ----------------------------------------------------------------------------- review reasons
async def test_data_quality_problems_force_manual_review(db_session, clinician_user):
    up = await make_upload(db_session, clinician_user)
    add_doc(db_session, up, DS.generating_report, 0)
    add_doc(db_session, up, DS.failed, 1)
    await add_job(db_session, up, flags=["stage_order_unverified", "no_ecg_pages_detected"],
                  pages=[CLEAN, ("uncertain", "held_for_review", "required"), ("ctmt", "held_for_review", "required")])
    await db_session.commit()
    draft = await db_session.get(DraftReport, await finalize_upload(db_session, up.id))
    ctx = await db_session.get(DraftReportContext, draft.id)
    assert draft.requires_manual_review is True
    assert {"pages_held_for_review", "uncertain_pages", "documents_failed", "stage_order_unverified", "no_ecg_pages_detected"} <= set(ctx.review_reasons)
    assert draft.narrative_text.startswith("[Templated draft")
    assert "Some forwarded pages failed" in draft.narrative_text


async def test_no_draft_when_no_page_completed_the_chain(db_session, clinician_user):
    up = await make_upload(db_session, clinician_user)
    add_doc(db_session, up, DS.rejected, 0)
    add_doc(db_session, up, DS.failed, 1)
    await add_job(db_session, up, pages=[CLEAN, CLEAN])
    await db_session.commit()
    assert await finalize_upload(db_session, up.id) is None and not await drafts_of(db_session, up.id)


async def test_legacy_image_upload_without_manifest_still_gets_one_draft(db_session, clinician_user):
    up = await make_upload(db_session, clinician_user, SourceFormat.photo)
    add_doc(db_session, up, DS.generating_report, 0, DocumentType.ecg_rhythm_strip)
    add_doc(db_session, up, DS.rejected, 1, DocumentType.out_of_scope)
    await db_session.commit()
    draft = await db_session.get(DraftReport, await finalize_upload(db_session, up.id))
    ctx = await db_session.get(DraftReportContext, draft.id)
    assert draft.status == DraftReportStatus.pending_review and "documents_rejected" in ctx.review_reasons


async def test_creating_drafts_never_emits_findings_or_approvals(db_session, clinician_user):
    up = await make_upload(db_session, clinician_user)
    add_doc(db_session, up, DS.generating_report)
    await add_job(db_session, up, pages=[CLEAN])
    await db_session.commit()
    draft = await db_session.get(DraftReport, await finalize_upload(db_session, up.id))
    assert (draft.approved_by, draft.approved_at, draft.status) == (None, None, DraftReportStatus.pending_review)
    assert (await db_session.execute(select(func.count()).select_from(EcgFinding))).scalar_one() == 0
    audit = (await db_session.execute(select(AuditLog).where(AuditLog.action == "draft_report.generated"))).scalars().one()
    assert audit.actor_id is None and set(audit.details) == {"pages_total", "requires_manual_review", "review_reasons"}


# ----------------------------------------------------------------------------- failure handling (spec 8.1)
async def test_failed_page_is_marked_and_lets_the_upload_settle(db_session, clinician_user, worker_sessions):
    from app.workers._support import _mark_failed

    up = await make_upload(db_session, clinician_user)
    ok = add_doc(db_session, up, DS.generating_report, 0)
    bad = add_doc(db_session, up, DS.ocr_in_progress, 1)
    await add_job(db_session, up, pages=[CLEAN, CLEAN])
    await db_session.commit()
    assert await finalize_upload(db_session, up.id) is None                 # blocked by the in-flight page
    await _mark_failed(str(bad.id), "ocr", "RuntimeError")
    await db_session.refresh(bad)
    assert bad.status == DS.failed and bad.rejection_reason == "ocr:RuntimeError"
    drafts = await drafts_of(db_session, up.id)                              # the failure itself triggered finalisation
    assert len(drafts) == 1 and drafts[0].requires_manual_review is True
    acts = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "document.failed" in acts and "draft_report.generated" in acts
    await db_session.refresh(ok)
    assert ok.status == DS.pending_review


def test_fail_or_retry_retries_until_exhausted(monkeypatch):
    from app.workers import _support

    marked = []

    async def fake_mark_failed(*a):
        marked.append(a)

    monkeypatch.setattr(_support, "_mark_failed", fake_mark_failed)

    class Task:
        max_retries = 3

        def __init__(self, n):
            self.request = type("R", (), {"retries": n})()

        def retry(self, exc, countdown):
            return RuntimeError("retry")

    with pytest.raises(RuntimeError):
        _support.fail_or_retry(Task(0), "doc", "ocr", ValueError("x"))
    assert marked == []
    _support.fail_or_retry(Task(3), "doc", "ocr", ValueError("x"))           # exhausted: no raise, document marked failed
    assert marked == [("doc", "ocr", "ValueError")]
    _support.fail_or_retry(Task(0), "doc", "classification", NotImplementedError(), retryable=False)
    assert len(marked) == 2                                                  # non-retryable: fails immediately


async def test_report_task_body_creates_the_draft_for_the_last_page(db_session, clinician_user, worker_sessions):
    from app.workers.report_generation_worker import _generate_report

    up = await make_upload(db_session, clinician_user)
    d0 = add_doc(db_session, up, DS.generating_report, 0)
    d1 = add_doc(db_session, up, DS.generating_report, 1)
    await add_job(db_session, up, pages=[CLEAN, CLEAN])
    await db_session.commit()
    await _generate_report(str(d0.id))
    await _generate_report(str(d1.id))
    assert len(await drafts_of(db_session, up.id)) == 1


# ----------------------------------------------------------------------------- processing-status API
async def test_processing_status_requires_login_and_404s(client, clinician_user):
    assert (await client.get(f"{API}/uploads/{uuid.uuid4()}/processing-status")).status_code == 401
    assert (await client.get(f"{API}/uploads/{uuid.uuid4()}/processing-status", headers=auth_header(clinician_user))).status_code == 404


async def test_processing_status_follows_the_lifecycle(client, db_session, clinician_user, viewer_user):
    up = await make_upload(db_session, clinician_user)
    job = await add_job(db_session, up, status=PdfProcessingStatus.queued)
    await db_session.commit()
    url = f"{API}/uploads/{up.id}/processing-status"
    body = (await client.get(url, headers=auth_header(viewer_user))).json()          # metadata only: any signed-in role
    assert body["overall_state"] == "queued" and body["clinical_predictions_enabled"] is False
    assert body["pdf_jobs"][0]["status"] == "queued" and "clinical_predictions_disabled" in body["notices"]

    job.status = PdfProcessingStatus.completed
    add_doc(db_session, up, DS.classifying)
    await db_session.commit()
    assert (await client.get(url, headers=auth_header(viewer_user))).json()["overall_state"] == "processing"

    doc = (await db_session.execute(select(UploadDocument).where(UploadDocument.upload_id == up.id))).scalars().one()
    doc.status = DS.generating_report
    await db_session.commit()
    await finalize_upload(db_session, up.id)
    body = (await client.get(url, headers=auth_header(viewer_user))).json()
    assert body["overall_state"] == "awaiting_clinician_review" and body["draft_status"] == "pending_review" and body["draft_report_id"]
    assert body["documents_by_status"] == {"pending_review": 1}


async def test_rejected_pdf_is_reported_as_rejected(client, db_session, clinician_user):
    up = await make_upload(db_session, clinician_user)
    await add_job(db_session, up, status=PdfProcessingStatus.rejected)
    await db_session.commit()
    body = (await client.get(f"{API}/uploads/{up.id}/processing-status", headers=auth_header(clinician_user))).json()
    assert body["overall_state"] == "rejected" and body["draft_report_id"] is None


# ----------------------------------------------------------------------------- review queue + detail
async def two_drafts(db_session, user):
    """one clean draft, then one that needs manual review (created later)."""
    ids = []
    for flags, pages in (([], [CLEAN]), (["stage_order_unverified"], [CLEAN, ("uncertain", "held_for_review", "required")])):
        up = await make_upload(db_session, user)
        add_doc(db_session, up, DS.generating_report)
        await add_job(db_session, up, flags=flags, pages=pages)
        await db_session.commit()
        ids.append(await finalize_upload(db_session, up.id))
    return ids


async def test_review_queue_is_clinician_only_and_flags_come_first(client, db_session, clinician_user, viewer_user, admin_user):
    clean_id, flagged_id = await two_drafts(db_session, clinician_user)
    url = f"{API}/review-queue/items"
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=auth_header(viewer_user))).status_code == 403
    assert (await client.get(url, headers=auth_header(admin_user))).status_code == 403
    body = (await client.get(url, headers=auth_header(clinician_user))).json()
    assert body["total"] == 2 and [i["draft_report_id"] for i in body["items"]] == [str(flagged_id), str(clean_id)]
    first = body["items"][0]
    assert first["requires_manual_review"] is True and "uncertain_pages" in first["review_reasons"] and first["pages_total"] == 2
    oldest = (await client.get(url + "?sort=oldest", headers=auth_header(clinician_user))).json()["items"]
    assert oldest[0]["draft_report_id"] == str(clean_id)
    only = (await client.get(url + "?requires_manual_review=false", headers=auth_header(clinician_user))).json()
    assert only["total"] == 1 and only["items"][0]["draft_report_id"] == str(clean_id)


async def test_review_queue_pagination_is_bounded(client, clinician_user):
    h = auth_header(clinician_user)
    assert (await client.get(f"{API}/review-queue/items?limit=101", headers=h)).status_code == 422
    assert (await client.get(f"{API}/review-queue/items?limit=0", headers=h)).status_code == 422
    assert (await client.get(f"{API}/review-queue/items?offset=-1", headers=h)).status_code == 422
    assert (await client.get(f"{API}/review-queue/items?sort=bogus", headers=h)).status_code == 422


async def test_draft_detail_and_review_through_the_unchanged_hard_gate(client, db_session, clinician_user, viewer_user):
    _, flagged_id = await two_drafts(db_session, clinician_user)
    h = auth_header(clinician_user)
    assert (await client.get(f"{API}/draft-reports/{uuid.uuid4()}", headers=h)).status_code == 404
    assert (await client.get(f"{API}/draft-reports/{flagged_id}", headers=auth_header(viewer_user))).status_code == 403
    d = (await client.get(f"{API}/draft-reports/{flagged_id}", headers=h)).json()
    assert d["status"] == "pending_review" and d["requires_manual_review"] and d["clinical_predictions_enabled"] is False
    assert "uncertain_pages" in d["review_reasons"] and d["narrative_text"].startswith("[Templated draft")

    assert (await client.post(f"{API}/draft-reports/{flagged_id}/review", json={"action": "approve"}, headers=auth_header(viewer_user))).status_code == 403
    ok = await client.post(f"{API}/draft-reports/{flagged_id}/review", json={"action": "approve", "comment": "checked"}, headers=h)
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    assert (await client.post(f"{API}/draft-reports/{flagged_id}/review", json={"action": "approve"}, headers=h)).status_code == 409
    assert (await client.get(f"{API}/review-queue/items", headers=h)).json()["total"] == 1       # approved items leave the queue


# ----------------------------------------------------------------------------- dashboard + audit log
async def test_dashboard_reports_real_counts_and_no_invented_metrics(client, db_session, clinician_user, viewer_user):
    _, flagged_id = await two_drafts(db_session, clinician_user)
    h = auth_header(clinician_user)
    assert (await client.get(f"{API}/dashboard/metrics", headers=auth_header(viewer_user))).status_code == 403
    m = (await client.get(f"{API}/dashboard/metrics", headers=h)).json()
    assert (m["total_uploads"], m["pending_review_count"], m["pending_manual_review_count"]) == (2, 2, 1)
    assert m["pages_by_type"] == {"ctmt": 2, "uncertain": 1} and m["pending_review_reasons"] == {"pages_held_for_review": 1, "uncertain_pages": 1, "stage_order_unverified": 1}
    assert m["turnaround"]["reviewed_reports"] == 0 and m["turnaround"]["median_seconds"] is None
    assert m["confidence_distributions"] is None and m["clinical_predictions_enabled"] is False

    await client.post(f"{API}/draft-reports/{flagged_id}/review", json={"action": "reject", "comment": "x"}, headers=h)
    m = (await client.get(f"{API}/dashboard/metrics", headers=h)).json()
    assert m["turnaround"]["reviewed_reports"] == 1 and m["turnaround"]["median_seconds"] >= 0
    assert m["drafts_by_status"] == {"pending_review": 1, "rejected": 1}


async def test_audit_log_is_admin_only_bounded_filterable_and_serialises_inet(client, db_session, admin_user, clinician_user):
    await write_audit_log(db_session, actor_id=clinician_user.id, action="x.test", resource_type="t", resource_id="r1", ip_address="203.0.113.5",
                          details={"k": "v"})
    await write_audit_log(db_session, actor_id=None, action="y.test", resource_type="t", resource_id="r2")
    await db_session.commit()
    url = f"{API}/audit-log"
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=auth_header(clinician_user))).status_code == 403
    h = auth_header(admin_user)
    assert (await client.get(url + "?limit=201", headers=h)).status_code == 422
    assert (await client.get(url + "?offset=-1", headers=h)).status_code == 422
    rows = (await client.get(url + "?action=x.test", headers=h)).json()
    assert len(rows) == 1 and rows[0]["ip_address"] == "203.0.113.5" and rows[0]["details"] == {"k": "v"}
    assert {r["resource_id"] for r in (await client.get(url + "?resource_type=t", headers=h)).json()} == {"r1", "r2"}
    assert (await client.get(url + f"?actor_id={clinician_user.id}", headers=h)).json()[0]["action"] == "x.test"
