"""Pure-logic tests for upload-level orchestration (no database, no Celery)."""
import ast
import itertools
import random
import re
import unittest
from pathlib import Path

from app.orchestration import state as S

ENUMS = Path(__file__).resolve().parents[1] / "app" / "models" / "enums.py"
FRONTEND_API = Path(__file__).resolve().parents[2] / "frontend" / "src" / "api" / "workflow.ts"


def enum_values(name: str) -> set[str]:
    for node in ast.parse(ENUMS.read_text()).body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return {s.value.value for s in node.body if isinstance(s, ast.Assign) and isinstance(s.value, ast.Constant)}
    raise AssertionError(name)


class EnumSyncTests(unittest.TestCase):
    def test_every_document_status_is_classified_exactly_once(self):
        groups = [S.DOC_IN_FLIGHT, S.DOC_READY, S.DOC_REPORTED, S.DOC_REJECTED, S.DOC_FAILED]
        self.assertEqual(set().union(*groups), enum_values("UploadDocumentStatus"))
        self.assertEqual(sum(len(g) for g in groups), len(enum_values("UploadDocumentStatus")))   # disjoint

    def test_job_statuses_match_enum(self):
        self.assertEqual(S.JOB_ACTIVE | S.JOB_TERMINAL, enum_values("PdfProcessingStatus"))

    def test_draft_status_strings_used_here_exist(self):
        self.assertLessEqual({"pending_review", "approved", "edited_and_approved", "rejected"}, enum_values("DraftReportStatus"))

    def test_frontend_reason_labels_cover_every_backend_reason(self):
        """Drift guard: a reason code the UI has no text for would render as a raw code."""
        if not FRONTEND_API.exists():
            self.skipTest("frontend api module not present")
        ts = FRONTEND_API.read_text()
        block = ts[ts.index("REVIEW_REASON_TEXT"):]
        keys = set(re.findall(r"^\s{2}([a-z_]+):", block.split("};")[0], re.M))
        self.assertEqual(keys, set(S.REASON_TEXT), "frontend REVIEW_REASON_TEXT is out of sync with orchestration.state.REASON_TEXT")


class BarrierTests(unittest.TestCase):
    def test_nothing_registered_is_not_open(self):
        self.assertFalse(S.barrier_open([], []))

    def test_in_flight_document_keeps_barrier_closed(self):
        for st in S.DOC_IN_FLIGHT:
            self.assertFalse(S.barrier_open(["generating_report", st], ["completed"]), st)

    def test_active_pdf_job_keeps_barrier_closed(self):
        for st in S.JOB_ACTIVE:
            self.assertFalse(S.barrier_open(["generating_report"], [st]))

    def test_settled_upload_opens_barrier(self):
        self.assertTrue(S.barrier_open(["generating_report", "failed", "rejected"], ["completed", "failed"]))

    def test_image_upload_without_pdf_jobs(self):
        self.assertTrue(S.barrier_open(["generating_report"], []))


class DraftCreationTests(unittest.TestCase):
    def test_one_draft_for_many_pages(self):
        docs = ["generating_report"] * 13
        self.assertTrue(S.should_create_draft(docs, ["completed"], draft_exists=False))
        self.assertFalse(S.should_create_draft(docs, ["completed"], draft_exists=True))   # idempotent

    def test_waits_for_the_last_page(self):
        self.assertFalse(S.should_create_draft(["generating_report"] * 12 + ["classifying"], ["completed"], False))

    def test_no_draft_when_no_page_completed_the_chain(self):
        self.assertFalse(S.should_create_draft(["failed", "rejected"], ["completed"], False))
        self.assertFalse(S.should_create_draft([], ["rejected"], False))

    def test_failed_pages_do_not_block_a_draft_for_the_rest(self):
        self.assertTrue(S.should_create_draft(["generating_report", "failed"], ["completed"], False))

    def test_fuzz_invariants(self):
        rng = random.Random(1234)
        docs_pool, jobs_pool = sorted(S.ALL_DOC_STATUSES), sorted(S.JOB_ACTIVE | S.JOB_TERMINAL)
        for _ in range(3000):
            docs = [rng.choice(docs_pool) for _ in range(rng.randint(0, 8))]
            jobs = [rng.choice(jobs_pool) for _ in range(rng.randint(0, 3))]
            create = S.should_create_draft(docs, jobs, False)
            if create:
                self.assertTrue(S.barrier_open(docs, jobs))
                self.assertTrue(any(d in S.DOC_READY for d in docs))
                self.assertFalse(any(d in S.DOC_IN_FLIGHT for d in docs))
            self.assertFalse(S.should_create_draft(docs, jobs, True))            # never a second draft
            if any(d in S.DOC_IN_FLIGHT for d in docs):
                self.assertIn(S.overall_state(docs, jobs, None), ("processing", "queued"))


