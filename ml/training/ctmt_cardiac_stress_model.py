"""
CTMT Cardiac Treadmill Stress Test Sequential Model.

Processes chronological exercise stress test stages:
[Supine, Standing, Hyperventilation, Stage 1, Stage 2, ..., Peak Exercise, Recovery T60, Recovery T120...]

Architecture:
1. Shared Pretrained Image Stage Encoder (ConvNeXt-Tiny applied per stage-capture image).
2. Bidirectional LSTM temporal aggregator across ordered exercise and recovery phases.
3. Masked temporal pooling handling variable sequence lengths and missing stages without zero leakage.
4. Optional Tabular Feature Branch with explicit missing-value masking (for peak HR, METs, SBP, ST-dep).
"""
from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F

from pretrained_convnext import PretrainedConvNeXtEncoder, build_image_encoder


class TabularFeatureEncoder(nn.Module):
    """
    Encoder for validated CTMT summary-table parameters:
    (Peak HR, Max METs, Max SBP, Peak ST Depression, Duration, Resting HR/SBP, RPP).

    CRITICAL SAFETY REQUIREMENT:
    Missing values are NEVER silently replaced with misleading zeros (e.g. 0 bpm or 0 mmHg).
    Instead, features are paired with an explicit binary validity mask m_i in {0, 1}.
    Input: (batch, D) features + (batch, D) mask -> Concatenate -> MLP -> (batch, out_dim).
    """

    def __init__(self, in_features: int = 6, out_dim: int = 64, dropout: float = 0.1) -> None:
        super().__init__()
        self.in_features = in_features
        self.out_dim = out_dim

        # Input is 2 * in_features (values concatenated with validity mask)
        self.mlp = nn.Sequential(
            nn.Linear(in_features * 2, 128),
            nn.LayerNorm(128),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(128, out_dim),
            nn.LayerNorm(out_dim),
        )

        # Learned representation when the entire summary table is missing
        self.missing_table_embedding = nn.Parameter(torch.zeros(out_dim))

    def forward(
        self,
        features: torch.Tensor,
        mask: torch.Tensor,
        has_tabular: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """
        features: (batch, D) float tensor
        mask: (batch, D) boolean/float tensor (1 = observed, 0 = missing)
        has_tabular: (batch,) boolean tensor (True = patient has summary table, False = completely missing)
        """
        batch_size = features.shape[0]
        mask_f = mask.float()

        # Combine observed values with explicit observation mask
        x = torch.cat([features, mask_f], dim=-1)  # (batch, 2 * D)
        emb = self.mlp(x)  # (batch, out_dim)

        if has_tabular is not None:
            # Condition on table availability: if false, use learned absence token
            has_tab_f = has_tabular.float().view(batch_size, 1)
            emb = has_tab_f * emb + (1.0 - has_tab_f) * self.missing_table_embedding

        return emb


class CtmtCardiacStressSequenceModel(nn.Module):
    """
    Sequential CTMT model capturing cardiovascular trajectory over exercise and recovery phases.
    Takes ordered stage images -> Shared ConvNeXt -> BiLSTM -> Sequence Embedding.
    """

    def __init__(
        self,
        stage_encoder: nn.Module | None = None,
        backbone_type: str = "convnext_tiny",
        in_channels: int = 3,
        stage_feat_dim: int = 128,
        lstm_hidden_dim: int = 128,
        ctmt_output_dim: int = 256,
        tabular_dim: int = 64,
        tabular_features_count: int = 6,
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        self.stage_feat_dim = stage_feat_dim
        self.lstm_hidden_dim = lstm_hidden_dim
        self.ctmt_output_dim = ctmt_output_dim

        # 1. Stage image encoder (applied to each exercise phase image independently)
        if stage_encoder is not None:
            self.stage_encoder = stage_encoder
        else:
            self.stage_encoder = build_image_encoder(
                backbone_type=backbone_type,
                in_channels=in_channels,
                proj_dim=stage_feat_dim,
                dropout=dropout,
            )

        # 2. Bidirectional LSTM across chronological exercise and recovery stages
        self.lstm = nn.LSTM(
            input_size=stage_feat_dim,
            hidden_size=lstm_hidden_dim,
            batch_first=True,
            bidirectional=True,
        )
        self.bilstm = self.lstm
        bilstm_out_dim = lstm_hidden_dim * 2

        # 3. Sequence projection layer
        self.seq_proj = nn.Sequential(
            nn.Linear(bilstm_out_dim, ctmt_output_dim),
            nn.LayerNorm(ctmt_output_dim),
            nn.GELU(),
            nn.Dropout(dropout),
        )

        # 4. Optional Tabular Summary Branch
        self.tabular_encoder = TabularFeatureEncoder(
            in_features=tabular_features_count,
            out_dim=tabular_dim,
            dropout=dropout,
        )

    def forward_visual_sequence(
        self,
        stages: torch.Tensor,
        stage_mask: torch.Tensor,
    ) -> torch.Tensor:
        """
        stages: (batch, max_stages, C, H, W) - chronologically ordered stage-capture images
        stage_mask: (batch, max_stages) - boolean mask (True = valid stage, False = missing/padding)
        """
        batch_size, max_stages, c, h, w = stages.shape

        # Flatten stages for shared CNN encoding: (batch * max_stages, C, H, W)
        flat_stages = stages.view(batch_size * max_stages, c, h, w)
        flat_feats = self.stage_encoder(flat_stages)  # (batch * max_stages, stage_feat_dim)

        # Reshape to sequence: (batch, max_stages, stage_feat_dim)
        seq_feats = flat_feats.view(batch_size, max_stages, self.stage_feat_dim)

        # Mask invalid stages before passing to LSTM to prevent zero/noise contamination
        mask_expanded = stage_mask.unsqueeze(-1).float()  # (batch, max_stages, 1)
        masked_seq = seq_feats * mask_expanded

        # Bidirectional LSTM forward
        lstm_out, _ = self.lstm(masked_seq)  # (batch, max_stages, bilstm_out_dim)

        # Masked temporal pooling over valid chronological stages
        masked_lstm_out = lstm_out * mask_expanded
        valid_counts = mask_expanded.sum(dim=1).clamp(min=1.0)  # (batch, 1)
        pooled = masked_lstm_out.sum(dim=1) / valid_counts  # (batch, bilstm_out_dim)

        # Project to CTMT sequence embedding
        ctmt_embedding = self.seq_proj(pooled)  # (batch, ctmt_output_dim)
        return ctmt_embedding

    def forward(
        self,
        stages: torch.Tensor,
        stage_mask: torch.Tensor,
        tabular_features: torch.Tensor | None = None,
        tabular_mask: torch.Tensor | None = None,
        has_tabular: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor | None]:
        """
        Returns:
          (ctmt_visual_seq_embedding, tabular_embedding_or_None)
        """
        ctmt_emb = self.forward_visual_sequence(stages, stage_mask)

        tab_emb = None
        if tabular_features is not None and tabular_mask is not None:
            tab_emb = self.tabular_encoder(tabular_features, tabular_mask, has_tabular)

        return ctmt_emb, tab_emb

    def freeze_backbone(self) -> None:
        """Freezes stage image encoder weights."""
        if hasattr(self.stage_encoder, "freeze_backbone"):
            self.stage_encoder.freeze_backbone()

    def unfreeze_all(self) -> None:
        """Unfreezes all parameters."""
        for param in self.parameters():
            param.requires_grad = True

    def unfreeze_stages(self, stage_indices: list[int]) -> None:
        """Gradually unfreezes stage encoder CNN stages."""
        if hasattr(self.stage_encoder, "unfreeze_stages"):
            self.stage_encoder.unfreeze_stages(stage_indices)
