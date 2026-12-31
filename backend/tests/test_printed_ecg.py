"""Printed readings are independent of waveform extraction."""

import shutil
from unittest import TestCase, skipUnless

from app.pdfpipeline import PipelineConfig, process_pdf_bytes
from app.pdfpipeline.schema import ExtractionStatus
from tests.pdfpipeline.helpers import ECG_LINES, XRAY_LINES, pages_to_pdf, text_page

from app.pdfpipeline.printed_ecg import parse_printed_ecg


class PrintedEcgTests(TestCase):
    def test_explicit_values_and_units(self):
        self.assertEqual(
            parse_printed_ecg(
                "Heart Rate: 72 bpm\nPR interval 160 ms  QRS duration 90 ms\n"
                "QT 400 ms  QTc 425 ms\nChart Speed: 25 mm/sec  Gain: 10 mm/mV"
            ),
            {
                "heart_rate_bpm": 72,
                "pr_ms": 160,
                "qrs_ms": 90,
                "qt_ms": 400,
                "qtc_ms": 425,
                "paper_speed_mm_per_s": 25,
                "gain_mm_per_mV": 10,
            },
        )

    def test_missing_and_conflicting_values_remain_absent(self):
        self.assertEqual(
            parse_printed_ecg(
                "Respiratory rate: 20 bpm\nPR 150\n"
                "QT 391 ms\nQT 392 ms\n12/05/2026\n10 mm/mV\n10 mm/mV"
            ),
            {"gain_mm_per_mV": 10},
        )

    def test_explicit_qt_pair_and_implicit_gain(self):
        self.assertEqual(
            parse_printed_ecg("QT/QTc 400/425 ms\nAmp: 10 mm\nSpeed 25 mm/s"),
            {"qt_ms": 400, "qtc_ms": 425, "paper_speed_mm_per_s": 25},
        )

    def test_ambiguous_qt_pair_does_not_supply_qtc(self):
        self.assertEqual(parse_printed_ecg("QT/QTc 425 ms"), {})
        self.assertEqual(parse_printed_ecg("QT / QTc 425 ms"), {})

    def test_qtc_correction_suffixes_in_paired_and_standalone_labels(self):
        self.assertEqual(
            parse_printed_ecg("QT / QTcBaz : 388 / 444 ms"),
            {"qt_ms": 388, "qtc_ms": 444},
        )
        self.assertEqual(
            parse_printed_ecg("QTcBaz: 444 ms"),
            {"qtc_ms": 444},
        )
        self.assertEqual(
            parse_printed_ecg("QT / QTcF 390 / 430 ms  QTcB 435 ms"),
            {"qt_ms": 390},
        )

    def test_parenthesized_heart_rate_unit_and_standalone_bpm_omitted(self):
        self.assertEqual(
            parse_printed_ecg("HR 83(bpm)\n79 bpm"),
            {"heart_rate_bpm": 83},
        )
        self.assertEqual(parse_printed_ecg("79 bpm"), {})

    def test_trailing_ocr_punctuation_on_gain_unit_and_corrupted_units_omitted(self):
        self.assertEqual(
            parse_printed_ecg("10 mm/mV_~"),
            {"gain_mm_per_mV": 10},
        )
        self.assertEqual(
            parse_printed_ecg("10 mmimV  25 mms  PR 124  QTcBaz 444"),
            {},
        )

    @skipUnless(shutil.which("tesseract"), "tesseract not installed")
    def test_page_text_provides_measurements_while_waveforms_stay_on_hold(self):
        observations: dict[int, dict[str, float]] = {}
        manifest = process_pdf_bytes(
            pages_to_pdf([text_page(XRAY_LINES), text_page(ECG_LINES)]),
            PipelineConfig(min_rule_score=1.01),
            printed_ecg=observations,
        )
        self.assertEqual(manifest.pages[1].extraction_status, ExtractionStatus.held_for_review)
        self.assertEqual(observations[2]["heart_rate_bpm"], 72)
        self.assertEqual(observations[2]["qrs_ms"], 90)
        self.assertNotIn(1, observations)
        self.assertNotIn("printed_ecg", manifest.to_dict()["pages"][1])
