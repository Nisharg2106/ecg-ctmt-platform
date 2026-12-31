"""Dataset tooling tests. All data is synthetic and non-clinical."""
import csv
import dataclasses
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "datasets"))
import patient_dataset as pd  # noqa: E402

SECRET = "k3Jx9QwErTyUiOpAsDfGhJkLzXcVbNm1234567890abcdef"  # synthetic, high-entropy
SECRET2 = "Zz9Yy8Xx7Ww6Vv5Uu4Tt3Ss2Rr1Qq0PpOoNnMmLlKkJjIiHh"
APPROVED = pd.AuditPolicy(approved_label_sources=frozenset({"adjudicated"}),
                          approved_taxonomy_versions=frozenset({"tax-v1"}),
                          approved_outcome_time_points=frozenset({"index_visit"}), min_eligible_patients=1)


def pid(i): return pd.pseudonymize(f"ref-{i}", SECRET)
def eid(p, e): return pd.pseudonymize(f"{p}|{e}", SECRET, domain="encounter")
def doc(n): return f"{n:016x}"
def rec(p, e, d, **kw): return pd.Record(pid(p), eid(p, e), d, **kw)
def good(p, e, d, label="A"):
    return rec(p, e, d, label=label, label_source="adjudicated", label_status="verified",
               label_taxonomy_version="tax-v1", label_reviewer="R1", outcome_time_point="index_visit")


def docinfo(ecg=True, stages=9, review=0.0, **kw):
    base = {"page_count": 10, "has_ecg": ecg, "stage_count": stages, "review_fraction": review, "flags": [],
            "ecg_pages": [1] if ecg else [], "ctmt_stage_pages": [{"page": 2 + i, "phase": None, "phase_order": None} for i in range(stages)],
            "ctmt_summary_pages": [], "ctmt_st_table_pages": [], "uncertain_pages": [], "review_required_pages": [],
            "stage_order_source": "page_order"}
    base.update(kw)
    return base


DOCS = {doc(i): docinfo() for i in range(1, 60)}


def tmp(): return Path(tempfile.mkdtemp())


class PseudonymTests(unittest.TestCase):
    def test_deterministic_keyed_and_domain_separated(self):
        self.assertEqual(pd.pseudonymize("A1", SECRET), pd.pseudonymize(" A1 ", SECRET))
        self.assertNotEqual(pd.pseudonymize("A1", SECRET), pd.pseudonymize("A1", SECRET2))
        self.assertNotEqual(pd.pseudonymize("A1", SECRET), pd.pseudonymize("A1", SECRET, domain="encounter"))
        self.assertRegex(pd.pseudonymize("A1", SECRET), pd.PSEUDO_RE)

    def test_weak_placeholder_and_low_entropy_secrets_rejected(self):
        for bad in ("short", "s" * 40, "change-me-" * 5, "abababababababababababababababab"):
            with self.assertRaises(ValueError):
                pd.pseudonymize("A1", bad)

    def test_empty_value_and_unknown_domain_rejected(self):
        with self.assertRaises(ValueError): pd.pseudonymize("  ", SECRET)
        with self.assertRaises(ValueError): pd.pseudonymize("x", SECRET, domain="other")

    def test_encounter_derivation_is_injective(self):
        self.assertNotEqual(pd.encounter_pseudonym("a|b", "c", SECRET), pd.encounter_pseudonym("a", "b|c", SECRET))
        self.assertNotEqual(pd.encounter_pseudonym("MRN-1", "V1", SECRET), pd.encounter_pseudonym("MRN-2", "V1", SECRET))

    def _raw(self, body, header="hospital_reference_key,encounter_ref,source_doc_id,label\n"):
        d = tmp(); (d / "raw.csv").write_text(header + body); return d

    def test_roundtrip_drops_raw_identifiers_and_unknown_columns(self):
        d = self._raw("MRN-123,V1," + doc(1) + ",\n", "hospital_reference_key,encounter_ref,source_doc_id,patient_name\n")
        (d / "raw.csv").write_text("hospital_reference_key,encounter_ref,source_doc_id,patient_name\nMRN-123,V1," + doc(1) + ",Jane Doe\n")
        self.assertEqual(pd.pseudonymize_csv(d / "raw.csv", d / "out.csv", SECRET), 1)
        text = (d / "out.csv").read_text()
        for leaked in ("MRN-123", "Jane", "V1"):
            self.assertNotIn(leaked, text)
        self.assertEqual(len(pd.load_records(d / "out.csv")), 1)

    def test_refuses_to_overwrite_raw_input_or_existing_output(self):
        d = self._raw("MRN-1,V1," + doc(1) + ",\n")
        before = (d / "raw.csv").read_text()
        with self.assertRaises(ValueError): pd.pseudonymize_csv(d / "raw.csv", d / "raw.csv", SECRET)
        self.assertEqual((d / "raw.csv").read_text(), before)
        (d / "out.csv").write_text("x")
        with self.assertRaises(ValueError): pd.pseudonymize_csv(d / "raw.csv", d / "out.csv", SECRET)
        self.assertEqual(pd.pseudonymize_csv(d / "raw.csv", d / "out.csv", SECRET, overwrite=True), 1)

    def test_malformed_rows_rejected_all_or_nothing_without_echoing_values(self):
        d = self._raw("MRN-SECRET-9,,notahash,Jane Doe 1970\n")
        with self.assertRaises(pd.DatasetInputError) as cm:
            pd.pseudonymize_csv(d / "raw.csv", d / "out.csv", SECRET)
        msg = str(cm.exception)
        self.assertGreaterEqual(len(cm.exception.issues), 3)
        for v in ("MRN-SECRET-9", "Jane", "notahash"):
            self.assertNotIn(v, msg)
        self.assertFalse((d / "out.csv").exists())

    def test_missing_column_and_blank_key(self):
        d = self._raw("MRN-1,V1\n", "hospital_reference_key,encounter_ref\n")
        with self.assertRaises(pd.DatasetInputError): pd.pseudonymize_csv(d / "raw.csv", d / "o.csv", SECRET)
        d = self._raw(",V1," + doc(1) + ",\n")
        with self.assertRaises(pd.DatasetInputError): pd.pseudonymize_csv(d / "raw.csv", d / "o.csv", SECRET)

    def test_free_text_label_rejected(self):
        d = self._raw("MRN-1,V1," + doc(1) + ",John Smith had an MI\n")
        with self.assertRaises(pd.DatasetInputError): pd.pseudonymize_csv(d / "raw.csv", d / "o.csv", SECRET)


