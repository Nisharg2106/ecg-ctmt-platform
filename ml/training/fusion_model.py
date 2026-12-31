"""
Multimodal ECG-CTMT Fusion Architecture — §7.4 / §7.5.

Combines 1D ECG waveform embeddings (256-d) with 2D CTMT exercise-stage
embeddings (128-d) into a unified joint diagnostic prediction head.

Supports:
1. Concatenation Fusion Head (feature-level fusion with MLP projection).
2. Gated Multimodal Fusion Head (learnable cross-modality gating network).
3. Graceful unimodal fallback when one modality is withheld or missing,
   without zero-filling or fabricating missing signals.
"""
from __future__ import annotations

import torch
from torch import nn

from ecg_model import EcgMultiLabelClassifier
from ctmt_model import CtmtStageModel


class ConcatenationFusionHead(nn.Module):
    """
    Concatenates ECG (256-d) and CTMT (128-d) embeddings -> 384-d,
    projecting through an MLP to class logits.
    """

    def __init__(self, ecg_dim: int = 256, ctmt_dim: int = 128, n_classes: int = 5, dropout: float = 0.2) -> None:
        super().__init__()
        self.ecg_dim = ecg_dim
        self.ctmt_dim = ctmt_dim
        self.joint_dim = ecg_dim + ctmt_dim  # 384
        self.mlp = nn.Sequential(
            nn.Linear(self.joint_dim, 128),
            nn.BatchNorm1d(128),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(128, 64),
            nn.ReLU(inplace=True),
            nn.Linear(64, n_classes),
        )

    def forward(self, ecg_emb: torch.Tensor, ctmt_emb: torch.Tensor) -> torch.Tensor:
        joint = torch.cat([ecg_emb, ctmt_emb], dim=-1)
        return self.mlp(joint)


class GatedFusionHead(nn.Module):
    """
    Learns an attention gate alpha in [0, 1] weighting the projected
    ECG and CTMT embeddings:
      fused = alpha * W_e(ecg) + (1 - alpha) * W_c(ctmt)
    """

    def __init__(self, ecg_dim: int = 256, ctmt_dim: int = 128, hidden_dim: int = 128, n_classes: int = 5) -> None:
        super().__init__()
        self.ecg_proj = nn.Linear(ecg_dim, hidden_dim)
        self.ctmt_proj = nn.Linear(ctmt_dim, hidden_dim)
        self.gate = nn.Sequential(
            nn.Linear(hidden_dim * 2, hidden_dim),
            nn.ReLU(inplace=True),
            nn.Linear(hidden_dim, hidden_dim),
            nn.Sigmoid(),
        )
        self.classifier = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(inplace=True),
            nn.Linear(hidden_dim // 2, n_classes),
        )

    def forward(self, ecg_emb: torch.Tensor, ctmt_emb: torch.Tensor) -> torch.Tensor:
        h_ecg = torch.relu(self.ecg_proj(ecg_emb))
        h_ctmt = torch.relu(self.ctmt_proj(ctmt_emb))
        gate_val = self.gate(torch.cat([h_ecg, h_ctmt], dim=-1))
        fused = gate_val * h_ecg + (1.0 - gate_val) * h_ctmt
        return self.classifier(fused)


class MultimodalCardiacModel(nn.Module):
    """
    Full multimodal system comprising:
      - ECG branch (1D ResNet-18 + Attention + Transformer -> 256-d)
      - CTMT branch (2D CNN + Masked BiLSTM -> 128-d)
      - Fusion heads (Concatenation and Gated)
      - Unimodal heads for independent evaluation and fallback.
    """

    def __init__(
        self,
        n_classes: int = 5,
        ecg_dim: int = 256,
        ctmt_dim: int = 128,
        fusion_type: str = "concat",
    ) -> None:
        super().__init__()
        self.n_classes = n_classes
        self.ecg_dim = ecg_dim
        self.ctmt_dim = ctmt_dim
        self.fusion_type = fusion_type

        # Encoders
        self.ecg_branch = EcgMultiLabelClassifier(n_labels=n_classes, transformer_d_model=ecg_dim)
        self.ctmt_branch = CtmtStageModel(n_labels=n_classes, lstm_hidden_dim=ctmt_dim // 2)

        # Unimodal heads (for ablation & missing-modality evaluation)
        self.ecg_unimodal_head = nn.Linear(ecg_dim, n_classes)
        self.ctmt_unimodal_head = nn.Linear(ctmt_dim, n_classes)

        # Multimodal fusion heads
        self.concat_head = ConcatenationFusionHead(ecg_dim=ecg_dim, ctmt_dim=ctmt_dim, n_classes=n_classes)
        self.gated_head = GatedFusionHead(ecg_dim=ecg_dim, ctmt_dim=ctmt_dim, hidden_dim=128, n_classes=n_classes)

    def extract_features(
        self,
        ecg_signals: torch.Tensor | None = None,
        ctmt_stages: torch.Tensor | None = None,
        ctmt_mask: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor | None, torch.Tensor | None]:
        ecg_emb = self.ecg_branch.extract_embedding(ecg_signals) if ecg_signals is not None else None
        ctmt_emb = self.ctmt_branch.extract_embedding(ctmt_stages, mask=ctmt_mask) if ctmt_stages is not None else None
        return ecg_emb, ctmt_emb

    def fuse_embeddings(
        self,
        ecg_emb: torch.Tensor,
        ctmt_emb: torch.Tensor,
        fusion_type: str | None = None,
    ) -> torch.Tensor:
        mode = fusion_type or self.fusion_type
        if mode == "gated":
            return self.gated_head(ecg_emb, ctmt_emb)
        return self.concat_head(ecg_emb, ctmt_emb)

    def forward(
        self,
        ecg_signals: torch.Tensor | None = None,
        ctmt_stages: torch.Tensor | None = None,
        ctmt_mask: torch.Tensor | None = None,
        ecg_emb: torch.Tensor | None = None,
        ctmt_emb: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        """
        Forward pass with explicit modality tracking.
        Returns dictionary with 'logits', 'modality_used', and embedding keys.
        """
        if ecg_emb is None and ecg_signals is not None:
            ecg_emb = self.ecg_branch.extract_embedding(ecg_signals)
        if ctmt_emb is None and ctmt_stages is not None:
            ctmt_emb = self.ctmt_branch.extract_embedding(ctmt_stages, mask=ctmt_mask)

        has_ecg = ecg_emb is not None
        has_ctmt = ctmt_emb is not None

        if has_ecg and has_ctmt:
            logits = self.fuse_embeddings(ecg_emb, ctmt_emb)
            modality = "paired"
        elif has_ecg:
            logits = self.ecg_unimodal_head(ecg_emb)
            modality = "ecg_only"
        elif has_ctmt:
            logits = self.ctmt_unimodal_head(ctmt_emb)
            modality = "ctmt_only"
        else:
            raise ValueError("At least one modality (ECG or CTMT) must be provided")

        return {
            "logits": logits,
            "modality_used": modality,
            "ecg_emb": ecg_emb,
            "ctmt_emb": ctmt_emb,
        }
