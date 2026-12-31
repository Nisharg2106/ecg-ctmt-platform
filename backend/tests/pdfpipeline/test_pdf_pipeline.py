import json
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.pdfpipeline import PipelineConfig, process_pdf_bytes
from app.pdfpipeline.pdf_io import PdfValidationError, validate_pdf_bytes
from app.pdfpipeline.rules import classify_text, detect_phases, phase_order
from app.pdfpipeline.schema import CtmtSubtype, ExtractionStatus, PageType
from tests.pdfpipeline.helpers import ECG_LINES, STAGE_LINES, XRAY_LINES, pages_to_pdf, text_page

HAS_TESSERACT = shutil.which("tesseract") is not None
CFG = PipelineConfig()


class RulesTests(unittest.TestCase):
    def test_stage_capture_with_phase(self):
        c = classify_text("Test Report Protocol Bruce Stage: Standing Linked Median", CFG)
        self.assertEqual((c.page_type, c.ctmt_subtype, c.phase_name), (PageType.ctmt, CtmtSubtype.stage_capture, "standing"))

    def test_ecg_calibration_and_intervals(self):
        c = classify_text("Resting ECG 12 lead Heart Rate 72 bpm QRS QT PR 25 mm/s", CFG)
        self.assertEqual(c.page_type, PageType.ecg)

    def test_stage_page_with_ecg_words_stays_ctmt(self):
        c = classify_text("ECG Stage 2 Bruce Median Speed 25 mm/s aVR aVL", CFG)
        self.assertEqual(c.page_type, PageType.ctmt)

    def test_unrelated_report_is_other(self):
        self.assertEqual(classify_text("Radiology Report X-RAY CHEST PA", CFG).page_type, PageType.other)

    def test_weak_evidence_is_uncertain_never_guessed(self):
        c = classify_text("QRS", CFG)
        self.assertEqual(c.page_type, PageType.uncertain)
        self.assertIn("insufficient_text_evidence", c.review_reasons)

    def test_summary_table_lists_many_phases(self):
        c = classify_text("Summary Supine Standing Hyperventilation Stage 1 Stage 2 Recovery METS BP", CFG)
        self.assertEqual(c.ctmt_subtype, CtmtSubtype.summary_table)

    def test_stage_ordinal_ignores_elapsed_time(self):
        self.assertEqual(detect_phases("Recovery(1:00)"), {"recovery_t60"})
        self.assertEqual(detect_phases("Stage 3 (3:00)"), {"stage_3"})
        self.assertNotIn("stage_3", detect_phases("Stage: 3:00"))

    def test_phase_order_is_clinically_sequential(self):
        names = ["supine", "standing", "hypervent", "stage_1", "stage_2", "peak_exercise", "post_exercise", "recovery_t60", "recovery_t120", "recovery_t180", "recovery_t182"]
        orders = [phase_order(n) for n in names]
        self.assertEqual(orders, sorted(orders))

    def test_recovery_ordinal_and_timed_ordering_consistency(self):
        # recovery_1 (1 min = 60s) aligns with recovery_t60 (160)
        self.assertEqual(phase_order("recovery_1"), phase_order("recovery_t60"))
        # recovery_2 (2 min = 120s) aligns with recovery_t120 (220)
        self.assertEqual(phase_order("recovery_2"), phase_order("recovery_t120"))
        # recovery_3 (3 min = 180s) aligns with recovery_t180 (280)
        self.assertEqual(phase_order("recovery_3"), phase_order("recovery_t180"))
        # recovery_4 (340) is strictly greater than recovery_t182 (282)
        self.assertGreater(phase_order("recovery_4"), phase_order("recovery_t182"))
        # recovery_1..6 are strictly monotonically increasing
        ordinal_names = ["recovery_1", "recovery_2", "recovery_3", "recovery_4", "recovery_5", "recovery_6"]
        ordinal_orders = [phase_order(n) for n in ordinal_names]
        self.assertEqual(ordinal_orders, sorted(ordinal_orders))
        self.assertEqual(len(ordinal_orders), len(set(ordinal_orders)))