class LoaderTests(unittest.TestCase):
    H = "pseudo_patient_id,encounter_id,source_doc_id,label,label_source,label_status\n"

    def load(self, text):
        d = tmp(); (d / "r.csv").write_text(text, encoding="utf-8"); return pd.load_records(d / "r.csv")

    def test_rejects_raw_identifiers_bad_hash_and_short_rows(self):
        for body in ("John Smith,e1," + doc(1) + ",,,\n", f"{pid(1)},{eid(1,0)},ABCDEF0123456789,,,\n", f"{pid(1)},{eid(1,0)}\n"):
            with self.assertRaises(pd.DatasetInputError):
                self.load(self.H + body)

    def test_rejects_free_text_label_and_unknown_status(self):
        with self.assertRaises(pd.DatasetInputError): self.load(self.H + f"{pid(1)},{eid(1,0)},{doc(1)},John Smith MRN 12,adjudicated,verified\n")
        with self.assertRaises(pd.DatasetInputError): self.load(self.H + f"{pid(1)},{eid(1,0)},{doc(1)},A,adjudicated,approved-ish\n")

    def test_accepts_bom_and_reports_all_problems(self):
        self.assertEqual(len(self.load("\ufeff" + self.H + f"{pid(1)},{eid(1,0)},{doc(1)},,,\n")), 1)
        with self.assertRaises(pd.DatasetInputError) as cm:
            self.load(self.H + "x,y,z,,,\n" * 3)
        self.assertGreaterEqual(len(cm.exception.issues), 6)

    def test_header_only_is_empty(self):
        self.assertEqual(self.load(self.H), [])


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.records = [rec(p, e, doc(p * 10 + e)) for p in range(40) for e in range(2)]

    def test_all_encounters_of_a_patient_share_a_split_and_no_leak(self):
        a = pd.patient_level_split(self.records, seed=1)
        self.assertEqual(pd.verify_no_leakage(self.records, a), [])
        self.assertEqual(set(a.values()), {"train", "val", "test"})
        self.assertEqual(set(a), {pid(p) for p in range(40)})  # every patient assigned

    def test_deterministic_across_runs_and_input_order_independent(self):
        shuffled = self.records[:]; random.Random(5).shuffle(shuffled)
        self.assertEqual(pd.patient_level_split(self.records, 3), pd.patient_level_split(shuffled, 3))
        self.assertEqual(pd.patient_level_split(self.records, 3), pd.patient_level_split(self.records, 3))
        self.assertNotEqual(pd.patient_level_split(self.records, 3), pd.patient_level_split(self.records, 4))

    def test_proportions(self):
        c = list(pd.patient_level_split(self.records).values())
        self.assertEqual((c.count("train"), c.count("val"), c.count("test")), (28, 6, 6))

    def test_duplicate_rows_do_not_change_the_split(self):
        self.assertEqual(pd.patient_level_split(self.records, 2), pd.patient_level_split(self.records + self.records[:10], 2))

    def test_transitive_shared_documents_stay_together(self):
        recs = [rec(p, 0, doc(p)) for p in range(30)] + [rec(1, 1, doc(2)), rec(2, 1, doc(3)), rec(3, 1, doc(4))]
        for seed in range(25):
            a = pd.patient_level_split(recs, seed)
            self.assertEqual(len({a[pid(i)] for i in (1, 2, 3, 4)}), 1)
            self.assertEqual(pd.verify_no_leakage(recs, a), [])

    def test_shared_encounter_id_across_patients_stays_together(self):
        e = pd.pseudonymize("shared", SECRET, domain="encounter")
        recs = [rec(p, 0, doc(p)) for p in range(30)] + [pd.Record(pid(0), e, doc(40)), pd.Record(pid(1), e, doc(41))]
        for seed in range(25):
            a = pd.patient_level_split(recs, seed)
            self.assertEqual(a[pid(0)], a[pid(1)])

    def test_verify_detects_patient_document_encounter_and_extra_patient_leakage(self):
        recs = [rec(1, 0, doc(1)), rec(2, 0, doc(1))]
        self.assertTrue(any("document" in x for x in pd.verify_no_leakage(recs, {pid(1): "train", pid(2): "test"})))
        e = pd.pseudonymize("x", SECRET, domain="encounter")
        recs = [pd.Record(pid(1), e, doc(1)), pd.Record(pid(2), e, doc(2))]
        self.assertTrue(any("encounter" in x for x in pd.verify_no_leakage(recs, {pid(1): "train", pid(2): "val"})))
        self.assertTrue(any("not in the records" in x for x in pd.verify_no_leakage([rec(1, 0, doc(1))], {pid(1): "train", pid(9): "val"})))
        self.assertTrue(any("invalid split" in x for x in pd.verify_no_leakage([rec(1, 0, doc(1))], {pid(1): "holdout"})))
        self.assertTrue(any("no split" in x for x in pd.verify_no_leakage([rec(1, 0, doc(1))], {})))

    def test_empty_tiny_and_invalid_inputs(self):
        with self.assertRaises(ValueError): pd.patient_level_split([])
        for n in (1, 2):  # cannot fill three non-empty splits: must NOT silently put everyone in train
            with self.assertRaises(ValueError): pd.patient_level_split([rec(p, 0, doc(p)) for p in range(n)])
        self.assertEqual(sorted(pd.patient_level_split([rec(p, 0, doc(p)) for p in range(3)]).values()), ["test", "train", "val"])
        recs = [rec(p, 0, doc(p)) for p in range(10)]
        for bad in ((0.5, 0.5, 0.5), (float("nan"), 0.5, 0.5), (float("inf"), 0, 0), (-0.1, 0.6, 0.5), (0, 0.5, 0.5), (1, 0), "abc"):
            with self.assertRaises(ValueError): pd.patient_level_split(recs, fractions=bad)
        with self.assertRaises(ValueError): pd.patient_level_split(recs, seed="1")
        self.assertEqual(set(pd.patient_level_split(recs, fractions=(1, 0, 0)).values()), {"train"})

    def test_small_cohort_warning(self):
        self.assertTrue(pd.split_warnings([rec(p, 0, doc(p)) for p in range(5)]))
        self.assertFalse(pd.split_warnings(self.records))

    def test_split_rows_join_unambiguously_and_keep_pairs_together(self):
        a = pd.patient_level_split(self.records)
        rows = pd.split_rows(self.records, a)
        self.assertEqual(len(rows), 80)
        self.assertEqual(pd.verify_split_table(self.records, rows), [])
        self.assertEqual(len({(p, e) for p, e, _s, _g in rows}), 80)
        bad = rows[:-1]
        self.assertTrue(any("no split row" in x for x in pd.verify_split_table(self.records, bad)))
        self.assertTrue(any("more than once" in x for x in pd.verify_split_table(self.records, rows + [rows[0]])))


