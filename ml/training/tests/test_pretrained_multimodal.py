"""
Unit and Integration Tests for Pretrained ECG-CTMT Multimodal Architecture.

Covers:
1. Checkpoint loading, checksum validation, shape verification, and missing/unexpected key handling.
2. Fallback architecture backbones (ResNet-50 and DenseNet-121).
3. CTMT Bruce protocol stage ordering validation and inversion detection.
4. Variable-length stage sequence masking and pooling.
5. Tabular feature encoder with explicit missing value mask propagation.
6. Strict patient-level split isolation (zero patient leakage across train, val, and test).
7. Multimodal forward pass, StandaloneEcgClassifier, StandaloneCtmtClassifier, and Softmax output.
8. Supplementary cross-modality branch-masking analysis.
9. End-to-end gradient flow verification across all branches.
"""
from __future__ import annotations

import sys
from pathlib import Path
import tempfile

import numpy as np
import pytest
import torch
import torch.nn as nn
import torch.nn.functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from checkpoint_loader import (
    CHECKPOINT_FILENAME,
    CheckpointMetadata,
    compute_file_sha256,
    load_and_verify_checkpoint,
)
from ctmt_cardiac_stress_model import (
    CtmtCardiacStressSequenceModel,
    TabularFeatureEncoder,
)
from multimodal_dataset import (
    CLASSES,
    MultimodalEncounterRecord,
    PairedMultimodalDataset,
    STAGE_ORDER_MAP,
    assert_zero_patient_leakage,
    generate_paired_multimodal_benchmark,
    split_multimodal_corpus_by_patient,
    validate_ctmt_stage_ordering,
)
from multimodal_transformer import (
    MultimodalCardiacClassifier,
    StandaloneCtmtClassifier,
    StandaloneEcgClassifier,
)
from pretrained_convnext import (
    ConvNeXtTiny,
    DenseNet121Fallback,
    PretrainedConvNeXtEncoder,
    ResNet50Fallback,
    build_image_encoder,
)

N_CLASSES = len(CLASSES)


# ===========================================================================
# 1. Checkpoint Loading & State-Dict Validation Tests
# ===========================================================================


def test_checkpoint_loading_and_shape_validation(tmp_path: Path):
    """
    Verifies that checkpoint loading:
    1. Correctly removes 'model.' PyTorch Lightning prefix.
    2. Strips original 13-class emergency classifier head.
    3. Successfully validates tensor shapes against ConvNeXt-Tiny architecture.
    4. Accurately reports loaded, missing, and unexpected keys.
    """
    # 1. Construct a mock checkpoint matching fmenegui/pretrained_image_ecg_doc structure
    tiny = ConvNeXtTiny(in_channels=3)
    raw_state_dict = tiny.state_dict()

    # Add 'model.' prefix (standard PyTorch Lightning format) and extraneous classification head
    simulated_ckpt = {}
    for k, v in raw_state_dict.items():
        simulated_ckpt[f"model.{k}"] = v
    # Add original 13-class classifier head that must be discarded
    simulated_ckpt["model.head.fc.weight"] = torch.randn(13, 768)
    simulated_ckpt["model.head.fc.bias"] = torch.randn(13)
    simulated_ckpt["extraneous_training_step"] = torch.tensor(1000)
    # Deliberately omit one backbone layer to verify missing_keys reporting
    del simulated_ckpt["model.norm.weight"]

    ckpt_file = tmp_path / CHECKPOINT_FILENAME
    torch.save(simulated_ckpt, ckpt_file)

    # 2. Instantiate encoder and load checkpoint
    encoder = PretrainedConvNeXtEncoder(backbone_dim=768, proj_dim=256)
    loaded_encoder, metadata = load_and_verify_checkpoint(
        encoder=encoder,
        ckpt_path=ckpt_file,
        allow_download=False,
    )

    assert metadata.status == "verified_loaded"
    assert metadata.is_compatible is True
    assert metadata.loaded_keys_count > 0
    # Classifier head keys must not be in missing_keys or matched_state
    assert not any("head.fc" in k for k in metadata.missing_keys)
    # The omitted backbone weight must be properly reported in missing_keys
    assert "norm.weight" in metadata.missing_keys
    # The extraneous training step must be reported in unexpected_keys
    assert "extraneous_training_step" in metadata.unexpected_keys

    # Checksum computation verification
    computed_sha = compute_file_sha256(ckpt_file)
    assert len(computed_sha) == 64
    assert metadata.sha256_checksum == computed_sha