class OverallStateTests(unittest.TestCase):
    def test_matrix(self):
        o = S.overall_state
        self.assertEqual(o([], [], None), "queued")
        self.assertEqual(o([], ["queued"], None), "queued")
        self.assertEqual(o([], ["processing"], None), "processing")
        self.assertEqual(o(["ocr_in_progress", "generating_report"], ["completed"], None), "processing")
        self.assertEqual(o(["generating_report"], ["completed"], None), "processing")          # finalizer about to run
        self.assertEqual(o(["pending_review"], ["completed"], "pending_review"), "awaiting_clinician_review")
        self.assertEqual(o(["approved"], ["completed"], "approved"), "approved")
        self.assertEqual(o(["approved"], ["completed"], "edited_and_approved"), "approved")
        self.assertEqual(o(["rejected_review"], ["completed"], "rejected"), "rejected_by_clinician")
        self.assertEqual(o([], ["rejected"], None), "rejected")
        self.assertEqual(o([], ["failed"], None), "failed")
        self.assertEqual(o([], ["failed", "rejected"], None), "failed")
        self.assertEqual(o(["rejected", "failed"], ["completed"], None), "no_reviewable_content")
        self.assertEqual(o([], ["completed"], None), "no_reviewable_content")


class FactsAndReasonsTests(unittest.TestCase):
    PAGES = [
        {"page_type": "ecg", "extraction_status": "extracted", "review_status": "not_required"},
        {"page_type": "ctmt", "ctmt_subtype": "stage_capture", "extraction_status": "extracted", "review_status": "not_required"},
        {"page_type": "ctmt", "ctmt_subtype": "stage_capture", "extraction_status": "held_for_review", "review_status": "required"},
        {"page_type": "uncertain", "extraction_status": "held_for_review", "review_status": "required"},
        {"page_type": "other", "extraction_status": "skipped", "review_status": "not_required"},
        {"page_type": "ctmt", "ctmt_subtype": "summary_table", "extraction_status": "failed", "review_status": "required"},
    ]

    def test_aggregate_pages(self):
        c = S.aggregate_pages(self.PAGES)
        self.assertEqual((c["total"], c["type:ctmt"], c["stage"], c["review_required"], c["route:held_for_review"], c["route:failed"]),
                         (6, 3, 2, 3, 2, 1))

    def test_clean_upload_has_no_reasons(self):
        f = S.build_facts(S.aggregate_pages(self.PAGES[:2] + self.PAGES[4:5]), ["generating_report"], ["completed"], [])
        self.assertEqual(S.review_reasons(f), [])

    def test_every_triggering_condition_yields_its_reason(self):
        f = S.build_facts(S.aggregate_pages(self.PAGES), ["generating_report", "failed", "rejected"], ["completed", "failed", "rejected"],
                          ["stage_order_unverified", "no_ecg_pages_detected", "irrelevant_flag"])
        r = S.review_reasons(f)
        for code in ("pages_held_for_review", "uncertain_pages", "page_processing_error", "documents_failed", "documents_rejected",
                     "pdf_job_failed", "pdf_job_rejected", "stage_order_unverified", "no_ecg_pages_detected"):
            self.assertIn(code, r)
        self.assertNotIn("irrelevant_flag", r)                                      # unknown manifest flags are ignored, not echoed

    def test_every_reason_code_has_human_text(self):
        for code in S.REASON_TEXT:
            self.assertTrue(S.REASON_TEXT[code].endswith("."))
        f = S.UploadFacts(pages_held=1, pages_uncertain=1, pages_failed=1, docs_failed=1, docs_rejected=1, jobs_failed=1, jobs_rejected=1,
                          manifest_flags=tuple(S._MANIFEST_FLAG_REASONS))
        self.assertTrue(set(S.review_reasons(f)) <= set(S.REASON_TEXT))


