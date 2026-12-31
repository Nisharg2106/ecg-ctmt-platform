"""
Clinical Ingestion & Quality Control Test Suite — Phase 7 Governance Preparation.

Tests data governance, de-identification, audit, eligible set selection,
label policy gating, patient-level split isolation, and paired manifest generation
strictly using synthetic, non-clinical fixtures.

Safety Rules:
- No real clinical data, PHI, or hospital identifiers.
- DRAFT_NOT_APPROVED label policies can never be approved.
- Eligible set is written only when training_ready=True.
- Injective encounter pseudonymization guarantees no collision.
- Patient-level split isolation guarantees zero cross-split leakage.
"""
from __future__ import annotations

import csv
import dataclasses
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

# Add ml/datasets to sys.path
datasets_dir = Path(__file__).resolve().parent
if str(datasets_dir) not in sys.path:
    sys.path.insert(0, str(datasets_dir))

import patient_dataset as pd

VALID_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
TEMPLATE_POLICY_PATH = datasets_dir.parent.parent / "docs" / "label_policy.template.json"


# ---------------------------------------------------------------------------
# Fixture Helpers
# ---------------------------------------------------------------------------


def make_page_manifest(source_doc_id: str, pages: list[dict], groups: dict | None = None) -> dict:
    if groups is None:
        ecg_pages = [p["page_number"] for p in pages if p.get("page_type") == "ecg"]
        ctmt_stage_pages = [
            {"page": p["page_number"], "phase": "exercise", "phase_order": idx + 1}
            for idx, p in enumerate(p for p in pages if p.get("page_type") == "ctmt" and p.get("ctmt_subtype") == "stage_capture")
        ]
        ctmt_summary_pages = [p["page_number"] for p in pages if p.get("page_type") == "ctmt" and p.get("ctmt_subtype") == "summary_table"]
        ctmt_st_table_pages = [p["page_number"] for p in pages if p.get("page_type") == "ctmt" and p.get("ctmt_subtype") == "st_table"]
        uncertain_pages = [p["page_number"] for p in pages if p.get("page_type") == "uncertain"]
        groups = {
            "ecg_pages": ecg_pages,
            "ctmt_stage_count": len(ctmt_stage_pages),
            "ctmt_stage_pages": ctmt_stage_pages,
            "ctmt_summary_pages": ctmt_summary_pages,
            "ctmt_st_table_pages": ctmt_st_table_pages,
            "uncertain_pages": uncertain_pages,
            "ctmt_stage_order_source": "stage_order_inferred" if ctmt_stage_pages else "none",
        }
    return {
        "source_doc_id": source_doc_id,
        "schema_version": "1.0",
        "page_count": len(pages),
        "pages": pages,
        "groups": groups,
    }


def make_approved_policy(path: Path) -> dict:
    policy = {
        "schema_version": "label_policy/1",
        "status": "approved",
        "approved_by": "Dr. Lead Clinician, MD (Institutional Review Authority)",
        "approval_date": "2026-10-29",
        "approved_label_sources": ["hospital_cardiology_emr", "expert_panel_adjudication"],
        "approved_taxonomy_versions": ["hospital-taxonomy-v1.0"],
        "approved_outcome_time_points": ["baseline", "peak_exercise", "30_day_followup"],
    }
    path.write_text(json.dumps(policy, indent=2), encoding="utf-8")
    return policy


# ---------------------------------------------------------------------------
# 1. Pseudonymization & Injective Derivation Tests
# ---------------------------------------------------------------------------


def test_pseudonymization_format_and_domain_separation():
    # 24 hex characters
    p_id1 = pd.pseudonymize("PATIENT_1001", VALID_SECRET, domain="patient")
    p_id2 = pd.pseudonymize("PATIENT_1001", VALID_SECRET, domain="encounter")
    assert pd.PSEUDO_RE.match(p_id1)
    assert pd.PSEUDO_RE.match(p_id2)
    # Domain separation guarantees distinct hashes for identical key
    assert p_id1 != p_id2


def test_injective_encounter_pseudonymization():
    # Injective encoding prevents ('a|b', 'c') colliding with ('a', 'b|c')
    enc1 = pd.encounter_pseudonym("PAT_A|B", "ENC_C", VALID_SECRET)
    enc2 = pd.encounter_pseudonym("PAT_A", "B|ENC_C", VALID_SECRET)
    assert enc1 != enc2
    assert pd.PSEUDO_RE.match(enc1)
    assert pd.PSEUDO_RE.match(enc2)