def test_checkpoint_nonexistent_fallback():
    """Verifies graceful fallback when checkpoint is missing and download is disabled."""
    encoder = PretrainedConvNeXtEncoder(backbone_dim=768, proj_dim=256)
    non_existent = Path("non/existent/path/model_fold0.ckpt")
    _, metadata = load_and_verify_checkpoint(
        encoder=encoder,
        ckpt_path=non_existent,
        allow_download=False,
    )
    assert metadata.status == "fallback_initialized"
    assert metadata.is_compatible is False


# ===========================================================================
# 2. Fallback Backbone Architectures Tests
# ===========================================================================


def test_fallback_architectures_resnet_densenet():
    """Tests ResNet-50 and DenseNet-121 fallback encoders for shape and gradient flow."""
    x = torch.randn(2, 3, 64, 64)

    # ResNet-50 fallback
    resnet_enc = build_image_encoder("resnet50", in_channels=3, proj_dim=256)
    out_resnet = resnet_enc(x)
    assert out_resnet.shape == (2, 256)

    # DenseNet-121 fallback
    densenet_enc = build_image_encoder("densenet121", in_channels=3, proj_dim=256)
    out_densenet = densenet_enc(x)
    assert out_densenet.shape == (2, 256)

    # Test freezing and unfreezing methods on encoders
    resnet_enc.freeze_backbone()
    trainable_params = sum(p.requires_grad for p in resnet_enc.backbone.parameters())
    assert trainable_params == 0

    resnet_enc.unfreeze_all()
    all_trainable = all(p.requires_grad for p in resnet_enc.parameters())
    assert all_trainable is True


# ===========================================================================
# 3. CTMT Bruce Protocol Stage Ordering & Inversion Tests
# ===========================================================================


def test_ctmt_bruce_stage_ordering_validation():
    """
    Validates canonical chronological progression of Bruce protocol stages
    and checks detection of inversions.
    """
    # 1. Valid monotonic progression
    valid_stages = [
        "supine",
        "standing",
        "hypervent",
        "stage_1",
        "stage_2",
        "stage_3",
        "peak_exercise",
        "recovery_t60",
        "recovery_t120",
        "recovery_t180",
        "recovery_t182",
    ]
    is_valid, inversions = validate_ctmt_stage_ordering(valid_stages)
    assert is_valid is True
    assert len(inversions) == 0

    # 2. Inverted exercise sequence (Stage 2 before Stage 1)
    inverted_stages = ["supine", "stage_2", "stage_1", "peak_exercise"]
    is_valid, inversions = validate_ctmt_stage_ordering(inverted_stages)
    assert is_valid is False
    assert len(inversions) == 1
    assert "stage_2" in inversions[0] and "stage_1" in inversions[0]

    # 3. Recovery ordering fix verification:
    # Ordinal recovery_4 (order 340) must follow recovery_t180 (order 280) and recovery_t182 (order 282)
    recovery_stages = ["peak_exercise", "recovery_t60", "recovery_t120", "recovery_t182", "recovery_4", "recovery_6"]
    is_valid, inversions = validate_ctmt_stage_ordering(recovery_stages)
    assert is_valid is True
    assert len(inversions) == 0

    # 4. Inverted recovery: recovery_4 placed before recovery_t60
    inverted_recovery = ["peak_exercise", "recovery_4", "recovery_t60"]
    is_valid, inversions = validate_ctmt_stage_ordering(inverted_recovery)
    assert is_valid is False
    assert len(inversions) == 1


# ===========================================================================
# 4. Variable-Length Stage Sequence Masking & Pooling Tests
# ===========================================================================


