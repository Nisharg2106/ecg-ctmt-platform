"""Tests for DEF-03: approved report export (JSON/PDF), upload history, and approved reports list."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pypdfium2 as pdfium
from httpx import ASGITransport, AsyncClient

from app.core.security import create_token
from app.main import app
from app.models.audit_and_registry import AuditLog
from app.models.base import get_db
from app.models.enums import DraftReportStatus, ReviewAction, UserRole


class _QueryRes:
    def __init__(self, *, scalar=None, scalars_list=None, rows=None):
        self._scalar = scalar
        self._scalars_list = scalars_list or []
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._scalar

    def scalar_one(self):
        return self._scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._scalars_list))

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)
        self.added = []
        self.committed = False

    async def execute(self, _stmt):
        return self._responses.pop(0)

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        return None

    async def commit(self):
        self.committed = True


def _auth(role: str) -> tuple[uuid.UUID, dict[str, str]]:
    uid = uuid.uuid4()
    return uid, {"Authorization": f"Bearer {create_token(uid, role, 'access')}"}


async def test_viewer_and_unauthenticated_blocked_on_history_and_export():
    uid, viewer_headers = _auth("viewer")
    viewer_row = SimpleNamespace(id=uid, role=UserRole.viewer)

    async def _override_viewer():
        yield _FakeSession([_QueryRes(scalar=viewer_row)])

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            assert (await ac.get("/api/v1/uploads")).status_code == 401
            assert (await ac.get("/api/v1/draft-reports")).status_code == 401
            assert (await ac.get(f"/api/v1/draft-reports/{uuid.uuid4()}/export")).status_code == 401

        app.dependency_overrides[get_db] = _override_viewer
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            assert (await ac.get("/api/v1/uploads", headers=viewer_headers)).status_code == 403
            assert (
                await ac.post(
                    "/api/v1/uploads",
                    data={"hospital_reference_key": "REF-VIEWER"},
                    files=[("files", ("a.pdf", b"%PDF-1.4\n", "application/pdf"))],
                    headers=viewer_headers,
                )
            ).status_code == 403
            assert (await ac.get(f"/api/v1/uploads/{uuid.uuid4()}", headers=viewer_headers)).status_code == 403
            assert (await ac.get("/api/v1/draft-reports", headers=viewer_headers)).status_code == 403
            assert (await ac.get(f"/api/v1/draft-reports/{uuid.uuid4()}/export", headers=viewer_headers)).status_code == 403
    finally:
        app.dependency_overrides.clear()


async def test_export_rejects_unapproved_draft_with_409_and_missing_with_404():
    uid, headers = _auth("clinician")
    clinician_row = SimpleNamespace(id=uid, role=UserRole.clinician)
    draft_id = uuid.uuid4()

    try:
        # Pending/rejected draft -> 409 Conflict
        sess_409 = _FakeSession([
            _QueryRes(scalar=clinician_row),
            _QueryRes(scalar=None),       # approved filter returns None
            _QueryRes(scalar=draft_id),   # exists check finds row
        ])

        async def _override_409():
            yield sess_409

        app.dependency_overrides[get_db] = _override_409
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(f"/api/v1/draft-reports/{draft_id}/export?format=json", headers=headers)
        assert resp.status_code == 409
        assert sess_409.added == []

        # Missing draft -> 404 Not Found
        sess_404 = _FakeSession([
            _QueryRes(scalar=clinician_row),
            _QueryRes(scalar=None),
            _QueryRes(scalar=None),
        ])

        async def _override_404():
            yield sess_404

        app.dependency_overrides[get_db] = _override_404
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(f"/api/v1/draft-reports/{draft_id}/export?format=pdf", headers=headers)
        assert resp.status_code == 404
    finally:
        app.dependency_overrides.clear()


async def test_export_json_and_pdf_preserve_approved_snapshot_and_audit_log():
    now = datetime.now(timezone.utc)
    uid, headers = _auth("clinician")
    clinician_row = SimpleNamespace(id=uid, role=UserRole.clinician)
    upload_id = uuid.uuid4()
    job_id = uuid.uuid4()
    page_id = uuid.uuid4()
    b_id = uuid.uuid4()
    c_id = uuid.uuid4()
    draft_id = uuid.uuid4()

    draft_row = SimpleNamespace(
        id=draft_id,
        upload_id=upload_id,
        status=DraftReportStatus.edited_and_approved,
        narrative_text="Approved clinician-edited summary.",
        clinician_edits={"edited_text": "Approved clinician-edited summary."},
        requires_manual_review=False,
        extraction_snapshot_id="snap_abc123",
        stage_b_extraction_ids=[str(b_id)],
        stage_c_extraction_ids=[str(c_id)],
        created_at=now,
        approved_by=uid,
        approved_at=now,
    )
    upload_row = SimpleNamespace(id=upload_id, hospital_reference_key="REF-EXP-01")
    action_row = SimpleNamespace(
        action=ReviewAction.edit_and_approve,
        reviewer_id=uid,
        timestamp=now,
        comment="Verified against source pages.",
    )
    job_row = SimpleNamespace(id=job_id, upload_id=upload_id, file_index=0)
    page_row = SimpleNamespace(
        id=page_id, job_id=job_id, page_number=1, text_source="embedded",
        printed_ecg={"heart_rate_bpm": 74.0, "qtc_ms": 410.0},
    )
    b_row = SimpleNamespace(
        id=b_id, page_index=0, pdf_manifest_page_id=page_id,
        layout_type="3x4_plus_rhythm", calibration_state="calibrated",
        paper_speed_mm_s=25.0, voltage_gain_mm_mv=10.0, extraction_status="extracted",
    )
    lead_row = SimpleNamespace(
        extraction_id=b_id, lead_name="II", status="SUCCESS", is_calibrated=True,
        sampling_rate_hz=500.0, duration_s=10.0, signal_quality_snr=24.5,
        source_page_box={"x0": 0.1, "y0": 0.2, "x1": 0.8, "y1": 0.4},
    )
    c_row = SimpleNamespace(
        id=c_id, template_name="rms_vega_201",
        extraction_methods_used=["embedded_text"], extraction_status="extracted",
    )
    meas_row = SimpleNamespace(
        extraction_id=c_id, scope="summary", phase="", field_name="max_hr",
        value_text="158", numeric_value=158.0, systolic=None, diastolic=None,
        unit="bpm", status="extracted", source_page=2,
        source_region=[0.12, 0.22, 0.45, 0.28], extraction_method="embedded_text",
    )

    def _make_session():
        return _FakeSession([
            _QueryRes(scalar=clinician_row),
            _QueryRes(scalar=draft_row),
            _QueryRes(scalar=upload_row),
            _QueryRes(scalars_list=[action_row]),
            _QueryRes(scalars_list=[job_row]),
            _QueryRes(scalars_list=[page_row]),
            _QueryRes(scalars_list=[b_row]),
            _QueryRes(scalars_list=[lead_row]),
            _QueryRes(scalars_list=[c_row]),
            _QueryRes(scalars_list=[meas_row]),
        ])

    try:
        sess_json = _make_session()
        app.dependency_overrides[get_db] = lambda: sess_json
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_json = await ac.get(f"/api/v1/draft-reports/{draft_id}/export?format=json", headers=headers)
        assert r_json.status_code == 200
        assert r_json.headers["content-disposition"] == f'attachment; filename="report-{draft_id}.json"'
        assert r_json.headers["cache-control"] == "private, no-store"
        body = r_json.json()
        assert body["status"] == "edited_and_approved"
        assert body["narrative_text"] == "Approved clinician-edited summary."
        assert body["extraction_snapshot_id"] == "snap_abc123"
        assert body["clinical_predictions_enabled"] is False
        assert body["printed_ecg_pages"][0]["fields"]["heart_rate_bpm"] == 74.0
        assert body["ecg_extractions"][0]["leads"][0]["lead_name"] == "II"
        assert body["ctmt_extractions"][0]["measurements"][0]["source_region"] == [0.12, 0.22, 0.45, 0.28]
        assert sess_json.committed is True
        assert any(isinstance(o, AuditLog) and o.action == "draft_report.exported" for o in sess_json.added)

        sess_pdf = _make_session()
        app.dependency_overrides[get_db] = lambda: sess_pdf
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_pdf = await ac.get(f"/api/v1/draft-reports/{draft_id}/export?format=pdf", headers=headers)
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-type"] == "application/pdf"
        assert r_pdf.headers["content-disposition"] == f'attachment; filename="report-{draft_id}.pdf"'
        pdf_doc = pdfium.PdfDocument(r_pdf.content)
        assert len(pdf_doc) >= 1
        pdf_doc.close()
        assert sess_pdf.committed is True
    finally:
        app.dependency_overrides.clear()


async def test_export_handles_legacy_record_without_snapshot_ids():
    now = datetime.now(timezone.utc)
    uid, headers = _auth("admin")
    admin_row = SimpleNamespace(id=uid, role=UserRole.admin)
    upload_id = uuid.uuid4()
    draft_id = uuid.uuid4()

    legacy_draft = SimpleNamespace(
        id=draft_id,
        upload_id=upload_id,
        status=DraftReportStatus.approved,
        narrative_text="Legacy approved narrative.",
        clinician_edits=None,
        requires_manual_review=False,
        extraction_snapshot_id=None,
        stage_b_extraction_ids=[],
        stage_c_extraction_ids=[],
        created_at=now,
        approved_by=uid,
        approved_at=now,
    )
    upload_row = SimpleNamespace(id=upload_id, hospital_reference_key="LEGACY-01")

    sess = _FakeSession([
        _QueryRes(scalar=admin_row),
        _QueryRes(scalar=legacy_draft),
        _QueryRes(scalar=upload_row),
        _QueryRes(scalars_list=[]),
        _QueryRes(scalars_list=[]),
    ])

    try:
        app.dependency_overrides[get_db] = lambda: sess
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(f"/api/v1/draft-reports/{draft_id}/export?format=json", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["extraction_snapshot_id"] is None
        assert data["ecg_extractions"] == []
        assert data["ctmt_extractions"] == []
    finally:
        app.dependency_overrides.clear()


async def test_upload_history_and_approved_reports_list_endpoints():
    now = datetime.now(timezone.utc)
    uid, headers = _auth("clinician")
    clinician_row = SimpleNamespace(id=uid, role=UserRole.clinician)
    upload_id = uuid.uuid4()
    draft_id = uuid.uuid4()

    upload_row = SimpleNamespace(
        id=upload_id, hospital_reference_key="REF-HIST-1",
        source_format="pdf", data_origin="synthetic", uploaded_at=now, uploaded_by=uid,
    )
    draft_row = SimpleNamespace(
        id=draft_id, upload_id=upload_id, status=DraftReportStatus.approved,
        requires_manual_review=False, extraction_snapshot_id="snap_1",
        created_at=now, approved_by=uid, approved_at=now,
    )

    try:
        sess_uploads = _FakeSession([
            _QueryRes(scalar=clinician_row),
            _QueryRes(scalar=1),
            _QueryRes(scalars_list=[upload_row]),
            _QueryRes(scalars_list=[draft_row]),
        ])
        app.dependency_overrides[get_db] = lambda: sess_uploads
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_up = await ac.get("/api/v1/uploads?limit=10&offset=0", headers=headers)
        assert r_up.status_code == 200
        assert r_up.json()["total"] == 1
        assert r_up.json()["items"][0]["hospital_reference_key"] == "REF-HIST-1"
        assert r_up.json()["items"][0]["draft_status"] == "approved"

        sess_reports = _FakeSession([
            _QueryRes(scalar=clinician_row),
            _QueryRes(scalar=1),
            _QueryRes(rows=[(draft_row, "REF-HIST-1")]),
        ])
        app.dependency_overrides[get_db] = lambda: sess_reports
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_rep = await ac.get("/api/v1/draft-reports?status=all_approved", headers=headers)
        assert r_rep.status_code == 200
        assert r_rep.json()["total"] == 1
        assert r_rep.json()["items"][0]["draft_report_id"] == str(draft_id)
        assert r_rep.json()["items"][0]["clinical_predictions_enabled"] is False
    finally:
        app.dependency_overrides.clear()
