"""Reproducible page-classifier baselines: grouped cross-validation + JSON checkpoint + run record.

  build-features --pdf-dir DIR --manifests DIR --out features.csv        (renders PDFs: PHI stays local, output is numeric)
  run --features features.csv --labels labels.csv --manifests DIR --out-dir RUN [--records records.csv] [--seed 0]
      [--development-only]

Evaluation honesty rules enforced here:
  * labels that are not human_verified are NEVER used for headline results. With zero verified labels the run is BLOCKED;
    --development-only runs on unverified labels and stamps the result DEVELOPMENT_ONLY (agreement with drafts, not accuracy).
  * cross-validation folds are grouped by PATIENT (patients sharing a document are merged); disjointness is asserted.
  * simpler baselines (majority class, the existing rule classifier) are always reported next to learned models.
Exit codes: 0 ok, 2 input error, 3 blocked.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
for sub in (HERE, HERE.parents[1] / "evaluation", HERE.parents[1] / "datasets"):
    sys.path.insert(0, str(sub))

import eval_page_classification as ev  # noqa: E402
from features import FEATURE_NAMES, FEATURES_VERSION, page_features  # noqa: E402
from metrics import TRUTH, brier, ece, report  # noqa: E402
from models import FACTORIES, LinearModel, canonical_sha256, export_linear, fit_predict_proba, make_logreg  # noqa: E402

RUN_SCHEMA = "page-classifier-run/1"
STATUS_BLOCKED = "BLOCKED_NO_HUMAN_VERIFIED_LABELS"
STATUS_DEV = "DEVELOPMENT_ONLY_UNVERIFIED_LABELS"
STATUS_VERIFIED = "HUMAN_VERIFIED_LABELS"
BANNER = {
    STATUS_BLOCKED: "No human-verified labels: nothing was trained or evaluated.",
    STATUS_DEV: ("DEVELOPMENT ONLY: labels are NOT human-verified, so figures below measure agreement with draft annotations, not "
                 "accuracy. Do not cite as performance. Small cohort; classes with few examples are not meaningful."),
    STATUS_VERIFIED: "Labels are human-verified; figures are out-of-fold on THIS cohort only (not clinical or real-world validation).",
}
ABSTAIN_THRESHOLDS = (0.5, 0.7, 0.9)


class RunInputError(ValueError):
    pass


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ---------------------------------------------------------------- build-features
def build_features(pdf_dir: Path, manifests: Path, out: Path) -> int:
    import pypdfium2 as pdfium  # backend dependency; imported lazily so the rest of this module needs no PDF stack

    from_rot: dict[tuple[str, int], int] = {}
    for mf in sorted(Path(manifests).rglob("manifest.json")):
        m = json.loads(mf.read_text(encoding="utf-8"))
        for p in m["pages"]:
            from_rot[(m["source_doc_id"], p["page_number"])] = int(p.get("rotation_cw_deg", 0))
    rows, seen_docs = [], set()
    for pdf in sorted(Path(pdf_dir).glob("*.pdf")):
        data = pdf.read_bytes()
        doc_id = hashlib.sha256(data).hexdigest()[:16]
        if doc_id in seen_docs:
            continue
        seen_docs.add(doc_id)
        doc = pdfium.PdfDocument(data)
        for i in range(len(doc)):
            if (doc_id, i + 1) not in from_rot:
                raise RunInputError(f"no manifest entry for a page of document {doc_id}: run the PDF pipeline first")
            page = doc[i]
            w, h = page.get_size()
            scale = min(100 / 72.0, (3000 / max(w, h)))
            gray = page.render(scale=scale, grayscale=True).to_numpy()
            page.close()
            if gray.ndim == 3:
                gray = gray[..., 0]
            gray = np.ascontiguousarray(np.rot90(gray, k=-(from_rot[(doc_id, i + 1)] // 90) % 4))  # make upright
            rows.append([doc_id, i + 1, *[repr(float(x)) for x in page_features(gray)]])
        doc.close()
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["doc_id", "page", *FEATURE_NAMES])
        w.writerows(rows)
    print(f"wrote {len(rows)} pages from {len(seen_docs)} documents ({FEATURES_VERSION})")
    return 0


# ---------------------------------------------------------------- data assembly
def load_feature_table(path: Path) -> dict[tuple[str, int], np.ndarray]:
    out: dict[tuple[str, int], np.ndarray] = {}
    with Path(path).open(newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        if list(rd.fieldnames or [])[2:] != list(FEATURE_NAMES):
            raise RunInputError("feature table columns do not match this FEATURES_VERSION: rebuild it")
        for i, r in enumerate(rd, start=2):
            try:
                key = (r["doc_id"], int(r["page"]))
                vec = np.array([float(r[c]) for c in FEATURE_NAMES])
            except (TypeError, ValueError):
                raise RunInputError(f"features line {i}: malformed row") from None
            if not np.isfinite(vec).all() or key in out:
                raise RunInputError(f"features line {i}: non-finite value or duplicate (doc, page) key")
            out[key] = vec
    return out


def patient_group_of(docs: list[str], records_csv: Path | None) -> tuple[dict[str, str], str]:
    """doc -> patient group. Without a records file each document is its own group (documented limitation)."""
    if records_csv is None:
        return {d: d for d in docs}, "each document treated as a separate patient (patient identity not supplied)"
    import patient_dataset as pdset

    recs = pdset.load_records(Path(records_csv))
    groups = pdset.patient_groups(recs)
    doc_group: dict[str, str] = {}
    for r in recs:
        doc_group[r.source_doc_id] = groups[r.pseudo_patient_id]
    unknown = sorted(set(docs) - set(doc_group))
    if unknown:
        raise RunInputError(f"{len(unknown)} labelled document(s) are not in the records file (patient unknown)")
    return {d: doc_group[d] for d in docs}, "patient groups from the records file (patients sharing a document are merged)"


def assert_group_disjoint(groups: list[str], train_idx: np.ndarray, test_idx: np.ndarray) -> None:
    """Defence in depth: a patient group must never be on both sides of a fold (page-level leakage)."""
    g = np.asarray(groups)
    both = set(g[train_idx]) & set(g[test_idx])
    if both:
        raise AssertionError(f"leakage: {len(both)} patient group(s) appear in both train and test")


def grouped_folds(groups: list[str]) -> list[tuple[np.ndarray, np.ndarray]]:
    """Leave-one-patient-group-out (deterministic). Asserts train/test groups are disjoint."""
    g = np.array(groups)
    folds = []
    for grp in sorted(set(groups)):
        te = np.where(g == grp)[0]
        tr = np.where(g != grp)[0]
        assert_group_disjoint(groups, tr, te)
        folds.append((tr, te))
    return folds


# ---------------------------------------------------------------- run
def run(a: argparse.Namespace) -> int:
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    labels = ev.load_labels(Path(a.labels))
    usable = [r for r in labels if r["truth"] in TRUTH]
    unlabelable = len(labels) - len(usable)
    verified = [r for r in usable if r["verified"]]
    if verified and len(verified) == len(usable):
        status, rows = STATUS_VERIFIED, usable
    elif verified:
        status, rows = STATUS_VERIFIED, verified               # strict: unverified rows are dropped, never mixed in
    elif a.development_only:
        status, rows = STATUS_DEV, usable
    else:
        status, rows = STATUS_BLOCKED, []
    record = {"schema": RUN_SCHEMA, "status": status, "banner": BANNER[status], "seed": a.seed,
              "label_counts": {"rows": len(labels), "unlabelable_excluded": unlabelable, "verified": len(verified),
                               "used": len(rows), "unverified_dropped": len(usable) - len(verified) if verified else 0}}
    if status == STATUS_BLOCKED:
        (out_dir / "run.json").write_text(json.dumps(record, indent=2))
        print(f"{status}: provide human-verified labels (human_verified=true) or pass --development-only for a stamped dry run",
              file=sys.stderr)
        return 3

    feats = load_feature_table(Path(a.features))
    manif = ev.load_manifests(Path(a.manifests))
    missing_f = [(r["doc"], r["page"]) for r in rows if (r["doc"], r["page"]) not in feats]
    missing_m = [(r["doc"], r["page"]) for r in rows if (r["doc"], r["page"]) not in manif]
    if missing_f or missing_m:
        raise RunInputError(f"{len(missing_f)} labelled page(s) have no features and {len(missing_m)} have no manifest prediction "
                            "(nothing is silently dropped)")
    rows = sorted(rows, key=lambda r: (r["doc"], r["page"]))
    X = np.stack([feats[(r["doc"], r["page"])] for r in rows])
    y = [r["truth"] for r in rows]
    y_idx = np.array([TRUTH.index(c) for c in y])
    doc_group, group_note = patient_group_of(sorted({r["doc"] for r in rows}), Path(a.records) if a.records else None)
    groups = [doc_group[r["doc"]] for r in rows]
    folds = grouped_folds(groups)
    record.update({"patient_grouping": group_note, "n_patient_groups": len(set(groups)), "n_folds": len(folds),
                   "cv": "leave-one-patient-group-out", "features_version": FEATURES_VERSION,
                   "inputs_sha256": {"features": sha256_file(Path(a.features)), "labels": sha256_file(Path(a.labels))},
                   "environment": {"python": platform.python_version(), "numpy": np.__version__, "sklearn": __import__("sklearn").__version__}})

    results: dict[str, dict] = {}
    oof_prob: dict[str, np.ndarray] = {}
    for name, factory in FACTORIES.items():
        prob = np.zeros((len(rows), len(TRUTH)))
        for tr, te in folds:
            prob[te] = fit_predict_proba(factory, a.seed, X[tr], [y[i] for i in tr], X[te])
        pred = [TRUTH[int(i)] for i in prob.argmax(axis=1)]
        res = report(y, pred)
        res["calibration"] = {"ece_10bin": round(ece(prob, y_idx), 4), "brier": round(brier(prob, y_idx), 4),
                              "note": "uncalibrated model probabilities; tiny cohort so these are unstable"}
        if name != "majority_class":
            res["abstention_sweep"] = {}
            for t in ABSTAIN_THRESHOLDS:
                keep = prob.max(axis=1) >= t
                res["abstention_sweep"][str(t)] = {
                    "coverage": round(float(keep.mean()), 3),
                    "accuracy_on_covered": round(float((prob.argmax(axis=1)[keep] == y_idx[keep]).mean()), 3) if keep.any() else None}
        results[name] = res
        oof_prob[name] = prob
    rule_pred = [manif[(r["doc"], r["page"])]["page_type"] for r in rows]
    results["rule_ocr_baseline"] = report(y, rule_pred)
    results["rule_ocr_baseline"]["note"] = "existing pipeline predictions (no training); 'uncertain' counts as an abstention"
    record["results"] = results

    # final model on ALL rows: a development artefact, stamped with its status
    pipe = make_logreg(a.seed)
    pipe.fit(X, y_idx)
    ckpt = export_linear(pipe)
    ckpt["status"], ckpt["banner"] = status, BANNER[status]
    ckpt["trained_on"] = {"n_pages": len(rows), "n_patient_groups": len(set(groups)), "labels_human_verified": status == STATUS_VERIFIED}
    ckpt["not_for_clinical_use"] = True
    ck_path = out_dir / "page_classifier_logreg.json"
    ck_path.write_text(json.dumps(ckpt, indent=2, sort_keys=True))
    record["checkpoint"] = {"file": ck_path.name, "sha256": sha256_file(ck_path)}
    record["run_sha256"] = canonical_sha256({k: v for k, v in record.items() if k != "run_sha256"})
    (out_dir / "run.json").write_text(json.dumps(record, indent=2, sort_keys=True))
    print(f"{status}: wrote run.json (run_sha256 {record['run_sha256'][:12]}) and checkpoint")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build-features"); b.add_argument("--pdf-dir", required=True); b.add_argument("--manifests", required=True); b.add_argument("--out", required=True)
    r = sub.add_parser("run")
    for k in ("--features", "--labels", "--manifests", "--out-dir"):
        r.add_argument(k, required=True)
    r.add_argument("--records"); r.add_argument("--seed", type=int, default=0); r.add_argument("--development-only", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "build-features":
            return build_features(Path(a.pdf_dir), Path(a.manifests), Path(a.out))
        return run(a)
    except (RunInputError, ev.EvalInputError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
