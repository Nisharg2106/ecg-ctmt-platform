"""Phase 13B Milestone 2 tests: Study Visit APIs, RBAC, origin guards, HMAC policy, and cutoff locking."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.security import create_token, hash_password
from app.main import app
from app.models import Base
from app.models.base import get_db
from app.models.audit_and_registry import AuditLog
from app.models.enums import DataOrigin, SourceFormat, UserRole
from app.models.study_adjudication import StudyVisitUpload
from app.models.uploads import Upload
from app.models.users import User
from app.services.study_adjudication_service import _resolve_hmac_key, compute_patient_group_token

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


# ---- Pure unit tests (no DB required) ----


def test_patient_token_hmac_key_required_outside_dev(monkeypatch):
    valid_jwt = "X9kQ2mP7vR4nL8wZ1cT6yB3jF5hD0sA9"
    valid_hmac = "A1bC2dE3fG4hI5jK6lM7nO8pQ9rS0tU1"
    valid_db = "postgresql+asyncpg://ecg_app:StrongProdPass99!@db.internal:5432/ecg"

    with pytest.raises(ValueError, match="PATIENT_TOKEN_HMAC_KEY"):
        Settings(
            environment="production",
            jwt_secret_key=valid_jwt,
            s3_access_key="prod-access-99",
            s3_secret_key="prod-secret-99",
            database_url=valid_db,
            patient_token_hmac_key=None,
        )

    with pytest.raises(ValueError, match="PATIENT_TOKEN_HMAC_KEY"):
        Settings(
            environment="staging",
            jwt_secret_key=valid_jwt,
            s3_access_key="prod-access-99",
            s3_secret_key="prod-secret-99",
            database_url=valid_db,
            patient_token_hmac_key="dev_placeholder_secret_not_allowed_here",
        )

    prod_settings = Settings(
        environment="production",
        jwt_secret_key=valid_jwt,
        s3_access_key="prod-access-99",
        s3_secret_key="prod-secret-99",
        database_url=valid_db,
        patient_token_hmac_key=valid_hmac,
    )
    assert prod_settings.clinical_predictions_enabled is False

    monkeypatch.setattr(
        "app.services.study_adjudication_service.get_settings",
        lambda: Settings.model_construct(environment="production", patient_token_hmac_key=None),
    )
    with pytest.raises(RuntimeError, match="PATIENT_TOKEN_HMAC_KEY"):
        _resolve_hmac_key()


def test_compute_patient_group_token_deterministic_and_opaque(monkeypatch):
    monkeypatch.setattr(
        "app.services.study_adjudication_service.get_settings",
        lambda: Settings.model_construct(
            environment="dev",
            patient_token_hmac_key="K9mP2xR7vL4nQ8wZ1cT6yB3jF5hD0sA9",
        ),
    )
    t1 = compute_patient_group_token(" hosp-001 ")
    t2 = compute_patient_group_token("HOSP-001")
    t3 = compute_patient_group_token("HOSP-002")
    assert t1 == t2
    assert t1 != t3
    assert len(t1) == 64
    assert "HOSP" not in t1.upper()


# ---- PostgreSQL + FastAPI integration tests ----


@pytest_asyncio.fixture()
async def m2_env():
    if not _pg_reachable():
        pytest.skip("PostgreSQL not reachable")

    engine = create_async_engine(PG_TEST_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: sc.execute(text("CREATE EXTENSION IF NOT EXISTS vector")))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest.mark.asyncio
async def test_study_visit_rbac_origin_linkage_cutoff_and_audit(m2_env):
    factory = m2_env
    async with factory() as s:
        clinician = User(
            id=uuid.uuid4(),
            role=UserRole.clinician,
            auth_provider_id="m2-clinician@test.local",
            hashed_password=hash_password("x"),
        )
        admin = User(
            id=uuid.uuid4(),
            role=UserRole.admin,
            auth_provider_id="m2-admin@test.local",
            hashed_password=hash_password("x"),
        )
        viewer = User(
            id=uuid.uuid4(),
            role=UserRole.viewer,
            auth_provider_id="m2-viewer@test.local",
            hashed_password=hash_password("x"),
        )
        s.add_all([clinician, admin, viewer])
        await s.flush()

        def mk_upload(ref: str, origin: str) -> Upload:
            u = Upload(
                id=uuid.uuid4(),
                hospital_reference_key=ref,
                source_format=SourceFormat.pdf,
                storage_uri=f"s3://b/{ref}.pdf",
                uploaded_by=clinician.id,
                data_origin=origin,
            )
            s.add(u)
            return u

        u_real_ecg = mk_upload("SECRET-PAT-001", DataOrigin.real_clinical.value)
        u_real_ctmt = mk_upload("SECRET-PAT-001", DataOrigin.real_clinical.value)
        u_real_ctmt_v2 = mk_upload("SECRET-PAT-001", DataOrigin.real_clinical.value)
        u_other_pat = mk_upload("SECRET-PAT-002", DataOrigin.real_clinical.value)
        u_syn = mk_upload("SECRET-PAT-001", DataOrigin.synthetic.value)
        u_pub = mk_upload("SECRET-PAT-001", DataOrigin.public_research.value)
        u_unk = mk_upload("SECRET-PAT-001", DataOrigin.unknown.value)
        await s.commit()

    clin_hdr = {"Authorization": f"Bearer {create_token(clinician.id, 'clinician')}"}
    admin_hdr = {"Authorization": f"Bearer {create_token(admin.id, 'admin')}"}
    view_hdr = {"Authorization": f"Bearer {create_token(viewer.id, 'viewer')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Unauthenticated and viewer rejected
        r_unauth = await client.post("/api/v1/study-visits", json={"hospital_reference_key": "SECRET-PAT-001"})
        assert r_unauth.status_code == 401
        r_view = await client.post(
            "/api/v1/study-visits",
            headers=view_hdr,
            json={"hospital_reference_key": "SECRET-PAT-001"},
        )
        assert r_view.status_code == 403

        # 2. Reject synthetic, public_research, unknown, and mixed-origin uploads
        for bad_u in (u_syn, u_pub, u_unk):
            r_bad = await client.post(
                "/api/v1/study-visits",
                headers=clin_hdr,
                json={
                    "uploads": [
                        {"upload_id": str(bad_u.id), "modality_role": "ecg", "linkage_source": "test_manifest"}
                    ]
                },
            )
            assert r_bad.status_code == 422

        r_mixed_origin = await client.post(
            "/api/v1/study-visits",
            headers=clin_hdr,
            json={
                "uploads": [
                    {"upload_id": str(u_real_ecg.id), "modality_role": "ecg", "linkage_source": "test_manifest"},
                    {"upload_id": str(u_syn.id), "modality_role": "ctmt", "linkage_source": "test_manifest"},
                ]
            },
        )
        assert r_mixed_origin.status_code == 422

        # 3. Create visit with real_clinical ECG upload
        r_create = await client.post(
            "/api/v1/study-visits",
            headers=clin_hdr,
            json={
                "uploads": [
                    {"upload_id": str(u_real_ecg.id), "modality_role": "ecg", "linkage_source": "test_manifest"}
                ]
            },
        )
        assert r_create.status_code == 201, r_create.text
        v_data = r_create.json()
        sv_id = v_data["study_visit_id"]
        assert sv_id.startswith("SV_")
        assert "SECRET-PAT-001" not in r_create.text
        assert len(v_data["links"]) == 1

        # 4. Viewer cannot read visit
        assert (await client.get(f"/api/v1/study-visits/{sv_id}", headers=view_hdr)).status_code == 403

        # 5. Reject linking a different patient's upload or conflicting active upload
        r_diff_pat = await client.post(
            f"/api/v1/study-visits/{sv_id}/links",
            headers=admin_hdr,
            json={"upload_id": str(u_other_pat.id), "modality_role": "ctmt", "linkage_source": "test_manifest"},
        )
        assert r_diff_pat.status_code == 422

        r_dup = await client.post(
            f"/api/v1/study-visits/{sv_id}/links",
            headers=admin_hdr,
            json={"upload_id": str(u_real_ecg.id), "modality_role": "ecg", "linkage_source": "test_manifest"},
        )
        assert r_dup.status_code == 409

        # 6. Link CTMT upload, deactivate it with reason, and link replacement CTMT upload
        r_link1 = await client.post(
            f"/api/v1/study-visits/{sv_id}/links",
            headers=admin_hdr,
            json={"upload_id": str(u_real_ctmt.id), "modality_role": "ctmt", "linkage_source": "test_manifest"},
        )
        assert r_link1.status_code == 201
        link1_id = r_link1.json()["id"]

        r_deact = await client.post(
            f"/api/v1/study-visits/{sv_id}/links/{link1_id}/deactivate",
            headers=admin_hdr,
            json={"deactivation_reason": "Wrong scan date linked initially"},
        )
        assert r_deact.status_code == 200
        assert r_deact.json()["is_active"] is False

        r_link2 = await client.post(
            f"/api/v1/study-visits/{sv_id}/links",
            headers=clin_hdr,
            json={"upload_id": str(u_real_ctmt_v2.id), "modality_role": "ctmt", "linkage_source": "test_manifest"},
        )
        assert r_link2.status_code == 201
        link2_id = r_link2.json()["id"]

        # 7. Lock prediction cutoff
        future_ts = (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat()
        r_cutoff = await client.post(
            f"/api/v1/study-visits/{sv_id}/cutoff",
            headers=clin_hdr,
            json={"verification_completed_at": future_ts, "earliest_eligible_prediction_time": future_ts},
        )
        assert r_cutoff.status_code == 200
        assert r_cutoff.json()["earliest_eligible_prediction_time"] is not None

        # 8. Locked visit rejects relocking, new links, and deactivation
        assert (
            await client.post(
                f"/api/v1/study-visits/{sv_id}/cutoff",
                headers=clin_hdr,
                json={"verification_completed_at": future_ts},
            )
        ).status_code == 409
        assert (
            await client.post(
                f"/api/v1/study-visits/{sv_id}/links",
                headers=clin_hdr,
                json={"upload_id": str(u_real_ctmt.id), "modality_role": "ctmt", "linkage_source": "test_manifest"},
            )
        ).status_code == 409
        assert (
            await client.post(
                f"/api/v1/study-visits/{sv_id}/links/{link2_id}/deactivate",
                headers=clin_hdr,
                json={"deactivation_reason": "Attempt after lock"},
            )
        ).status_code == 409

    # 9. Verify audit trail and preserved deactivated link row
    async with factory() as s:
        audits = (
            await s.execute(
                select(AuditLog).where(AuditLog.resource_id == sv_id).order_by(AuditLog.timestamp.asc())
            )
        ).scalars().all()
        actions = [a.action for a in audits]
        assert actions == [
            "study_visit.create",
            "study_visit.link_upload",
            "study_visit.deactivate_link",
            "study_visit.link_upload",
            "study_visit.lock_cutoff",
        ]
        for a in audits:
            assert "SECRET-PAT-001" not in str(a.details)

        links_in_db = (
            await s.execute(select(StudyVisitUpload).where(StudyVisitUpload.study_visit_pk == uuid.UUID(v_data["id"])))
        ).scalars().all()
        assert len(links_in_db) == 3  # 1 ECG + 1 deactivated CTMT + 1 active replacement CTMT
