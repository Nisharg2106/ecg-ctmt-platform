"""Evaluation-script tests. Synthetic, non-clinical fixtures only: they test the code, not any model."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evaluation"))
import eval_page_classification as ev  # noqa: E402

D1, D2 = "a" * 16, "b" * 16
H = "doc_id,page,page_type,ctmt_subtype,annotator,human_verified\n"


def page(n, t, st="extracted", sub=None, review="not_required"):
    return {"page_number": n, "page_type": t, "extraction_status": st, "ctmt_subtype": sub, "review_status": review, "review_reasons": []}


def setup(label_rows, manifests):
    d = Path(tempfile.mkdtemp())
    (d / "l.csv").write_text(H + label_rows)
    for i, (doc, pages) in enumerate(manifests.items()):
        (d / f"m{i}").mkdir(); (d / f"m{i}" / "manifest.json").write_text(json.dumps({"source_doc_id": doc, "pages": pages}))
    return d


class EvalTests(unittest.TestCase):
    def run_eval(self, rows, manifests, **kw):
        d = setup(rows, manifests); return ev.evaluate(d / "l.csv", d, **kw)

    def test_perfect_verified_set(self):
        r = self.run_eval(f"{D1},1,ecg,,h,true\n{D1},2,ctmt,stage_capture,h,true\n{D1},3,other,,h,true\n",
                          {D1: [page(1, "ecg"), page(2, "ctmt", sub="stage_capture"), page(3, "other", "skipped")]})
        m = r["metrics"]
        self.assertEqual((r["status"], r["evidence_grade"]), ("EVALUATED", "human_verified"))
        self.assertEqual((m["accuracy_missing_counted_as_error"], m["coverage_predicted"], m["ctmt_subtype_accuracy_when_ctmt_detected"]), (1.0, 1.0, 1.0))
        self.assertTrue(all(v["f1"] == 1.0 for v in m["per_class"].values()))

    def test_empty_labels_are_blocked_not_verified(self):
        r = self.run_eval("", {D1: [page(1, "ecg")]})
        self.assertEqual(r["status"], "BLOCKED_NO_HUMAN_VERIFIED_LABELS")
        self.assertFalse(r["labels_human_verified"]); self.assertIsNone(r["metrics"]); self.assertIn("needed", r)

    def test_ai_drafted_labels_are_not_ground_truth_by_default(self):
        rows = f"{D1},1,ecg,,ai_draft,false\n"
        self.assertEqual(self.run_eval(rows, {D1: [page(1, "ecg")]})["status"], "BLOCKED_NO_HUMAN_VERIFIED_LABELS")
        r = self.run_eval(rows, {D1: [page(1, "ecg")]}, include_unverified=True)
        self.assertEqual(r["evidence_grade"], "DEVELOPMENT_ONLY_includes_unverified_labels")

    def test_mixed_rows_only_verified_are_scored(self):
        r = self.run_eval(f"{D1},1,ecg,,h,true\n{D1},2,ecg,,ai,false\n", {D1: [page(1, "ecg"), page(2, "other", "skipped")]})
        self.assertEqual((r["metrics"]["n_pages_scored"], r["n_unverified"], r["metrics"]["accuracy_missing_counted_as_error"]), (1, 1, 1.0))

    def test_missing_predictions_cannot_inflate_accuracy(self):
        rows = f"{D1},1,ecg,,h,true\n" + "".join(f"{D2},{i},ecg,,h,true\n" for i in range(1, 9))
        m = self.run_eval(rows, {D1: [page(1, "ecg")]})["metrics"]
        self.assertEqual((m["n_labels_without_prediction"], m["coverage_predicted"], m["accuracy_missing_counted_as_error"], m["accuracy_on_predicted_only"]), (8, 0.111, 0.111, 1.0))
        self.assertEqual(m["per_class"]["ecg"]["recall"], 0.111)

    def test_routing_safety_metrics_and_abstention(self):
        rows = (f"{D1},1,ecg,,h,true\n{D1},2,ecg,,h,true\n{D1},3,ctmt,,h,true\n{D1},4,other,,h,true\n{D1},5,other,,h,true\n{D1},6,ecg,,h,true\n")
        m = self.run_eval(rows, {D1: [page(1, "other", "skipped"),                     # relevant silently dropped
                                      page(2, "uncertain", "held_for_review", review="required"),  # abstained
                                      page(3, "ecg"),                                  # forwarded to WRONG branch
                                      page(4, "ecg"),                                  # irrelevant leaked to model
                                      page(5, "other", "skipped"),
                                      page(6, "ecg", "failed")]})["metrics"]
        r = m["routing"]
        self.assertEqual((r["relevant_silently_dropped_as_other"], r["relevant_held_for_review"], r["relevant_forwarded_to_WRONG_branch"],
                          r["non_relevant_forwarded_to_model_LEAK"], r["relevant_processing_failed"]), (1, 1, 1, 1, 1))
        self.assertEqual(m["unsafe_rates"]["relevant_silently_dropped"]["of"], 4)
        self.assertEqual(m["unsafe_rates"]["non_relevant_leaked_to_model"]["rate"], 0.5)
        self.assertEqual(m["abstention_rate_uncertain"], round(1 / 6, 3)); self.assertEqual(m["review_required_rate"], round(1 / 6, 3))
        self.assertEqual(m["confusion_truth_x_pred"]["ecg"]["uncertain"], 1)

    def test_subtype_only_scored_on_annotated_ctmt_detected_pages(self):
        rows = f"{D1},1,ctmt,stage_capture,h,true\n{D1},2,ctmt,,h,true\n{D1},3,ecg,,h,true\n{D1},4,ctmt,summary_table,h,true\n"
        m = self.run_eval(rows, {D1: [page(1, "ctmt", sub="summary_table"), page(2, "ctmt", sub="x"), page(3, "ctmt"), page(4, "ecg")]})["metrics"]
        self.assertEqual((m["ctmt_subtype_n"], m["ctmt_subtype_accuracy_when_ctmt_detected"]), (1, 0.0))

    def test_unlabelable_pages_excluded_and_counted(self):
        r = self.run_eval(f"{D1},1,ecg,,h,true\n{D1},2,unlabelable,,h,true\n", {D1: [page(1, "ecg"), page(2, "ecg")]})
        self.assertEqual((r["n_unlabelable_excluded"], r["metrics"]["n_pages_scored"]), (1, 1))

    def test_malformed_annotations_rejected_with_actionable_errors(self):
        bad = {"banana class": f"{D1},1,banana,,h,true\n", "uncertain as truth": f"{D1},1,uncertain,,h,true\n",
               "bad page": f"{D1},x,ecg,,h,true\n", "zero page": f"{D1},0,ecg,,h,true\n", "bad hash": "zz,1,ecg,,h,true\n",
               "bad verified flag": f"{D1},1,ecg,,h,yes\n", "subtype on ecg": f"{D1},1,ecg,stage_capture,h,true\n",
               "unknown subtype": f"{D1},1,ctmt,weird,h,true\n", "short row": f"{D1},1,ecg\n",
               "duplicate key": f"{D1},1,ecg,,h,true\n{D1},1,ctmt,,h,true\n"}
        for name, rows in bad.items():
            with self.assertRaises(ev.EvalInputError, msg=name) as cm:
                self.run_eval(rows, {D1: [page(1, "ecg")]})
            self.assertIn("line", str(cm.exception), name)
        d = Path(tempfile.mkdtemp()); (d / "l.csv").write_text("doc_id,page\n")
        with self.assertRaises(ev.EvalInputError): ev.load_labels(d / "l.csv")

    def test_malformed_or_duplicate_manifests_rejected(self):
        for pages in ([page(1, "banana")], [page(1, "ecg"), page(1, "ecg")], [{"page_number": 1}]):
            with self.assertRaises(ev.EvalInputError):
                self.run_eval(f"{D1},1,ecg,,h,true\n", {D1: pages})

    def test_cli_exit_codes(self):
        d = setup(f"{D1},1,ecg,,ai,false\n", {D1: [page(1, "ecg")]})
        base = ["--labels", str(d / "l.csv"), "--manifests", str(d)]
        self.assertEqual(ev.main(base), 4)
        self.assertEqual(ev.main([*base, "--include-unverified"]), 0)
        (d / "l.csv").write_text(H + f"{D1},1,nope,,h,true\n")
        self.assertEqual(ev.main(base), 2)


if __name__ == "__main__":
    unittest.main()