class NarrativeSafetyTests(unittest.TestCase):
    BANNED = re.compile(r"(?i)\b(normal|abnormal|healthy|disease|ischemi\w*|infarct\w*|arrhythm\w*|diagnos\w*|negative|positive|safe|"
                        r"take|prescri\w*|exercise more|medication)\b")

    def narratives(self):
        for pages, reasons in itertools.product(
            [S.UploadFacts(), S.UploadFacts(pages_total=9, pages_ecg=1, pages_ctmt=8, pages_review_required=2, ctmt_stage_pages=8)],
            [[], list(S.REASON_TEXT)],
        ):
            yield S.compose_narrative(pages, reasons)

    def test_always_labelled_as_template_with_no_predictions(self):
        for n in self.narratives():
            self.assertTrue(n.startswith(S.TEMPLATE_LABEL))
            self.assertIn("clinical predictions are disabled", n)
            self.assertIn("qualified clinician", n)

    def test_never_states_a_finding_or_gives_advice(self):
        for n in self.narratives():
            text = n.replace(S.TEMPLATE_LABEL, "")        # the label itself legitimately says 'No automated clinical findings'
            self.assertIsNone(self.BANNED.search(text), text)

    def test_is_deterministic(self):
        f = S.UploadFacts(pages_total=3, pages_ecg=1, pages_ctmt=2)
        self.assertEqual(S.compose_narrative(f, ["uncertain_pages"]), S.compose_narrative(f, ["uncertain_pages"]))