def test_variable_length_stage_masking_and_pooling():
    """
    Verifies that CtmtCardiacStressSequenceModel processes variable numbers
    of stages using boolean masking without padding corruption or NaN generation.
    """
    batch_size = 3
    max_stages = 5
    H, W = 64, 64

    # Stage images: (batch, max_stages, 3, H, W)
    stages = torch.randn(batch_size, max_stages, 3, H, W)

    # Patient 0: all 5 stages valid
    # Patient 1: 3 stages valid
    # Patient 2: 1 stage valid (e.g. baseline supine only)
    mask = torch.tensor([
        [True, True, True, True, True],
        [True, True, True, False, False],
        [True, False, False, False, False],
    ], dtype=torch.bool)

    # Corrupt padded stages with large values to verify mask isolates them
    stages[1, 3:] = 999.0
    stages[2, 1:] = 999.0

    model = CtmtCardiacStressSequenceModel(
        stage_feat_dim=64,
        lstm_hidden_dim=64,
        ctmt_output_dim=128,
        tabular_dim=64,
    )
    model.eval()

    with torch.no_grad():
        out_emb, _ = model(stages, mask)

    assert out_emb.shape == (batch_size, 128)
    assert not torch.isnan(out_emb).any()
    assert not torch.isinf(out_emb).any()


# ===========================================================================
# 5. Tabular Feature Encoder Missing-Value Mask Tests
# ===========================================================================


def test_tabular_feature_encoder_mask_propagation():
    """
    Verifies that TabularFeatureEncoder:
    1. Distinguishes observed 0 (e.g., 0 mm ST depression) from missing data.
    2. Uses explicit missing value mask m in {0, 1}^D rather than silent zero substitution.
    3. Emits learned absence token when entire summary table is missing.
    """
    encoder = TabularFeatureEncoder(in_features=4, out_dim=32)
    encoder.eval()

    # Case A: Feature 0 is genuinely 0.0 with mask = 1.0 (observed)
    feat_observed_zero = torch.tensor([[0.0, 150.0, 10.0, 120.0]])
    mask_observed_zero = torch.tensor([[1.0, 1.0, 1.0, 1.0]])

    # Case B: Feature 0 is missing with value 0.0 but mask = 0.0
    feat_missing = torch.tensor([[0.0, 150.0, 10.0, 120.0]])
    mask_missing = torch.tensor([[0.0, 1.0, 1.0, 1.0]])

    with torch.no_grad():
        emb_observed = encoder(feat_observed_zero, mask_observed_zero)
        emb_missing = encoder(feat_missing, mask_missing)

    # Critical requirement: representation of observed 0 must differ from missing feature
    assert not torch.allclose(emb_observed, emb_missing, atol=1e-4)

    # Case C: Entire summary table missing (has_tabular=False)
    has_tab = torch.tensor([False])
    with torch.no_grad():
        emb_no_table = encoder(feat_observed_zero, mask_observed_zero, has_tabular=has_tab)

    assert torch.allclose(emb_no_table[0], encoder.missing_table_embedding, atol=1e-5)


# ===========================================================================
# 6. Patient-Level Split Zero-Leakage Tests
# ===========================================================================


