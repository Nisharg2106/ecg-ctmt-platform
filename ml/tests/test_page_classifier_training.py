"""Phase 5 tests: features, metrics, grouped CV, reproducible runs, status gating, and the clinical-training gate.

All data here is SYNTHETIC. The 'separable data' test checks that the pipeline can learn at all; it is not a
performance claim about any real model.
"""
import contextlib
import csv
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ML = Path(__file__).resolve().parents[1]
for sub in ("training/page_classifier", "training", "datasets", "evaluation"):
    sys.path.insert(0, str(ML / sub))

import features as F  # noqa: E402
import gates  # noqa: E402
import metrics as M  # noqa: E402
import models as MD  # noqa: E402
import patient_dataset as pdset  # noqa: E402
import run as R  # noqa: E402

N_DOCS, PAGES = 12, 6
CLS = ["ecg", "ctmt", "ctmt", "ctmt", "ctmt", "other"]  # page 1 ECG, 2-5 CTMT, 6 other


def tmp() -> Path:
    return Path(tempfile.mkdtemp())


def doc(i: int) -> str:
    return f"{i:016x}"


def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*a, **k)


def make_workspace(verified_docs=None, rule_uncertain=(), drop_feature=None, unlabelable=None):
    """Synthetic cohort: class-dependent Gaussian features, labels CSV, rule-baseline manifests."""
    d = tmp()
    rng = np.random.RandomState(7)
    centres = {c: rng.randn(len(F.FEATURE_NAMES)) * 3 for c in M.TRUTH}
    with (d / "features.csv").open("w", newline="") as f, (d / "labels.csv").open("w", newline="") as lf:
        w, lw = csv.writer(f, lineterminator="\n"), csv.writer(lf, lineterminator="\n")
        w.writerow(["doc_id", "page", *F.FEATURE_NAMES])
        lw.writerow(["doc_id", "page", "page_type", "ctmt_subtype", "annotator", "human_verified"])
        for i in range(N_DOCS):
            pages = []
            for p, c in enumerate(CLS, start=1):
                vec = centres[c] + rng.randn(len(F.FEATURE_NAMES)) * 0.5
                if (i, p) != drop_feature:
                    w.writerow([doc(i), p, *[repr(float(x)) for x in vec]])
                truth = "unlabelable" if unlabelable == (i, p) else c
                ver = "true" if (verified_docs is None or i in verified_docs) else "false"
                lw.writerow([doc(i), p, truth, "stage_capture" if truth == "ctmt" else "", "tester", ver])
                pred = "uncertain" if (i, p) in rule_uncertain else c
                pages.append({"page_number": p, "page_type": pred, "extraction_status": "extracted" if pred != "other" else "skipped",
                              "ctmt_subtype": None, "review_status": "not_required"})
            (d / "m" / f"d{i}").mkdir(parents=True, exist_ok=True)
            (d / "m" / f"d{i}" / "manifest.json").write_text(json.dumps(
                {"schema_version": "1.0", "source_doc_id": doc(i), "page_count": PAGES, "pages": pages}))
    return d


def run_cli(d, out="run", dev=False, extra=()):
    argv = ["run", "--features", str(d / "features.csv"), "--labels", str(d / "labels.csv"), "--manifests", str(d / "m"),
            "--out-dir", str(d / out), *extra] + (["--development-only"] if dev else [])
    return quiet(R.main, argv)