def test_pseudonymization_rejects_weak_secrets():
    with pytest.raises(ValueError, match="at least 32 characters"):
        pd._check_secret("short_secret")

    with pytest.raises(ValueError, match="placeholder or low-entropy"):
        pd._check_secret("your_secret_password_placeholder_1234567890")


def test_pseudonymize_csv_drops_raw_columns(tmp_path: Path):
    raw_csv = tmp_path / "raw.csv"
    with raw_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["hospital_reference_key", "encounter_ref", "source_doc_id", "patient_full_name", "mrn"])
        writer.writerow(["HOSP_PAT_001", "ENC_2026_01", "a1b2c3d4e5f60718", "John Doe", "MRN998877"])

    out_csv = tmp_path / "records.csv"
    count = pd.pseudonymize_csv(raw_csv, out_csv, VALID_SECRET)
    assert count == 1

    with out_csv.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        assert len(rows) == 1
        row = rows[0]
        # Required columns present
        assert "pseudo_patient_id" in row
        assert "encounter_id" in row
        assert "source_doc_id" in row
        assert pd.PSEUDO_RE.match(row["pseudo_patient_id"])
        assert pd.PSEUDO_RE.match(row["encounter_id"])
        # Raw PHI columns MUST be completely dropped
        assert "hospital_reference_key" not in row
        assert "patient_full_name" not in row
        assert "mrn" not in row


# ---------------------------------------------------------------------------
# 2. Label-Policy Approval Gates (Requirement 3: DRAFT can NEVER be approved)
# ---------------------------------------------------------------------------


def test_shipped_template_policy_is_strictly_rejected():
    # docs/label_policy.template.json must fail audit
    assert TEMPLATE_POLICY_PATH.exists()
    with pytest.raises(pd.DatasetInputError):
        pd.load_label_policy(TEMPLATE_POLICY_PATH)


def test_policy_missing_fields_rejected(tmp_path: Path):
    bad_policy_path = tmp_path / "bad_policy.json"
    bad_policy_path.write_text(json.dumps({
        "schema_version": "label_policy/1",
        "status": "approved",
        # missing approved_by, approval_date, approved_label_sources
    }))
    with pytest.raises(pd.DatasetInputError):
        pd.load_label_policy(bad_policy_path)


def test_policy_empty_approval_lists_rejected(tmp_path: Path):
    bad_policy_path = tmp_path / "empty_lists.json"
    bad_policy_path.write_text(json.dumps({
        "schema_version": "label_policy/1",
        "status": "approved",
        "approved_by": "Medical Director",
        "approval_date": "2026-10-29",
        "approved_label_sources": [],
        "approved_taxonomy_versions": ["tax-v1"],
        "approved_outcome_time_points": ["baseline"],
    }))
    with pytest.raises(pd.DatasetInputError):
        pd.load_label_policy(bad_policy_path)


def test_compliant_approved_policy_loads(tmp_path: Path):
    policy_path = tmp_path / "approved_policy.json"
    make_approved_policy(policy_path)
    policy_obj = pd.load_label_policy(policy_path)
    assert policy_obj.approval_basis == "policy_file"
    assert "hospital_cardiology_emr" in policy_obj.approved_label_sources
    assert "hospital-taxonomy-v1.0" in policy_obj.approved_taxonomy_versions


# ---------------------------------------------------------------------------
# 3. Eligible-Set Selection & Audit Workflow
# ---------------------------------------------------------------------------


