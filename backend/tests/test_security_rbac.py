import pytest

from tests.conftest import auth_header


@pytest.mark.asyncio
async def test_review_queue_requires_clinician_role(client, viewer_user):
    resp = await client.get("/api/v1/review-queue", headers=auth_header(viewer_user))
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_audit_log_requires_admin_role(client, clinician_user):
    resp = await client.get("/api/v1/audit-log", headers=auth_header(clinician_user))
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_unauthenticated_request_rejected(client):
    resp = await client.get("/api/v1/review-queue")
    assert resp.status_code == 401
