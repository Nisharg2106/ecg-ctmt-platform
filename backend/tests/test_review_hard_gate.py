"""
Hard-gate tests (§8.3).

§16.3 acceptance criterion: "Attempting to bypass the approval gate
(direct API call) fails with 409 and is logged (tested, §8.3)." This file
is that test, plus supporting coverage of the review-service invariants.
"""

import pytest
from sqlalchemy import select

from app.models.enums import DraftReportStatus, SourceFormat
from app.models.review import DraftReport
from app.models.uploads import Upload
from tests.conftest import auth_header


@pytest.mark.asyncio
async def test_fhir_push_rejects_unapproved_report(client, db_session, clinician_user):
    """Crafted request pushing a still-pending_review draft must 409, never succeed."""
    upload = Upload(
        hospital_reference_key="TEST-REF-001",
        source_format=SourceFormat.photo,
        storage_uri="s3://test-bucket/fake.jpg",
        uploaded_by=clinician_user.id,
    )
    db_session.add(upload)
    await db_session.flush()

    draft = DraftReport(
        upload_id=upload.id,
        narrative_text="[Phase 1 — templated draft, not LLM-generated]\nPlaceholder.",
        status=DraftReportStatus.pending_review,
    )
    db_session.add(draft)
    await db_session.commit()
    await db_session.refresh(draft)

    resp = await client.post(f"/api/v1/fhir/push/{draft.id}", headers=auth_header(clinician_user))
    # clinician role isn't authorized for the push endpoint at all (admin/
    # system only) — RBAC blocks it before the gate logic even runs.
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_admin_fhir_push_still_409s_on_unapproved_report(client, db_session, admin_user, clinician_user):
    """Even a correctly-authorized admin cannot push an unapproved report —
    the 409 gate is enforced at the DB-query level, not just by RBAC
    (§8.3 point 2). This is the exact acceptance test required by §16.3."""
    upload = Upload(
        hospital_reference_key="TEST-REF-001B",
        source_format=SourceFormat.photo,
        storage_uri="s3://test-bucket/fake1b.jpg",
        uploaded_by=clinician_user.id,
    )
    db_session.add(upload)
    await db_session.flush()

    draft = DraftReport(
        upload_id=upload.id,
        narrative_text="placeholder, still pending_review",
        status=DraftReportStatus.pending_review,
    )
    db_session.add(draft)
    await db_session.commit()
    await db_session.refresh(draft)

    resp = await client.post(f"/api/v1/fhir/push/{draft.id}", headers=auth_header(admin_user))
    assert resp.status_code == 409

    # And confirm the DB was untouched — status still pending_review.
    result = await db_session.execute(select(DraftReport).where(DraftReport.id == draft.id))
    refreshed = result.scalar_one()
    assert refreshed.status == DraftReportStatus.pending_review


@pytest.mark.asyncio
async def test_review_endpoint_is_only_path_to_approval(client, db_session, clinician_user):
    """Approving via POST /draft-reports/{id}/review sets approved_by/approved_at
    together with the status change, in one transaction (§8.3)."""
    upload = Upload(
        hospital_reference_key="TEST-REF-002",
        source_format=SourceFormat.photo,
        storage_uri="s3://test-bucket/fake2.jpg",
        uploaded_by=clinician_user.id,
    )
    db_session.add(upload)
    await db_session.flush()

    draft = DraftReport(
        upload_id=upload.id,
        narrative_text="[Phase 1 — templated draft, not LLM-generated]\nPlaceholder.",
        status=DraftReportStatus.pending_review,
    )
    db_session.add(draft)
    await db_session.commit()
    await db_session.refresh(draft)

    resp = await client.post(
        f"/api/v1/draft-reports/{draft.id}/review",
        json={"action": "approve"},
        headers=auth_header(clinician_user),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "approved"
    assert body["approved_by"] == str(clinician_user.id)
    assert body["approved_at"] is not None


@pytest.mark.asyncio
async def test_non_clinician_cannot_review(client, db_session, viewer_user):
    upload = Upload(
        hospital_reference_key="TEST-REF-003",
        source_format=SourceFormat.photo,
        storage_uri="s3://test-bucket/fake3.jpg",
        uploaded_by=viewer_user.id,
    )
    db_session.add(upload)
    await db_session.flush()

    draft = DraftReport(
        upload_id=upload.id,
        narrative_text="placeholder",
        status=DraftReportStatus.pending_review,
    )
    db_session.add(draft)
    await db_session.commit()
    await db_session.refresh(draft)

    resp = await client.post(
        f"/api/v1/draft-reports/{draft.id}/review",
        json={"action": "approve"},
        headers=auth_header(viewer_user),
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_cannot_review_an_already_reviewed_draft(client, db_session, clinician_user):
    """Re-reviewing must 409 — you cannot flip an approved/rejected draft again
    through this endpoint (§8.1 state machine, §20.7)."""
    upload = Upload(
        hospital_reference_key="TEST-REF-004",
        source_format=SourceFormat.photo,
        storage_uri="s3://test-bucket/fake4.jpg",
        uploaded_by=clinician_user.id,
    )
    db_session.add(upload)
    await db_session.flush()

    draft = DraftReport(
        upload_id=upload.id,
        narrative_text="placeholder",
        status=DraftReportStatus.pending_review,
    )
    db_session.add(draft)
    await db_session.commit()
    await db_session.refresh(draft)

    first = await client.post(
        f"/api/v1/draft-reports/{draft.id}/review",
        json={"action": "approve"},
        headers=auth_header(clinician_user),
    )
    assert first.status_code == 200

    second = await client.post(
        f"/api/v1/draft-reports/{draft.id}/review",
        json={"action": "reject"},
        headers=auth_header(clinician_user),
    )
    assert second.status_code == 409