class FeatureTests(unittest.TestCase):
    def test_shape_finite_deterministic(self):
        rng = np.random.RandomState(0)
        for img in (np.full((300, 200), 255, np.uint8), (rng.rand(300, 200) * 255).astype(np.uint8), np.zeros((50, 400), np.uint8)):
            a, b = F.page_features(img), F.page_features(img)
            self.assertEqual(a.shape, (len(F.FEATURE_NAMES),))
            self.assertTrue(np.isfinite(a).all())
            np.testing.assert_array_equal(a, b)

    def test_grid_page_is_distinguishable_from_blank(self):
        grid = np.full((600, 400), 255, np.uint8)
        grid[::8, :] = 120
        grid[:, ::8] = 120
        i = F.FEATURE_NAMES.index
        fg, fb = F.page_features(grid), F.page_features(np.full((600, 400), 255, np.uint8))
        self.assertGreater(fg[i("row_periodicity")], 0.5)
        self.assertEqual(fb[i("row_periodicity")], 0.0)
        self.assertEqual(fb[i("ink_ratio")], 0.0)

    def test_aspect_ratio_reflects_orientation(self):
        i = F.FEATURE_NAMES.index("aspect_ratio")
        img = np.full((400, 300), 200, np.uint8)
        self.assertLess(F.page_features(img)[i], 1.0)
        self.assertGreater(F.page_features(np.rot90(img).copy())[i], 1.0)

    def test_invalid_input_rejected(self):
        for bad in (np.zeros((0, 5), np.uint8), np.zeros((4, 4, 3), np.uint8)):
            with self.assertRaises(ValueError):
                F.page_features(bad)


class MetricTests(unittest.TestCase):
    def test_hand_computed_report(self):
        t = ["ecg", "ecg", "ctmt", "ctmt", "ctmt", "other"]
        p = ["ecg", "ctmt", "ctmt", "ctmt", "uncertain", "ctmt"]
        r = M.report(t, p)
        self.assertEqual(r["confusion_truth_rows_by_pred_cols"]["matrix"], [[1, 1, 0, 0], [0, 2, 0, 1], [0, 1, 0, 0]])
        self.assertEqual((r["per_class"]["ecg"]["precision"], r["per_class"]["ecg"]["recall"]), (1.0, 0.5))
        self.assertEqual((r["per_class"]["ctmt"]["precision"], r["per_class"]["ctmt"]["recall"]), (round(2 / 4, 3), round(2 / 3, 3)))
        self.assertEqual(r["coverage"], round(5 / 6, 3))
        self.assertEqual(r["routing_safety"], {"relevant_pages": 5, "relevant_silently_dropped_as_other": 0,
                                               "relevant_to_wrong_relevant_class": 1, "relevant_held_by_abstention": 1,
                                               "non_relevant_pages": 1, "non_relevant_leaked_into_medical_branch": 1})

    def test_never_predicted_class_scores_zero_f1_not_ignored(self):
        """Regression: a majority-class predictor must not look good because the classes it misses were dropped."""
        t = ["ecg"] * 3 + ["ctmt"] * 7
        r = M.report(t, ["ctmt"] * 10)
        self.assertEqual(r["per_class"]["ecg"]["f1"], 0.0)
        self.assertEqual(r["macro_f1_over_classes_with_support"], round((0.0 + r["per_class"]["ctmt"]["f1"]) / 2, 3))
        self.assertLess(r["macro_f1_over_classes_with_support"], 0.5)

    def test_class_without_examples_is_undefined_not_zero(self):
        r = M.report(["ctmt"] * 3, ["ctmt"] * 3)
        self.assertIsNone(r["per_class"]["other"]["f1"])

    def test_unknown_classes_rejected(self):
        with self.assertRaises(ValueError):
            M.report(["banana"], ["ecg"])
        with self.assertRaises(ValueError):
            M.report(["ecg"], ["ecg", "ecg"])

    def test_silent_drop_is_measured(self):
        r = M.report(["ecg", "ctmt"], ["other", "other"])
        self.assertEqual(r["routing_safety"]["relevant_silently_dropped_as_other"], 2)

    def test_ece_and_brier(self):
        self.assertAlmostEqual(M.ece(np.array([[1.0, 0, 0]]), np.array([1])), 1.0)       # confident and wrong
        self.assertAlmostEqual(M.ece(np.array([[1.0, 0, 0]]), np.array([0])), 0.0)       # confident and right
        self.assertAlmostEqual(M.brier(np.array([[1.0, 0, 0]]), np.array([1])), 2.0)
        self.assertAlmostEqual(M.brier(np.array([[1.0, 0, 0]]), np.array([0])), 0.0)

    def test_wilson(self):
        self.assertIsNone(M.wilson(0, 0))
        lo, hi = M.wilson(5, 10)
        self.assertTrue(0 <= lo < 0.5 < hi <= 1)
        self.assertEqual(M.wilson(10, 10)[1], 1.0)