class AuditTests(unittest.TestCase):
    def ready(self, extra=()):
        return [good(p, 0, doc(p)) for p in range(1, 4)] + list(extra)

    def test_clean_dataset_is_ready_and_eligible_set_is_complete(self):
        recs = self.ready()
        eligible, rep = pd.select_eligible(recs, DOCS, APPROVED)
        self.assertTrue(rep["training_ready"], rep["fatal_blockers"])
        self.assertEqual(eligible, sorted(recs, key=pd.Record.sort_key))

    def test_blocked_by_default_even_with_verified_labels(self):
        rep = pd.audit([good(1, 0, doc(1))], DOCS, set())
        self.assertFalse(rep["training_ready"])
        self.assertEqual(rep["labels"]["usable_for_training"], 0)
        self.assertTrue(any("approved label sources" in b for b in rep["fatal_blockers"]))
        self.assertFalse(pd.select_eligible([good(1, 0, doc(1))], DOCS, pd.AuditPolicy())[0])

    def test_each_integrity_problem_is_fatal(self):
        cases = {
            "duplicate rows": self.ready([good(1, 0, doc(1))]),
            "conflicting labels": self.ready([good(1, 0, doc(1), label="B")]),
            "shared document": self.ready([good(9, 0, doc(1))]),
            "document without manifest": self.ready([good(9, 0, doc(99))]),
            "encounter shared": self.ready([pd.Record(pid(9), eid(1, 0), doc(9), "A", "adjudicated", "verified", "tax-v1", "R1")]),
        }
        for name, recs in cases.items():
            rep = pd.audit(recs, DOCS, policy=APPROVED)
            self.assertFalse(rep["training_ready"], name)

    def test_one_good_label_does_not_make_a_dirty_dataset_ready(self):
        recs = [good(1, 0, doc(1)), good(1, 0, doc(1)), good(2, 0, doc(2), "X"), good(2, 0, doc(3), "Y")]
        eligible, rep = pd.select_eligible(recs, DOCS, APPROVED)
        self.assertFalse(rep["training_ready"]); self.assertEqual(eligible, [])

    def test_label_gate_exclusions_are_warnings_and_blocked_records_never_enter_eligible_set(self):
        bad = [rec(5, 0, doc(5), label="A"),
               rec(6, 0, doc(6), label="B", label_source="adjudicated", label_status="pending", label_taxonomy_version="tax-v1", label_reviewer="R1"),
               rec(7, 0, doc(7), label="C", label_source="model_prediction", label_status="verified", label_taxonomy_version="tax-v1", label_reviewer="R1"),
               rec(8, 0, doc(8), label="D", label_source="adjudicated", label_status="verified", label_taxonomy_version="tax-v1"),
               rec(9, 0, doc(9), label="E", label_source="adjudicated", label_status="verified", label_taxonomy_version="other", label_reviewer="R1"),
               rec(10, 0, doc(10), label="F", label_source="adjudicated", label_status="conflicting", label_taxonomy_version="tax-v1", label_reviewer="R1"),
               rec(11, 0, doc(11))]
        eligible, rep = pd.select_eligible(self.ready(bad), DOCS, APPROVED)
        self.assertTrue(rep["training_ready"], rep["fatal_blockers"])
        self.assertEqual({r.pseudo_patient_id for r in eligible}, {pid(1), pid(2), pid(3)})
        why = rep["excluded_encounters_by_reason"]
        for k in ("no_label_provenance", "not_verified", "unapproved_source:model_prediction", "missing_label_field:label_reviewer",
                  "unapproved_taxonomy_version:other", "label_status_conflicting", "no_label"):
            self.assertIn(k, why)
        self.assertTrue(rep["warnings"])

    def test_paired_encounter_is_never_partially_admitted(self):
        e = eid(1, 0)
        ok = pd.Record(pid(1), e, doc(1), "A", "adjudicated", "verified", "tax-v1", "R1")
        bad = pd.Record(pid(1), e, doc(2), "A", "adjudicated", "pending", "tax-v1", "R1")
        eligible, rep = pd.select_eligible(self.ready([ok, bad])[3:] + self.ready(), DOCS, APPROVED)
        self.assertNotIn(e, {r.encounter_id for r in eligible})

    def test_high_review_fraction_excludes_encounter(self):
        docs = dict(DOCS); docs[doc(2)] = docinfo(review=0.5)
        eligible, rep = pd.select_eligible(self.ready(), docs, APPROVED)
        self.assertEqual(rep["documents_with_high_review_fraction"], [doc(2)])
        self.assertNotIn(pid(2), {r.pseudo_patient_id for r in eligible})

    def test_required_modality_and_minimum_cohort(self):
        docs = dict(DOCS); docs[doc(2)] = docinfo(ecg=False)
        pol = pd.AuditPolicy(APPROVED.approved_label_sources, APPROVED.approved_taxonomy_versions, approved_outcome_time_points=APPROVED.approved_outcome_time_points, require_modalities=frozenset({"ecg"}), min_eligible_patients=1)
        eligible, rep = pd.select_eligible(self.ready(), docs, pol)
        self.assertNotIn(pid(2), {r.pseudo_patient_id for r in eligible})
        small = pd.AuditPolicy(APPROVED.approved_label_sources, APPROVED.approved_taxonomy_versions, approved_outcome_time_points=APPROVED.approved_outcome_time_points, min_eligible_patients=10)
        self.assertTrue(any("minimum" in b for b in pd.audit(self.ready(), DOCS, policy=small)["fatal_blockers"]))

    def test_empty_dataset_and_unusable_manifests_block(self):
        self.assertFalse(pd.audit([], {}, policy=APPROVED)["training_ready"])
        rep = pd.audit(self.ready(), DOCS, policy=APPROVED, manifest_issues=["manifest #1: unreadable"])
        self.assertFalse(rep["training_ready"])

    def test_modalities_ecg_and_ctmt_in_separate_pdfs_is_paired(self):
        docs = {doc(1): docinfo(ecg=True, stages=0), doc(2): docinfo(ecg=False, stages=9)}
        e = eid(1, 0)
        rep = pd.audit([pd.Record(pid(1), e, doc(1)), pd.Record(pid(1), e, doc(2))], docs, set())
        self.assertEqual(rep["encounters_by_modality"], {"paired": 1})

    def test_missing_ecg_ctmt_and_unknown_modalities(self):
        docs = {doc(1): docinfo(ecg=True, stages=0), doc(2): docinfo(ecg=False, stages=9), doc(3): docinfo(ecg=False, stages=0)}
        recs = [rec(1, 0, doc(1)), rec(2, 0, doc(2)), rec(3, 0, doc(3)), rec(4, 0, doc(99))]
        self.assertEqual(pd.audit(recs, docs, set())["encounters_by_modality"],
                         {"ecg_only": 1, "ctmt_only": 1, "neither": 1, "unknown_missing_manifest": 1})

    def test_multiple_reports_per_encounter_and_multiple_encounters_per_patient(self):
        recs = [rec(1, 0, doc(1)), rec(1, 0, doc(2)), rec(1, 1, doc(3))]
        rep = pd.audit(recs, DOCS, set())
        self.assertEqual((rep["n_patients"], rep["n_encounters"], rep["n_documents"]), (1, 2, 3))
        self.assertEqual(rep["encounters_per_patient"], {"2": 1})

    def test_report_contains_no_free_text_and_states_limitations(self):
        rep = pd.audit(self.ready(), DOCS, policy=APPROVED)
        self.assertTrue(any("PROVISIONAL" in v for v in [rep["info"]["modality_basis"]]))
        self.assertTrue(rep["limitations"])


