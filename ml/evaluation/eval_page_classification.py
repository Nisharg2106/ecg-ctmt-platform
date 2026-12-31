"""Evaluate the PDF page classifier against HUMAN-VERIFIED page labels.

Usage:
    python ml/evaluation/eval_page_classification.py --labels page_labels.csv --manifests <dir with */manifest.json> [--json out.json]
        [--include-unverified]   # development only: also scores unverified/AI-drafted rows, flagged as such

Labels CSV columns (all required): doc_id, page, page_type, ctmt_subtype, annotator, human_verified
  page_type in {ecg, ctmt, other, unlabelable}; human_verified in {true, false}; ctmt_subtype only for ctmt.
  'unlabelable' pages are counted and excluded from metrics. 'uncertain' is a classifier OUTPUT, not ground truth.

Safeguards:
  * Metrics use ONLY rows with human_verified=true (unless --include-unverified, which marks the result
    development-only). With zero verified rows the status is BLOCKED and no metric is produced.
  * Labels with no prediction are scored as errors (accuracy cannot be inflated by missing pages).
  * Malformed rows, unknown classes and duplicate (doc_id, page) keys are rejected with line numbers (no content).
  * Results are about this label set only: never clinical performance, never real-world accuracy.
Stdlib only. Exit codes: 0 = evaluated, 2 = invalid input, 4 = BLOCKED (no human-verified labels).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

TRUTH_CLASSES = ["ecg", "ctmt", "other"]
PRED_CLASSES = ["ecg", "ctmt", "other", "uncertain"]
NO_PRED = "no_prediction"
SUBTYPES = {"stage_capture", "summary_table", "st_table_or_average", "unspecified"}
STATUSES = {"extracted", "skipped", "held_for_review", "failed"}
REQUIRED_COLS = ("doc_id", "page", "page_type", "ctmt_subtype", "annotator", "human_verified")
DOC_ID_RE = re.compile(r"^[0-9a-f]{16}$")
MAX_ISSUES = 25


class EvalInputError(ValueError):
    def __init__(self, issues: list[str]):
        self.issues = issues
        shown = issues[:MAX_ISSUES]
        super().__init__("; ".join(shown) + (f" (+{len(issues) - len(shown)} more)" if len(issues) > len(shown) else ""))


def load_manifests(root: Path) -> dict[tuple[str, int], dict]:
    out: dict[tuple[str, int], dict] = {}
    issues: list[str] = []
    for n, mf in enumerate(sorted(Path(root).rglob("manifest.json")), start=1):
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
            doc = m["source_doc_id"]
            for p in m["pages"]:
                page = {"page_type": p["page_type"], "extraction_status": p["extraction_status"],
                        "ctmt_subtype": p.get("ctmt_subtype") or "", "review_status": p.get("review_status", "not_required"),
                        "review_reasons": p.get("review_reasons", [])}
                if page["page_type"] not in PRED_CLASSES or page["extraction_status"] not in STATUSES or not isinstance(p["page_number"], int):
                    raise ValueError("unknown class/status/page number")
                key = (doc, p["page_number"])
                if key in out:
                    raise ValueError("duplicate page prediction")
                out[key] = page
            if not DOC_ID_RE.match(str(doc)):
                raise ValueError("bad source_doc_id")
        except (KeyError, TypeError, ValueError, OSError) as exc:
            issues.append(f"manifest #{n}: malformed ({type(exc).__name__})")
    if issues:
        raise EvalInputError(issues)
    return out


def load_labels(path: Path) -> list[dict]:
    issues: list[str] = []
    rows: list[dict] = []
    seen: set[tuple[str, int]] = set()
    with Path(path).open(newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLS if c not in (rd.fieldnames or [])]
        if missing:
            raise EvalInputError([f"labels file is missing required column(s): {missing}"])
        for i, r in enumerate(rd, start=2):
            if None in r or any(r.get(c) is None for c in REQUIRED_COLS):
                issues.append(f"line {i}: wrong number of fields")
                continue
            doc, page_s, ptype = r["doc_id"].strip(), r["page"].strip(), r["page_type"].strip().lower()
            sub, hv = r["ctmt_subtype"].strip().lower(), r["human_verified"].strip().lower()
            ok = True
            if not DOC_ID_RE.match(doc):
                issues.append(f"line {i}: doc_id must be a 16-hex content hash"); ok = False
            if not page_s.isdigit() or int(page_s) < 1:
                issues.append(f"line {i}: page must be a positive integer"); ok = False
            if ptype not in (*TRUTH_CLASSES, "unlabelable"):
                issues.append(f"line {i}: page_type must be one of {TRUTH_CLASSES + ['unlabelable']}"); ok = False
            if hv not in ("true", "false"):
                issues.append(f"line {i}: human_verified must be 'true' or 'false'"); ok = False
            if sub and (ptype != "ctmt" or sub not in SUBTYPES):
                issues.append(f"line {i}: ctmt_subtype is only valid for ctmt pages and must be one of {sorted(SUBTYPES)}"); ok = False
            if ok:
                key = (doc, int(page_s))
                if key in seen:
                    issues.append(f"line {i}: duplicate (doc_id, page) key")
                    continue
                seen.add(key)
                rows.append({"doc": doc, "page": int(page_s), "truth": ptype, "sub": sub, "annotator": r["annotator"].strip() or "unknown",
                             "verified": hv == "true", "line": i})
    if issues:
        raise EvalInputError(issues)
    return rows


def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)]


def evaluate(labels_csv: Path, manifests: Path, include_unverified: bool = False) -> dict:
    labels = load_labels(labels_csv)
    preds = load_manifests(manifests)
    n_verified = sum(r["verified"] for r in labels)
    base = {
        "n_label_rows": len(labels), "n_human_verified": n_verified, "n_unverified": len(labels) - n_verified,
        "n_unlabelable_excluded": sum(1 for r in labels if r["truth"] == "unlabelable"),
        "annotators": dict(Counter(r["annotator"] for r in labels)),
        "labels_human_verified": bool(labels) and n_verified == len(labels),
        "disclaimer": "Metrics describe THIS label set only. They are not clinical performance or real-world accuracy.",
    }
    scored = [r for r in labels if r["truth"] != "unlabelable" and (r["verified"] or include_unverified)]
    if not scored:
        return {**base, "status": "BLOCKED_NO_HUMAN_VERIFIED_LABELS", "evidence_grade": "none", "metrics": None,
                "needed": "Human-reviewed page labels (human_verified=true) from a representative set of de-identified "
                          "PDFs, including ECG-only, CTMT-only, mixed, non-relevant (X-ray/lab/blank), rotated/low-quality "
                          "and ambiguous pages, with the annotator recorded."}
    grade = "human_verified" if all(r["verified"] for r in scored) else "DEVELOPMENT_ONLY_includes_unverified_labels"
    conf: Counter = Counter()
    errors: list[dict] = []
    route: Counter = Counter()
    sub_ok = sub_n = n_review = 0
    for r in scored:
        p = preds.get((r["doc"], r["page"]))
        truth = r["truth"]
        if p is None:
            conf[(truth, NO_PRED)] += 1
            route["relevant_no_prediction" if truth != "other" else "non_relevant_no_prediction"] += 1
            errors.append({"doc_id": r["doc"], "page": r["page"], "truth": truth, "pred": NO_PRED})
            continue
        pred = p["page_type"]
        conf[(truth, pred)] += 1
        n_review += p["review_status"] == "required"
        forwarded, st = p["extraction_status"] == "extracted", p["extraction_status"]
        if truth in ("ecg", "ctmt"):
            if forwarded and pred == truth:
                route["relevant_forwarded_to_correct_branch"] += 1
            elif forwarded:
                route["relevant_forwarded_to_WRONG_branch"] += 1
            elif st == "held_for_review":
                route["relevant_held_for_review"] += 1
            elif st == "skipped":
                route["relevant_silently_dropped_as_other"] += 1
            else:
                route["relevant_processing_failed"] += 1
        else:
            route["non_relevant_forwarded_to_model_LEAK" if forwarded else "non_relevant_not_forwarded"] += 1
        if truth == "ctmt" and pred == "ctmt" and r["sub"]:  # only where a subtype was annotated
            sub_n += 1
            sub_ok += int(p["ctmt_subtype"] == r["sub"])
        if truth != pred:
            errors.append({"doc_id": r["doc"], "page": r["page"], "truth": truth, "pred": pred, "status": st})
    cols = PRED_CLASSES + [NO_PRED]
    per_class = {}
    for c in TRUTH_CLASSES:
        tp = conf[(c, c)]
        fp = sum(conf[(t, c)] for t in TRUTH_CLASSES if t != c)
        fn = sum(conf[(c, q)] for q in cols if q != c)
        pr, rc, f1 = prf(tp, fp, fn)
        per_class[c] = {"precision": round(pr, 3), "recall": round(rc, 3), "f1": round(f1, 3),
                        "support": sum(conf[(c, q)] for q in cols)}
    total = len(scored)
    predicted = total - sum(conf[(t, NO_PRED)] for t in TRUTH_CLASSES)
    correct = sum(conf[(c, c)] for c in TRUTH_CLASSES)
    decided = sum(conf[(t, q)] for t in TRUTH_CLASSES for q in ("ecg", "ctmt", "other"))
    n_rel = sum(1 for r in scored if r["truth"] in ("ecg", "ctmt"))
    n_non = total - n_rel
    drop, leak = route["relevant_silently_dropped_as_other"], route["non_relevant_forwarded_to_model_LEAK"]
    return {
        **base, "status": "EVALUATED", "evidence_grade": grade,
        "metrics": {
            "n_pages_scored": total,
            "n_labels_without_prediction": total - predicted,
            "coverage_predicted": round(predicted / total, 3),
            "accuracy_missing_counted_as_error": round(correct / total, 3),
            "accuracy_95ci_wilson": wilson(correct, total),
            "accuracy_on_predicted_only": round(correct / predicted, 3) if predicted else None,
            "abstention_rate_uncertain": round(sum(conf[(t, "uncertain")] for t in TRUTH_CLASSES) / total, 3),
            "review_required_rate": round(n_review / predicted, 3) if predicted else None,
            "decided_rate": round(decided / total, 3),
            "per_class": per_class,
            "confusion_truth_x_pred": {t: {q: conf[(t, q)] for q in cols} for t in TRUTH_CLASSES},
            "ctmt_subtype_accuracy_when_ctmt_detected": round(sub_ok / sub_n, 3) if sub_n else None,
            "ctmt_subtype_n": sub_n,
            "routing": dict(route),
            "unsafe_rates": {
                "relevant_silently_dropped": {"count": drop, "of": n_rel, "rate": round(drop / n_rel, 3) if n_rel else None, "ci95": wilson(drop, n_rel)},
                "non_relevant_leaked_to_model": {"count": leak, "of": n_non, "rate": round(leak / n_non, 3) if n_non else None, "ci95": wilson(leak, n_non)},
            },
        },
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", required=True)
    ap.add_argument("--manifests", required=True)
    ap.add_argument("--json")
    ap.add_argument("--include-unverified", action="store_true", help="development only")
    a = ap.parse_args(argv)
    try:
        res = evaluate(Path(a.labels), Path(a.manifests), a.include_unverified)
    except (EvalInputError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if res["status"] != "EVALUATED":
        print(f"BLOCKED: no human-verified labels ({res['n_label_rows']} rows, {res['n_human_verified']} verified). "
              "AI-drafted labels are not ground truth.\nNeeded: " + res["needed"], file=sys.stderr)
    elif res["evidence_grade"] != "human_verified":
        print("WARNING: includes UNVERIFIED labels; development metrics only.\n", file=sys.stderr)
    print(json.dumps({k: v for k, v in res.items() if k != "errors"}, indent=2))
    if res["status"] == "EVALUATED":
        by_doc: dict[str, list[str]] = defaultdict(list)
        for e in res["errors"]:
            by_doc[e["doc_id"]].append(f"p{e['page']}:{e['truth']}->{e['pred']}")
        print(f"\n{len(res['errors'])} page disagreements (page numbers only, no content):")
        for d, v in by_doc.items():
            print(" ", d, " ".join(v))
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=2), encoding="utf-8")
    return 0 if res["status"] == "EVALUATED" else 4


if __name__ == "__main__":
    sys.exit(main())
