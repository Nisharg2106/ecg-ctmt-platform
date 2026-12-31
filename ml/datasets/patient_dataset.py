"""Patient-level dataset tooling: pseudonymisation, audit, eligible set, paired manifest, leakage-free splits.

Stdlib only. Inputs/outputs contain pseudonymous IDs and document content-hashes only; never names, MRNs,
filenames or OCR text. See docs/DATASET.md for the data contract and the limits of what this can establish.

NO clinical target is defined here. ``label`` columns are carried through but are BLOCKED for training unless
their source AND taxonomy version are on explicit approved lists (both empty by default), the label is
``verified``, and the required provenance fields are present. Model predictions and unverified report text can
never become ground truth by default.

CLI (all commands print actionable, PHI-free errors; exit 2 = unusable input, 3 = not training-ready, 1 = leakage):
  pseudonymize --in raw.csv --out records.csv [--overwrite]                       (env PSEUDONYM_SECRET)
  audit        --records records.csv --manifests DIR [policy opts] [--json out.json] [--eligible-out eligible.csv]
  pair         --records records.csv --manifests DIR --out paired_manifest.json [--splits splits.csv] [policy opts]
  split        --records records.csv --out splits.csv [--seed 0] [--fractions 0.7,0.15,0.15]
  verify       --records records.csv --splits splits.csv [--paired-manifest paired_manifest.json]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import hmac
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

TOOL_VERSION = "3.1"
PSEUDONYM_SCHEME_VERSION = 2  # v2: injective (length-prefixed) encounter derivation; patient domain unchanged
PAIRED_MANIFEST_SCHEMA = ("ecg_ctmt_paired_manifest", "1.0")

PSEUDO_RE = re.compile(r"^[0-9a-f]{24}$")
DOC_ID_RE = re.compile(r"^[0-9a-f]{16}$")  # content-hash prefix produced by app.pdfpipeline
TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")  # codes / opaque ids only; free text is rejected (PHI risk)
LABEL_REF_RE = re.compile(r"^[0-9a-f]{16}:p[1-9][0-9]{0,3}$")  # "<source_doc_id>:p<page>"
REQUIRED = ("pseudo_patient_id", "encounter_id", "source_doc_id")
LABEL_FIELDS = ("label", "label_source", "label_status", "label_taxonomy_version", "label_reviewer",
                "label_reference", "outcome_time_point")
OUT_FIELDS = REQUIRED + LABEL_FIELDS
LABEL_STATUSES = ("verified", "pending", "conflicting", "indeterminate", "rejected")
SPLIT_NAMES = ("train", "val", "test")
REVIEW_FRACTION_FLAG = 0.30
MAX_REPORTED_ERRORS = 25
_PLACEHOLDER_WORDS = ("change", "example", "secret", "password", "placeholder", "your")


class DatasetInputError(ValueError):
    """Unusable input. ``issues`` never contain cell values, file names or paths (they may be PHI)."""

    def __init__(self, issues: list[str]):
        self.issues = issues
        shown = issues[:MAX_REPORTED_ERRORS]
        more = f" (+{len(issues) - len(shown)} more)" if len(issues) > len(shown) else ""
        super().__init__("; ".join(shown) + more)


# ============================================================================ pseudonymisation
def _check_secret(secret: str) -> None:
    if len(secret) < 32:
        raise ValueError("PSEUDONYM_SECRET must be at least 32 characters")
    if len(set(secret)) < 12 or any(w in secret.lower() for w in _PLACEHOLDER_WORDS):
        raise ValueError("PSEUDONYM_SECRET looks like a placeholder or low-entropy value; "
                         "generate one with: python -c \"import secrets; print(secrets.token_hex(32))\"")


def pseudonymize(value: str, secret: str, *, domain: str = "patient") -> str:
    """Deterministic keyed pseudonym (HMAC-SHA256, 96 bits). Different secret => unlinkable; domain-separated."""
    _check_secret(secret)
    if domain not in ("patient", "encounter"):
        raise ValueError("unknown pseudonym domain")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("cannot pseudonymise an empty identifier")
    mac = hmac.new(secret.encode(), f"{domain}\x00{value.strip()}".encode(), hashlib.sha256)
    return mac.hexdigest()[:24]


def encounter_pseudonym(patient_key: str, encounter_ref: str, secret: str) -> str:
    """Injective encoding: ('a|b','c') and ('a','b|c') no longer collide (they did in scheme v1)."""
    pk, er = patient_key.strip(), encounter_ref.strip()
    if not pk or not er:
        raise ValueError("patient key and encounter reference must both be non-empty")
    return pseudonymize(f"{len(pk)}:{pk}\x1f{len(er)}:{er}", secret, domain="encounter")


def _clean_token(value: str | None, column: str, line: int, issues: list[str]) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if not TOKEN_RE.match(v):
        issues.append(f"line {line}: column '{column}' must be a short code (letters, digits, _ . : -), not free text")
        return ""
    return v


def pseudonymize_csv(src: Path, dst: Path, secret: str, *, overwrite: bool = False) -> int:
    """raw columns: hospital_reference_key, encounter_ref, source_doc_id[, label columns].

    All-or-nothing: nothing is written if any row is invalid. Never overwrites the raw input, and refuses to
    overwrite an existing output unless ``overwrite`` is set. Unknown raw columns are dropped, never copied.
    """
    _check_secret(secret)
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        raise ValueError("output path must differ from the raw input path (the raw file would be destroyed)")
    if dst.exists() and not overwrite:
        raise ValueError("output file already exists; pass overwrite to replace it")
    issues: list[str] = []
    rows_out: list[dict] = []
    with src.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = [c for c in ("hospital_reference_key", "encounter_ref", "source_doc_id") if c not in (reader.fieldnames or [])]
        if missing:
            raise DatasetInputError([f"raw file is missing required column(s): {missing}"])
        for i, r in enumerate(reader, start=2):
            key = (r.get("hospital_reference_key") or "").strip()
            enc = (r.get("encounter_ref") or "").strip()
            doc = (r.get("source_doc_id") or "").strip()
            if not key:
                issues.append(f"line {i}: hospital_reference_key is empty")
            if not enc:
                issues.append(f"line {i}: encounter_ref is empty (it would silently merge all of a patient's documents)")
            if not DOC_ID_RE.match(doc):
                issues.append(f"line {i}: source_doc_id is not a 16-hex content hash")
            row = {c: _clean_token(r.get(c), c, i, issues) for c in LABEL_FIELDS if c != "label_reference"}
            ref = (r.get("label_reference") or "").strip()
            if ref and not LABEL_REF_RE.match(ref):
                issues.append(f"line {i}: column 'label_reference' must look like <16-hex>:p<page>")
                ref = ""
            row["label_reference"] = ref
            if row["label_status"] and row["label_status"] not in LABEL_STATUSES:
                issues.append(f"line {i}: label_status must be one of {list(LABEL_STATUSES)}")
            if key and enc and DOC_ID_RE.match(doc):
                rows_out.append({"pseudo_patient_id": pseudonymize(key, secret, domain="patient"),
                                 "encounter_id": encounter_pseudonym(key, enc, secret), "source_doc_id": doc, **row})
    if issues:
        raise DatasetInputError(issues)
    fd, tmp = tempfile.mkstemp(dir=str(dst.parent), prefix=".pseudo_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(OUT_FIELDS), lineterminator="\n")
            w.writeheader()
            w.writerows(rows_out)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return len(rows_out)


# ============================================================================ loading / validation
@dataclass(frozen=True)
class Record:
    pseudo_patient_id: str
    encounter_id: str
    source_doc_id: str
    label: str = ""
    label_source: str = ""
    label_status: str = ""
    label_taxonomy_version: str = ""
    label_reviewer: str = ""      # opaque reviewer/authority code, never a name
    label_reference: str = ""     # "<source_doc_id>:p<page>" the label was read from, if any
    outcome_time_point: str = ""  # e.g. "index_visit", "30d"; protocol-defined code

    def key(self) -> tuple[str, str, str]:
        return (self.pseudo_patient_id, self.encounter_id, self.source_doc_id)

    def sort_key(self) -> tuple:
        return tuple(getattr(self, f) for f in OUT_FIELDS)


def load_records(path: Path) -> list[Record]:
    """Strict loader. Collects every problem (line numbers + column names only) before failing."""
    issues: list[str] = []
    out: list[Record] = []
    with Path(path).open(newline="", encoding="utf-8-sig") as f:  # utf-8-sig: tolerate an Excel BOM
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            raise DatasetInputError([f"records file is missing columns: {missing}"])
        for i, r in enumerate(reader, start=2):
            if None in r or any(r.get(c) is None for c in REQUIRED):
                issues.append(f"line {i}: row has a different number of fields than the header")
                continue
            ok = True
            if not PSEUDO_RE.match(r["pseudo_patient_id"]) or not PSEUDO_RE.match(r["encounter_id"]):
                issues.append(f"line {i}: patient/encounter id is not a 24-hex pseudonym (raw identifier?)")
                ok = False
            if not DOC_ID_RE.match(r["source_doc_id"]):
                issues.append(f"line {i}: source_doc_id is not a 16-hex content hash")
                ok = False
            vals = {c: (r.get(c) or "").strip() for c in LABEL_FIELDS}
            for c in LABEL_FIELDS:
                if c == "label_reference":
                    if vals[c] and not LABEL_REF_RE.match(vals[c]):
                        issues.append(f"line {i}: column 'label_reference' must look like <16-hex>:p<page>")
                        ok = False
                elif vals[c] and not TOKEN_RE.match(vals[c]):
                    issues.append(f"line {i}: column '{c}' must be a short code, not free text")
                    ok = False
            if vals["label_status"] and vals["label_status"] not in LABEL_STATUSES:
                issues.append(f"line {i}: label_status must be one of {list(LABEL_STATUSES)}")
                ok = False
            if ok:
                out.append(Record(r["pseudo_patient_id"], r["encounter_id"], r["source_doc_id"], **vals))
    if issues:
        raise DatasetInputError(issues)
    return out


def records_sha256(records: list[Record]) -> str:
    h = hashlib.sha256()
    for r in sorted(records, key=Record.sort_key):
        h.update("\x1f".join(r.sort_key()).encode() + b"\n")
    return h.hexdigest()


_PAGE_TYPES = {"ecg", "ctmt", "other", "uncertain"}


def load_manifest_details(root: Path) -> tuple[dict[str, dict], list[str]]:
    """Read every manifest.json under root -> ({source_doc_id: derived signals}, issues).

    Malformed / unsupported / duplicate manifests are reported (never silently skipped). Issues contain no
    file names or paths (a folder may be named after a patient).
    """
    out: dict[str, dict] = {}
    issues: list[str] = []
    for n, mf in enumerate(sorted(Path(root).rglob("manifest.json")), start=1):
        tag = f"manifest #{n}"
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
            doc = m["source_doc_id"]
            if not isinstance(doc, str) or not DOC_ID_RE.match(doc):
                issues.append(f"{tag}: source_doc_id is not a 16-hex content hash")
                continue
            if not str(m.get("schema_version", "")).startswith("1."):
                issues.append(f"{tag}: unsupported manifest schema_version")
                continue
            n_pages = m["page_count"]
            pages = m["pages"]
            if not isinstance(n_pages, int) or n_pages < 0 or not isinstance(pages, list) or len(pages) != n_pages:
                issues.append(f"{tag}: page_count does not match the pages list")
                continue
            nums = [p["page_number"] for p in pages]
            if len(set(nums)) != len(nums) or any(not isinstance(x, int) or not 1 <= x <= n_pages for x in nums):
                issues.append(f"{tag}: page numbers are duplicated or out of range")
                continue
            if any(p["page_type"] not in _PAGE_TYPES or p["review_status"] not in ("required", "not_required") for p in pages):
                issues.append(f"{tag}: unknown page_type or review_status")
                continue
            g = m.get("groups") or {}
            review_pages = sorted(p["page_number"] for p in pages if p["review_status"] == "required")
            detail = {
                "page_count": n_pages,
                "has_ecg": bool(g.get("ecg_pages")),
                "stage_count": int(g.get("ctmt_stage_count", 0) or 0),
                "review_fraction": round(len(review_pages) / n_pages, 3) if n_pages else 0.0,
                "flags": sorted(str(x) for x in m.get("document_flags", [])),
                "ecg_pages": sorted(int(x) for x in g.get("ecg_pages", [])),
                "ctmt_stage_pages": [{"page": int(s["page"]), "phase": s.get("phase"), "phase_order": s.get("phase_order")}
                                     for s in g.get("ctmt_stage_pages", [])],
                "ctmt_summary_pages": sorted(int(x) for x in g.get("ctmt_summary_pages", [])),
                "ctmt_st_table_pages": sorted(int(x) for x in g.get("ctmt_st_table_pages", [])),
                "uncertain_pages": sorted(int(x) for x in g.get("uncertain_pages", [])),
                "review_required_pages": review_pages,
                "stage_order_source": g.get("ctmt_stage_order_source", "none"),
            }
        except (KeyError, TypeError, ValueError, OSError) as exc:
            issues.append(f"{tag}: unreadable or malformed ({type(exc).__name__})")
            continue
        if doc in out:
            if out[doc] != detail:
                issues.append(f"document {doc}: two manifests with the same content hash disagree")
            continue  # identical duplicate manifest of the same bytes: harmless
        out[doc] = detail
    return out, issues


def load_doc_summaries(root: Path) -> dict[str, dict]:
    """Backward-compatible wrapper: raises (instead of silently skipping) if any manifest is unusable."""
    docs, issues = load_manifest_details(root)
    if issues:
        raise DatasetInputError(issues)
    return docs


# ============================================================================ audit
@dataclass(frozen=True)
class AuditPolicy:
    """What counts as an eligible label. Everything defaults to 'nothing approved' (target not finalised)."""
    approved_label_sources: frozenset = frozenset()
    approved_taxonomy_versions: frozenset = frozenset()
    required_label_fields: tuple = ("label_taxonomy_version", "label_reviewer")
    review_fraction_flag: float = REVIEW_FRACTION_FLAG
    min_eligible_patients: int = 10  # engineering floor so a split is meaningful; NOT a statistical power claim
    require_modalities: frozenset = frozenset()  # subset of {"ecg","ctmt"}; empty => no pairing requirement
    approved_outcome_time_points: frozenset = frozenset()  # protocol-defined outcome codes; empty => nothing eligible
    approval_basis: str = "cli_flags_unrecorded"  # or "policy_file": who/when approval is NOT recorded for CLI flags
    approval_date: str = ""
    policy_sha256: str = ""


def _label_gate(r: Record, p: AuditPolicy, encounter_docs: set[str] | None = None,
                docs: dict[str, dict] | None = None) -> str | None:
    """Reason a LABELLED record may not be used as a supervised label, else None."""
    if not r.label_source:
        return "no_label_provenance"
    if r.label_source not in p.approved_label_sources:
        return f"unapproved_source:{r.label_source}"
    if r.label_status != "verified":
        return "not_verified" if r.label_status in ("", "pending") else f"label_status_{r.label_status}"
    if not p.approved_taxonomy_versions:
        return "no_approved_taxonomy_versions"
    if r.label_taxonomy_version and r.label_taxonomy_version not in p.approved_taxonomy_versions:
        return f"unapproved_taxonomy_version:{r.label_taxonomy_version}"
    for fld in p.required_label_fields:
        if not getattr(r, fld):
            return f"missing_label_field:{fld}"
    # The outcome time point defines WHAT was measured WHEN; it must be one the approving authority named.
    if not p.approved_outcome_time_points:
        return "no_approved_outcome_time_points"
    if not r.outcome_time_point:
        return "missing_label_field:outcome_time_point"
    if r.outcome_time_point not in p.approved_outcome_time_points:
        return "unapproved_outcome_time_point"
    # Provenance: the document/page a label was read from must belong to THIS encounter and exist.
    if r.label_reference:
        doc_id, _, page = r.label_reference.partition(":p")
        if encounter_docs is not None and doc_id not in encounter_docs:
            return "label_reference_not_in_encounter"
        n_pages = (docs or {}).get(doc_id, {}).get("page_count")
        if n_pages is not None and int(page) > n_pages:
            return "label_reference_page_out_of_range"
    return None


@dataclass
class Analysis:
    report: dict
    eligible: list[Record] = field(default_factory=list)
    encounters: dict = field(default_factory=dict)  # (patient, encounter) -> {"records", "reasons", "review", "label"}


def _modalities(found: list[dict]) -> tuple[str, str]:
    ecg = any(d["has_ecg"] for d in found)
    ctmt = any(d["stage_count"] > 0 or d.get("ctmt_summary_pages") or d.get("ctmt_st_table_pages") for d in found)
    return ("present" if ecg else "absent", "present" if ctmt else "absent")


_LABEL_GATE_PREFIXES = ("no_label_provenance", "unapproved_", "not_verified", "label_status_", "missing_label_field",
                        "no_approved_taxonomy", "no_approved_outcome", "label_reference_")


def analyze(records: list[Record], docs: dict[str, dict], policy: AuditPolicy,
            manifest_issues: list[str] | None = None) -> Analysis:
    by_enc: dict[tuple[str, str], list[Record]] = defaultdict(list)
    doc_patients: dict[str, set[str]] = defaultdict(set)
    enc_patients: dict[str, set[str]] = defaultdict(set)
    for r in records:
        by_enc[(r.pseudo_patient_id, r.encounter_id)].append(r)
        doc_patients[r.source_doc_id].add(r.pseudo_patient_id)
        enc_patients[r.encounter_id].add(r.pseudo_patient_id)

    review: dict[tuple[str, str], set[str]] = defaultdict(set)    # integrity problems needing a human
    excluded: dict[tuple[str, str], set[str]] = defaultdict(set)  # why an encounter is not in the eligible set

    shared = {d: sorted(p) for d, p in doc_patients.items() if len(p) > 1}
    multi_patient_enc = {e: sorted(p) for e, p in enc_patients.items() if len(p) > 1}
    dup_rows = sorted(k for k, v in Counter(r.key() for r in records).items() if v > 1)
    dup_set = set(dup_rows)
    missing_docs = sorted({r.source_doc_id for r in records} - set(docs))
    review_heavy = sorted(d for d, s in docs.items() if d in doc_patients and s["review_fraction"] > policy.review_fraction_flag)
    review_heavy_set = set(review_heavy)
    conflicting: list[str] = []

    def flag(key, reason, *, integrity=True):
        excluded[key].add(reason)
        if integrity:
            review[key].add(reason)

    modality: Counter = Counter()
    resolved_label: dict[tuple[str, str], dict] = {}
    for key, recs in by_enc.items():
        eid = key[1]
        doc_ids = {r.source_doc_id for r in recs}
        found = [docs[d] for d in doc_ids if d in docs]
        has_ecg, has_ctmt = _modalities(found)
        if len(found) < len(doc_ids):
            modality["unknown_missing_manifest"] += 1
        else:
            modality["paired" if has_ecg == "present" and has_ctmt == "present" else "ecg_only" if has_ecg == "present"
                     else "ctmt_only" if has_ctmt == "present" else "neither"] += 1
        labelled = [r for r in recs if r.label]
        if len({r.label for r in labelled}) > 1:
            conflicting.append(eid)
            flag(key, "conflicting_labels")
        if sum(1 for d in found if d["stage_count"] > 0) > 1:
            flag(key, "multiple_ctmt_documents")
        if doc_ids & shared.keys():
            flag(key, "document_shared_across_patients")
        if eid in multi_patient_enc:
            flag(key, "encounter_id_used_by_multiple_patients")
        if any(r.key() in dup_set for r in recs):
            flag(key, "duplicate_record_rows")
        if len(found) < len(doc_ids):
            flag(key, "document_without_manifest")
        if doc_ids & review_heavy_set:
            flag(key, "high_review_fraction", integrity=False)
        for need in policy.require_modalities:
            if (has_ecg if need == "ecg" else has_ctmt) != "present":
                flag(key, f"required_modality_not_detected:{need}", integrity=False)
        # The label gate runs on EVERY labelled row; one bad row excludes the whole encounter so that a
        # paired record can never be partially admitted.
        if not labelled:
            flag(key, "no_label", integrity=False)
        for r in labelled:
            reason = _label_gate(r, policy, doc_ids, docs)
            if reason:
                flag(key, reason, integrity=False)
        if labelled and not excluded[key]:
            first = sorted(labelled, key=Record.sort_key)[0]
            resolved_label[key] = {f: getattr(first, f) for f in LABEL_FIELDS}

    eligible_keys = {k for k in by_enc if not excluded.get(k)}
    eligible = sorted((r for k in eligible_keys for r in by_enc[k]), key=Record.sort_key)
    eligible_patients = {r.pseudo_patient_id for r in eligible}

    excl_reasons = Counter(reason for rs in excluded.values() for reason in rs)
    label_excl = {k: v for k, v in excl_reasons.items() if k == "no_label" or k.startswith(_LABEL_GATE_PREFIXES)}

    blockers: list[str] = []
    if not records:
        blockers.append("no records (empty dataset)")
    if not policy.approved_label_sources:
        blockers.append("no approved label sources configured (prediction target / reference standard not finalised)")
    if not policy.approved_taxonomy_versions:
        blockers.append("no approved label taxonomy versions configured (target not finalised)")
    if not policy.approved_outcome_time_points:
        blockers.append("no approved outcome time points configured (target not finalised)")
    if manifest_issues:
        blockers.append(f"{len(manifest_issues)} page manifest(s) are malformed, unsupported or conflicting")
    if missing_docs:
        blockers.append(f"{len(missing_docs)} referenced documents have no page manifest (modality cannot be established)")
    if dup_rows:
        blockers.append(f"{len(dup_rows)} duplicate record rows")
    if shared:
        blockers.append(f"{len(shared)} documents are shared between patients (duplicate document / identity conflict)")
    if multi_patient_enc:
        blockers.append(f"{len(multi_patient_enc)} encounter ids are attached to more than one patient (ambiguous association)")
    if conflicting:
        blockers.append(f"{len(conflicting)} encounters carry conflicting labels")
    if records and not eligible:
        blockers.append("zero eligible encounters pass every integrity and label gate")
    elif records and len(eligible_patients) < policy.min_eligible_patients:
        blockers.append(f"only {len(eligible_patients)} eligible patients (< configured minimum {policy.min_eligible_patients})")

    warnings: list[str] = []
    if label_excl:
        warnings.append("encounters excluded by the label gate (kept OUT of the eligible set): "
                        + json.dumps(dict(sorted(label_excl.items()))))
    if review_heavy:
        warnings.append(f"{len(review_heavy)} documents have > {int(policy.review_fraction_flag * 100)}% review-required "
                        "pages (their encounters are excluded)")
    if any(k.startswith("required_modality") for k in excl_reasons):
        warnings.append("encounters excluded for lacking a required modality (modality is provisional, see limitations)")
    n_uncertain = sum(1 for d in docs if d in doc_patients and docs[d]["uncertain_pages"])
    if n_uncertain:
        warnings.append(f"{n_uncertain} documents contain pages the classifier could not decide ('uncertain')")
    unordered = sum(1 for d in docs if d in doc_patients and "stage_order_unverified" in docs[d]["flags"])
    if unordered:
        warnings.append(f"{unordered} documents have CTMT stage order inferred from page order only (unverified)")

    patients = {r.pseudo_patient_id for r in records}
    enc_per_patient = Counter(len({e for (p2, e) in by_enc if p2 == p}) for p in patients)
    stage_dist = dict(sorted(Counter(s["stage_count"] for d, s in docs.items() if d in doc_patients).items()))
    enc_docs = {k: {r.source_doc_id for r in v} for k, v in by_enc.items()}
    blocked = Counter(g for r in records if r.label and (g := _label_gate(r, policy, enc_docs[(r.pseudo_patient_id, r.encounter_id)], docs)))
    report = {
        "tool_version": TOOL_VERSION,
        "records_sha256": records_sha256(records),
        "training_ready": not blockers,
        "fatal_blockers": blockers,
        "training_blockers": blockers,  # legacy alias of fatal_blockers
        "warnings": warnings,
        "info": {
            "modality_basis": "rule-based page classifier output: PROVISIONAL, not human-verified",
            "unlabelled_records": sum(1 for r in records if not r.label),
            "label_policy": {"approval_basis": policy.approval_basis, "approval_date": policy.approval_date or None,
                             "policy_sha256": policy.policy_sha256 or None},
        },
        "n_records": len(records), "n_patients": len(patients),
        "n_encounters": len(by_enc), "n_documents": len({r.source_doc_id for r in records}),
        "encounters_by_modality": dict(modality),
        "encounters_per_patient": {str(k): v for k, v in sorted(enc_per_patient.items())},
        "documents_without_manifest": missing_docs,
        "documents_shared_across_patients": shared,
        "encounter_ids_shared_across_patients": multi_patient_enc,
        "duplicate_record_rows": [list(k) for k in dup_rows],
        "documents_with_high_review_fraction": review_heavy,
        "stage_count_distribution": stage_dist,
        "problems": {"conflicting_labels_in_encounter": conflicting} if conflicting else {},
        "manifest_issues": list(manifest_issues or []),
        "labels": {"labelled_records": sum(1 for r in records if r.label), "blocked": dict(blocked),
                   "usable_for_training": sum(1 for r in eligible if r.label)},
        "excluded_encounters_by_reason": dict(sorted(excl_reasons.items())),
        "eligible": {
            "n_encounters": len(eligible_keys), "n_patients": len(eligible_patients), "n_records": len(eligible),
            "eligible_set_sha256": records_sha256(eligible),
            "excluded_encounter_ids": sorted({k[1] for k, v in excluded.items() if v}),
        },
        "limitations": [
            "Modality counts come from a rule/OCR page classifier whose recall is imperfect: provisional.",
            "Duplicate detection is exact (content hash) only; re-scans and near-duplicate pages are NOT detected.",
            "Patient/encounter identity is supplied by the hospital mapping and cannot be verified from the PDFs.",
            "No clinical target or reference standard is defined; passing this audit does not validate any label.",
        ],
    }
    encounters = {k: {"records": v, "reasons": sorted(excluded.get(k, ())), "review": sorted(review.get(k, ())),
                      "label": resolved_label.get(k)} for k, v in by_enc.items()}
    return Analysis(report=report, eligible=eligible, encounters=encounters)


def audit(records: list[Record], docs: dict[str, dict], approved_label_sources: set[str] | None = None, *,
          policy: AuditPolicy | None = None, manifest_issues: list[str] | None = None) -> dict:
    if policy is None:
        policy = AuditPolicy(approved_label_sources=frozenset(approved_label_sources or ()))
    return analyze(records, docs, policy, manifest_issues).report


def select_eligible(records: list[Record], docs: dict[str, dict], policy: AuditPolicy,
                    manifest_issues: list[str] | None = None) -> tuple[list[Record], dict]:
    """The ONLY supported training input. Empty unless the whole audit is training_ready."""
    a = analyze(records, docs, policy, manifest_issues)
    return (a.eligible if a.report["training_ready"] else []), a.report


# ============================================================================ canonical paired manifest
def build_paired_manifest(records: list[Record], docs: dict[str, dict], policy: AuditPolicy,
                          manifest_issues: list[str] | None = None, split_table: list[tuple] | None = None,
                          split_meta: dict | None = None) -> dict:
    """One entry per (patient, encounter), joined ONLY through the supplied hospital mapping.

    Nothing is paired by file name, page order, visual similarity or stage count. Ambiguous or conflicting
    associations are flagged ``needs_review`` and never merged. No OCR text, names or file names appear.
    """
    a = analyze(records, docs, policy, manifest_issues)
    split_of = {(p, e): s for p, e, s, _g in (split_table or [])}
    encounters = []
    for (pid, eid), info in sorted(a.encounters.items()):
        recs = sorted(info["records"], key=Record.sort_key)
        doc_ids = sorted({r.source_doc_id for r in recs})
        documents = []
        for d in doc_ids:
            s = docs.get(d)
            entry = {"source_doc_id": d, "manifest_available": s is not None}
            if s:
                entry.update({
                    "page_count": s["page_count"], "ecg_pages": s["ecg_pages"], "ctmt_stage_pages": s["ctmt_stage_pages"],
                    "ctmt_summary_pages": s["ctmt_summary_pages"], "ctmt_st_table_pages": s["ctmt_st_table_pages"],
                    "uncertain_pages": s["uncertain_pages"], "review_required_pages": s["review_required_pages"],
                    "ctmt_stage_order_source": s["stage_order_source"], "document_flags": s["flags"]})
            documents.append(entry)
        found = [docs[d] for d in doc_ids if d in docs]
        ecg, ctmt = ("unknown", "unknown") if len(found) < len(doc_ids) else _modalities(found)
        stage_docs = [d for d in found if d["stage_count"] > 0]
        labels = []
        for r in recs:
            if r.label:
                g = _label_gate(r, policy, set(doc_ids), docs)
                labels.append({"source_doc_id": r.source_doc_id, **{f: getattr(r, f) for f in LABEL_FIELDS},
                               "label_eligible": g is None, "label_blocked_reason": g})
        encounters.append({
            "pseudo_patient_id": pid, "encounter_id": eid,
            "review_status": "needs_review" if info["review"] else "ok", "review_reasons": list(info["review"]),
            "documents": documents,
            "modality": {"ecg": ecg, "ctmt": ctmt, "paired": ecg == "present" and ctmt == "present", "provisional": True},
            # variable stage count; None = ambiguous because several CTMT documents contribute stages
            "ctmt_stage_count": (stage_docs[0]["stage_count"] if len(stage_docs) == 1 else (0 if not stage_docs else None)),
            "labels": labels,
            "training_eligibility": {"eligible": a.report["training_ready"] and not info["reasons"],
                                     "exclusion_reasons": info["reasons"]},
            "split": split_of.get((pid, eid), "unassigned"),
        })
    return {
        "schema_name": PAIRED_MANIFEST_SCHEMA[0], "schema_version": PAIRED_MANIFEST_SCHEMA[1],
        "tool_version": TOOL_VERSION, "pseudonym_scheme_version": PSEUDONYM_SCHEME_VERSION,
        "records_sha256": a.report["records_sha256"],
        "modality_basis": "rule_based_page_classifier_provisional",
        "clinical_target": "unfinalized",
        "pairing_basis": "hospital_supplied_patient_encounter_mapping_only",
        "training_ready": a.report["training_ready"], "fatal_blockers": a.report["fatal_blockers"],
        "split": ({**split_meta, "stratified": False} if split_meta else None),
        "encounters": encounters,
    }


_FORBIDDEN_KEYS = {"text", "ocr", "ocr_text", "filename", "file_name", "name", "mrn", "patient_name"}


def _walk_keys(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk_keys(v)


def validate_paired_manifest(m: dict) -> list[str]:
    """Structural validator for consumers/tests. Returns problems (empty == valid)."""
    errs: list[str] = []
    if m.get("schema_name") != PAIRED_MANIFEST_SCHEMA[0] or m.get("schema_version") != PAIRED_MANIFEST_SCHEMA[1]:
        errs.append("unsupported schema_name/schema_version")
    seen: set[tuple[str, str]] = set()
    for i, e in enumerate(m.get("encounters", [])):
        k = (e.get("pseudo_patient_id", ""), e.get("encounter_id", ""))
        if not (PSEUDO_RE.match(k[0]) and PSEUDO_RE.match(k[1])):
            errs.append(f"encounter[{i}]: invalid patient/encounter id")
        if k in seen:
            errs.append(f"encounter[{i}]: duplicate (patient, encounter) key")
        seen.add(k)
        if e.get("review_status") not in ("ok", "needs_review"):
            errs.append(f"encounter[{i}]: invalid review_status")
        if e.get("split") not in (*SPLIT_NAMES, "unassigned"):
            errs.append(f"encounter[{i}]: invalid split")
        for d in e.get("documents", []):
            if not DOC_ID_RE.match(d.get("source_doc_id", "")):
                errs.append(f"encounter[{i}]: invalid source_doc_id")
            for fld in ("ecg_pages", "ctmt_summary_pages", "ctmt_st_table_pages", "uncertain_pages", "review_required_pages"):
                if any((not isinstance(p, int)) or p < 1 or p > d.get("page_count", 0) for p in d.get(fld, [])):
                    errs.append(f"encounter[{i}]: page number out of range in {fld}")
        if e.get("training_eligibility", {}).get("eligible") and e.get("review_status") != "ok":
            errs.append(f"encounter[{i}]: eligible but flagged for review")
    if _FORBIDDEN_KEYS & {str(k).lower() for k in _walk_keys(m)}:
        errs.append("manifest contains a forbidden text/name/filename key")
    return errs


# ============================================================================ patient-level split
def patient_groups(records: list[Record]) -> dict[str, str]:
    """patient -> group id. Patients are merged (union-find) when they share a document OR an encounter id,
    so transitive links cannot straddle splits. The root is the smallest patient id (deterministic)."""
    parent: dict[str, str] = {r.pseudo_patient_id: r.pseudo_patient_id for r in records}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    owners: dict[tuple[str, str], str] = {}
    for r in records:
        for tag, ident in (("doc", r.source_doc_id), ("enc", r.encounter_id)):
            owner = owners.setdefault((tag, ident), r.pseudo_patient_id)
            a, b = find(owner), find(r.pseudo_patient_id)
            if a != b:
                parent[max(a, b)] = min(a, b)
    return {p: find(p) for p in parent}


def _validate_fractions(fractions) -> tuple[float, float, float]:
    try:
        fr = tuple(float(x) for x in fractions)
    except (TypeError, ValueError) as exc:
        raise ValueError("fractions must be three numbers") from exc
    if len(fr) != 3 or not all(math.isfinite(x) and x >= 0 for x in fr) or abs(sum(fr) - 1.0) > 1e-6:
        raise ValueError("fractions must be three finite non-negative numbers that sum to 1")
    if fr[0] <= 0:
        raise ValueError("the train fraction must be greater than 0")
    return fr  # type: ignore[return-value]


def patient_level_split(records: list[Record], seed: int = 0,
                        fractions: tuple[float, float, float] = (0.7, 0.15, 0.15)) -> dict[str, str]:
    """Not stratified: no approved target exists. Deterministic and independent of input order."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    fractions = _validate_fractions(fractions)
    if not records:
        raise ValueError("no records to split")
    groups = patient_groups(records)
    members: dict[str, list[str]] = defaultdict(list)
    for p, g in groups.items():
        members[g].append(p)
    ranked = sorted(members, key=lambda g: hashlib.sha256(f"{seed}:{g}".encode()).hexdigest())
    n = len(ranked)
    nonzero = sum(1 for f in fractions if f > 0)
    if n < nonzero:
        raise ValueError(f"cohort has only {n} independent patient group(s); {nonzero} are needed so every requested "
                         "split is non-empty (patients sharing documents/encounters count as one group)")
    n_val, n_test = round(n * fractions[1]), round(n * fractions[2])
    if fractions[1] > 0:
        n_val = max(n_val, 1)
    if fractions[2] > 0:
        n_test = max(n_test, 1)
    n_train = n - n_val - n_test
    if n_train < 1:
        raise ValueError("cohort too small for the requested fractions")
    assignment: dict[str, str] = {}
    for i, g in enumerate(ranked):
        split = "train" if i < n_train else "val" if i < n_train + n_val else "test"
        for p in members[g]:
            assignment[p] = split
    return assignment