class GroupingTests(unittest.TestCase):
    def test_folds_are_disjoint_and_cover_every_page_once(self):
        groups = ["a", "a", "b", "b", "b", "c", "d", "d"]
        folds = R.grouped_folds(groups)
        self.assertEqual(len(folds), 4)
        seen = []
        for tr, te in folds:
            self.assertFalse({groups[i] for i in tr} & {groups[i] for i in te})
            seen += list(te)
        self.assertEqual(sorted(seen), list(range(len(groups))))

    def test_leakage_assertion_fires_on_overlapping_folds(self):
        groups = ["a", "a", "b", "b"]
        R.assert_group_disjoint(groups, np.array([2, 3]), np.array([0, 1]))              # clean
        with self.assertRaises(AssertionError):
            R.assert_group_disjoint(groups, np.array([0, 2, 3]), np.array([1]))          # group 'a' on both sides

    def test_patients_sharing_a_document_share_a_fold(self):
        secret = "k3Jx9QwErTyUiOpAsDfGhJkLzXcVbNm1234567890abcdef"
        d = tmp()
        p = lambda i: pdset.pseudonymize(f"p{i}", secret)
        recs = [pdset.Record(p(1), pdset.encounter_pseudonym("p1", "v", secret), doc(1)),
                pdset.Record(p(2), pdset.encounter_pseudonym("p2", "v", secret), doc(1)),   # patient 2 shares doc 1
                pdset.Record(p(3), pdset.encounter_pseudonym("p3", "v", secret), doc(3))]
        with (d / "records.csv").open("w", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["pseudo_patient_id", "encounter_id", "source_doc_id"])
            w.writerows([[r.pseudo_patient_id, r.encounter_id, r.source_doc_id] for r in recs])
        g, _ = R.patient_group_of([doc(1), doc(3)], d / "records.csv")
        self.assertNotEqual(g[doc(1)], g[doc(3)])
        with self.assertRaises(R.RunInputError):
            R.patient_group_of([doc(1), doc(9)], d / "records.csv")          # doc not in records
        g2, note = R.patient_group_of([doc(1), doc(3)], None)
        self.assertEqual(g2, {doc(1): doc(1), doc(3): doc(3)})
        self.assertIn("separate patient", note)


class ModelTests(unittest.TestCase):
    def data(self):
        rng = np.random.RandomState(1)
        y = [M.TRUTH[i % 3] for i in range(90)]
        X = np.stack([rng.randn(len(F.FEATURE_NAMES)) + 4 * M.TRUTH.index(c) for c in y])
        return X, y

    def test_json_checkpoint_matches_sklearn_exactly_and_has_no_pickle(self):
        X, y = self.data()
        pipe = MD.make_logreg(0)
        pipe.fit(X, np.array([M.TRUTH.index(c) for c in y]))
        ck = MD.export_linear(pipe)
        again = json.loads(json.dumps(ck))
        np.testing.assert_allclose(MD.LinearModel(again).predict_proba(X), pipe.predict_proba(X), atol=1e-9)
        self.assertEqual(set(again), {"schema", "features_version", "feature_names", "classes", "scaler_mean", "scaler_scale",
                                      "coef", "intercept", "multinomial"})

    def test_checkpoint_version_mismatch_rejected(self):
        X, y = self.data()
        pipe = MD.make_logreg(0)
        pipe.fit(X, np.array([M.TRUTH.index(c) for c in y]))
        ck = MD.export_linear(pipe)
        ck["features_version"] = "other"
        with self.assertRaises(ValueError):
            MD.LinearModel(ck)

    def test_unseen_training_classes_get_zero_probability(self):
        X, y = self.data()
        keep = [i for i, c in enumerate(y) if c != "other"]
        prob = MD.fit_predict_proba(MD.make_logreg, 0, X[keep], [y[i] for i in keep], X[:5])
        self.assertTrue((prob[:, M.TRUTH.index("other")] == 0).all())
        np.testing.assert_allclose(prob.sum(axis=1), 1.0)

    def test_single_class_training_fold_degrades_safely(self):
        X, _ = self.data()
        prob = MD.fit_predict_proba(MD.make_logreg, 0, X[:5], ["ctmt"] * 5, X[:3])
        self.assertTrue((prob.argmax(axis=1) == M.TRUTH.index("ctmt")).all())

    def test_same_seed_same_model(self):
        X, y = self.data()
        yi = np.array([M.TRUTH.index(c) for c in y])
        a, b = MD.make_forest(3).fit(X, yi), MD.make_forest(3).fit(X, yi)
        np.testing.assert_array_equal(a.predict_proba(X), b.predict_proba(X))


