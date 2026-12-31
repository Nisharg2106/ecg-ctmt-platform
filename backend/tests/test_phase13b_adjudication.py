"""Phase 13B Milestone 3 tests: blinded adjudication queue, COI, dual review, consensus, and inventory."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.security import create_token, hash_password
from app.main import app
from app.models import Base
from app.models.audit_and_registry import AuditLog
from app.models.base import get_db
from app.models.enums import (
    DataOrigin,
    DraftReportStatus,
    PdfExtractionStatus,
    PdfPageType,
    PdfProcessingStatus,
    PdfReviewStatus,
    SourceFormat,
    UserRole,
)
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
)
from app.models.study_adjudication import ClinicalAdjudication
from app.models.uploads import Upload
from app.models.users import User
from app.services.dataset_inventory import REQUIRED_CTMT_SUMMARY_FIELDS, build_dataset_inventory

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
async def m3_env():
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
async def test_blinded_adjudication_coi_dual_review_consensus_and_inventory(m3_env):
    factory = m3_env
    t_base = datetime.now(timezone.utc) - timedelta(hours=2)

    async with factory() as s:
        u_linker = User(id=uuid.uuid4(), role=UserRole.clinician, auth_provider_id="m3-linker@t.local", hashed_password=hash_password("x"))
        u_approver = User(id=uuid.uuid4(), role=UserRole.clinician, auth_provider_id="m3-approver@t.local", hashed_password=hash_password("x"))
        u_rev1 = User(id=uuid.uuid4(), role=UserRole.clinician, auth_provider_id="m3-rev1@t.local", hashed_password=hash_password("x"))
        u_rev2 = User(id=uuid.uuid4(), role=UserRole.clinician, auth_provider_id="m3-rev2@t.local", hashed_password=hash_password("x"))
        u_rev3 = User(id=uuid.uuid4(), role=UserRole.clinician, auth_provider_id="m3-rev3@t.local", hashed_password=hash_password("x"))
        u_admin = User(id=uuid.uuid4(), role=UserRole.admin, auth_provider_id="m3-admin@t.local", hashed_password=hash_password("x"))
        u_viewer = User(id=uuid.uuid4(), role=UserRole.viewer, auth_provider_id="m3-viewer@t.local", hashed_password=hash_password("x"))
        s.add_all([u_linker, u_approver, u_rev1, u_rev2, u_rev3, u_admin, u_viewer])
        await s.flush()

        async def seed_real_upload(ref: str, *, ext_ts: datetime) -> Upload:
            up = Upload(
                id=uuid.uuid4(),
                hospital_reference_key=ref,
                source_format=SourceFormat.pdf,
                storage_uri=f"s3://b/{ref}.pdf",
                uploaded_by=u_linker.id,
                data_origin=DataOrigin.real_clinical.value,
            )
            s.add(up)
            await s.flush()
            job = PdfProcessingJob(
                id=uuid.uuid4(), upload_id=up.id, file_index=0,
                source_storage_uri=f"s3://b/{ref}.pdf", status=PdfProcessingStatus.completed,
            )
            s.add(job)
            await s.flush()
            pg_b = PdfManifestPage(
                id=uuid.uuid4(), job_id=job.id, page_number=1, page_type=PdfPageType.ecg,
                text_source="pdf_text", rule_score=0.9,
                extraction_status=PdfExtractionStatus.extracted, review_status=PdfReviewStatus.not_required,
            )
            pg_c = PdfManifestPage(
                id=uuid.uuid4(), job_id=job.id, page_number=2, page_type=PdfPageType.ctmt,
                text_source="pdf_text", rule_score=0.9,
                extraction_status=PdfExtractionStatus.extracted, review_status=PdfReviewStatus.not_required,
            )
            s.add_all([pg_b, pg_c])
            await s.flush()
            ext_b = StageBEcgExtraction(
                id=uuid.uuid4(), upload_id=up.id, job_id=job.id, pdf_manifest_page_id=pg_b.id,
                source_sha256="a" * 64, page_index=0, extractor_version="stage_b_v1",
                layout_type="12x1", calibration_state="DETECTED", extraction_status="extracted",
                review_required=False, is_current=True, created_at=ext_ts,
            )
            ext_c = StageCCtmtExtraction(
                id=uuid.uuid4(), upload_id=up.id, job_id=job.id, template_name="alpha",
                extractor_version="stage_c_alpha_v1", extraction_methods_used=["embedded_text"],
                extraction_status="extracted", review_required=False, is_current=True, created_at=ext_ts,
            )
            s.add_all([ext_b, ext_c])
            await s.flush()
            s.add(
                StageBEcgLead(
                    id=uuid.uuid4(), extraction_id=ext_b.id, lead_name="II", status="SUCCESS",
                    is_calibrated=True, sampling_rate_hz=150.0, duration_s=10.0,
                    waveforms_npz_uri="s3://b/w.npz",
                )
            )
            for fname in REQUIRED_CTMT_SUMMARY_FIELDS:
                s.add(
                    StageCCtmtMeasurement(
                        id=uuid.uuid4(), extraction_id=ext_c.id, job_id=job.id, scope="summary",
                        phase="", field_name=fname, value_text="100", numeric_value=100.0,
                        extraction_method="embedded_text", status="extracted",
                    )
                )
            s.add(
                DraftReport(
                    id=uuid.uuid4(),
                    upload_id=up.id,
                    narrative_text="SECRET_DRAFT_NARRATIVE_MUST_NOT_LEAK",
                    status=DraftReportStatus.approved,
                    approved_by=u_approver.id,
                    approved_at=t_base,
                )
            )
            return up

        # Visit A: pre-cutoff extractions (eligible for modeling once adjudicated)
        up_a = await seed_real_upload("SECRET-M3-PAT-A", ext_ts=t_base)
        # Visit B: post-cutoff extractions (adjudicated, but excluded from modeling due to late extraction)
        up_b = await seed_real_upload("SECRET-M3-PAT-B", ext_ts=datetime.now(timezone.utc) + timedelta(minutes=10))
        await s.commit()

    def hdr(u: User) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_token(u.id, u.role.value)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Create and lock Visit A and Visit B via u_linker
        sv_a = (
            await client.post(
                "/api/v1/study-visits",
                headers=hdr(u_linker),
                json={"uploads": [{"upload_id": str(up_a.id), "modality_role": "paired_bundle", "linkage_source": "manifest"}]},
            )
        ).json()["study_visit_id"]
        sv_b = (
            await client.post(
                "/api/v1/study-visits",
                headers=hdr(u_linker),
                json={"uploads": [{"upload_id": str(up_b.id), "modality_role": "paired_bundle", "linkage_source": "manifest"}]},
            )
        ).json()["study_visit_id"]

        cutoff_ts = (datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat()
        assert (await client.post(f"/api/v1/study-visits/{sv_a}/cutoff", headers=hdr(u_linker), json={"verification_completed_at": cutoff_ts})).status_code == 200
        assert (await client.post(f"/api/v1/study-visits/{sv_b}/cutoff", headers=hdr(u_linker), json={"verification_completed_at": cutoff_ts})).status_code == 200

        # 1. RBAC: viewer & admin cannot access adjudication queue or submit
        assert (await client.get("/api/v1/adjudication/queue", headers=hdr(u_viewer))).status_code == 403
        assert (await client.get("/api/v1/adjudication/queue", headers=hdr(u_admin))).status_code == 403

        # 2. COI: linker/creator and DraftReport approver see empty queue and get 403 on submit
        assert (await client.get("/api/v1/adjudication/queue", headers=hdr(u_linker))).json() == []
        assert (await client.get("/api/v1/adjudication/queue", headers=hdr(u_approver))).json() == []

        payload_pos = {
            "target_name": "post_test_ischemia_v1",
            "review_status": "submitted",
            "proposed_outcome": "positive",
            "outcome_provenance": "coronary_angiography",
            "evidence_reference_id": "ANGIO-001",
            "criteria_version": "criteria_v1",
        }
        assert (await client.post(f"/api/v1/study-visits/{sv_a}/adjudicate", headers=hdr(u_linker), json=payload_pos)).status_code == 403
        assert (await client.post(f"/api/v1/study-visits/{sv_a}/adjudicate", headers=hdr(u_approver), json=payload_pos)).status_code == 403

        # 3. Extra unblinding fields rejected (422), and invalid workflow/outcome pairs rejected (422)
        assert (
            await client.post(
                f"/api/v1/study-visits/{sv_a}/adjudicate",
                headers=hdr(u_rev1),
                json={**payload_pos, "blinded_to_model_outputs": False},
            )
        ).status_code == 422
        assert (
            await client.post(
                f"/api/v1/study-visits/{sv_a}/adjudicate",
                headers=hdr(u_rev1),
                json={**payload_pos, "review_status": "insufficient_evidence"},
            )
        ).status_code == 422

        # 4. Blinded queue for u_rev1 omits DraftReport text and patient keys
        q1 = await client.get("/api/v1/adjudication/queue", headers=hdr(u_rev1))
        assert q1.status_code == 200
        assert "SECRET_DRAFT_NARRATIVE" not in q1.text
        assert "SECRET-M3-PAT" not in q1.text
        assert len(q1.json()) == 2

        # 5. Visit A: Dual concordant review (rev1=positive -> pending; rev2=positive -> completed)
        r_a1 = await client.post(f"/api/v1/study-visits/{sv_a}/adjudicate", headers=hdr(u_rev1), json=payload_pos)
        assert r_a1.status_code == 200
        assert r_a1.json()["adjudication"]["workflow_status"] == "pending"
        assert r_a1.json()["adjudication"]["clinical_outcome"] is None

        # Duplicate vote by same reviewer blocked
        assert (await client.post(f"/api/v1/study-visits/{sv_a}/adjudicate", headers=hdr(u_rev1), json=payload_pos)).status_code == 409

        r_a2 = await client.post(f"/api/v1/study-visits/{sv_a}/adjudicate", headers=hdr(u_rev2), json=payload_pos)
        assert r_a2.status_code == 200
        assert r_a2.json()["adjudication"]["workflow_status"] == "completed"
        assert r_a2.json()["adjudication"]["clinical_outcome"] == "positive"
        assert r_a2.json()["adjudication"]["resolution_method"] == "dual_concordant"
        assert r_a2.json()["adjudication"]["conflict_detected"] is False

        # 6. Visit B: Discordant review (rev1=positive, rev2=negative -> conflict pending -> rev3 consensus_tiebreak=negative)
        payload_neg = {**payload_pos, "proposed_outcome": "negative", "evidence_reference_id": "ANGIO-002"}
        assert (await client.post(f"/api/v1/study-visits/{sv_b}/adjudicate", headers=hdr(u_rev1), json=payload_pos)).status_code == 200
        r_b2 = await client.post(f"/api/v1/study-visits/{sv_b}/adjudicate", headers=hdr(u_rev2), json=payload_neg)
        assert r_b2.status_code == 200
        assert r_b2.json()["adjudication"]["workflow_status"] == "pending"
        assert r_b2.json()["adjudication"]["clinical_outcome"] is None
        assert r_b2.json()["adjudication"]["conflict_detected"] is True

        # Queue for rev3 shows sv_b as consensus_tiebreak
        q3 = (await client.get("/api/v1/adjudication/queue", headers=hdr(u_rev3))).json()
        assert len(q3) == 1 and q3[0]["study_visit_id"] == sv_b and q3[0]["eligible_review_role"] == "consensus_tiebreak"

        r_b3 = await client.post(f"/api/v1/study-visits/{sv_b}/adjudicate", headers=hdr(u_rev3), json=payload_neg)
        assert r_b3.status_code == 200
        assert r_b3.json()["adjudication"]["workflow_status"] == "completed"
        assert r_b3.json()["adjudication"]["clinical_outcome"] == "negative"
        assert r_b3.json()["adjudication"]["resolution_method"] == "consensus_tiebreak"
        assert r_b3.json()["adjudication"]["conflict_detected"] is True

    # 7. Verify superseded history, audit_log, and dataset_inventory integration
    async with factory() as s:
        adj_a = (
            await s.execute(
                select(ClinicalAdjudication).where(
                    ClinicalAdjudication.study_visit_pk == select(ClinicalAdjudication.study_visit_pk).where(ClinicalAdjudication.id == uuid.UUID(r_a2.json()["adjudication"]["id"])).scalar_subquery()
                )
            )
        ).scalars().all()
        assert len(adj_a) == 2
        assert sum(1 for x in adj_a if x.is_current) == 1

        audits = (
            await s.execute(select(AuditLog).where(AuditLog.action == "adjudication.review_submitted"))
        ).scalars().all()
        assert len(audits) == 5

        inv = await build_dataset_inventory(s)
        assert inv["clinical_adjudication"] == {
            "linked_visits": 2,
            "pending": 0,
            "insufficient_evidence": 0,
            "completed_total": 2,
            "outcomes": {"positive": 1, "negative": 1, "indeterminate": 0},
            "modeling_eligible_labeled_visits": 1,  # Only Visit A; Visit B had post-cutoff extractions!
        }
