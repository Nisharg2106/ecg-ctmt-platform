"""
Tests for Multimodal ECG-CTMT Pipeline — §7.4 / §7.5.

Covers:
- CtmtStageModel (2D CNN stage feature extractor + masked BiLSTM aggregator)
- ConcatenationFusionHead and GatedFusionHead
- MultimodalCardiacModel end-to-end forward passes
- Missing modality handling (paired, ECG-only, CTMT-only, empty input rejection)
- Gradient propagation back to both ECG and CTMT backbone stems
- Numerical stability and deterministic execution
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import torch
import torch.nn.functional as F

# Ensure ml/training is on import path
training_dir = Path(__file__).resolve().parent.parent / "training"
if str(training_dir) not in sys.path:
    sys.path.insert(0, str(training_dir))

from ctmt_model import Conv2DStageFeatureExtractor, CtmtStageModel, MaskedBiLSTMAggregator
from ecg_model import EcgMultiLabelClassifier
from fusion_model import ConcatenationFusionHead, GatedFusionHead, MultimodalCardiacModel

N_CLASSES = 5


# ---------------------------------------------------------------------------
# CTMT Model Unit Tests
# ---------------------------------------------------------------------------


def test_conv2d_stage_feature_extractor():
    extractor = Conv2DStageFeatureExtractor(in_channels=1, feature_dim=128)
    crops = torch.randn(4, 1, 64, 64)
    out = extractor(crops)
    assert out.shape == (4, 128)


def test_masked_bilstm_aggregator():
    aggregator = MaskedBiLSTMAggregator(in_dim=128, hidden_dim=64)
    assert aggregator.output_dim == 128

    # Batch of 2 samples, 5 stages
    seq = torch.randn(2, 5, 128)
    # Sample 0 has all 5 stages; Sample 1 only has 2 stages
    mask = torch.tensor(
        [[True, True, True, True, True], [True, True, False, False, False]],
        dtype=torch.bool,
    )
    pooled = aggregator(seq, mask=mask)
    assert pooled.shape == (2, 128)
    assert not torch.isnan(pooled).any()
    assert not torch.isinf(pooled).any()


def test_ctmt_stage_model_forward_and_predict():
    torch.manual_seed(42)
    model = CtmtStageModel(n_labels=N_CLASSES, in_channels=1, stage_feature_dim=128, lstm_hidden_dim=64)
    model.eval()

    # Batch of 3 samples, up to 4 stages, 1x48x48 images
    stages = torch.randn(3, 4, 1, 48, 48)
    mask = torch.tensor(
        [
            [True, True, True, True],
            [True, True, False, False],
            [True, False, False, False],
        ],
        dtype=torch.bool,
    )

    logits = model(stages, mask=mask)
    assert logits.shape == (3, N_CLASSES)

    probs = model.predict_proba(stages, mask=mask)
    assert probs.shape == (3, N_CLASSES)
    assert bool((probs >= 0.0).all()) and bool((probs <= 1.0).all())


def test_ctmt_gradients_reach_backbone():
    torch.manual_seed(42)
    model = CtmtStageModel(n_labels=N_CLASSES, in_channels=1, stage_feature_dim=128, lstm_hidden_dim=64)
    stages = torch.randn(2, 3, 1, 32, 32)
    mask = torch.tensor([[True, True, True], [True, True, False]], dtype=torch.bool)
    target = torch.randint(0, 2, (2, N_CLASSES)).float()

    logits = model(stages, mask=mask)
    loss = F.binary_cross_entropy_with_logits(logits, target)
    loss.backward()

    first_conv_grad = model.backbone.net[0].weight.grad
    assert first_conv_grad is not None
    assert first_conv_grad.norm().item() > 0, "gradient failed to reach CTMT 2D CNN stem"


# ---------------------------------------------------------------------------
# Fusion Head Tests
# ---------------------------------------------------------------------------


def test_concatenation_fusion_head():
    head = ConcatenationFusionHead(ecg_dim=256, ctmt_dim=128, n_classes=N_CLASSES)
    ecg_emb = torch.randn(4, 256, requires_grad=True)
    ctmt_emb = torch.randn(4, 128, requires_grad=True)

    logits = head(ecg_emb, ctmt_emb)
    assert logits.shape == (4, N_CLASSES)

    loss = logits.sum()
    loss.backward()
    assert ecg_emb.grad is not None and ecg_emb.grad.norm().item() > 0
    assert ctmt_emb.grad is not None and ctmt_emb.grad.norm().item() > 0


def test_gated_fusion_head():
    head = GatedFusionHead(ecg_dim=256, ctmt_dim=128, hidden_dim=128, n_classes=N_CLASSES)
    ecg_emb = torch.randn(4, 256, requires_grad=True)
    ctmt_emb = torch.randn(4, 128, requires_grad=True)

    logits = head(ecg_emb, ctmt_emb)
    assert logits.shape == (4, N_CLASSES)

    loss = logits.sum()
    loss.backward()
    assert ecg_emb.grad is not None and ecg_emb.grad.norm().item() > 0
    assert ctmt_emb.grad is not None and ctmt_emb.grad.norm().item() > 0


# ---------------------------------------------------------------------------
# Full Multimodal Pipeline Tests
# ---------------------------------------------------------------------------


def test_multimodal_model_paired_forward():
    torch.manual_seed(42)
    model = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128, fusion_type="concat")

    # ECG: (batch=2, leads=12, time=1000)
    ecg = torch.randn(2, 12, 1000)
    # CTMT: (batch=2, stages=3, 1, 32, 32)
    ctmt = torch.randn(2, 3, 1, 32, 32)
    mask = torch.tensor([[True, True, True], [True, True, False]], dtype=torch.bool)

    out = model(ecg_signals=ecg, ctmt_stages=ctmt, ctmt_mask=mask)
    assert out["modality_used"] == "paired"
    assert out["logits"].shape == (2, N_CLASSES)
    assert out["ecg_emb"].shape == (2, 256)
    assert out["ctmt_emb"].shape == (2, 128)


def test_multimodal_model_unimodal_fallbacks():
    torch.manual_seed(42)
    model = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128)

    ecg = torch.randn(2, 12, 1000)
    ctmt = torch.randn(2, 3, 1, 32, 32)

    # ECG only
    out_ecg = model(ecg_signals=ecg)
    assert out_ecg["modality_used"] == "ecg_only"
    assert out_ecg["logits"].shape == (2, N_CLASSES)
    assert out_ecg["ctmt_emb"] is None

    # CTMT only
    out_ctmt = model(ctmt_stages=ctmt)
    assert out_ctmt["modality_used"] == "ctmt_only"
    assert out_ctmt["logits"].shape == (2, N_CLASSES)
    assert out_ctmt["ecg_emb"] is None

    # Neither modality provided -> ValueError
    with pytest.raises(ValueError, match="At least one modality"):
        model()


def test_multimodal_end_to_end_gradient_flow():
    """Verify gradients propagate end-to-end to both the ECG 1D stem and CTMT 2D stem."""
    torch.manual_seed(42)
    model = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128, fusion_type="concat")

    ecg = torch.randn(2, 12, 1000)
    ctmt = torch.randn(2, 3, 1, 32, 32)
    target = torch.randint(0, 2, (2, N_CLASSES)).float()

    out = model(ecg_signals=ecg, ctmt_stages=ctmt)
    loss = F.binary_cross_entropy_with_logits(out["logits"], target)
    loss.backward()

    # ECG Stem grad check
    ecg_stem_grad = model.ecg_branch.backbone.stem[0].weight.grad
    assert ecg_stem_grad is not None
    assert ecg_stem_grad.norm().item() > 0, "Gradient did not reach ECG stem"

    # CTMT Stem grad check
    ctmt_stem_grad = model.ctmt_branch.backbone.net[0].weight.grad
    assert ctmt_stem_grad is not None
    assert ctmt_stem_grad.norm().item() > 0, "Gradient did not reach CTMT stem"


def test_gated_fusion_modality_toggle():
    torch.manual_seed(42)
    model_gated = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128, fusion_type="gated")

    ecg = torch.randn(2, 12, 1000)
    ctmt = torch.randn(2, 3, 1, 32, 32)

    out = model_gated(ecg_signals=ecg, ctmt_stages=ctmt)
    assert out["modality_used"] == "paired"
    assert out["logits"].shape == (2, N_CLASSES)


def test_multimodal_deterministic_execution():
    torch.manual_seed(123)
    model1 = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128)
    model1.eval()

    torch.manual_seed(123)
    model2 = MultimodalCardiacModel(n_classes=N_CLASSES, ecg_dim=256, ctmt_dim=128)
    model2.eval()

    ecg = torch.randn(2, 12, 1000)
    ctmt = torch.randn(2, 3, 1, 32, 32)

    with torch.no_grad():
        out1 = model1(ecg_signals=ecg, ctmt_stages=ctmt)
        out2 = model2(ecg_signals=ecg, ctmt_stages=ctmt)

    torch.testing.assert_close(out1["logits"], out2["logits"])