class RunTests(unittest.TestCase):
    def setUp(self):
        # speed only: the production forest keeps 300 trees; the fold/gating logic under test is unaffected
        from sklearn.ensemble import RandomForestClassifier
        self._orig = MD.FACTORIES["random_forest"]
        MD.FACTORIES["random_forest"] = lambda seed: RandomForestClassifier(n_estimators=15, random_state=seed, n_jobs=1)
        self.addCleanup(MD.FACTORIES.__setitem__, "random_forest", self._orig)

    def test_blocked_without_verified_labels_trains_nothing(self):
        d = make_workspace(verified_docs=set())
        self.assertEqual(run_cli(d), 3)
        rec = json.loads((d / "run" / "run.json").read_text())
        self.assertEqual(rec["status"], R.STATUS_BLOCKED)
        self.assertFalse(list((d / "run").glob("*checkpoint*")) or list((d / "run").glob("page_classifier*")))
        self.assertNotIn("results", rec)

    def test_development_only_is_stamped_everywhere(self):
        d = make_workspace(verified_docs=set())
        self.assertEqual(run_cli(d, dev=True), 0)
        rec = json.loads((d / "run" / "run.json").read_text())
        ck = json.loads((d / "run" / "page_classifier_logreg.json").read_text())
        self.assertEqual((rec["status"], ck["status"]), (R.STATUS_DEV, R.STATUS_DEV))
        self.assertTrue(ck["not_for_clinical_use"] and not ck["trained_on"]["labels_human_verified"])
        self.assertIn("NOT human-verified", rec["banner"])
        self.assertEqual(set(rec["results"]), {"majority_class", "logistic_regression", "random_forest", "rule_ocr_baseline"})

    def test_run_is_reproducible(self):
        d = make_workspace(verified_docs=set())
        run_cli(d, "a", dev=True)
        run_cli(d, "b", dev=True)
        a, b = (json.loads((d / x / "run.json").read_text()) for x in "ab")
        self.assertEqual(a["run_sha256"], b["run_sha256"])
        self.assertEqual(a["checkpoint"]["sha256"], b["checkpoint"]["sha256"])
        run_cli(d, "c", dev=True, extra=("--seed", "5"))
        c = json.loads((d / "c" / "run.json").read_text())
        self.assertNotEqual(a["run_sha256"], c["run_sha256"])          # the seed is part of the record

    def test_verified_labels_only_when_some_are_verified(self):
        d = make_workspace(verified_docs=set(range(8)))
        self.assertEqual(run_cli(d), 0)
        rec = json.loads((d / "run" / "run.json").read_text())
        self.assertEqual(rec["status"], R.STATUS_VERIFIED)
        self.assertEqual(rec["label_counts"]["used"], 8 * PAGES)
        self.assertEqual(rec["label_counts"]["unverified_dropped"], 4 * PAGES)
        self.assertEqual(rec["n_patient_groups"], 8)

    def test_pipeline_can_learn_separable_synthetic_data(self):
        d = make_workspace(verified_docs=None)
        self.assertEqual(run_cli(d), 0)
        r = json.loads((d / "run" / "run.json").read_text())["results"]["logistic_regression"]
        self.assertGreaterEqual(r["accuracy_abstain_counts_as_error"], 0.95)   # sanity of the PIPELINE, not a performance claim
        self.assertEqual(r["routing_safety"]["non_relevant_leaked_into_medical_branch"], 0)

    def test_rule_baseline_abstentions_are_reported(self):
        d = make_workspace(verified_docs=None, rule_uncertain={(0, 1), (1, 1)})
        run_cli(d)
        rb = json.loads((d / "run" / "run.json").read_text())["results"]["rule_ocr_baseline"]
        self.assertEqual((rb["abstained"], rb["routing_safety"]["relevant_held_by_abstention"]), (2, 2))
        self.assertEqual(rb["per_class"]["ecg"]["recall"], round(10 / 12, 3))

    def test_missing_features_fail_loudly_instead_of_dropping_rows(self):
        d = make_workspace(verified_docs=None, drop_feature=(3, 2))
        self.assertEqual(run_cli(d), 2)
        self.assertFalse((d / "run" / "run.json").exists())

    def test_unlabelable_pages_are_excluded_and_counted(self):
        d = make_workspace(verified_docs=None, unlabelable=(0, 6))
        self.assertEqual(run_cli(d), 0)
        rec = json.loads((d / "run" / "run.json").read_text())
        self.assertEqual((rec["label_counts"]["unlabelable_excluded"], rec["label_counts"]["used"]), (1, N_DOCS * PAGES - 1))

    def test_malformed_labels_are_rejected(self):
        d = make_workspace(verified_docs=None)
        lines = (d / "labels.csv").read_text().splitlines()
        (d / "labels.csv").write_text("\n".join(lines + [lines[1]]) + "\n")                 # duplicate key
        self.assertEqual(run_cli(d), 2)

    def test_feature_table_from_another_version_is_rejected(self):
        d = make_workspace(verified_docs=None)
        t = (d / "features.csv").read_text().replace("aspect_ratio", "aspect_ratio_v0", 1)
        (d / "features.csv").write_text(t)
        self.assertEqual(run_cli(d), 2)