def test_audit_and_eligible_set_with_approved_policy(tmp_path: Path):
    manifests_dir = tmp_path / "manifests"
    manifests_dir.mkdir()

    # Create 12 patients, 2 encounters each, both ECG and CTMT documents
    records_file = tmp_path / "records.csv"
    rows = []

    for p in range(12):
        pid = pd.pseudonymize(f"PATIENT_{p:03d}", VALID_SECRET, domain="patient")
        for e in range(2):
            eid = pd.encounter_pseudonym(f"PATIENT_{p:03d}", f"ENC_{e:02d}", VALID_SECRET)
            doc_ecg = hashlib.sha256(f"ecg_{p}_{e}".encode()).hexdigest()[:16]
            doc_ctmt = hashlib.sha256(f"ctmt_{p}_{e}".encode()).hexdigest()[:16]

            # Manifests
            (manifests_dir / doc_ecg).mkdir()
            (manifests_dir / doc_ecg / "manifest.json").write_text(
                json.dumps(make_page_manifest(doc_ecg, [
                    {"page_number": 1, "page_type": "ecg", "extraction_status": "extracted", "review_status": "not_required"}
                ]))
            )

            (manifests_dir / doc_ctmt).mkdir()
            (manifests_dir / doc_ctmt / "manifest.json").write_text(
                json.dumps(make_page_manifest(doc_ctmt, [
                    {"page_number": 1, "page_type": "ctmt", "extraction_status": "extracted", "review_status": "not_required", "ctmt_subtype": "stage_capture"},
                    {"page_number": 2, "page_type": "ctmt", "extraction_status": "extracted", "review_status": "not_required", "ctmt_subtype": "stage_capture"},
                    {"page_number": 3, "page_type": "ctmt", "extraction_status": "extracted", "review_status": "not_required", "ctmt_subtype": "summary_table"},
                ]))
            )

            rows.append({
                "pseudo_patient_id": pid,
                "encounter_id": eid,
                "source_doc_id": doc_ecg,
                "label": "myocardial_infarction",
                "label_source": "hospital_cardiology_emr",
                "label_status": "verified",
                "label_taxonomy_version": "hospital-taxonomy-v1.0",
                "label_reviewer": "REV_401",
                "label_reference": f"{doc_ecg}:p1",
                "outcome_time_point": "baseline",
            })
            rows.append({
                "pseudo_patient_id": pid,
                "encounter_id": eid,
                "source_doc_id": doc_ctmt,
                "label": "myocardial_infarction",
                "label_source": "hospital_cardiology_emr",
                "label_status": "verified",
                "label_taxonomy_version": "hospital-taxonomy-v1.0",
                "label_reviewer": "REV_401",
                "label_reference": f"{doc_ctmt}:p1",
                "outcome_time_point": "baseline",
            })

    with records_file.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[
            "pseudo_patient_id", "encounter_id", "source_doc_id",
            "label", "label_source", "label_status", "label_taxonomy_version",
            "label_reviewer", "label_reference", "outcome_time_point"
        ])
        w.writeheader()
        w.writerows(rows)

    policy_file = tmp_path / "label_policy.json"
    make_approved_policy(policy_file)
    base_policy = pd.load_label_policy(policy_file)
    policy = dataclasses.replace(
        base_policy,
        min_eligible_patients=10,
        require_modalities=frozenset({"ecg", "ctmt"}),
    )

    records = pd.load_records(records_file)
    docs, issues = pd.load_manifest_details(manifests_dir)
    assert not issues

    analysis = pd.analyze(records, docs, policy=policy)
    assert analysis.report["training_ready"] is True
    assert analysis.report["eligible"]["n_patients"] == 12
    assert analysis.report["eligible"]["n_encounters"] == 24

    eligible_records, audit_report = pd.select_eligible(records, docs, policy=policy)
    assert audit_report["training_ready"] is True
    assert len(eligible_records) == 48  # 12 patients * 2 encounters * 2 docs


# ---------------------------------------------------------------------------
# 4. Patient-Level Split Isolation & Leakage Prevention
# ---------------------------------------------------------------------------


def test_patient_level_split_and_verify(tmp_path: Path):
    records: list[pd.Record] = []
    for p in range(20):
        pid = pd.pseudonymize(f"PATIENT_{p:03d}", VALID_SECRET, domain="patient")
        for e in range(2):
            eid = pd.encounter_pseudonym(f"PATIENT_{p:03d}", f"ENC_{e:02d}", VALID_SECRET)
            doc_id = hashlib.sha256(f"doc_{p}_{e}".encode()).hexdigest()[:16]
            records.append(
                pd.Record(
                    pseudo_patient_id=pid,
                    encounter_id=eid,
                    source_doc_id=doc_id,
                    label="normal",
                    label_source="hospital_cardiology_emr",
                    label_status="verified",
                    label_taxonomy_version="hospital-taxonomy-v1.0",
                    label_reviewer="REV_01",
                    label_reference=f"{doc_id}:p1",
                    outcome_time_point="baseline",
                )
            )

    assignment = pd.patient_level_split(records, seed=42, fractions=(0.70, 0.15, 0.15))
    leakage_errors = pd.verify_no_leakage(records, assignment)
    assert leakage_errors == [], f"Patient leakage detected: {leakage_errors}"

    # Build encounter split rows
    rows = pd.split_rows(records, assignment)
    table_errors = pd.verify_split_table(records, rows)
    assert table_errors == [], f"Split table errors: {table_errors}"


# ---------------------------------------------------------------------------
# 5. Paired Manifest Generation & Missing Modality Flagging
# ---------------------------------------------------------------------------


