"""
ECG multi-label classifier architecture — §7.4.

"Architecture: ResNet-18 feature extractor -> multiscale attention block
-> Transformer encoder -> multi-label sigmoid output head."

Input: a 12-lead ECG signal, shape (batch, 12, n_samples) at 500Hz
(matching the resampling target in app/ml/digitization/digitize.py,
TARGET_SAMPLING_RATE_HZ). Since the leads share the same time axis and
overall waveform shape, "ResNet-18" here means a 1D-convolutional
ResNet-18-style stack (not the image-classification 2D ResNet-18) — this
is the standard adaptation used for ECG deep learning, consistent with
the architectures cited in Lit. Review [1][4].

Output: per-label probability (sigmoid, multi-label — a recording can
carry several findings at once, e.g. both "sinus_rhythm_normal" is
mutually exclusive with abnormal findings but multiple abnormal findings
can co-occur). Label order/count comes from
ml/datasets/label_taxonomy.py::all_labels() — never hard-coded here,
per §7.4's configurable-taxonomy requirement.
"""
from __future__ import annotations

import torch
from torch import nn


class ResidualBlock1D(nn.Module):
    """A single 1D residual block: conv-bn-relu-conv-bn + skip connection,
    with a projection shortcut when the channel count or stride changes —
    the standard ResNet building block, adapted to 1D signals."""

    def __init__(self, in_channels: int, out_channels: int, stride: int = 1) -> None:
        super().__init__()
        self.conv1 = nn.Conv1d(in_channels, out_channels, kernel_size=7, stride=stride, padding=3, bias=False)
        self.bn1 = nn.BatchNorm1d(out_channels)
        self.conv2 = nn.Conv1d(out_channels, out_channels, kernel_size=7, stride=1, padding=3, bias=False)
        self.bn2 = nn.BatchNorm1d(out_channels)
        self.relu = nn.ReLU(inplace=True)

        self.shortcut: nn.Module
        if stride != 1 or in_channels != out_channels:
            self.shortcut = nn.Sequential(
                nn.Conv1d(in_channels, out_channels, kernel_size=1, stride=stride, bias=False),
                nn.BatchNorm1d(out_channels),
            )
        else:
            self.shortcut = nn.Identity()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        identity = self.shortcut(x)
        out = self.relu(self.bn1(self.conv1(x)))
        out = self.bn2(self.conv2(out))
        return self.relu(out + identity)


class ResNet18Backbone1D(nn.Module):
    """1D ResNet-18: stem + 4 stages of 2 residual blocks each (the
    standard ResNet-18 layer count), operating per-lead-independently in
    the channel dimension (in_channels=12 for a 12-lead ECG)."""

    def __init__(self, in_channels: int = 12, base_width: int = 64) -> None:
        super().__init__()
        self.stem = nn.Sequential(
            nn.Conv1d(in_channels, base_width, kernel_size=15, stride=2, padding=7, bias=False),
            nn.BatchNorm1d(base_width),
            nn.ReLU(inplace=True),
            nn.MaxPool1d(kernel_size=3, stride=2, padding=1),
        )
        widths = [base_width, base_width * 2, base_width * 4, base_width * 8]
        self.stage1 = self._make_stage(base_width, widths[0], n_blocks=2, stride=1)
        self.stage2 = self._make_stage(widths[0], widths[1], n_blocks=2, stride=2)
        self.stage3 = self._make_stage(widths[1], widths[2], n_blocks=2, stride=2)
        self.stage4 = self._make_stage(widths[2], widths[3], n_blocks=2, stride=2)
        self.out_channels = widths[3]

    @staticmethod
    def _make_stage(in_channels: int, out_channels: int, n_blocks: int, stride: int) -> nn.Sequential:
        blocks = [ResidualBlock1D(in_channels, out_channels, stride=stride)]
        blocks += [ResidualBlock1D(out_channels, out_channels, stride=1) for _ in range(n_blocks - 1)]
        return nn.Sequential(*blocks)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.stem(x)
        x = self.stage1(x)
        x = self.stage2(x)
        x = self.stage3(x)
        x = self.stage4(x)
        return x  # (batch, out_channels, seq_len_reduced)