class ValidationTests(unittest.TestCase):
    def test_rejects_non_pdf(self):
        with self.assertRaises(PdfValidationError):
            validate_pdf_bytes(b"MZ\x90\x00 not a pdf", CFG)

    def test_rejects_empty_and_oversize(self):
        with self.assertRaises(PdfValidationError):
            validate_pdf_bytes(b"", CFG)
        with self.assertRaises(PdfValidationError):
            validate_pdf_bytes(b"%PDF-1.4" + b"0" * 100, PipelineConfig(max_pdf_bytes=50))

    def test_rejects_corrupt_pdf(self):
        with self.assertRaises(PdfValidationError):
            process_pdf_bytes(b"%PDF-1.4\ngarbage", CFG)

    def test_page_limit(self):
        data = pages_to_pdf([Image.new("L", (100, 100), 255)] * 3)
        with self.assertRaises(PdfValidationError):
            process_pdf_bytes(data, PipelineConfig(max_pages=2))


@unittest.skipUnless(HAS_TESSERACT, "tesseract not installed")
class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pages = [
            text_page(XRAY_LINES),                      # 1: unrelated
            text_page(ECG_LINES),                       # 2: resting ECG
            Image.new("L", (850, 1100), 255),           # 3: blank
            text_page(STAGE_LINES, rotate_cw=90),       # 4: stage capture scanned rotated
            text_page(["Test Report", "Bruce Protocol", "Stage: Supine", "Median", "25 mm/s Filter"]),   # 5
            text_page(["Test Report", "Bruce Protocol", "Stage: Recovery(2:00)", "Median", "25 mm/s"]),   # 6
            text_page(["Test Report", "Bruce Protocol", "Stage: Recovery(1:00)", "Median", "25 mm/s"]),   # 7
        ]
        cls.out = tempfile.mkdtemp()
        cls.manifest = process_pdf_bytes(pages_to_pdf(pages), CFG, cls.out)
        cls.by = {p.page_number: p for p in cls.manifest.pages}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_every_page_has_a_record_with_original_number(self):
        self.assertEqual([p.page_number for p in self.manifest.pages], list(range(1, 8)))

    def test_routing(self):
        self.assertEqual(self.by[1].page_type, PageType.other)
        self.assertEqual(self.by[1].extraction_status, ExtractionStatus.skipped)
        self.assertEqual(self.by[2].page_type, PageType.ecg)
        self.assertEqual(self.by[3].page_type, PageType.other)   # blank
        self.assertEqual(self.by[4].page_type, PageType.ctmt)

    def test_rotated_scan_is_corrected(self):
        self.assertEqual(self.by[4].rotation_cw_deg, 90)
        self.assertTrue(self.by[4].orientation_reliable)

    def test_stage_order_follows_phase_labels_not_page_order(self):
        g = self.manifest.groups
        self.assertEqual(g["ctmt_stage_order_source"], "phase_labels")
        pages = [s["page"] for s in g["ctmt_stage_pages"]]
        self.assertEqual(pages, [5, 4, 7, 6])  # supine, standing, recovery 1:00, recovery 2:00
        self.assertIn("stage_order_differs_from_page_order", self.manifest.document_flags)

    def test_only_extracted_pages_are_written_and_named_by_original_page(self):
        files = sorted(p.name for p in Path(self.out).glob("*.png"))
        self.assertIn("p002_ecg.png", files)
        self.assertIn("p004_ctmt.png", files)
        self.assertNotIn("p001_other.png", files)

    def test_manifest_contains_no_ocr_text_or_filenames(self):
        blob = json.dumps(self.manifest.to_dict(), default=str).lower()
        for leaked in ("lungs are clear", "heart rate 72", ".pdf"):
            self.assertNotIn(leaked, blob)
        self.assertFalse(any(p.confidence_calibrated for p in self.manifest.pages))


