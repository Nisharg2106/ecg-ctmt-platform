"""
Tests for Phase 6 Multimodal Fusion Contracts and Heads.

Verifies:
1. Standard ECG specification creation.
2. ConcatenationFusionHead initialization, dimensions, and prediction.
3. GatedFusionHead gating weights, dimensions, and prediction.
4. fuse() clinical safety checks (disabled when clinical_predictions_enabled=False).
5. fuse_research() handling of paired, missing-modality, and invalid inputs.
"""
import unittest
import numpy as np

from app.ml_contracts.common import Availability, ContractError, EncounterRef, ModelInfo, ValidationStatus
from app.ml_contracts.ctmt_encoder import CtmtEncoding
from app.ml_contracts.ecg_encoder import EcgEncoding, create_standard_ecg_spec, STANDARD_12_LEADS
from app.ml_contracts.fusion import (
    ConcatenationFusionHead,
    GatedFusionHead,
    fuse,
    fuse_research,
)

ENC = EncounterRef("patient-001-hex-24chars", "encounter-001-hex-24chars")
OTHER_ENC = EncounterRef("patient-002-hex-24chars", "encounter-002-hex-24chars")

ECG_DIM = 256
CTMT_DIM = 128
N_CLASSES = 5

INFO = ModelInfo(
    name="multimodal_fusion_research",
    version="1.0.0",
    output_dim=N_CLASSES,
    validation_status=ValidationStatus.development_validated,
    clinical_use_approved=False,
)

APPROVED_INFO = ModelInfo(
    name="multimodal_fusion_clinical",
    version="1.0.0",
    output_dim=N_CLASSES,
    validation_status=ValidationStatus.clinically_validated,
    clinical_use_approved=True,
)


def valid_ecg_enc(enc=ENC, dim=ECG_DIM):
    return EcgEncoding(Availability.available, enc, np.ones(dim, dtype=np.float32), (), INFO)


def valid_ctmt_enc(enc=ENC, dim=CTMT_DIM):
    return CtmtEncoding(Availability.available, enc, np.ones(dim, dtype=np.float32), (), 5, 0, (), INFO)