class ManifestLoadingTests(unittest.TestCase):
    def write(self, d, name, obj):
        (d / name).mkdir(); (d / name / "manifest.json").write_text(obj if isinstance(obj, str) else json.dumps(obj))

    def man(self, n, **kw):
        m = {"schema_version": "1.0", "source_doc_id": doc(n), "page_count": 2, "document_flags": ["x"],
             "groups": {"ecg_pages": [1], "ctmt_stage_count": 1, "ctmt_stage_pages": [{"page": 2, "phase": "standing", "phase_order": 1}]},
             "pages": [{"page_number": 1, "page_type": "ecg", "review_status": "required"},
                       {"page_number": 2, "page_type": "ctmt", "review_status": "not_required"}]}
        m.update(kw); return m

    def test_reads_real_shape(self):
        d = tmp(); self.write(d, "d1", self.man(7))
        docs, issues = pd.load_manifest_details(d)
        s = docs[doc(7)]
        self.assertEqual(issues, [])
        self.assertEqual((s["has_ecg"], s["stage_count"], s["review_fraction"], s["review_required_pages"]), (True, 1, 0.5, [1]))

    def test_malformed_unsupported_and_conflicting_manifests_are_reported_not_skipped(self):
        d = tmp()
        self.write(d, "a", "{not json")
        self.write(d, "b", self.man(8, schema_version="9.0"))
        self.write(d, "c", self.man(9, page_count=5))
        self.write(d, "e", self.man(10, source_doc_id="SECRET_PATIENT_NAME"))
        bad_page = self.man(11); bad_page["pages"][0]["page_type"] = "banana"; self.write(d, "f", bad_page)
        dup_page = self.man(12); dup_page["pages"][1]["page_number"] = 1; self.write(d, "g", dup_page)
        docs, issues = pd.load_manifest_details(d)
        self.assertEqual(docs, {}); self.assertEqual(len(issues), 6)
        self.assertNotIn("SECRET_PATIENT_NAME", " ".join(issues))
        with self.assertRaises(pd.DatasetInputError): pd.load_doc_summaries(d)

    def test_same_hash_two_identical_manifests_ok_but_disagreeing_ones_flagged(self):
        d = tmp(); self.write(d, "a", self.man(1)); self.write(d, "b", self.man(1))
        self.assertEqual(pd.load_manifest_details(d)[1], [])
        other = self.man(1); other["pages"][0]["review_status"] = "not_required"; self.write(d, "c", other)
        self.assertTrue(pd.load_manifest_details(d)[1])


