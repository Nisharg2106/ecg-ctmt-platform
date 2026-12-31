"""Phase 4 contract tests. Synthetic, NON-CLINICAL fixtures only: no weights, no patient data, no clinical claims."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from app.ml_contracts.common import Availability, ContractError, EncounterRef, ModelInfo, ValidationStatus
from app.ml_contracts.ctmt_encoder import CtmtEncoder, MaskedMeanAggregator, StageCrop, StageSequence, StageStatus
from app.ml_contracts.ecg_encoder import (
    EcgInputSpec, EcgReportImageInput, EcgWaveformInput, UnavailableEcgEncoder, WaveformEncoder,
)
from app.ml_contracts.fusion import fuse
from app.ml_contracts.page_classifier import PageInput, RuleBaselineClassifier, VisualClassifierAdapter
from app.ml_contracts.registry import load_registry
from app.pdfpipeline.schema import PageType

ENC = EncounterRef("a" * 24, "b" * 24)
OTHER = EncounterRef("a" * 24, "c" * 24)
LEADS = tuple(f"L{i}" for i in range(12))
SPEC = EcgInputSpec(12, LEADS, 500.0, 5.0, 12.0)           # arbitrary TEST spec, not a real model's requirement
INFO = ModelInfo("test", "0", output_dim=4, validation_status=ValidationStatus.unvalidated)


def wave(leads=12, secs=10.0, fs=500.0, names=LEADS, enc=ENC, fill=0.1):
    return EcgWaveformInput(np.full((leads, int(secs * fs)), fill, dtype=np.float32), fs, names, enc)


class FakeBackbone:
    feature_dim = 8

    def __init__(self, bad_shape=False):
        self.calls, self.bad = [], bad_shape

    def extract(self, images):
        self.calls.append(len(images))
        return np.ones((len(images) + (1 if self.bad else 0), 8), dtype=np.float32)


def crop(i, status=StageStatus.ok, page=None, img=True, phase=None):
    return StageCrop(i, page or i + 2, "d" * 16, status, phase, np.zeros((4, 4), np.uint8) if img else None)


def seq(stages, basis="phase_labels", enc=ENC):
    return StageSequence(enc, tuple(stages), basis)


class PageClassifierContractTests(unittest.TestCase):
    def test_baseline_matches_rules_and_never_claims_calibration(self):
        out = RuleBaselineClassifier().classify(PageInput(3, text="Test Report Bruce Protocol Stage: Standing Linked Median"))
        self.assertEqual((out.page_number, out.page_type, out.phase_name), (3, PageType.ctmt, "standing"))
        self.assertFalse(out.score_is_calibrated)

    def test_weak_text_is_uncertain_and_needs_review(self):
        out = RuleBaselineClassifier().classify(PageInput(1, text="QRS"))
        self.assertEqual(out.page_type, PageType.uncertain)
        self.assertTrue(out.review_required)

    def test_unreliable_orientation_forces_review(self):
        out = RuleBaselineClassifier().classify(PageInput(1, text="Radiology Report X-RAY CHEST PA", orientation_reliable=False))
        self.assertTrue(out.review_required)
        self.assertIn("orientation_unreliable", out.review_reasons)

    def test_no_text_is_unavailable_not_a_guess(self):
        self.assertEqual(RuleBaselineClassifier().classify(PageInput(1)).availability, Availability.unavailable_no_input)

    def test_visual_adapter_without_backend_is_unavailable(self):
        out = VisualClassifierAdapter().classify(PageInput(1, image=np.zeros((4, 4), np.uint8)))
        self.assertEqual(out.availability, Availability.unavailable_no_model)
        self.assertTrue(out.review_required)

    def test_visual_adapter_validates_backend_output(self):
        ok = VisualClassifierAdapter(backend=lambda im: (PageType.ecg, 0.5))
        self.assertEqual(ok.classify(PageInput(1, image=np.zeros((4, 4), np.uint8))).page_type, PageType.ecg)
        bad = VisualClassifierAdapter(backend=lambda im: ("ecg", 7))
        with self.assertRaises(ContractError):
            bad.classify(PageInput(1, image=np.zeros((4, 4), np.uint8)))

    def test_malformed_page_inputs_rejected(self):
        with self.assertRaises(ContractError):
            PageInput(0)
        with self.assertRaises(ContractError):
            PageInput(1, image=np.zeros((4, 4, 3), np.uint8))

    def test_serialised_output_contains_no_text(self):
        d = RuleBaselineClassifier().classify(PageInput(1, text="Radiology Report X-RAY CHEST PA SECRETNAME")).to_dict()
        self.assertNotIn("SECRETNAME", json.dumps(d))


class EcgContractTests(unittest.TestCase):
    def test_spec_requires_consistent_lead_count_and_bounds(self):
        with self.assertRaises(ContractError):
            EcgInputSpec(3, LEADS, 500, 1, 2)
        with self.assertRaises(ContractError):
            EcgInputSpec(12, LEADS, 500, 5, 2)

    def test_default_encoder_is_unavailable_for_waveforms(self):
        out = UnavailableEcgEncoder().encode(wave())
        self.assertEqual(out.availability, Availability.unavailable_no_model)
        self.assertIsNone(out.embedding)

    def test_report_image_is_never_sent_to_a_waveform_model(self):
        calls = []
        enc = WaveformEncoder(INFO, SPEC, lambda s: calls.append(1) or np.zeros(4))
        img = EcgReportImageInput(np.zeros((10, 10), np.uint8), ENC, digitisation_method="x")
        for e in (enc, UnavailableEcgEncoder()):
            self.assertEqual(e.encode(img).availability, Availability.unsupported_input)
        self.assertEqual(calls, [])

    def test_valid_waveform_is_encoded_with_declared_dimension(self):
        out = WaveformEncoder(INFO, SPEC, lambda s: np.arange(4, dtype=np.float32)).encode(wave())
        self.assertEqual((out.availability, out.embedding.shape, out.encounter), (Availability.available, (4,), ENC))

    def test_invalid_waveforms_are_rejected_with_reasons_and_backend_not_called(self):
        calls = []
        enc = WaveformEncoder(INFO, SPEC, lambda s: calls.append(1) or np.zeros(4))
        bad = {
            "wrong lead count": wave(leads=8),
            "wrong sampling rate": wave(fs=250.0),
            "too short": wave(secs=1.0),
            "too long": wave(secs=60.0),
            "lead order differs": wave(names=tuple(reversed(LEADS))),
            "NaN": wave(fill=float("nan")),
            "integer dtype": EcgWaveformInput(np.zeros((12, 5000), np.int16), 500.0, LEADS, ENC),
            "1-D": EcgWaveformInput(np.zeros(5000, np.float32), 500.0, LEADS, ENC),
        }
        for name, w in bad.items():
            out = enc.encode(w)
            self.assertEqual(out.availability, Availability.invalid_input, name)
            self.assertTrue(out.reasons, name)
        self.assertEqual(calls, [])

    def test_backend_contradicting_declared_dim_is_a_contract_error(self):
        with self.assertRaises(ContractError):
            WaveformEncoder(INFO, SPEC, lambda s: np.zeros(7)).encode(wave())
        with self.assertRaises(ContractError):
            WaveformEncoder(ModelInfo("x", "1"), SPEC, lambda s: np.zeros(4))   # output_dim undeclared


class CtmtContractTests(unittest.TestCase):
    def enc(self, bb=None, **kw):
        return CtmtEncoder(INFO, bb or FakeBackbone(), MaskedMeanAggregator(8), **kw)

    def test_variable_stage_counts(self):
        for n in (1, 5, 9, 13):
            out = self.enc().encode(seq([crop(i) for i in range(n)]))
            self.assertEqual((out.availability, out.n_used, out.embedding.shape), (Availability.available, n, (8,)), n)

    def test_unusable_stages_are_excluded_but_traced(self):
        bb = FakeBackbone()
        stages = [crop(0), crop(1, StageStatus.unreadable), crop(2, StageStatus.missing, img=False), crop(3, StageStatus.uncertain), crop(4)]
        out = self.enc(bb).encode(seq(stages))
        self.assertEqual((out.n_used, out.n_excluded, bb.calls), (2, 3, [2]))        # backbone saw ONLY usable crops
        self.assertEqual([t[2] for t in out.stage_trace], ["ok", "unreadable", "missing", "uncertain", "ok"])
        self.assertEqual([t[1] for t in out.stage_trace], [2, 3, 4, 5, 6])           # original page numbers preserved

    def test_no_usable_stage_is_unavailable(self):
        out = self.enc().encode(seq([crop(0, StageStatus.unreadable), crop(1, StageStatus.missing, img=False)]))
        self.assertEqual(out.availability, Availability.unavailable_no_input)
        self.assertIsNone(out.embedding)
        out = self.enc().encode(seq([]))
        self.assertEqual(out.availability, Availability.unavailable_no_input)

    def test_min_stages_enforced(self):
        self.assertEqual(self.enc(min_stages=3).encode(seq([crop(0), crop(1)])).availability, Availability.unavailable_no_input)

    def test_unverified_stage_order_is_refused(self):
        self.assertEqual(self.enc().encode(seq([crop(0)], basis="unverified")).availability, Availability.invalid_input)

    def test_order_violations_rejected_at_construction(self):
        for stages in ([crop(1), crop(0)], [crop(0), crop(0)]):
            with self.assertRaises(ContractError):
                seq(stages)
        with self.assertRaises(ContractError):
            StageSequence(ENC, (StageCrop(-1, 2, "d" * 16, StageStatus.ok, None, np.zeros((2, 2), np.uint8)),), "phase_labels")

    def test_missing_backbone_is_unavailable_model(self):
        out = CtmtEncoder(INFO, None, None).encode(seq([crop(0)]))
        self.assertEqual(out.availability, Availability.unavailable_no_model)

    def test_incompatible_backbone_output_is_a_contract_error(self):
        with self.assertRaises(ContractError):
            self.enc(FakeBackbone(bad_shape=True)).encode(seq([crop(0), crop(1)]))


class FusionContractTests(unittest.TestCase):
    class Head:
        ecg_dim, ctmt_dim = 4, 8

        def __init__(self, status=ValidationStatus.clinically_validated, approved=True):
            self.info = ModelInfo("head", "1", validation_status=status, clinical_use_approved=approved)
            self.called = False

        def predict(self, e, c):
            self.called = True
            return "PRED"

    def encs(self, ecg_enc=ENC, ctmt_enc=ENC, ecg_dim=4):
        e = WaveformEncoder(INFO, SPEC, lambda s: np.zeros(ecg_dim)) if ecg_dim == 4 else None
        ecg = e.encode(wave(enc=ecg_enc))
        ctmt = CtmtEncoder(INFO, FakeBackbone(), MaskedMeanAggregator(8)).encode(seq([crop(0)], enc=ctmt_enc))
        return ecg, ctmt

    def test_everything_valid_but_predictions_disabled_yields_no_prediction(self):
        ecg, ctmt = self.encs()
        head = self.Head()
        r = fuse(ENC, ecg, ctmt, head, clinical_predictions_enabled=False)
        self.assertEqual((r.availability, r.prediction, head.called), (Availability.disabled, None, False))
        self.assertIn("clinical_predictions_disabled", r.reasons)

    def test_missing_modality_is_explicit_never_filled(self):
        ecg, ctmt = self.encs()
        head = self.Head()
        r = fuse(ENC, None, ctmt, head, clinical_predictions_enabled=True)
        self.assertEqual((r.availability, r.modality_mask, r.prediction), (Availability.unavailable_no_input, {"ecg": False, "ctmt": True}, None))
        r = fuse(ENC, ecg, None, head, clinical_predictions_enabled=True)
        self.assertEqual(r.modality_mask, {"ecg": True, "ctmt": False})
        self.assertFalse(head.called)

    def test_unavailable_upstream_encoding_blocks_fusion(self):
        _, ctmt = self.encs()
        ecg = UnavailableEcgEncoder().encode(wave())
        r = fuse(ENC, ecg, ctmt, self.Head(), clinical_predictions_enabled=True)
        self.assertEqual((r.availability, r.modality_mask["ecg"]), (Availability.unavailable_no_input, False))

    def test_encounter_mismatch_rejected(self):
        ecg, ctmt = self.encs(ctmt_enc=OTHER)
        r = fuse(ENC, ecg, ctmt, self.Head(), clinical_predictions_enabled=True)
        self.assertEqual((r.availability, r.reasons), (Availability.invalid_input, ("encounter_mismatch",)))

    def test_dimension_incompatibility_rejected(self):
        ecg, ctmt = self.encs()
        h = self.Head(); h.ecg_dim = 5
        self.assertEqual(fuse(ENC, ecg, ctmt, h, clinical_predictions_enabled=True).availability, Availability.invalid_input)

    def test_no_head_or_unvalidated_head_is_never_used(self):
        ecg, ctmt = self.encs()
        self.assertEqual(fuse(ENC, ecg, ctmt, None, clinical_predictions_enabled=True).availability, Availability.unavailable_no_model)
        for h in (self.Head(ValidationStatus.unvalidated, False), self.Head(ValidationStatus.development_validated, False),
                  self.Head(ValidationStatus.clinically_validated, False)):
            r = fuse(ENC, ecg, ctmt, h, clinical_predictions_enabled=True)
            self.assertEqual((r.availability, r.prediction, h.called), (Availability.disabled, None, False))

    def test_only_full_prerequisites_produce_a_prediction(self):
        ecg, ctmt = self.encs()
        h = self.Head()
        r = fuse(ENC, ecg, ctmt, h, clinical_predictions_enabled=True)
        self.assertEqual((r.availability, r.prediction, r.modality_mask), (Availability.available, "PRED", {"ecg": True, "ctmt": True}))


class RegistryContractTests(unittest.TestCase):
    def write(self, models, weights=None):
        d = Path(tempfile.mkdtemp())
        (d / "reg.json").write_text(json.dumps({"schema_version": "model-registry/1", "models": models}))
        if weights is not None:
            (d / "w.bin").write_bytes(weights)
        return d

    def entry(self, **over):
        e = {"name": "m", "version": "1", "license": "TEST-ONLY", "input_contract": "x", "preprocessing_version": "p1",
             "validation_status": "unvalidated"}
        e.update(over)
        return e

    def test_shipped_registry_is_empty_and_valid(self):
        p = Path(__file__).resolve().parents[2] / "model_registry.json"
        self.assertEqual(load_registry(p), {})

    def test_missing_weights_and_checksum_problems_are_unavailable(self):
        d = self.write([self.entry(), self.entry(version="2", weights_file="nope.bin", sha256="0" * 64)], weights=b"abc")
        reg = load_registry(d / "reg.json")
        self.assertEqual(reg["m@1"].availability, Availability.unavailable_no_model)
        self.assertEqual(reg["m@2"].reasons, ("weights_file_missing",))
        d = self.write([self.entry(weights_file="w.bin", sha256="f" * 64)], weights=b"abc")
        self.assertEqual(load_registry(d / "reg.json")["m@1"].reasons, ("weights_checksum_mismatch_or_undeclared",))
        d = self.write([self.entry(weights_file="w.bin")], weights=b"abc")      # checksum not declared
        self.assertEqual(load_registry(d / "reg.json")["m@1"].availability, Availability.unavailable_no_model)

    def test_matching_checksum_is_available(self):
        d = self.write([self.entry(weights_file="w.bin", sha256=hashlib.sha256(b"abc").hexdigest())], weights=b"abc")
        self.assertEqual(load_registry(d / "reg.json")["m@1"].availability, Availability.available)

    def test_malformed_registries_rejected(self):
        for models in ([self.entry(license="")], [{"name": "x"}], [self.entry(validation_status="great")],
                       [self.entry(clinical_use_approved=True)], [self.entry(), self.entry()]):
            with self.assertRaises(ContractError, msg=str(models)):
                load_registry(self.write(models) / "reg.json")
        d = Path(tempfile.mkdtemp()); (d / "r.json").write_text("nope")
        with self.assertRaises(ContractError):
            load_registry(d / "r.json")
        (d / "r.json").write_text('{"schema_version": "other", "models": []}')
        with self.assertRaises(ContractError):
            load_registry(d / "r.json")


if __name__ == "__main__":
    unittest.main()
