"""Phase 3 regression tests for defects found on a real PostgreSQL (all fixtures synthetic)."""
import uuid

import pytest

from app.core.config import Settings
from app.core.security import create_token
from tests.conftest import auth_header
from tests.test_pdf_manifest_api import URL, _three_page_pdf, enqueued, fake_store  # noqa: F401  (pytest fixtures)


async def _post(client, headers, key="REF-1"):
    return await client.post(
        URL, data={"hospital_reference_key": key},
        files=[("files", ("a.pdf", _three_page_pdf(), "application/pdf"))], headers=headers,
    )


# ---------------------------------------------------------------- upload authorisation / validation
async def test_viewer_cannot_upload_or_read_uploads(client, viewer_user, clinician_user, fake_store, enqueued):
    assert (await _post(client, auth_header(viewer_user))).status_code == 403
    up = (await _post(client, auth_header(clinician_user))).json()["upload_id"]
    for path in (f"{URL}/{up}", f"{URL}/{up}/documents", f"{URL}/{up}/pdf-manifests"):
        assert (await client.get(path, headers=auth_header(viewer_user))).status_code == 403
        assert (await client.get(path, headers=auth_header(clinician_user))).status_code == 200


@pytest.mark.parametrize("key", ["", "   ", "K" * 129, "bad\x00key", "line\nbreak"])
async def test_invalid_reference_key_is_422_not_500(client, clinician_user, fake_store, enqueued, key):
    resp = await _post(client, auth_header(clinician_user), key=key)
    assert resp.status_code == 422 and not fake_store


async def test_reference_key_in_query_string_is_not_accepted(client, clinician_user, fake_store, enqueued):
    resp = await client.post(f"{URL}?hospital_reference_key=REF-1", headers=auth_header(clinician_user),
                             files=[("files", ("a.pdf", _three_page_pdf(), "application/pdf"))])
    assert resp.status_code == 422 and not fake_store


# ---------------------------------------------------------------- authentication
async def test_token_for_nonexistent_user_is_401(client, fake_store, enqueued):
    ghost = {"Authorization": f"Bearer {create_token(uuid.uuid4(), 'clinician', 'access')}"}
    assert (await _post(client, ghost)).status_code == 401


async def test_role_comes_from_database_not_from_token(client, viewer_user, fake_store, enqueued):
    forged = {"Authorization": f"Bearer {create_token(viewer_user.id, 'admin', 'access')}"}  # token claims admin
    assert (await _post(client, forged)).status_code == 403


async def test_refresh_token_is_read_from_body_not_url(client, clinician_user):
    refresh = create_token(clinician_user.id, "clinician", "refresh")
    assert (await client.post(f"/api/v1/auth/refresh?refresh_token={refresh}")).status_code == 422
    ok = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh})
    assert ok.status_code == 200 and "access_token" in ok.json()


# ---------------------------------------------------------------- configuration guard
def _prod(**kw):
    base = dict(  # noqa: C408
        environment="production", jwt_secret_key="kR9vX2mQ7pL4wZ8nB3tY6uF1cH5jG0sD-aE", s3_access_key="AKIA-not-a-dev-default",
        s3_secret_key="prod-secret-value", database_url="postgresql+asyncpg://u:strongpw@db:5432/x",
        patient_token_hmac_key="pT8kM3xN9vQ2wL5zR7yF4cH1jG6sD0bE-uA",
    )
    base.update(kw)
    return Settings(_env_file=None, **base)


def test_production_rejects_default_or_weak_secrets_without_echoing_them():
    _prod()  # a fully-specified production config is accepted
    for bad in (
        {"jwt_secret_key": "CHANGE_ME_IN_PRODUCTION_ONLY_DEV_DEFAULT"},
        {"jwt_secret_key": "short"},
        {"s3_access_key": "minio_dev_access_key"},
        {"database_url": "postgresql+asyncpg://ecg_app:ecg_app_dev_password@db:5432/x"},
        {"clinical_predictions_enabled": True},
    ):
        with pytest.raises(ValueError) as exc:
            _prod(**bad)
        assert "Refusing to start" in str(exc.value)
        for v in bad.values():
            assert not (isinstance(v, str) and len(v) > 8 and v in str(exc.value))  # secret values never echoed


def test_dev_defaults_still_work_in_dev():
    assert Settings(_env_file=None, environment="dev").clinical_predictions_enabled is False