class PairedManifestTests(unittest.TestCase):
    def build(self, recs, docs=None, **kw):
        return pd.build_paired_manifest(recs, docs or DOCS, kw.pop("policy", APPROVED), **kw)

    def test_schema_valid_and_represents_required_cases(self):
        docs = {doc(1): docinfo(ecg=True, stages=0), doc(2): docinfo(ecg=False, stages=9), doc(3): docinfo(ecg=True, stages=11),
                doc(4): docinfo(ecg=False, stages=0, uncertain_pages=[3], review_required_pages=[3])}
        e = eid(1, 0)
        recs = [pd.Record(pid(1), e, doc(1)), pd.Record(pid(1), e, doc(2)),     # ECG and CTMT in separate PDFs
                good(1, 1, doc(3)),                                              # same patient, 2nd encounter, one PDF, 11 stages
                good(2, 0, doc(4)),                                              # uncertain/review pages, no ECG/CTMT
                good(3, 0, doc(55))]                                             # manifest missing
        m = self.build(recs, docs)
        self.assertEqual(pd.validate_paired_manifest(m), [])
        enc = {(x["pseudo_patient_id"], x["encounter_id"]): x for x in m["encounters"]}
        self.assertEqual(len(enc), 4)
        sep = enc[(pid(1), e)]
        self.assertTrue(sep["modality"]["paired"]); self.assertEqual(len(sep["documents"]), 2); self.assertEqual(sep["ctmt_stage_count"], 9)
        self.assertEqual(enc[(pid(1), eid(1, 1))]["ctmt_stage_count"], 11)
        self.assertEqual(enc[(pid(2), eid(2, 0))]["documents"][0]["uncertain_pages"], [3])
        self.assertEqual(enc[(pid(3), eid(3, 0))]["modality"]["ecg"], "unknown")
        self.assertEqual(enc[(pid(3), eid(3, 0))]["review_status"], "needs_review")
        self.assertEqual(m["clinical_target"], "unfinalized"); self.assertFalse(m["training_ready"])

    def test_conflicts_are_flagged_never_merged_or_paired_by_guessing(self):
        e = eid(1, 0)
        two_ctmt = [pd.Record(pid(1), e, doc(1)), pd.Record(pid(1), e, doc(2))]
        m = self.build(two_ctmt)
        x = m["encounters"][0]
        self.assertEqual(x["review_status"], "needs_review"); self.assertIn("multiple_ctmt_documents", x["review_reasons"])
        self.assertIsNone(x["ctmt_stage_count"])  # not summed silently
        shared = self.build([good(1, 0, doc(1)), good(2, 0, doc(1))])
        self.assertTrue(all("document_shared_across_patients" in x["review_reasons"] for x in shared["encounters"]))
        self.assertFalse(any(x["training_eligibility"]["eligible"] for x in shared["encounters"]))

    def test_no_text_names_or_filenames_and_validator_rejects_them(self):
        m = self.build([good(1, 0, doc(1))])
        self.assertEqual(pd.validate_paired_manifest(m), [])
        m["encounters"][0]["documents"][0]["filename"] = "x.pdf"
        self.assertTrue(pd.validate_paired_manifest(m))
        m2 = self.build([good(1, 0, doc(1))]); m2["encounters"][0]["pseudo_patient_id"] = "John"
        self.assertTrue(pd.validate_paired_manifest(m2))

    def test_split_is_stamped_and_joinable(self):
        recs = [good(p, e, doc(p * 2 + e)) for p in range(1, 21) for e in (0, 1)]
        docs = {doc(i): docinfo() for i in range(0, 60)}
        rows = pd.split_rows(recs, pd.patient_level_split(recs))
        m = self.build(recs, docs, split_table=rows, split_meta={"seed": 0})
        self.assertEqual(pd.validate_paired_manifest(m), [])
        by = {(p, e): s for p, e, s, _g in rows}
        self.assertTrue(all(x["split"] == by[(x["pseudo_patient_id"], x["encounter_id"])] for x in m["encounters"]))
        self.assertFalse(m["split"]["stratified"])

    def test_duplicate_key_detected_by_validator(self):
        m = self.build([good(1, 0, doc(1))]); m["encounters"].append(dict(m["encounters"][0]))
        self.assertTrue(any("duplicate" in x for x in pd.validate_paired_manifest(m)))