class MultimodalFusionContractTests(unittest.TestCase):
    def test_standard_ecg_spec_creation(self):
        spec = create_standard_ecg_spec()
        self.assertEqual(spec.n_leads, 12)
        self.assertEqual(spec.lead_names, STANDARD_12_LEADS)
        self.assertEqual(spec.sampling_rate_hz, 500.0)
        self.assertEqual(spec.units, "mV")

    def test_concat_head_initialization_and_prediction(self):
        weights = np.zeros((ECG_DIM + CTMT_DIM, N_CLASSES), dtype=np.float32)
        bias = np.zeros(N_CLASSES, dtype=np.float32)
        head = ConcatenationFusionHead(INFO, ECG_DIM, CTMT_DIM, weights=weights, bias=bias, n_classes=N_CLASSES)

        self.assertEqual(head.ecg_dim, ECG_DIM)
        self.assertEqual(head.ctmt_dim, CTMT_DIM)
        self.assertEqual(head.joint_dim, ECG_DIM + CTMT_DIM)

        ecg = np.ones(ECG_DIM, dtype=np.float32)
        ctmt = np.ones(CTMT_DIM, dtype=np.float32)
        pred = head.predict(ecg, ctmt)

        self.assertEqual(pred.shape, (N_CLASSES,))
        # All-zero weights + bias should produce sigmoid(0) = 0.5
        np.testing.assert_allclose(pred, 0.5, rtol=1e-5)

    def test_concat_head_rejects_dimension_mismatch(self):
        head = ConcatenationFusionHead(INFO, ECG_DIM, CTMT_DIM, n_classes=N_CLASSES)
        with self.assertRaises(ContractError):
            head.predict(np.ones(100, dtype=np.float32), np.ones(CTMT_DIM, dtype=np.float32))

        with self.assertRaises(ContractError):
            ConcatenationFusionHead(INFO, 0, CTMT_DIM)

    def test_gated_head_prediction_and_bounds(self):
        head = GatedFusionHead(INFO, ECG_DIM, CTMT_DIM, gate_weight=0.6, n_classes=N_CLASSES)
        ecg = np.ones(ECG_DIM, dtype=np.float32)
        ctmt = np.ones(CTMT_DIM, dtype=np.float32)
        pred = head.predict(ecg, ctmt)
        self.assertEqual(pred.shape, (N_CLASSES,))
        self.assertTrue((pred >= 0.0).all() and (pred <= 1.0).all())

        with self.assertRaises(ContractError):
            GatedFusionHead(INFO, ECG_DIM, CTMT_DIM, gate_weight=1.5)

    def test_clinical_fuse_hard_gate_blocks_unapproved_or_disabled(self):
        head = ConcatenationFusionHead(INFO, ECG_DIM, CTMT_DIM, n_classes=N_CLASSES)
        ecg = valid_ecg_enc()
        ctmt = valid_ctmt_enc()

        # Development validated head without clinical approval is BLOCKED
        res = fuse(ENC, ecg, ctmt, head, clinical_predictions_enabled=True)
        self.assertEqual(res.availability, Availability.disabled)
        self.assertIn("fusion_head_not_clinically_validated_and_approved", res.reasons)

        # Even with clinically approved head, if clinical_predictions_enabled=False, it is DISABLED
        approved_head = ConcatenationFusionHead(APPROVED_INFO, ECG_DIM, CTMT_DIM, n_classes=N_CLASSES)
        res_disabled = fuse(ENC, ecg, ctmt, approved_head, clinical_predictions_enabled=False)
        self.assertEqual(res_disabled.availability, Availability.disabled)
        self.assertIn("clinical_predictions_disabled", res_disabled.reasons)

        # Only when BOTH approved and enabled does fuse() produce available result
        res_ok = fuse(ENC, ecg, ctmt, approved_head, clinical_predictions_enabled=True)
        self.assertEqual(res_ok.availability, Availability.available)
        self.assertIsNotNone(res_ok.prediction)

    def test_fuse_research_paired_success(self):
        head = ConcatenationFusionHead(INFO, ECG_DIM, CTMT_DIM, n_classes=N_CLASSES)
        ecg = valid_ecg_enc()
        ctmt = valid_ctmt_enc()

        res = fuse_research(ENC, ecg, ctmt, head)
        self.assertEqual(res.availability, Availability.available)
        self.assertEqual(res.modality_mask, {"ecg": True, "ctmt": True})
        self.assertIsNotNone(res.prediction)

    def test_fuse_research_encounter_and_dimension_mismatch(self):
        head = ConcatenationFusionHead(INFO, ECG_DIM, CTMT_DIM, n_classes=N_CLASSES)
        ecg = valid_ecg_enc(enc=OTHER_ENC)
        ctmt = valid_ctmt_enc(enc=ENC)

        # Encounter mismatch
        res_mismatch = fuse_research(ENC, ecg, ctmt, head)
        self.assertEqual(res_mismatch.availability, Availability.invalid_input)
        self.assertIn("encounter_mismatch", res_mismatch.reasons)

        # Dimension mismatch
        bad_ecg = valid_ecg_enc(dim=64)
        res_dim = fuse_research(ENC, bad_ecg, ctmt, head)
        self.assertEqual(res_dim.availability, Availability.invalid_input)
        self.assertIn("embedding_dimension_incompatible_with_head", res_dim.reasons)

    def test_fuse_research_missing_modalities(self):
        head = ConcatenationFusionHead(INFO, ECG_DIM, CTMT_DIM, n_classes=N_CLASSES)
        ecg = valid_ecg_enc()

        # CTMT missing without fallback
        res_no_ctmt = fuse_research(ENC, ecg, None, head, allow_unimodal_fallback=False)
        self.assertEqual(res_no_ctmt.availability, Availability.unavailable_no_input)
        self.assertEqual(res_no_ctmt.modality_mask, {"ecg": True, "ctmt": False})
        self.assertIn("ctmt_embedding_unavailable", res_no_ctmt.reasons)

        # CTMT missing with unimodal research fallback
        res_fallback = fuse_research(ENC, ecg, None, head, allow_unimodal_fallback=True)
        self.assertEqual(res_fallback.availability, Availability.available)
        self.assertEqual(res_fallback.modality_mask, {"ecg": True, "ctmt": False})
        self.assertIn("unimodal_ecg_fallback", res_fallback.reasons)

        # Both missing
        res_both_missing = fuse_research(ENC, None, None, head)
        self.assertEqual(res_both_missing.availability, Availability.unavailable_no_input)
        self.assertEqual(res_both_missing.modality_mask, {"ecg": False, "ctmt": False})
        self.assertIn("both_modalities_unavailable", res_both_missing.reasons)


if __name__ == "__main__":
    unittest.main()