class NarrativeEvidenceTests(unittest.TestCase):
    def test_ecg_only_evidence(self):
        f = S.UploadFacts(pages_total=1, pages_ecg=1)
        evidence = S.NarrativeEvidence(
            printed_ecg=(
                S.PrintedEcgSummary(
                    page_number=1,
                    fields=(("heart_rate_bpm", 72.0), ("pr_ms", 160.0), ("qrs_ms", 92.0), ("qtc_ms", 412.0)),
                ),
            ),
            ecg_extractions=(
                S.EcgExtractionSummary(
                    page_number=1,
                    layout_type="3x4_plus_rhythm",
                    calibration_state="calibrated",
                    extraction_status="extracted",
                    leads_total=12,
                    leads_extracted=12,
                ),
            ),
        )
        out = S.compose_narrative(f, [], evidence=evidence)
        self.assertIn("Printed ECG (page 1): HR 72 bpm, PR 160 ms, QRS 92 ms, QTc 412 ms", out)
        self.assertNotIn("QT ", out)  # absent qt_ms must not be invented
        self.assertIn("Digitized ECG (page 1): layout=3x4_plus_rhythm, calibration=calibrated, status=extracted, leads=12/12 extracted", out)
        self.assertIn("CTMT extracted summary: none extracted.", out)
        self.assertIsNone(NarrativeSafetyTests.BANNED.search(out.replace(S.TEMPLATE_LABEL, "")))

    def test_ctmt_only_evidence_with_source_pages(self):
        f = S.UploadFacts(pages_total=2, pages_ctmt=2, ctmt_stage_pages=1)
        evidence = S.NarrativeEvidence(
            ctmt_extractions=(
                S.CtmtExtractionSummary(
                    template_name="gemini_adx",
                    extraction_status="extracted",
                    measurements=(
                        S.CtmtMeasurementSummary(
                            scope="summary", phase="", field_name="max_hr",
                            value_text="156", numeric_value=156.0, unit="bpm", source_page=1, status="extracted",
                        ),
                        S.CtmtMeasurementSummary(
                            scope="summary", phase="", field_name="max_bp",
                            value_text=None, systolic=170.0, diastolic=85.0, unit="mmHg", source_page=1, status="extracted",
                        ),
                        S.CtmtMeasurementSummary(
                            scope="stage", phase="stage_1", field_name="hr",
                            value_text="118", numeric_value=118.0, unit="bpm", source_page=2, status="extracted",
                        ),
                    ),
                ),
            ),
        )
        out = S.compose_narrative(f, [], evidence=evidence)
        self.assertIn("ECG extracted summary: none extracted.", out)
        self.assertIn("Template gemini_adx (status=extracted):", out)
        self.assertIn("max bp: 170/85 mmHg [p.1]", out)
        self.assertIn("max hr: 156 bpm [p.1]", out)
        self.assertIn("Stage stage_1: hr: 118 bpm [p.2]", out)
        self.assertIsNone(NarrativeSafetyTests.BANNED.search(out.replace(S.TEMPLATE_LABEL, "")))

    def test_paired_ecg_and_ctmt_evidence(self):
        f = S.UploadFacts(pages_total=3, pages_ecg=1, pages_ctmt=2, ctmt_stage_pages=1)
        evidence = S.NarrativeEvidence(
            printed_ecg=(S.PrintedEcgSummary(page_number=1, fields=(("heart_rate_bpm", 68.0),)),),
            ctmt_extractions=(
                S.CtmtExtractionSummary(
                    template_name="rms_vega_201",
                    extraction_status="extracted",
                    measurements=(
                        S.CtmtMeasurementSummary(
                            scope="summary", phase="", field_name="mets",
                            value_text="10.2", numeric_value=10.2, unit="METs", source_page=2, status="extracted",
                        ),
                    ),
                ),
            ),
        )
        out = S.compose_narrative(f, [], evidence=evidence)
        self.assertIn("Printed ECG (page 1): HR 68 bpm", out)
        self.assertIn("Template rms_vega_201 (status=extracted):", out)
        self.assertIn("mets: 10.2 METs [p.2]", out)
        self.assertEqual(out, S.compose_narrative(f, [], evidence=evidence))

    def test_missing_not_applicable_ambiguous_and_unreadable_statuses_preserved(self):
        f = S.UploadFacts(pages_total=2, pages_ctmt=2)
        evidence = S.NarrativeEvidence(
            ctmt_extractions=(
                S.CtmtExtractionSummary(
                    template_name="alpha",
                    extraction_status="needs_review",
                    measurements=(
                        S.CtmtMeasurementSummary(scope="summary", phase="", field_name="mets", status="missing"),
                        S.CtmtMeasurementSummary(scope="stage", phase="rest", field_name="speed", status="not_applicable"),
                        S.CtmtMeasurementSummary(
                            scope="stage", phase="peak", field_name="bp",
                            value_text="180/??", source_page=2, status="ambiguous",
                        ),
                        S.CtmtMeasurementSummary(
                            scope="stage", phase="peak", field_name="st_level",
                            source_page=2, status="unreadable",
                        ),
                    ),
                ),
            ),
        )
        out = S.compose_narrative(f, ["stage_c_needs_review"], evidence=evidence)
        self.assertIn("mets: missing", out)
        self.assertIn("speed: not applicable", out)
        self.assertIn("bp: ambiguous (verification required) [p.2]", out)
        self.assertNotIn("180/??", out)
        self.assertIn("st level: unreadable [p.2]", out)
        self.assertIsNone(NarrativeSafetyTests.BANNED.search(out.replace(S.TEMPLATE_LABEL, "")))


if __name__ == "__main__":
    unittest.main()