class CliEndToEndTests(unittest.TestCase):
    def test_pseudonymize_audit_pair_split_verify(self):
        import os
        d = tmp()
        for i in range(1, 13):
            (d / f"m{i}").mkdir()
            m = ManifestLoadingTests.man(None, i)
            m["pages"][0]["review_status"] = "not_required"  # keep below the review-fraction gate
            (d / f"m{i}" / "manifest.json").write_text(json.dumps(m))
        rows = ["hospital_reference_key,encounter_ref,source_doc_id,label,label_source,label_status,label_taxonomy_version,label_reviewer,outcome_time_point"]
        rows += [f"P{i},V1,{doc(i)},A,adjudicated,verified,tax-v1,R1,index_visit" for i in range(1, 13)]
        (d / "raw.csv").write_text("\n".join(rows) + "\n")
        os.environ["PSEUDONYM_SECRET"] = SECRET
        self.assertEqual(pd.main(["pseudonymize", "--in", str(d / "raw.csv"), "--out", str(d / "rec.csv")]), 0)
        pol = ["--approved-label-sources", "adjudicated", "--approved-taxonomy-versions", "tax-v1", "--approved-outcome-time-points", "index_visit", "--min-patients", "5"]
        self.assertEqual(pd.main(["audit", "--records", str(d / "rec.csv"), "--manifests", str(d)]), 3)  # nothing approved by default
        self.assertEqual(pd.main(["audit", "--records", str(d / "rec.csv"), "--manifests", str(d), *pol, "--eligible-out", str(d / "el.csv")]), 0)
        self.assertEqual(len(pd.load_records(d / "el.csv")), 12)
        self.assertEqual(pd.main(["split", "--records", str(d / "el.csv"), "--out", str(d / "sp.csv")]), 0)
        self.assertEqual(pd.main(["pair", "--records", str(d / "el.csv"), "--manifests", str(d), "--splits", str(d / "sp.csv"), "--out", str(d / "pm.json"), *pol]), 0)
        self.assertEqual(pd.main(["verify", "--records", str(d / "el.csv"), "--splits", str(d / "sp.csv"), "--paired-manifest", str(d / "pm.json")]), 0)
        self.assertEqual(pd.validate_paired_manifest(json.loads((d / "pm.json").read_text())), [])
        self.assertNotIn("P1,", (d / "pm.json").read_text())

    def test_not_ready_writes_no_eligible_file_and_bad_input_exits_2(self):
        import os
        d = tmp(); os.environ["PSEUDONYM_SECRET"] = SECRET
        (d / "raw.csv").write_text(f"hospital_reference_key,encounter_ref,source_doc_id\nP1,V1,{doc(1)}\n")
        pd.main(["pseudonymize", "--in", str(d / "raw.csv"), "--out", str(d / "rec.csv")])
        self.assertEqual(pd.main(["audit", "--records", str(d / "rec.csv"), "--manifests", str(d), "--eligible-out", str(d / "el.csv")]), 3)
        self.assertFalse((d / "el.csv").exists())
        (d / "bad.csv").write_text("pseudo_patient_id,encounter_id,source_doc_id\nJohn,e,x\n")
        self.assertEqual(pd.main(["audit", "--records", str(d / "bad.csv"), "--manifests", str(d)]), 2)
        self.assertEqual(pd.main(["split", "--records", str(d / "rec.csv"), "--out", str(d / "sp.csv")]), 2)  # 1 patient


