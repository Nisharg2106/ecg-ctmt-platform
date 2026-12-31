"""
Tests for ecg_model.py — §7.4 architecture.

These encode the manual verification done while building the model:
correct output shape, gradients reaching every stage of the stack
(backbone -> attention -> transformer -> head), and correct handling of
different input sequence lengths (PTB-XL ships both 100Hz and 500Hz
variants, and the digitization pipeline's resampled length may vary).
"""
import sys
from pathlib import Path

import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ecg_model import EcgMultiLabelClassifier, MultiscaleAttention, ResNet18Backbone1D

N_LABELS = 7


@pytest.fixture(scope="module")
def model() -> EcgMultiLabelClassifier:
    torch.manual_seed(0)
    m = EcgMultiLabelClassifier(n_labels=N_LABELS)
    m.eval()
    return m


def test_forward_output_shape(model):
    x = torch.randn(4, 12, 5000)
    logits = model(x)
    assert logits.shape == (4, N_LABELS)


def test_predict_proba_in_valid_range(model):
    x = torch.randn(2, 12, 5000)
    probs = model.predict_proba(x)
    assert probs.shape == (2, N_LABELS)
    assert bool((probs >= 0).all()) and bool((probs <= 1).all())


def test_gradients_reach_the_backbone_stem():
    """A broken connection anywhere in backbone -> attention -> transformer
    -> head would silently produce a trainable-looking model with dead
    early layers. This test would have caught that."""
    torch.manual_seed(0)
    m = EcgMultiLabelClassifier(n_labels=N_LABELS)
    x = torch.randn(2, 12, 2000)
    target = torch.randint(0, 2, (2, N_LABELS)).float()

    logits = m(x)
    loss = torch.nn.functional.binary_cross_entropy_with_logits(logits, target)
    loss.backward()

    stem_grad_norm = m.backbone.stem[0].weight.grad.norm().item()
    assert stem_grad_norm > 0, "gradient did not reach the backbone stem"


@pytest.mark.parametrize("n_samples", [1000, 2000, 3500, 5000])
def test_handles_variable_sequence_lengths(model, n_samples):
    """The AdaptiveAvgPool1d head makes the model length-agnostic — PTB-XL
    ships both 100Hz (1000 samples/10s) and 500Hz (5000 samples/10s)
    variants, and this must not silently break on either."""
    x = torch.randn(2, 12, n_samples)
    logits = model(x)
    assert logits.shape == (2, N_LABELS)


def test_backbone_output_channels_match_attention_input():
    backbone = ResNet18Backbone1D(in_channels=12, base_width=64)
    attention = MultiscaleAttention(backbone.out_channels)
    x = torch.randn(2, 12, 2000)
    features = backbone(x)
    out = attention(features)
    assert out.shape == features.shape  # attention preserves shape, only reweights