def split_warnings(records: list[Record]) -> list[str]:
    n = len(set(patient_groups(records).values()))
    if n < 10:
        return [f"only {n} independent patient groups: validation/test sets are too small to be statistically meaningful"]
    return []


def split_rows(records: list[Record], assignment: dict[str, str]) -> list[tuple[str, str, str, str]]:
    """(patient, encounter, split, group_id): the unambiguous join key to the paired manifest."""
    groups = patient_groups(records)
    return sorted({(r.pseudo_patient_id, r.encounter_id, assignment[r.pseudo_patient_id], groups[r.pseudo_patient_id])
                   for r in records})


def verify_no_leakage(records: list[Record], assignment: dict[str, str]) -> list[str]:
    """Return a list of violations (empty == clean)."""
    errs: list[str] = []
    doc_split: dict[str, set[str]] = defaultdict(set)
    pat_split: dict[str, set[str]] = defaultdict(set)
    enc_split: dict[str, set[str]] = defaultdict(set)
    for r in records:
        s = assignment.get(r.pseudo_patient_id)
        if s is None:
            errs.append(f"patient {r.pseudo_patient_id} has no split")
            continue
        if s not in SPLIT_NAMES:
            errs.append(f"patient {r.pseudo_patient_id} has invalid split name")
        pat_split[r.pseudo_patient_id].add(s)
        doc_split[r.source_doc_id].add(s)
        enc_split[r.encounter_id].add(s)
    in_records = {r.pseudo_patient_id for r in records}
    errs += [f"assignment contains patient {p} that is not in the records" for p in sorted(set(assignment) - in_records)]
    errs += [f"patient {p} spans splits {sorted(s)}" for p, s in pat_split.items() if len(s) > 1]
    errs += [f"document {d} spans splits {sorted(s)}" for d, s in doc_split.items() if len(s) > 1]
    errs += [f"encounter {e} spans splits {sorted(s)}" for e, s in enc_split.items() if len(s) > 1]
    return errs