def test_patient_level_split_zero_leakage():
    """
    Verifies that split_multimodal_corpus_by_patient strictly enforces zero patient leakage
    across train, val, and test splits even when patients have multiple encounters.
    """
    # Create synthetic records with multiple encounters per patient
    records: list[MultimodalEncounterRecord] = []
    patient_ids = [f"PAT_{i:03d}" for i in range(30)]

    for p_id in patient_ids:
        # Each patient has 1 to 3 distinct encounters
        n_encounters = (hash(p_id) % 3) + 1
        for e_idx in range(n_encounters):
            records.append(
                MultimodalEncounterRecord(
                    patient_id=p_id,
                    encounter_id=f"{p_id}_ENC_{e_idx}",
                    ecg_image=np.zeros((3, 32, 32), dtype=np.float32),
                    ctmt_stages=np.zeros((3, 3, 32, 32), dtype=np.float32),
                    ctmt_mask=np.array([True, True, False]),
                    stage_names=["supine", "stage_1"],
                    tabular_values=np.zeros((6,), dtype=np.float32),
                    tabular_mask=np.ones((6,), dtype=bool),
                    has_tabular=True,
                    label_idx=hash(p_id) % N_CLASSES,
                )
            )

    train_recs, val_recs, test_recs = split_multimodal_corpus_by_patient(
        records,
        train_ratio=0.6,
        val_ratio=0.2,
        test_ratio=0.2,
        seed=42,
    )

    train_pts = {r.patient_id for r in train_recs}
    val_pts = {r.patient_id for r in val_recs}
    test_pts = {r.patient_id for r in test_recs}

    # Zero leakage check
    assert len(train_pts & val_pts) == 0, f"Leakage between train and val: {train_pts & val_pts}"
    assert len(train_pts & test_pts) == 0, f"Leakage between train and test: {train_pts & test_pts}"
    assert len(val_pts & test_pts) == 0, f"Leakage between val and test: {val_pts & test_pts}"

    # All encounters partition accounted for
    assert len(train_recs) + len(val_recs) + len(test_recs) == len(records)

    # Test that assertion function raises ValueError if leakage is deliberately injected
    with pytest.raises(ValueError, match="Patient leakage detected"):
        leak_val = list(val_recs) + [train_recs[0]]
        assert_zero_patient_leakage(train_recs, leak_val, test_recs)


# ===========================================================================
# 7. Multimodal Forward Pass, Baselines & Softmax Tests
# ===========================================================================


def test_multimodal_forward_and_baselines_softmax():
    """
    Tests forward pass and Softmax probabilities for:
    1. MultimodalCardiacClassifier
    2. StandaloneEcgClassifier
    3. StandaloneCtmtClassifier
    """
    batch_size = 2
    H, W = 64, 64
    max_stages = 3

    ecg_images = torch.randn(batch_size, 3, H, W)
    ctmt_stages = torch.randn(batch_size, max_stages, 3, H, W)
    ctmt_mask = torch.tensor([[True, True, True], [True, True, False]], dtype=torch.bool)
    tabular_vals = torch.randn(batch_size, 6)
    tabular_mask = torch.tensor([[True, True, True, True, True, True], [True, True, False, False, True, True]])
    has_tabular = torch.tensor([True, False])

    # 1. Multimodal model
    multimodal_model = MultimodalCardiacClassifier(
        n_classes=N_CLASSES,
        ecg_dim=64,
        ctmt_dim=64,
        tabular_dim=32,
    )
    multimodal_model.eval()

    logits = multimodal_model(
        ecg_image=ecg_images,
        ctmt_stages=ctmt_stages,
        ctmt_mask=ctmt_mask,
        tabular_features=tabular_vals,
        tabular_mask=tabular_mask,
        has_tabular=has_tabular,
    )
    assert logits.shape == (batch_size, N_CLASSES)

    probs = multimodal_model.predict_proba(
        ecg_image=ecg_images,
        ctmt_stages=ctmt_stages,
        ctmt_mask=ctmt_mask,
        tabular_features=tabular_vals,
        tabular_mask=tabular_mask,
        has_tabular=has_tabular,
    )
    assert probs.shape == (batch_size, N_CLASSES)
    assert torch.all(probs >= 0.0) and torch.all(probs <= 1.0)
    assert torch.allclose(probs.sum(dim=-1), torch.ones(batch_size), atol=1e-5)

    # 2. Standalone ECG Baseline
    ecg_model = StandaloneEcgClassifier(n_classes=N_CLASSES, proj_dim=64)
    ecg_model.eval()
    ecg_logits = ecg_model(ecg_images)
    assert ecg_logits.shape == (batch_size, N_CLASSES)
    ecg_probs = ecg_model.predict_proba(ecg_images)
    assert torch.allclose(ecg_probs.sum(dim=-1), torch.ones(batch_size), atol=1e-5)

    # 3. Standalone CTMT Baseline
    ctmt_model = StandaloneCtmtClassifier(n_classes=N_CLASSES, ctmt_output_dim=64)
    ctmt_model.eval()
    ctmt_logits = ctmt_model(ctmt_stages, ctmt_mask)
    assert ctmt_logits.shape == (batch_size, N_CLASSES)
    ctmt_probs = ctmt_model.predict_proba(ctmt_stages, ctmt_mask)
    assert torch.allclose(ctmt_probs.sum(dim=-1), torch.ones(batch_size), atol=1e-5)