class ClinicalGateTests(unittest.TestCase):
    SECRET = "k3Jx9QwErTyUiOpAsDfGhJkLzXcVbNm1234567890abcdef"

    def ready_cohort(self):
        d = tmp()
        raw = [["hospital_reference_key", "encounter_ref", "source_doc_id", "label", "label_source", "label_status",
                "label_taxonomy_version", "label_reviewer", "outcome_time_point"]]
        for i in range(1, 13):
            pages = [{"page_number": 1, "page_type": "ecg", "extraction_status": "extracted", "review_status": "not_required", "ctmt_subtype": None}]
            pages += [{"page_number": k, "page_type": "ctmt", "extraction_status": "extracted", "review_status": "not_required",
                       "ctmt_subtype": "stage_capture"} for k in range(2, 6)]
            (d / "m" / f"d{i}").mkdir(parents=True, exist_ok=True)
            (d / "m" / f"d{i}" / "manifest.json").write_text(json.dumps({
                "schema_version": "1.0", "source_doc_id": doc(i), "page_count": 5, "pages": pages, "document_flags": [],
                "groups": {"ecg_pages": [1], "ctmt_stage_count": 4, "ctmt_stage_pages": [{"page": k, "phase": None, "phase_order": None} for k in range(2, 6)],
                           "ctmt_summary_pages": [], "ctmt_st_table_pages": [], "uncertain_pages": [], "ctmt_stage_order_source": "page_order"}}))
            raw.append([f"ref-{i}", "visit-1", doc(i), "A", "adjudicated", "verified", "tax-v1", "R1", "index_visit"])
        with (d / "raw.csv").open("w", newline="") as f:
            csv.writer(f, lineterminator="\n").writerows(raw)
        (d / "policy.json").write_text(json.dumps({
            "schema_version": "label_policy/1", "status": "approved", "approved_by": "Test Authority", "approval_date": "2026-01-01",
            "approved_label_sources": ["adjudicated"], "approved_taxonomy_versions": ["tax-v1"], "approved_outcome_time_points": ["index_visit"]}))
        old = os.environ.get("PSEUDONYM_SECRET")
        os.environ["PSEUDONYM_SECRET"] = self.SECRET
        try:
            self.assertEqual(quiet(pdset.main, ["pseudonymize", "--in", str(d / "raw.csv"), "--out", str(d / "records.csv")]), 0)
        finally:
            os.environ.pop("PSEUDONYM_SECRET", None) if old is None else os.environ.__setitem__("PSEUDONYM_SECRET", old)
        self.assertEqual(quiet(pdset.main, ["audit", "--records", str(d / "records.csv"), "--manifests", str(d / "m"), "--label-policy",
                                            str(d / "policy.json"), "--min-patients", "3", "--json", str(d / "audit.json"),
                                            "--eligible-out", str(d / "eligible.csv")]), 0)
        return d

    def test_current_project_state_is_blocked(self):
        self.assertTrue(gates.clinical_training_blockers(None, None))
        d = tmp()
        (d / "a.json").write_text(json.dumps({"training_ready": False, "fatal_blockers": ["no approved label sources"]}))
        (d / "e.csv").write_text("x\n")
        self.assertGreaterEqual(len(gates.clinical_training_blockers(d / "a.json", d / "e.csv")), 2)

    def test_audit_and_eligible_export_from_phase3_clear_the_gate(self):
        d = self.ready_cohort()
        self.assertEqual(gates.clinical_training_blockers(d / "audit.json", d / "eligible.csv"), [])
        self.assertEqual(quiet(gates.main, ["--audit", str(d / "audit.json"), "--eligible", str(d / "eligible.csv")]), 0)

    def test_modified_or_stale_eligible_file_is_refused(self):
        d = self.ready_cohort()
        lines = (d / "eligible.csv").read_text().splitlines()
        (d / "eligible.csv").write_text("\n".join(lines[:-1]) + "\n")
        self.assertIn("does not match", " ".join(gates.clinical_training_blockers(d / "audit.json", d / "eligible.csv")))
        (d / "eligible.csv").write_text("x,y\n1,2\n")
        self.assertTrue(gates.clinical_training_blockers(d / "audit.json", d / "eligible.csv"))

    def test_cli_flag_approval_is_not_accepted(self):
        d = self.ready_cohort()
        a = json.loads((d / "audit.json").read_text())
        a["info"]["label_policy"]["approval_basis"] = "cli_flags_unrecorded"
        (d / "audit.json").write_text(json.dumps(a))
        self.assertIn("recorded policy file", " ".join(gates.clinical_training_blockers(d / "audit.json", d / "eligible.csv")))

    def test_audit_not_ready_blocks_even_with_an_eligible_file(self):
        d = self.ready_cohort()
        a = json.loads((d / "audit.json").read_text())
        a["training_ready"], a["fatal_blockers"] = False, ["something"]
        (d / "audit.json").write_text(json.dumps(a))
        self.assertEqual(quiet(gates.main, ["--audit", str(d / "audit.json"), "--eligible", str(d / "eligible.csv")]), 3)

    def test_training_ready_false_alone_blocks(self):
        d = self.ready_cohort()
        a = json.loads((d / "audit.json").read_text())
        a["training_ready"] = False                                  # fatal_blockers stays empty on purpose
        (d / "audit.json").write_text(json.dumps(a))
        self.assertIn("training_ready", " ".join(gates.clinical_training_blockers(d / "audit.json", d / "eligible.csv")))

    def test_unreadable_audit_blocks(self):
        d = tmp()
        (d / "a.json").write_text("not json")
        self.assertTrue(gates.clinical_training_blockers(d / "a.json", d / "e.csv"))

    def test_research_only_acknowledgement_is_required(self):
        with self.assertRaises(gates.TrainingBlocked):
            gates.require_research_only_ack(False)
        gates.require_research_only_ack(True)
        self.assertEqual(gates.RESEARCH_ONLY_TAGS["clinical_use"], "false")

    def test_legacy_ecg_trainer_cannot_run_without_the_gate(self):
        src = (ML / "training" / "train_ecg_classifier.py").read_text()
        self.assertIn("require_research_only_ack(args.research_only)", src)
        self.assertIn("RESEARCH_ONLY_TAGS", src)
        self.assertNotIn("Model Version registry fields", src)


if __name__ == "__main__":
    unittest.main()