@unittest.skipUnless(HAS_TESSERACT, "tesseract not installed")
class UncertainRoutingTests(unittest.TestCase):
    def test_unreadable_page_is_held_not_forwarded(self):
        noise = Image.effect_noise((850, 1100), 60).convert("L")
        m = process_pdf_bytes(pages_to_pdf([noise]), CFG)
        rec = m.pages[0]
        self.assertNotEqual(rec.extraction_status, ExtractionStatus.extracted)
        self.assertEqual(rec.review_status.value, "required")


if __name__ == "__main__":
    unittest.main()


class LegacyMappingTests(unittest.TestCase):
    """The pdfpipeline -> legacy vocabulary mapping must stay in sync with app.models.enums.

    enums.py is parsed with ast (not imported) so this runs without SQLAlchemy installed.
    """

    @staticmethod
    def _enum_members(class_name: str) -> set[str]:
        import ast
        src = (Path(__file__).resolve().parents[2] / "app" / "models" / "enums.py").read_text()
        for node in ast.parse(src).body:
            if isinstance(node, ast.ClassDef) and node.name == class_name:
                return {t.id for s in node.body if isinstance(s, ast.Assign) for t in s.targets if isinstance(t, ast.Name)}
        raise AssertionError(f"{class_name} not found")

    def test_document_types_exist_in_enum(self):
        from app.pdfpipeline.legacy_mapping import to_legacy_document_type
        members = self._enum_members("DocumentType")
        for pt, sub in [(PageType.ecg, None), (PageType.ctmt, CtmtSubtype.stage_capture),
                        (PageType.ctmt, CtmtSubtype.summary_table)]:
            self.assertIn(to_legacy_document_type(pt, sub), members)

    def test_phase_names_are_subset_of_enum(self):
        from app.pdfpipeline.legacy_mapping import LEGACY_PHASE_NAMES
        self.assertEqual(LEGACY_PHASE_NAMES - self._enum_members("PhaseName"), set())

    def test_pdf_enums_match_pipeline_enums(self):
        from app.pdfpipeline.schema import ExtractionStatus, ReviewStatus
        for db_name, py_enum in [("PdfPageType", PageType), ("PdfExtractionStatus", ExtractionStatus),
                                 ("PdfReviewStatus", ReviewStatus)]:
            self.assertEqual(self._enum_members(db_name), {m.value for m in py_enum}, db_name)

    def test_unmappable_pages_are_not_forwarded(self):
        from app.pdfpipeline.legacy_mapping import to_legacy_document_type, to_legacy_phase_name
        self.assertIsNone(to_legacy_document_type(PageType.ctmt, CtmtSubtype.st_table_or_average))
        self.assertIsNone(to_legacy_document_type(PageType.other, None))
        self.assertIsNone(to_legacy_document_type(PageType.uncertain, None))
        self.assertIsNone(to_legacy_phase_name("recovery_t120"))  # timed recovery: left for manual tagging
        self.assertEqual(to_legacy_phase_name("peak_exercise"), "peak_exercise")


@unittest.skipUnless(HAS_TESSERACT, "tesseract not installed")
class PreviewTests(unittest.TestCase):
    def test_every_page_gets_a_preview_including_held_pages(self):
        pages = [text_page(ECG_LINES), Image.effect_noise((850, 1100), 60).convert("L")]
        out = tempfile.mkdtemp()
        try:
            m = process_pdf_bytes(pages_to_pdf(pages), CFG, out)
            for rec in m.pages:
                self.assertEqual(rec.preview_file, f"preview_p{rec.page_number:03d}.jpg")
                self.assertTrue((Path(out) / rec.preview_file).stat().st_size > 0)
            held = [r for r in m.pages if r.extraction_status != ExtractionStatus.extracted]
            self.assertTrue(held and all(r.image_file is None for r in held))  # only routed pages get full-res
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_previews_can_be_disabled(self):
        out = tempfile.mkdtemp()
        try:
            m = process_pdf_bytes(pages_to_pdf([text_page(ECG_LINES)]), PipelineConfig(write_previews=False), out)
            self.assertIsNone(m.pages[0].preview_file)
        finally:
            shutil.rmtree(out, ignore_errors=True)