class MultiscaleAttention(nn.Module):
    """
    Multiscale attention block: applies channel-wise squeeze-excitation
    style attention at three temporal pooling scales (fine/medium/coarse)
    and fuses them — lets the model weight both short QRS-scale features
    and longer rhythm-scale features before the Transformer encoder sees
    the sequence. This is the "multiscale attention" component (Lit.
    Review [1][4]) sitting between the CNN backbone and the Transformer.
    """

    def __init__(self, channels: int, scales: tuple[int, ...] = (1, 4, 16)) -> None:
        super().__init__()
        self.scales = scales
        self.gates = nn.ModuleList(
            [
                nn.Sequential(
                    nn.AdaptiveAvgPool1d(1),
                    nn.Conv1d(channels, channels // 4, kernel_size=1),
                    nn.ReLU(inplace=True),
                    nn.Conv1d(channels // 4, channels, kernel_size=1),
                    nn.Sigmoid(),
                )
                for _ in scales
            ]
        )
        self.fuse = nn.Conv1d(channels * len(scales), channels, kernel_size=1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, channels, seq_len)
        pooled_outputs = []
        for scale, gate in zip(self.scales, self.gates):
            if scale == 1:
                pooled = x
            else:
                pooled = nn.functional.avg_pool1d(x, kernel_size=scale, stride=scale, ceil_mode=True)
                pooled = nn.functional.interpolate(pooled, size=x.shape[-1], mode="linear", align_corners=False)
            attn = gate(pooled)  # (batch, channels, 1), broadcasts over seq_len
            pooled_outputs.append(pooled * attn)
        fused = torch.cat(pooled_outputs, dim=1)
        return self.fuse(fused)


class EcgMultiLabelClassifier(nn.Module):
    """Full model: 1D ResNet-18 -> multiscale attention -> Transformer
    encoder -> multi-label sigmoid head. See module docstring for I/O shapes."""

    def __init__(
        self,
        n_labels: int,
        in_channels: int = 12,
        backbone_width: int = 64,
        transformer_d_model: int = 256,
        transformer_nhead: int = 8,
        transformer_layers: int = 2,
        dropout: float = 0.1,
    ) -> None:
        super().__init__()
        self.backbone = ResNet18Backbone1D(in_channels=in_channels, base_width=backbone_width)
        self.attention = MultiscaleAttention(self.backbone.out_channels)

        self.project = nn.Conv1d(self.backbone.out_channels, transformer_d_model, kernel_size=1)
        encoder_layer = nn.TransformerEncoderLayer(
            d_model=transformer_d_model,
            nhead=transformer_nhead,
            dim_feedforward=transformer_d_model * 4,
            dropout=dropout,
            batch_first=True,
        )
        self.transformer = nn.TransformerEncoder(encoder_layer, num_layers=transformer_layers)

        self.pool = nn.AdaptiveAvgPool1d(1)
        self.classifier = nn.Sequential(
            nn.Linear(transformer_d_model, transformer_d_model // 2),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(transformer_d_model // 2, n_labels),
        )

    def extract_embedding(self, x: torch.Tensor) -> torch.Tensor:
        """Extract the pooled latent representation before the classifier head.
        x: (batch, 12, n_samples) -> embedding: (batch, d_model)"""
        features = self.backbone(x)              # (batch, C, T)
        features = self.attention(features)       # (batch, C, T)
        features = self.project(features)          # (batch, d_model, T)
        seq = features.transpose(1, 2)              # (batch, T, d_model) for batch_first Transformer
        encoded = self.transformer(seq)              # (batch, T, d_model)
        return self.pool(encoded.transpose(1, 2)).squeeze(-1)  # (batch, d_model)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """x: (batch, 12, n_samples) -> logits: (batch, n_labels).
        Apply sigmoid separately (BCEWithLogitsLoss expects raw logits)."""
        pooled = self.extract_embedding(x)
        return self.classifier(pooled)                # (batch, n_labels) — raw logits

    def predict_proba(self, x: torch.Tensor) -> torch.Tensor:
        """Convenience: forward + sigmoid, for inference (not training)."""
        with torch.no_grad():
            return torch.sigmoid(self.forward(x))