# ===========================================================================
# 8. Cross-Modality Branch-Masking Analysis Tests
# ===========================================================================


def test_multimodal_branch_masking():
    """
    Verifies that mask_branch='ecg' zeros out ECG representations,
    mask_branch='ctmt' zeros out CTMT representations, and invalid modes raise errors.
    """
    model = MultimodalCardiacClassifier(n_classes=N_CLASSES, ecg_dim=64, ctmt_dim=64, tabular_dim=32)
    model.eval()

    ecg_images = torch.randn(2, 3, 64, 64)
    ctmt_stages = torch.randn(2, 2, 3, 64, 64)
    ctmt_mask = torch.tensor([[True, True], [True, False]])

    # Full multimodal
    logits_full = model(ecg_images, ctmt_stages, ctmt_mask)

    # ECG branch masked
    logits_no_ecg = model(ecg_images, ctmt_stages, ctmt_mask, mask_branch="ecg")
    assert not torch.allclose(logits_full, logits_no_ecg)

    # CTMT branch masked
    logits_no_ctmt = model(ecg_images, ctmt_stages, ctmt_mask, mask_branch="ctmt")
    assert not torch.allclose(logits_full, logits_no_ctmt)

    # Invalid branch masking mode
    with pytest.raises(ValueError, match="Unknown mask_branch"):
        model(ecg_images, ctmt_stages, ctmt_mask, mask_branch="invalid_modality")


# ===========================================================================
# 9. Gradient Flow Across Multimodal Branches
# ===========================================================================


def test_multimodal_gradient_flow():
    """
    Verifies backpropagation gradients successfully reach:
    - Resting ECG ConvNeXt encoder stem
    - CTMT Stage ConvNeXt encoder stem
    - CTMT BiLSTM temporal aggregator
    - Tabular MLP projection
    - Multimodal Fusion Head
    """
    model = MultimodalCardiacClassifier(
        n_classes=N_CLASSES,
        ecg_dim=64,
        ctmt_dim=64,
        tabular_dim=32,
    )
    model.train()

    ecg_images = torch.randn(2, 3, 64, 64)
    ctmt_stages = torch.randn(2, 2, 3, 64, 64)
    ctmt_mask = torch.tensor([[True, True], [True, False]])
    tabular_vals = torch.randn(2, 6)
    tabular_mask = torch.ones((2, 6), dtype=torch.bool)
    has_tabular = torch.tensor([True, True])
    targets = torch.tensor([0, 2], dtype=torch.long)

    logits = model(
        ecg_image=ecg_images,
        ctmt_stages=ctmt_stages,
        ctmt_mask=ctmt_mask,
        tabular_features=tabular_vals,
        tabular_mask=tabular_mask,
        has_tabular=has_tabular,
    )
    loss = F.cross_entropy(logits, targets)
    loss.backward()

    # Check ECG stem gradient
    ecg_stem_grad = model.ecg_encoder.backbone.downsample_layers[0][0].weight.grad
    assert ecg_stem_grad is not None and ecg_stem_grad.norm().item() > 0

    # Check CTMT stage encoder stem gradient
    ctmt_stem_grad = model.ctmt_model.stage_encoder.backbone.downsample_layers[0][0].weight.grad
    assert ctmt_stem_grad is not None and ctmt_stem_grad.norm().item() > 0

    # Check BiLSTM gradient
    lstm_grad = model.ctmt_model.bilstm.weight_ih_l0.grad
    assert lstm_grad is not None and lstm_grad.norm().item() > 0

    # Check Tabular MLP gradient
    tab_grad = model.ctmt_model.tabular_encoder.mlp[0].weight.grad
    assert tab_grad is not None and tab_grad.norm().item() > 0

    # Check Fusion Head gradient
    fusion_head_grad = model.fusion_head[-1].weight.grad
    assert fusion_head_grad is not None and fusion_head_grad.norm().item() > 0
