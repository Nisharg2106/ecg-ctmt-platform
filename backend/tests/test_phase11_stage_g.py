"""Phase 11 Stage G acceptance tests: read-only aggregate dataset inventory."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.security import hash_password
from app.models import Base
from app.models.enums import (
    DraftReportStatus,
    PdfExtractionStatus,
    PdfPageType,
    PdfProcessingStatus,
    PdfReviewStatus,
    SourceFormat,
    UploadDocumentStatus,
    UserRole,
)
from app.models.pdf_manifest import PdfManifestPage, PdfProcessingJob
from app.models.review import DraftReport, ValidatedCase
from app.models.stage_d_extractions import (
    StageBEcgExtraction,
    StageBEcgLead,
    StageCCtmtExtraction,
    StageCCtmtMeasurement,
    StageDExtractionTask,
)
from app.models.uploads import Upload
from app.models.users import User
from app.services.dataset_inventory import build_dataset_inventory, format_inventory_text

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
async def g_env(monkeypatch):
    if not _pg_reachable():
        pytest.skip("PostgreSQL not reachable")

    engine = create_async_engine(PG_TEST_URL)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: sc.execute(text("CREATE EXTENSION IF NOT EXISTS vector")))
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    class _FakeSettings(Settings):
        clinical_predictions_enabled: bool = False

    monkeypatch.setattr("app.services.dataset_inventory.get_settings", lambda: _FakeSettings())

    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.mark.asyncio
async def test_stage_g_inventory_counts_pairing_labels_and_redaction(g_env, tmp_path):
    factory = g_env
    seeded_upload_ids: list[str] = []

    async with factory() as s:
        clinician = User(
            id=uuid.uuid4(),
            role=UserRole.clinician,
            auth_provider_id="clinician-stage-g@test.local",
            hashed_password=hash_password("irrelevant"),
        )
        s.add(clinician)
        await s.flush()

        # ---- Visit 1: ECG-only (2 ECG pages: 1 calibrated, 1 uncalibrated + 1 missing lead) ----
        u1 = uuid.uuid4()
        seeded_upload_ids.append(str(u1))
        j1 = uuid.uuid4()
        p1_1, p1_2 = uuid.uuid4(), uuid.uuid4()
        s.add(
            Upload(
                id=u1,
                uploaded_by=clinician.id,
                hospital_reference_key="SECRET-HOSP-REF-001",
                source_format=SourceFormat.pdf,
                storage_uri="s3://secret-bucket/secret_patient_ecg.pdf",
            )
        )
        await s.flush()
        s.add(
            PdfProcessingJob(
                id=j1,
                upload_id=u1,
                file_index=0,
                source_storage_uri="s3://secret-bucket/ecg_1.pdf",
                status=PdfProcessingStatus.completed,
            )
        )
        await s.flush()
        s.add_all(
            [
                PdfManifestPage(
                    id=p1_1,
                    job_id=j1,
                    page_number=1,
                    page_type=PdfPageType.ecg,
                    text_source="pdf_text",
                    rule_score=0.95,
                    extraction_status=PdfExtractionStatus.extracted,
                    review_status=PdfReviewStatus.not_required,
                ),
                PdfManifestPage(
                    id=p1_2,
                    job_id=j1,
                    page_number=2,
                    page_type=PdfPageType.ecg,
                    text_source="ocr",
                    rule_score=0.80,
                    extraction_status=PdfExtractionStatus.extracted,
                    review_status=PdfReviewStatus.required,
                ),
            ]
        )
        await s.flush()

        ext_b1_1, ext_b1_2 = uuid.uuid4(), uuid.uuid4()
        s.add_all(
            [
                StageBEcgExtraction(
                    id=ext_b1_1,
                    upload_id=u1,
                    job_id=j1,
                    pdf_manifest_page_id=p1_1,
                    source_sha256="a" * 64,
                    page_index=0,
                    extractor_version="stage_b_v1",
                    layout_type="3x4_rhythm",
                    calibration_state="DETECTED",
                    extraction_status="completed",
                    is_current=True,
                ),
                StageBEcgExtraction(
                    id=ext_b1_2,
                    upload_id=u1,
                    job_id=j1,
                    pdf_manifest_page_id=p1_2,
                    source_sha256="a" * 64,
                    page_index=1,
                    extractor_version="stage_b_v1",
                    layout_type="3x4_rhythm",
                    calibration_state="UNKNOWN",
                    extraction_status="partial",
                    review_required=True,
                    is_current=True,
                ),
            ]
        )
        await s.flush()
        s.add_all(
            [
                StageBEcgLead(
                    id=uuid.uuid4(),
                    extraction_id=ext_b1_1,
                    lead_name="II",
                    status="SUCCESS",
                    is_calibrated=True,
                    waveforms_npz_uri="s3://secret-bucket/b1_1.npz",
                ),
                StageBEcgLead(
                    id=uuid.uuid4(),
                    extraction_id=ext_b1_2,
                    lead_name="V1",
                    status="UNCALIBRATED",
                    is_calibrated=False,
                    waveforms_npz_uri="s3://secret-bucket/b1_2.npz",
                ),
                StageBEcgLead(
                    id=uuid.uuid4(),
                    extraction_id=ext_b1_2,
                    lead_name="V2",
                    status="MISSING_LEAD",
                    is_calibrated=False,
                    waveforms_npz_uri=None,
                ),
            ]
        )
        s.add(
            DraftReport(
                id=uuid.uuid4(),
                upload_id=u1,
                narrative_text="SECRET_RAW_NARRATIVE_VISIT1",
                status=DraftReportStatus.pending_review,
            )
        )

        # ---- Visit 2: CTMT-only (extracted + missing + not_applicable + ambiguous) ----
        u2 = uuid.uuid4()
        seeded_upload_ids.append(str(u2))
        j2 = uuid.uuid4()
        p2_1 = uuid.uuid4()
        s.add(
            Upload(
                id=u2,
                uploaded_by=clinician.id,
                hospital_reference_key="SECRET-HOSP-REF-002",
                source_format=SourceFormat.pdf,
                storage_uri="s3://secret-bucket/visit2.pdf",
            )
        )
        await s.flush()
        s.add(
            PdfProcessingJob(
                id=j2,
                upload_id=u2,
                file_index=0,
                source_storage_uri="s3://secret-bucket/ctmt_2.pdf",
                status=PdfProcessingStatus.completed,
            )
        )
        await s.flush()
        s.add(
            PdfManifestPage(
                id=p2_1,
                job_id=j2,
                page_number=1,
                page_type=PdfPageType.ctmt,
                text_source="pdf_text",
                rule_score=0.92,
                extraction_status=PdfExtractionStatus.extracted,
                review_status=PdfReviewStatus.not_required,
            )
        )
        await s.flush()
        ext_c2 = uuid.uuid4()
        s.add(
            StageCCtmtExtraction(
                id=ext_c2,
                upload_id=u2,
                job_id=j2,
                template_name="alpha",
                extractor_version="stage_c_alpha_v1",
                extraction_status="partial",
                review_required=True,
                is_current=True,
            )
        )
        await s.flush()
        s.add_all(
            [
                StageCCtmtMeasurement(
                    id=uuid.uuid4(),
                    extraction_id=ext_c2,
                    job_id=j2,
                    scope="summary",
                    phase="",
                    field_name="max_hr",
                    value_text="150",
                    numeric_value=150.0,
                    unit="bpm",
                    source_manifest_page_id=p2_1,
                    source_page=1,
                    original_text="SECRET_OCR_MAX_HR_150",
                    extraction_method="pdf_text",
                    status="extracted",
                ),
                StageCCtmtMeasurement(
                    id=uuid.uuid4(),
                    extraction_id=ext_c2,
                    job_id=j2,
                    scope="summary",
                    phase="",
                    field_name="peak_bp",
                    unit="mmHg",
                    extraction_method="pdf_text",
                    status="missing",
                ),
                StageCCtmtMeasurement(
                    id=uuid.uuid4(),
                    extraction_id=ext_c2,
                    job_id=j2,
                    scope="stage",
                    phase="recovery_1",
                    field_name="speed",
                    value_text="-",
                    unit="mph",
                    source_manifest_page_id=p2_1,
                    source_page=1,
                    original_text="-",
                    extraction_method="pdf_text",
                    status="not_applicable",
                ),
                StageCCtmtMeasurement(
                    id=uuid.uuid4(),
                    extraction_id=ext_c2,
                    job_id=j2,
                    scope="stage",
                    phase="recovery_1",
                    field_name="hr",
                    value_text="118?",
                    unit="bpm",
                    source_manifest_page_id=p2_1,
                    source_page=1,
                    original_text="118?",
                    extraction_method="ocr",
                    status="ambiguous",
                ),
            ]
        )
        s.add(
            DraftReport(
                id=uuid.uuid4(),
                upload_id=u2,
                narrative_text="SECRET_RAW_NARRATIVE_VISIT2",
                status=DraftReportStatus.pending_review,
            )
        )

        # ---- Visit 3: Paired extracted + approved snapshot + RAG finding_labels + post-approval rerun ----
        u3 = uuid.uuid4()
        seeded_upload_ids.append(str(u3))
        j3_ecg, j3_ctmt = uuid.uuid4(), uuid.uuid4()
        p3_ecg, p3_ctmt = uuid.uuid4(), uuid.uuid4()
        s.add(
            Upload(
                id=u3,
                uploaded_by=clinician.id,
                hospital_reference_key="SECRET-HOSP-REF-003",
                source_format=SourceFormat.pdf,
                storage_uri="s3://secret-bucket/visit3.pdf",
            )
        )
        await s.flush()
        s.add_all(
            [
                PdfProcessingJob(
                    id=j3_ecg,
                    upload_id=u3,
                    file_index=0,
                    source_storage_uri="s3://secret-bucket/v3_ecg.pdf",
                    status=PdfProcessingStatus.completed,
                ),
                PdfProcessingJob(
                    id=j3_ctmt,
                    upload_id=u3,
                    file_index=1,
                    source_storage_uri="s3://secret-bucket/v3_ctmt.pdf",
                    status=PdfProcessingStatus.completed,
                ),
            ]
        )
        await s.flush()
        s.add_all(
            [
                PdfManifestPage(
                    id=p3_ecg,
                    job_id=j3_ecg,
                    page_number=1,
                    page_type=PdfPageType.ecg,
                    text_source="pdf_text",
                    rule_score=0.95,
                    extraction_status=PdfExtractionStatus.extracted,
                    review_status=PdfReviewStatus.not_required,
                ),
                PdfManifestPage(
                    id=p3_ctmt,
                    job_id=j3_ctmt,
                    page_number=1,
                    page_type=PdfPageType.ctmt,
                    text_source="pdf_text",
                    rule_score=0.95,
                    extraction_status=PdfExtractionStatus.extracted,
                    review_status=PdfReviewStatus.not_required,
                ),
            ]
        )
        await s.flush()

        ext_b3_old, ext_b3_new = uuid.uuid4(), uuid.uuid4()
        ext_c3 = uuid.uuid4()
        draft3_id = uuid.uuid4()
        s.add(
            DraftReport(
                id=draft3_id,
                upload_id=u3,
                narrative_text="SECRET_RAW_NARRATIVE_VISIT3",
                status=DraftReportStatus.approved,
                extraction_snapshot_id="snap-visit-3",
                stage_b_extraction_ids=[str(ext_b3_old)],
                stage_c_extraction_ids=[str(ext_c3)],
                approved_by=clinician.id,
                approved_at=datetime.now(timezone.utc),
            )
        )
        await s.flush()
        s.add_all(
            [
                StageBEcgExtraction(
                    id=ext_b3_old,
                    upload_id=u3,
                    job_id=j3_ecg,
                    pdf_manifest_page_id=p3_ecg,
                    source_sha256="b" * 64,
                    page_index=0,
                    extractor_version="stage_b_v1",
                    layout_type="3x4_rhythm",
                    calibration_state="DETECTED",
                    extraction_status="completed",
                    is_current=False,
                    locked_by_review_id=draft3_id,
                ),
                StageBEcgExtraction(
                    id=ext_b3_new,
                    upload_id=u3,
                    job_id=j3_ecg,
                    pdf_manifest_page_id=p3_ecg,
                    source_sha256="b" * 64,
                    page_index=0,
                    extractor_version="stage_b_v1",
                    layout_type="3x4_rhythm",
                    calibration_state="DETECTED",
                    extraction_status="completed",
                    is_current=True,
                ),
                StageCCtmtExtraction(
                    id=ext_c3,
                    upload_id=u3,
                    job_id=j3_ctmt,
                    template_name="alpha",
                    extractor_version="stage_c_alpha_v1",
                    extraction_status="completed",
                    is_current=True,
                    locked_by_review_id=draft3_id,
                ),
            ]
        )
        await s.flush()
        s.add(
            StageBEcgLead(
                id=uuid.uuid4(),
                extraction_id=ext_b3_new,
                lead_name="II",
                status="SUCCESS",
                is_calibrated=True,
                waveforms_npz_uri="s3://secret-bucket/b3_new.npz",
            )
        )
        s.add(
            StageCCtmtMeasurement(
                id=uuid.uuid4(),
                extraction_id=ext_c3,
                job_id=j3_ctmt,
                scope="summary",
                phase="",
                field_name="max_hr",
                value_text="162",
                numeric_value=162.0,
                unit="bpm",
                source_manifest_page_id=p3_ctmt,
                source_page=1,
                original_text="Max HR: 162 bpm",
                extraction_method="pdf_text",
                status="extracted",
            )
        )
        s.add(
            ValidatedCase(
                id=uuid.uuid4(),
                source_report_id=draft3_id,
                embedding=[0.0] * 768,
                finding_labels=["normal_sinus"],
            )
        )

        # ---- Visit 4: Paired evidence-only (ECG extracted + CTMT unsupported + 1 uncertain page + 1 pending task) ----
        u4 = uuid.uuid4()
        seeded_upload_ids.append(str(u4))
        j4_ecg, j4_ctmt = uuid.uuid4(), uuid.uuid4()
        p4_ecg, p4_ctmt, p4_unc = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        s.add(
            Upload(
                id=u4,
                uploaded_by=clinician.id,
                hospital_reference_key="SECRET-HOSP-REF-004",
                source_format=SourceFormat.pdf,
                storage_uri="s3://secret-bucket/visit4.pdf",
            )
        )
        await s.flush()
        s.add_all(
            [
                PdfProcessingJob(
                    id=j4_ecg,
                    upload_id=u4,
                    file_index=0,
                    source_storage_uri="s3://secret-bucket/v4_ecg.pdf",
                    status=PdfProcessingStatus.completed,
                ),
                PdfProcessingJob(
                    id=j4_ctmt,
                    upload_id=u4,
                    file_index=1,
                    source_storage_uri="s3://secret-bucket/v4_ctmt.pdf",
                    status=PdfProcessingStatus.completed,
                ),
            ]
        )
        await s.flush()
        s.add_all(
            [
                PdfManifestPage(
                    id=p4_ecg,
                    job_id=j4_ecg,
                    page_number=1,
                    page_type=PdfPageType.ecg,
                    text_source="pdf_text",
                    rule_score=0.95,
                    extraction_status=PdfExtractionStatus.extracted,
                    review_status=PdfReviewStatus.not_required,
                ),
                PdfManifestPage(
                    id=p4_ctmt,
                    job_id=j4_ctmt,
                    page_number=1,
                    page_type=PdfPageType.ctmt,
                    text_source="ocr",
                    rule_score=0.90,
                    extraction_status=PdfExtractionStatus.extracted,
                    review_status=PdfReviewStatus.not_required,
                ),
                PdfManifestPage(
                    id=p4_unc,
                    job_id=j4_ctmt,
                    page_number=2,
                    page_type=PdfPageType.uncertain,
                    text_source="ocr",
                    rule_score=0.40,
                    extraction_status=PdfExtractionStatus.held_for_review,
                    review_status=PdfReviewStatus.required,
                ),
            ]
        )
        await s.flush()
        ext_b4 = uuid.uuid4()
        ext_c4 = uuid.uuid4()
        s.add_all(
            [
                StageBEcgExtraction(
                    id=ext_b4,
                    upload_id=u4,
                    job_id=j4_ecg,
                    pdf_manifest_page_id=p4_ecg,
                    source_sha256="c" * 64,
                    page_index=0,
                    extractor_version="stage_b_v1",
                    layout_type="3x4_rhythm",
                    calibration_state="DETECTED",
                    extraction_status="completed",
                    is_current=True,
                ),
                StageCCtmtExtraction(
                    id=ext_c4,
                    upload_id=u4,
                    job_id=j4_ctmt,
                    template_name="beta",
                    extractor_version="stage_c_alpha_v1",
                    extraction_status="unsupported",
                    review_required=True,
                    is_current=True,
                ),
            ]
        )
        await s.flush()
        s.add(
            StageBEcgLead(
                id=uuid.uuid4(),
                extraction_id=ext_b4,
                lead_name="II",
                status="SUCCESS",
                is_calibrated=True,
                waveforms_npz_uri="s3://secret-bucket/b4.npz",
            )
        )
        s.add(
            StageDExtractionTask(
                id=uuid.uuid4(),
                upload_id=u4,
                job_id=j4_ctmt,
                pdf_manifest_page_id=None,
                stage_kind="stage_c",
                operation_id="op-pending-v4",
                status="pending",
            )
        )
        await s.commit()

    async with factory() as s:
        report = await build_dataset_inventory(s)

    assert report["clinical_predictions_enabled"] is False
    assert report["visits"] == {
        "total": 4,
        "paired_evidence": 2,
        "paired_extracted": 1,
        "ecg_only": 1,
        "ctmt_only": 1,
        "other_or_unclassified": 0,
    }
    assert report["pdfs_and_pages"] == {
        "total_pdf_jobs": 6,
        "ecg_pdfs": 3,
        "ctmt_pdfs": 3,
        "pages_classified": {"ecg": 4, "ctmt": 3, "other": 0},
        "pages_uncertain": 1,
    }
    assert report["ecg_extractions"] == {
        "current_runs": 4,
        "total_runs_including_reruns": 5,
        "pages_with_extracted_traces": 4,
        "pages_with_calibrated_traces": 3,
        "pages_with_uncalibrated_traces": 1,
        "failed_or_unsupported_runs": 0,
        "leads_extracted": 4,
        "leads_calibrated": 3,
        "leads_uncalibrated": 1,
        "leads_missing_or_incomplete": 1,
    }
    assert report["ctmt_extractions"] == {
        "current_runs": 3,
        "total_runs_including_reruns": 3,
        "reports_with_extracted_measurements": 2,
        "failed_or_unsupported_runs": 1,
        "fields_extracted": 2,
        "fields_missing": 1,
        "fields_not_applicable": 1,
        "fields_ambiguous": 1,
        "fields_unreadable": 0,
    }
    assert report["pending_extraction_tasks"] == 1
    assert report["review_and_snapshots"] == {
        "current_results_awaiting_review": 2,
        "approved_extraction_snapshots": 1,
        "visits_current_differs_from_approved_snapshot": 1,
    }
    assert report["labels"]["availability"] == {
        "visits_with_approved_draft": 1,
        "visits_with_rag_finding_labels": 1,
    }
    assert report["labels"]["confirmation"]["status"] == "not_assessed"
    assert report["labels"]["confirmation"]["confirmed_clinical_labels"] is None

    # Verify CLI JSON & text outputs omit all seeded identifiers, filenames, storage URIs, and raw text
    json_out = tmp_path / "inventory.json"
    txt_out = tmp_path / "inventory.txt"
    cli_env = {**os.environ, "DATABASE_URL": PG_TEST_URL, "CLINICAL_PREDICTIONS_ENABLED": "false"}
    backend_dir = Path(__file__).resolve().parents[1]
    res_json = subprocess.run(
        [sys.executable, "scripts/dataset_inventory.py", "--json", "--out", str(json_out)],
        cwd=backend_dir,
        env=cli_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res_json.returncode == 0
    res_txt = subprocess.run(
        [sys.executable, "scripts/dataset_inventory.py", "--out", str(txt_out)],
        cwd=backend_dir,
        env=cli_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res_txt.returncode == 0

    json_text = json_out.read_text(encoding="utf-8")
    plain_text = txt_out.read_text(encoding="utf-8")
    assert json.loads(json_text) == report
    assert plain_text.strip() == format_inventory_text(report).strip()

    forbidden = [
        "SECRET-HOSP-REF",
        "secret_patient_ecg.pdf",
        "secret-bucket",
        "s3://",
        "SECRET_RAW_NARRATIVE",
        "SECRET_OCR_MAX_HR_150",
        "normal_sinus",
        *seeded_upload_ids,
    ]
    for token in forbidden:
        assert token not in json_text
        assert token not in plain_text
