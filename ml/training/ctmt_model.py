"""
CTMT Stage-Sequence Classifier and Feature Extractor — §7.5.

Architecture:
  Stage Crops (ordered 2D images, variable count)
    -> Shared 2D CNN Stage Backbone (maps each stage image to a feature vector)
    -> Masked Bidirectional LSTM (temporal aggregation across exercise stages)
    -> Masked Pooling -> 128-d CTMT embedding
    -> Multi-label sigmoid output head.

Supports explicit stage masking: unreadable, skipped, or missing stages
(e.g., test terminated early at Stage 2) are masked out during temporal aggregation.
"""
from __future__ import annotations

import torch
from torch import nn


class Conv2DStageFeatureExtractor(nn.Module):
    """
    Shared 2D CNN backbone for individual CTMT stage images.
    Input: (N, 1, H, W) grayscale stage crop -> Output: (N, feature_dim).
    """

    def __init__(self, in_channels: int = 1, feature_dim: int = 128) -> None:
        super().__init__()
        self.feature_dim = feature_dim
        self.net = nn.Sequential(
            nn.Conv2d(in_channels, 32, kernel_size=5, stride=2, padding=2, bias=False),
            nn.BatchNorm2d(32),
            nn.ReLU(inplace=True),
            nn.MaxPool2d(2, 2),
            nn.Conv2d(32, 64, kernel_size=3, stride=2, padding=1, bias=False),
            nn.BatchNorm2d(64),
            nn.ReLU(inplace=True),
            nn.MaxPool2d(2, 2),
            nn.Conv2d(64, feature_dim, kernel_size=3, stride=2, padding=1, bias=False),
            nn.BatchNorm2d(feature_dim),
            nn.ReLU(inplace=True),
            nn.AdaptiveAvgPool2d((1, 1)),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (N, C, H, W)
        feat = self.net(x)
        return feat.flatten(1)  # (N, feature_dim)


class MaskedBiLSTMAggregator(nn.Module):
    """
    Bidirectional LSTM aggregator across variable-length, ordered exercise phases.
    Input: (batch, seq_len, in_dim), mask: (batch, seq_len) bool.
    Output: (batch, hidden_dim * 2).
    """

    def __init__(self, in_dim: int = 128, hidden_dim: int = 64) -> None:
        super().__init__()
        self.in_dim = in_dim
        self.hidden_dim = hidden_dim
        self.output_dim = hidden_dim * 2
        self.lstm = nn.LSTM(
            input_size=in_dim,
            hidden_size=hidden_dim,
            batch_first=True,
            bidirectional=True,
        )

    def forward(self, seq: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
        # seq: (batch, seq_len, in_dim)
        # mask: (batch, seq_len) boolean tensor where True = valid stage
        out, _ = self.lstm(seq)  # (batch, seq_len, hidden_dim * 2)

        if mask is None:
            return out.mean(dim=1)

        # Apply mask: zero-out padded/unusable stages before pooling
        expanded_mask = mask.unsqueeze(-1).float()  # (batch, seq_len, 1)
        masked_out = out * expanded_mask
        counts = expanded_mask.sum(dim=1).clamp(min=1.0)  # (batch, 1)
        pooled = masked_out.sum(dim=1) / counts  # (batch, output_dim)
        return pooled


class CtmtStageModel(nn.Module):
    """
    Complete CTMT sequence model:
      (batch, max_stages, C, H, W) + mask: (batch, max_stages)
      -> (batch, 128) embedding
      -> (batch, n_labels) logits.
    """

    def __init__(
        self,
        n_labels: int,
        in_channels: int = 1,
        stage_feature_dim: int = 128,
        lstm_hidden_dim: int = 64,
        dropout: float = 0.1,
    ) -> None:
        super().__init__()
        self.n_labels = n_labels
        self.embedding_dim = lstm_hidden_dim * 2  # 128
        self.backbone = Conv2DStageFeatureExtractor(in_channels=in_channels, feature_dim=stage_feature_dim)
        self.aggregator = MaskedBiLSTMAggregator(in_dim=stage_feature_dim, hidden_dim=lstm_hidden_dim)

        self.classifier = nn.Sequential(
            nn.Linear(self.embedding_dim, self.embedding_dim // 2),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(self.embedding_dim // 2, n_labels),
        )

    def extract_embedding(self, stages: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
        """
        stages: (batch, max_stages, C, H, W)
        mask: (batch, max_stages) boolean tensor
        returns: (batch, embedding_dim)
        """
        b, s, c, h, w = stages.shape
        flat_stages = stages.view(b * s, c, h, w)
        flat_feats = self.backbone(flat_stages)  # (b * s, stage_feature_dim)
        feats = flat_feats.view(b, s, -1)  # (b, s, stage_feature_dim)
        embedding = self.aggregator(feats, mask=mask)  # (b, embedding_dim)
        return embedding

    def forward(self, stages: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
        """
        returns: (batch, n_labels) raw logits
        """
        emb = self.extract_embedding(stages, mask=mask)
        return self.classifier(emb)

    def predict_proba(self, stages: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
        with torch.no_grad():
            return torch.sigmoid(self.forward(stages, mask=mask))
