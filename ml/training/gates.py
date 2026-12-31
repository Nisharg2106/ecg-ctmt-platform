"""Safety gates for model training. Stdlib only (plus the Phase 3 dataset tool to recompute a hash).

CLINICAL training (any model whose output could inform patient care) is blocked unless the Phase 3 audit certifies an
approved, verified, leakage-checked eligible set. NO clinical prediction target, label policy or reference standard has
been approved for this project, so on the current data every check below fails by design.

    python ml/training/gates.py --audit audit.json --eligible eligible.csv      (exit 0 = clear, 3 = blocked)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_DATASETS = Path(__file__).resolve().parents[1] / "datasets"


class TrainingBlocked(RuntimeError):
    def __init__(self, reasons: list[str]) -> None:
        self.reasons = reasons
        super().__init__("; ".join(reasons))


def clinical_training_blockers(audit_path: Path | None, eligible_csv: Path | None) -> list[str]:
    """Every reason clinical supervised training must NOT start (empty list == all gates clear)."""
    if audit_path is None or eligible_csv is None:
        return ["no dataset audit and eligible-record export supplied (run `patient_dataset.py audit --label-policy ... "
                "--eligible-out ...` first)"]
    try:
        audit = json.loads(Path(audit_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["audit file is missing or not valid JSON"]
    if not isinstance(audit, dict):
        return ["audit file has an unexpected structure"]
    reasons: list[str] = []
    if audit.get("training_ready") is not True:
        reasons.append("dataset audit says training_ready is not true")
    if audit.get("fatal_blockers"):
        reasons.append(f"{len(audit['fatal_blockers'])} fatal dataset blocker(s) remain")
    policy = (audit.get("info") or {}).get("label_policy") or {}
    if policy.get("approval_basis") != "policy_file" or not policy.get("policy_sha256"):
        reasons.append("labels were not approved through a recorded policy file (CLI-flag approval is not accepted for clinical training)")
    elig = audit.get("eligible") or {}
    if not isinstance(elig.get("n_encounters"), int) or elig["n_encounters"] < 1:
        reasons.append("the audit lists no eligible encounters")
    # The exported file must be exactly the set the audit certified (a stale/edited file is refused).
    try:
        if str(_DATASETS) not in sys.path:
            sys.path.insert(0, str(_DATASETS))
        import patient_dataset as pdset  # noqa: PLC0415

        recs = pdset.load_records(Path(eligible_csv))
        if pdset.records_sha256(recs) != elig.get("eligible_set_sha256") or len(recs) != elig.get("n_records"):
            reasons.append("eligible-record file does not match the audited eligible set (stale or modified)")
    except Exception:  # unreadable/invalid export: never leak content, just block
        reasons.append("eligible-record file is missing or invalid")
    return reasons


def require_clinical_training_clear(audit_path: Path | None, eligible_csv: Path | None) -> None:
    reasons = clinical_training_blockers(audit_path, eligible_csv)
    if reasons:
        raise TrainingBlocked(reasons)


def require_research_only_ack(acknowledged: bool) -> None:
    """Scripts that train on public/other datasets may run only as clearly-labelled research, never as project models."""
    if not acknowledged:
        raise TrainingBlocked([
            "this script trains a diagnostic-style model on a public dataset; it is RESEARCH ONLY and its output must not be "
            "registered, served or cited as project performance. Re-run with --research-only to acknowledge."])


RESEARCH_ONLY_TAGS = {"research_only": "true", "clinical_use": "false", "project_label_policy_approved": "false"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--audit", type=Path)
    ap.add_argument("--eligible", type=Path)
    a = ap.parse_args(argv)
    reasons = clinical_training_blockers(a.audit, a.eligible)
    if reasons:
        print("CLINICAL TRAINING BLOCKED:\n  - " + "\n  - ".join(reasons), file=sys.stderr)
        return 3
    print("clinical training gates clear (this does NOT approve deployment or clinical use)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