def verify_split_table(records: list[Record], rows: list[tuple[str, str, str, str]]) -> list[str]:
    """Check an encounter-level splits table against the records (every encounter exactly once, no leakage)."""
    errs: list[str] = []
    keys = Counter((p, e) for p, e, _s, _g in rows)
    errs += [f"encounter {e} appears more than once in the split table" for (_p, e), c in keys.items() if c > 1]
    want = {(r.pseudo_patient_id, r.encounter_id) for r in records}
    errs += [f"encounter {e} has no split row" for (_p, e) in sorted(want - set(keys))]
    errs += [f"split row for unknown encounter {e}" for (_p, e) in sorted(set(keys) - want)]
    per_patient: dict[str, set[str]] = defaultdict(set)
    for p, _e, s, _g in rows:
        per_patient[p].add(s)
    errs += [f"patient {p} has encounters in several splits" for p, s in per_patient.items() if len(s) > 1]
    errs += verify_no_leakage(records, {p: sorted(s)[0] for p, s in per_patient.items()})
    return errs


def _read_split_rows(path: Path) -> list[tuple[str, str, str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        need = ("pseudo_patient_id", "encounter_id", "split", "split_group_id")
        if any(c not in (rd.fieldnames or []) for c in need):
            raise DatasetInputError([f"splits file must have columns {list(need)}"])
        return [(r["pseudo_patient_id"], r["encounter_id"], r["split"], r["split_group_id"]) for r in rd]


# ============================================================================ CLI
_POLICY_SCHEMA = "label_policy/1"


def load_label_policy(path: Path, base: AuditPolicy | None = None) -> AuditPolicy:
    """Load an APPROVED label policy file. Drafts/templates (status != "approved", TODO text, empty lists) are
    rejected so that copying the template can never switch label eligibility on. The approver's identity stays in
    the file; outputs only carry the approval date and the file's SHA-256 so approvals are traceable."""
    raw_bytes = Path(path).read_bytes()
    try:
        raw = json.loads(raw_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise DatasetInputError(["label policy is not valid JSON"]) from None
    issues: list[str] = []
    if not isinstance(raw, dict) or raw.get("schema_version") != _POLICY_SCHEMA:
        raise DatasetInputError([f"label policy schema_version must be '{_POLICY_SCHEMA}'"])
    if raw.get("status") != "approved":
        issues.append("status must be 'approved' (drafts/templates cannot enable label eligibility)")
    who = raw.get("approved_by")
    if not isinstance(who, str) or not who.strip() or "TODO" in who.upper():
        issues.append("approved_by must name the approving authority")
    try:
        import datetime as _dt
        _dt.date.fromisoformat(str(raw.get("approval_date", "")))
    except ValueError:
        issues.append("approval_date must be an ISO date (YYYY-MM-DD)")
    lists: dict[str, frozenset] = {}
    for k in ("approved_label_sources", "approved_taxonomy_versions", "approved_outcome_time_points"):
        v = raw.get(k)
        if not (isinstance(v, list) and v and all(isinstance(x, str) and TOKEN_RE.match(x) for x in v)):
            issues.append(f"{k} must be a non-empty list of code tokens")
        else:
            lists[k] = frozenset(v)
    if issues:
        raise DatasetInputError(issues)
    b = base or AuditPolicy()
    return AuditPolicy(
        approved_label_sources=lists["approved_label_sources"], approved_taxonomy_versions=lists["approved_taxonomy_versions"],
        approved_outcome_time_points=lists["approved_outcome_time_points"], required_label_fields=b.required_label_fields,
        review_fraction_flag=b.review_fraction_flag, min_eligible_patients=b.min_eligible_patients,
        require_modalities=b.require_modalities, approval_basis="policy_file", approval_date=str(raw["approval_date"]),
        policy_sha256=hashlib.sha256(raw_bytes).hexdigest())


def _csv_set(v: str) -> frozenset:
    return frozenset(x.strip() for x in v.split(",") if x.strip())


def _policy_from_args(a) -> AuditPolicy:
    mods = _csv_set(a.require_modalities)
    if not mods <= {"ecg", "ctmt"}:
        raise DatasetInputError(["--require-modalities accepts only: ecg, ctmt"])
    fields = _csv_set(a.require_label_fields)
    if not fields <= set(LABEL_FIELDS) - {"label"}:
        raise DatasetInputError([f"--require-label-fields accepts only: {sorted(set(LABEL_FIELDS) - {'label'})}"])
    base = AuditPolicy(required_label_fields=tuple(sorted(fields)), min_eligible_patients=a.min_patients,
                       require_modalities=mods)
    cli_approvals = (a.approved_label_sources, a.approved_taxonomy_versions, a.approved_outcome_time_points)
    if a.label_policy:
        if any(cli_approvals):
            raise DatasetInputError(["use EITHER --label-policy OR the --approved-* flags, not both"])
        return load_label_policy(Path(a.label_policy), base)
    return AuditPolicy(approved_label_sources=_csv_set(a.approved_label_sources),
                       approved_taxonomy_versions=_csv_set(a.approved_taxonomy_versions),
                       approved_outcome_time_points=_csv_set(a.approved_outcome_time_points),
                       required_label_fields=base.required_label_fields, min_eligible_patients=base.min_eligible_patients,
                       require_modalities=base.require_modalities)


def _add_policy_args(p) -> None:
    p.add_argument("--approved-label-sources", default="")
    p.add_argument("--approved-taxonomy-versions", default="")
    p.add_argument("--approved-outcome-time-points", default="")
    p.add_argument("--label-policy", help="approved label-policy JSON (preferred: records who approved and when)")
    p.add_argument("--require-label-fields", default="label_taxonomy_version,label_reviewer")
    p.add_argument("--min-patients", type=int, default=10)
    p.add_argument("--require-modalities", default="")


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(Path(path).parent), prefix=".out_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="patient_dataset")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("pseudonymize"); p1.add_argument("--in", dest="src", required=True); p1.add_argument("--out", required=True)
    p1.add_argument("--overwrite", action="store_true")
    p2 = sub.add_parser("audit"); p2.add_argument("--records", required=True); p2.add_argument("--manifests", required=True)
    _add_policy_args(p2); p2.add_argument("--json"); p2.add_argument("--eligible-out")
    p4 = sub.add_parser("pair"); p4.add_argument("--records", required=True); p4.add_argument("--manifests", required=True)
    p4.add_argument("--out", required=True); p4.add_argument("--splits"); _add_policy_args(p4)
    p3 = sub.add_parser("split"); p3.add_argument("--records", required=True); p3.add_argument("--out", required=True)
    p3.add_argument("--seed", type=int, default=0); p3.add_argument("--fractions", default="0.7,0.15,0.15")
    p5 = sub.add_parser("verify"); p5.add_argument("--records", required=True); p5.add_argument("--splits", required=True)
    p5.add_argument("--paired-manifest")
    a = ap.parse_args(argv)
    try:
        return _run(a)
    except (DatasetInputError, ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _run(a) -> int:
    if a.cmd == "pseudonymize":
        n = pseudonymize_csv(Path(a.src), Path(a.out), os.environ.get("PSEUDONYM_SECRET", ""), overwrite=a.overwrite)
        print(f"wrote {n} pseudonymised records (scheme v{PSEUDONYM_SCHEME_VERSION}; raw identifier columns dropped)")
        return 0
    records = load_records(Path(a.records))
    if a.cmd == "audit":
        policy = _policy_from_args(a)
        docs, issues = load_manifest_details(Path(a.manifests))
        eligible, rep = select_eligible(records, docs, policy, issues)
        text = json.dumps(rep, indent=2)
        print(text)
        if a.json:
            _atomic_write(Path(a.json), text)
        if a.eligible_out:
            if rep["training_ready"]:
                with Path(a.eligible_out).open("w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=list(OUT_FIELDS), lineterminator="\n")
                    w.writeheader()
                    w.writerows({c: getattr(r, c) for c in OUT_FIELDS} for r in eligible)
                print(f"eligible set written ({len(eligible)} records)", file=sys.stderr)
            else:
                print("NOT READY: eligible set was NOT written (any existing file at that path is stale; "
                      "do not train from it)", file=sys.stderr)
        return 0 if rep["training_ready"] else 3
    if a.cmd == "pair":
        policy = _policy_from_args(a)
        docs, issues = load_manifest_details(Path(a.manifests))
        rows = _read_split_rows(Path(a.splits)) if a.splits else None
        if rows is not None:
            errs = verify_split_table(records, rows)
            if errs:
                raise DatasetInputError(errs)
        m = build_paired_manifest(records, docs, policy, issues, rows, {"source": "splits_file"} if rows else None)
        bad = validate_paired_manifest(m)
        if bad:
            raise DatasetInputError(bad)
        _atomic_write(Path(a.out), json.dumps(m, indent=2))
        print(f"paired manifest written: {len(m['encounters'])} encounters; training_ready={m['training_ready']}")
        return 0
    if a.cmd == "verify":
        rows = _read_split_rows(Path(a.splits))
        errs = verify_split_table(records, rows)
        if a.paired_manifest:
            pm = json.loads(Path(a.paired_manifest).read_text(encoding="utf-8"))
            errs += validate_paired_manifest(pm)
            split_of = {(p, e): s for p, e, s, _g in rows}
            errs += [f"paired manifest split disagrees with the splits file for encounter {e['encounter_id']}"
                     for e in pm.get("encounters", []) if e.get("split") != "unassigned"
                     and split_of.get((e["pseudo_patient_id"], e["encounter_id"])) != e["split"]]
        if errs:
            print("\n".join(errs[:MAX_REPORTED_ERRORS]), file=sys.stderr)
            return 1
        print("split verified: no patient, encounter or document crosses a split boundary")
        return 0
    fr = tuple(float(x) for x in a.fractions.split(","))
    assignment = patient_level_split(records, a.seed, fr)  # type: ignore[arg-type]
    errs = verify_no_leakage(records, assignment)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 1
    rows = split_rows(records, assignment)
    with Path(a.out).open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["pseudo_patient_id", "encounter_id", "split", "split_group_id"])
        w.writerows(rows)
    meta = {"seed": a.seed, "fractions": list(fr), "stratified": False, "records_sha256": records_sha256(records),
            "n_patients": len(assignment), "n_groups": len(set(patient_groups(records).values())), "tool_version": TOOL_VERSION}
    _atomic_write(Path(str(a.out) + ".meta.json"), json.dumps(meta, indent=2))
    for msg in split_warnings(records):
        print(f"WARNING: {msg}", file=sys.stderr)
    print(dict(Counter(assignment.values())), "patients; split is NOT stratified (no approved target); leakage check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
