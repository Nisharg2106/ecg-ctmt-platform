"""
Multimodal ECG-CTMT Architecture and Standalone Baseline Classifiers.

Provides:
1. MultimodalCardiacClassifier:
   - Resting 12-lead ECG ConvNeXt branch (256-d)
   - Sequential CTMT Cardiac Stress BiLSTM branch (256-d)
   - Optional Tabular summary branch with explicit missing-value masking (64-d)
   - Multiclass MLP Fusion Head + Softmax output
   - Supplementary cross-modality branch-masking evaluation mode

2. StandaloneEcgClassifier:
   - Independent unimodal baseline trained and evaluated strictly on resting ECG images.

3. StandaloneCtmtClassifier:
   - Independent unimodal baseline trained and evaluated strictly on sequential CTMT stage images.
"""
from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F

from ctmt_cardiac_stress_model import CtmtCardiacStressSequenceModel
from pretrained_convnext import PretrainedConvNeXtEncoder, build_image_encoder


class MultimodalCardiacClassifier(nn.Module):
    """
    Multimodal Deep Learning Architecture fusing Resting 12-Lead ECG documents
    and sequential Cardiac Treadmill Test (CTMT) stress stages.
    """

    def __init__(
        self,
        n_classes: int = 5,
        backbone_type: str = "convnext_tiny",
        in_channels: int = 3,
        ecg_dim: int = 256,
        ctmt_dim: int = 256,
        tabular_dim: int = 64,
        tabular_features_count: int = 6,
        use_tabular_branch: bool = True,
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        self.n_classes = n_classes
        self.ecg_dim = ecg_dim
        self.ctmt_dim = ctmt_dim
        self.tabular_dim = tabular_dim if use_tabular_branch else 0
        self.use_tabular_branch = use_tabular_branch

        # 1. Resting 12-lead ECG ConvNeXt-Tiny Image Branch
        self.ecg_encoder = build_image_encoder(
            backbone_type=backbone_type,
            in_channels=in_channels,
            proj_dim=ecg_dim,
            dropout=dropout,
        )

        # 2. Sequential CTMT Cardiac Stress BiLSTM Branch
        self.ctmt_model = CtmtCardiacStressSequenceModel(
            backbone_type=backbone_type,
            in_channels=in_channels,
            stage_feat_dim=128,
            lstm_hidden_dim=128,
            ctmt_output_dim=ctmt_dim,
            tabular_dim=tabular_dim,
            tabular_features_count=tabular_features_count,
            dropout=dropout,
        )

        # 3. Multimodal MLP Fusion Head
        self.joint_dim = ecg_dim + ctmt_dim + self.tabular_dim
        self.fusion_head = nn.Sequential(
            nn.Linear(self.joint_dim, 256),
            nn.BatchNorm1d(256),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(256, 128),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(128, n_classes),
        )

    def forward(
        self,
        ecg_image: torch.Tensor,
        ctmt_stages: torch.Tensor,
        ctmt_mask: torch.Tensor,
        tabular_features: torch.Tensor | None = None,
        tabular_mask: torch.Tensor | None = None,
        has_tabular: torch.Tensor | None = None,
        mask_branch: str | None = None,  # Optional: "ecg" or "ctmt" for branch-masking analysis
    ) -> torch.Tensor:
        """
        ecg_image: (batch, 3, H, W)
        ctmt_stages: (batch, max_stages, 3, H, W)
        ctmt_mask: (batch, max_stages) boolean
        tabular_features: (batch, D) float or None
        tabular_mask: (batch, D) float/bool or None
        has_tabular: (batch,) bool or None
        mask_branch: None, 'ecg' (zero-out ECG), or 'ctmt' (zero-out CTMT)
        """
        batch_size = ecg_image.shape[0]

        # Extract ECG representation
        ecg_emb = self.ecg_encoder(ecg_image)  # (batch, ecg_dim)

        # Extract CTMT representation and optional tabular embedding
        ctmt_emb, tab_emb = self.ctmt_model(
            ctmt_stages,
            ctmt_mask,
            tabular_features if self.use_tabular_branch else None,
            tabular_mask if self.use_tabular_branch else None,
            has_tabular if self.use_tabular_branch else None,
        )

        # Supplementary branch-masking simulation
        if mask_branch == "ecg":
            ecg_emb = torch.zeros_like(ecg_emb)
        elif mask_branch == "ctmt":
            ctmt_emb = torch.zeros_like(ctmt_emb)
        elif mask_branch is not None:
            raise ValueError(f"Unknown mask_branch: '{mask_branch}'. Expected 'ecg', 'ctmt', or None.")

        # Concatenate modalities
        components = [ecg_emb, ctmt_emb]
        if self.use_tabular_branch and tab_emb is not None:
            components.append(tab_emb)
        elif self.use_tabular_branch:
            # Fallback zero tabular vector if omitted in forward pass
            dummy_tab = torch.zeros(batch_size, self.tabular_dim, device=ecg_image.device)
            components.append(dummy_tab)

        joint_rep = torch.cat(components, dim=-1)  # (batch, joint_dim)

        # Pass through MLP head to obtain multiclass logits
        logits = self.fusion_head(joint_rep)  # (batch, n_classes)
        return logits

    def predict_proba(
        self,
        ecg_image: torch.Tensor,
        ctmt_stages: torch.Tensor,
        ctmt_mask: torch.Tensor,
        tabular_features: torch.Tensor | None = None,
        tabular_mask: torch.Tensor | None = None,
        has_tabular: torch.Tensor | None = None,
        mask_branch: str | None = None,
    ) -> torch.Tensor:
        """Computes multiclass softmax probabilities."""
        logits = self.forward(
            ecg_image,
            ctmt_stages,
            ctmt_mask,
            tabular_features,
            tabular_mask,
            has_tabular,
            mask_branch=mask_branch,
        )
        return F.softmax(logits, dim=-1)

    def freeze_backbones(self) -> None:
        """Freezes both ECG and CTMT image backbones for Phase 1 training."""
        if hasattr(self.ecg_encoder, "freeze_backbone"):
            self.ecg_encoder.freeze_backbone()
        if hasattr(self.ctmt_model, "freeze_backbone"):
            self.ctmt_model.freeze_backbone()

    def unfreeze_all(self) -> None:
        """Unfreezes all parameters across all branches."""
        for param in self.parameters():
            param.requires_grad = True

    def unfreeze_stages(self, stage_indices: list[int] = (2, 3)) -> None:
        """Gradually unfreezes upper CNN stages for fine-tuning."""
        if hasattr(self.ecg_encoder, "unfreeze_stages"):
            self.ecg_encoder.unfreeze_stages(stage_indices)
        if hasattr(self.ctmt_model, "unfreeze_stages"):
            self.ctmt_model.unfreeze_stages(stage_indices)


# ---------------------------------------------------------------------------
# Standalone Unimodal Baseline Classifiers (for rigorous baseline comparisons)
# ---------------------------------------------------------------------------


class StandaloneEcgClassifier(nn.Module):
    """
    Independent ECG-only baseline model.
    Trained strictly on resting 12-lead ECG images without any CTMT information.
    """

    def __init__(
        self,
        n_classes: int = 5,
        backbone_type: str = "convnext_tiny",
        in_channels: int = 3,
        ecg_dim: int = 256,
        proj_dim: int | None = None,
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        if proj_dim is not None:
            ecg_dim = proj_dim
        self.n_classes = n_classes
        self.ecg_encoder = build_image_encoder(
            backbone_type=backbone_type,
            in_channels=in_channels,
            proj_dim=ecg_dim,
            dropout=dropout,
        )
        self.head = nn.Sequential(
            nn.Linear(ecg_dim, 128),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(128, n_classes),
        )

    def forward(self, ecg_image: torch.Tensor) -> torch.Tensor:
        emb = self.ecg_encoder(ecg_image)
        return self.head(emb)

    def predict_proba(self, ecg_image: torch.Tensor) -> torch.Tensor:
        return F.softmax(self.forward(ecg_image), dim=-1)

    def freeze_backbone(self) -> None:
        if hasattr(self.ecg_encoder, "freeze_backbone"):
            self.ecg_encoder.freeze_backbone()

    def unfreeze_all(self) -> None:
        for param in self.parameters():
            param.requires_grad = True


class StandaloneCtmtClassifier(nn.Module):
    """
    Independent CTMT-only baseline model.
    Trained strictly on sequential CTMT stage images without any resting ECG.
    """

    def __init__(
        self,
        n_classes: int = 5,
        backbone_type: str = "convnext_tiny",
        in_channels: int = 3,
        ctmt_dim: int = 256,
        ctmt_output_dim: int | None = None,
        tabular_dim: int = 64,
        tabular_features_count: int = 6,
        use_tabular_branch: bool = True,
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        if ctmt_output_dim is not None:
            ctmt_dim = ctmt_output_dim
        self.n_classes = n_classes
        self.use_tabular_branch = use_tabular_branch
        self.ctmt_dim = ctmt_dim
        self.tabular_dim = tabular_dim if use_tabular_branch else 0

        self.ctmt_model = CtmtCardiacStressSequenceModel(
            backbone_type=backbone_type,
            in_channels=in_channels,
            stage_feat_dim=128,
            lstm_hidden_dim=128,
            ctmt_output_dim=ctmt_dim,
            tabular_dim=tabular_dim,
            tabular_features_count=tabular_features_count,
            dropout=dropout,
        )

        joint_dim = ctmt_dim + self.tabular_dim
        self.head = nn.Sequential(
            nn.Linear(joint_dim, 128),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(128, n_classes),
        )

    def forward(
        self,
        ctmt_stages: torch.Tensor,
        ctmt_mask: torch.Tensor,
        tabular_features: torch.Tensor | None = None,
        tabular_mask: torch.Tensor | None = None,
        has_tabular: torch.Tensor | None = None,
    ) -> torch.Tensor:
        ctmt_emb, tab_emb = self.ctmt_model(
            ctmt_stages,
            ctmt_mask,
            tabular_features if self.use_tabular_branch else None,
            tabular_mask if self.use_tabular_branch else None,
            has_tabular if self.use_tabular_branch else None,
        )

        components = [ctmt_emb]
        if self.use_tabular_branch and tab_emb is not None:
            components.append(tab_emb)
        elif self.use_tabular_branch:
            batch_size = ctmt_stages.shape[0]
            components.append(torch.zeros(batch_size, self.tabular_dim, device=ctmt_stages.device))

        x = torch.cat(components, dim=-1)
        return self.head(x)

    def predict_proba(
        self,
        ctmt_stages: torch.Tensor,
        ctmt_mask: torch.Tensor,
        tabular_features: torch.Tensor | None = None,
        tabular_mask: torch.Tensor | None = None,
        has_tabular: torch.Tensor | None = None,
    ) -> torch.Tensor:
        return F.softmax(
            self.forward(ctmt_stages, ctmt_mask, tabular_features, tabular_mask, has_tabular),
            dim=-1,
        )

    def freeze_backbone(self) -> None:
        if hasattr(self.ctmt_model, "freeze_backbone"):
            self.ctmt_model.freeze_backbone()

    def unfreeze_all(self) -> None:
        for param in self.parameters():
            param.requires_grad = True