def test_paired_manifest_generation(tmp_path: Path):
    manifests_dir = tmp_path / "manifests"
    manifests_dir.mkdir()

    pid = pd.pseudonymize("PATIENT_01", VALID_SECRET, domain="patient")
    eid = pd.encounter_pseudonym("PATIENT_01", "ENC_01", VALID_SECRET)
    doc_ecg = hashlib.sha256(b"ecg").hexdigest()[:16]
    doc_ctmt = hashlib.sha256(b"ctmt").hexdigest()[:16]

    (manifests_dir / doc_ecg).mkdir()
    (manifests_dir / doc_ecg / "manifest.json").write_text(
        json.dumps(make_page_manifest(doc_ecg, [
            {"page_number": 1, "page_type": "ecg", "extraction_status": "extracted", "review_status": "not_required"}
        ]))
    )

    (manifests_dir / doc_ctmt).mkdir()
    (manifests_dir / doc_ctmt / "manifest.json").write_text(
        json.dumps(make_page_manifest(doc_ctmt, [
            {"page_number": 1, "page_type": "ctmt", "extraction_status": "extracted", "review_status": "not_required", "ctmt_subtype": "stage_capture"}
        ]))
    )

    records = [
        pd.Record(pseudo_patient_id=pid, encounter_id=eid, source_doc_id=doc_ecg,
                  label="mi", label_source="src", label_status="verified",
                  label_taxonomy_version="v1", label_reviewer="R1",
                  label_reference=f"{doc_ecg}:p1", outcome_time_point="t0"),
        pd.Record(pseudo_patient_id=pid, encounter_id=eid, source_doc_id=doc_ctmt,
                  label="mi", label_source="src", label_status="verified",
                  label_taxonomy_version="v1", label_reviewer="R1",
                  label_reference=f"{doc_ctmt}:p1", outcome_time_point="t0"),
    ]

    docs, _ = pd.load_manifest_details(manifests_dir)
    policy = pd.AuditPolicy(min_eligible_patients=1)
    manifest_data = pd.build_paired_manifest(records, docs, policy)

    validation_errors = pd.validate_paired_manifest(manifest_data)
    assert validation_errors == [], f"Paired manifest validation failed: {validation_errors}"
    assert manifest_data["schema_name"] == "ecg_ctmt_paired_manifest"
    assert manifest_data["schema_version"] == "1.0"
    assert len(manifest_data["encounters"]) == 1

    enc = manifest_data["encounters"][0]
    assert enc["pseudo_patient_id"] == pid
    assert enc["encounter_id"] == eid
    assert enc["modality"]["paired"] is True


def test_missing_modality_encounter_flagging(tmp_path: Path):
    manifests_dir = tmp_path / "manifests"
    manifests_dir.mkdir()

    pid = pd.pseudonymize("PATIENT_01", VALID_SECRET, domain="patient")
    eid = pd.encounter_pseudonym("PATIENT_01", "ENC_01", VALID_SECRET)
    doc_ecg = hashlib.sha256(b"ecg_only").hexdigest()[:16]

    (manifests_dir / doc_ecg).mkdir()
    (manifests_dir / doc_ecg / "manifest.json").write_text(
        json.dumps(make_page_manifest(doc_ecg, [
            {"page_number": 1, "page_type": "ecg", "extraction_status": "extracted", "review_status": "not_required"}
        ]))
    )

    records = [
        pd.Record(pseudo_patient_id=pid, encounter_id=eid, source_doc_id=doc_ecg,
                  label="normal", label_source="src", label_status="verified",
                  label_taxonomy_version="v1", label_reviewer="R1",
                  label_reference=f"{doc_ecg}:p1", outcome_time_point="t0"),
    ]

    docs, _ = pd.load_manifest_details(manifests_dir)
    policy = pd.AuditPolicy(min_eligible_patients=1)
    manifest_data = pd.build_paired_manifest(records, docs, policy)

    enc = manifest_data["encounters"][0]
    assert enc["modality"]["ecg"] == "present"
    assert enc["modality"]["ctmt"] == "absent"
    assert enc["modality"]["paired"] is False  # explicitly un-paired, never fabricated


# ---------------------------------------------------------------------------
# 6. Malformed Input Rejection
# ---------------------------------------------------------------------------


def test_rejects_free_text_in_label_columns(tmp_path: Path):
    raw_csv = tmp_path / "raw_with_phi.csv"
    with raw_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["hospital_reference_key", "encounter_ref", "source_doc_id", "label"])
        # Free-text clinical note snippet (PHI risk)
        writer.writerow(["HOSP_001", "ENC_01", "a1b2c3d4e5f60718", "Patient showed severe chest pain radiating to left arm"])

    out_csv = tmp_path / "records_failed.csv"
    with pytest.raises(pd.DatasetInputError, match="must be a short code"):
        pd.pseudonymize_csv(raw_csv, out_csv, VALID_SECRET)