if __name__ == "__main__":
    unittest.main()


def lab(p, e, d, **over):
    base = dict(label="A", label_source="adjudicated", label_status="verified", label_taxonomy_version="tax-v1",
                label_reviewer="R1", outcome_time_point="index_visit")
    base.update(over)
    return rec(p, e, d, **base)


class LabelProvenanceEnforcementTests(unittest.TestCase):
    """Outcome time point, source-document reference and approved-policy-file rules."""

    def run_audit(self, rec_kwargs, policy=None, docs_extra=None):
        docs = {doc(1): docinfo(), doc(2): docinfo()}
        recs = [lab(1, 0, doc(1), **rec_kwargs)]
        return pd.select_eligible(recs, docs, policy or APPROVED)

    def test_baseline_is_eligible(self):
        el, rep = self.run_audit({})
        self.assertEqual(len(el), 1, rep["fatal_blockers"])

    def test_wrong_or_empty_outcome_time_point_blocks_label(self):
        for tp in ("some_other_time", ""):
            el, rep = self.run_audit({"outcome_time_point": tp})
            self.assertEqual(len(el), 0, tp)
            self.assertFalse(rep["training_ready"])

    def test_no_approved_outcome_time_points_is_fatal(self):
        pol = dataclasses.replace(APPROVED, approved_outcome_time_points=frozenset(), min_eligible_patients=1)
        el, rep = self.run_audit({}, pol)
        self.assertEqual(len(el), 0)
        self.assertTrue(any("outcome time point" in b for b in rep["fatal_blockers"]))

    def test_label_reference_must_point_into_the_same_encounter(self):
        el, _ = self.run_audit({"label_reference": f"{doc(2)}:p3"})   # doc 2 exists but is not part of this encounter
        self.assertEqual(len(el), 0)
        el, _ = self.run_audit({"label_reference": f"{doc(1)}:p3"})
        self.assertEqual(len(el), 1)

    def test_label_reference_page_beyond_page_count_blocks(self):
        el, _ = self.run_audit({"label_reference": f"{doc(1)}:p999"})
        self.assertEqual(len(el), 0)

    def test_cli_flags_are_reported_as_unrecorded_approval(self):
        _, rep = self.run_audit({})
        self.assertEqual(rep["info"]["label_policy"]["approval_basis"], "cli_flags_unrecorded")

    def _policy_file(self, **over):
        d = tmp()
        body = {"schema_version": "label_policy/1", "status": "approved", "approved_by": "Dr Example Authority",
                "approval_date": "2026-01-15", "approved_label_sources": ["adjudicated"],
                "approved_taxonomy_versions": ["tax-v1"], "approved_outcome_time_points": ["index_visit"], **over}
        f = d / "policy.json"
        f.write_text(json.dumps(body))
        return f

    def test_policy_file_loads_and_records_hash_not_approver_name(self):
        f = self._policy_file()
        pol = pd.load_label_policy(f)
        self.assertEqual(pol.approval_basis, "policy_file")
        self.assertEqual(pol.approval_date, "2026-01-15")
        self.assertEqual(len(pol.policy_sha256), 64)
        el, rep = pd.select_eligible([lab(1, 0, doc(1))], {doc(1): docinfo()}, dataclasses.replace(pol, min_eligible_patients=1))
        self.assertEqual(len(el), 1)
        self.assertNotIn("Example Authority", json.dumps(rep))

    def test_shipped_template_is_rejected(self):
        tpl = Path(__file__).resolve().parents[2] / "docs" / "label_policy.template.json"
        with self.assertRaises(pd.DatasetInputError):
            pd.load_label_policy(tpl)

    def test_incomplete_or_malformed_policy_files_rejected(self):
        for over in ({"status": "draft"}, {"approved_by": "TODO"}, {"approval_date": "soon"},
                     {"approved_label_sources": []}, {"approved_outcome_time_points": "index_visit"},
                     {"approved_label_sources": ["bad token!"]}, {"schema_version": "x"}):
            with self.assertRaises(pd.DatasetInputError, msg=str(over)):
                pd.load_label_policy(self._policy_file(**over))

    def test_non_json_policy_rejected(self):
        d = tmp(); (d / "p.json").write_text("not json")
        with self.assertRaises(pd.DatasetInputError):
            pd.load_label_policy(d / "p.json")

    def test_cli_rejects_policy_file_combined_with_flags(self):
        d = tmp()
        f = self._policy_file()
        (d / "rec.csv").write_text("pseudo_patient_id,encounter_id,source_doc_id\n" + f"{pid(1)},{eid(1, 0)},{doc(1)}\n")
        rc = pd.main(["audit", "--records", str(d / "rec.csv"), "--manifests", str(d), "--label-policy", str(f),
                      "--approved-label-sources", "x"])
        self.assertEqual(rc, 2)
