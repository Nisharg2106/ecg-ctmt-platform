"""
Tests for train_ecg_classifier.py's training loop, metrics, and ONNX
export — §7.4.

The ONNX export tests specifically regression-test two real bugs found
while building this: (1) the default torch.onnx dynamo exporter breaks
this architecture's Transformer attention reshape when the sequence
length is dynamic, and (2) it also mis-traces a Gemm reshape when only
the batch axis is dynamic. Both are why export_onnx() pins seq_len fixed
and uses dynamo=False — see that function's docstring for the full
explanation. If either regresses, these tests catch it immediately
instead of failing silently in production inference.
"""
import sys
from pathlib import Path

import numpy as np
import pytest
import torch
from torch.utils.data import DataLoader, TensorDataset

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ecg_model import EcgMultiLabelClassifier
from train_ecg_classifier import compute_metrics, evaluate, export_onnx, train_one_epoch

N_LABELS = 5


@pytest.fixture()
def toy_loaders():
    torch.manual_seed(0)
    X_train, y_train = torch.randn(16, 12, 500), torch.randint(0, 2, (16, N_LABELS)).float()
    X_val, y_val = torch.randn(8, 12, 500), torch.randint(0, 2, (8, N_LABELS)).float()
    train_loader = DataLoader(TensorDataset(X_train, y_train), batch_size=4, shuffle=True)
    val_loader = DataLoader(TensorDataset(X_val, y_val), batch_size=4, shuffle=False)
    return train_loader, val_loader


def test_train_one_epoch_reduces_loss_over_several_epochs(toy_loaders):
    train_loader, _ = toy_loaders
    torch.manual_seed(0)
    model = EcgMultiLabelClassifier(n_labels=N_LABELS)
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-2)
    loss_fn = torch.nn.BCEWithLogitsLoss()

    losses = [train_one_epoch(model, train_loader, optimizer, loss_fn, torch.device("cpu")) for _ in range(5)]
    assert all(np.isfinite(losses))
    # Not asserting monotonic decrease (mini-batch noise on a tiny toy set
    # makes that flaky) — just that the model is actually training, not stuck.
    assert losses[-1] < losses[0]


def test_evaluate_returns_finite_loss_and_metrics(toy_loaders):
    _, val_loader = toy_loaders
    model = EcgMultiLabelClassifier(n_labels=N_LABELS)
    label_list = [f"label_{i}" for i in range(N_LABELS)]
    loss, metrics = evaluate(model, val_loader, torch.nn.BCEWithLogitsLoss(), torch.device("cpu"), label_list)
    assert np.isfinite(loss)
    assert isinstance(metrics, dict)


def test_compute_metrics_skips_single_class_columns():
    """A label with only one class present in a batch has undefined
    AUROC — must be skipped, not silently reported as a fabricated number
    (§20.6)."""
    y_true = np.array([[1, 0], [1, 0], [1, 1]])  # column 0 is all-1s: undefined AUROC
    y_prob = np.array([[0.9, 0.1], [0.8, 0.2], [0.7, 0.6]])
    metrics = compute_metrics(y_true, y_prob, ["always_positive", "mixed"])
    assert "auroc_always_positive" not in metrics
    assert "auroc_mixed" in metrics


class TestOnnxExport:
    """Regression tests for the two real export bugs found during manual
    verification (see module docstring)."""

    @staticmethod
    @pytest.fixture(scope="class")
    def exported_model(tmp_path_factory):
        torch.manual_seed(42)
        model = EcgMultiLabelClassifier(n_labels=N_LABELS)
        model.eval()
        tmp_dir = tmp_path_factory.mktemp("onnx_export")
        onnx_path = tmp_dir / "model.onnx"
        seq_len = 1000
        export_onnx(model, onnx_path, n_leads=12, seq_len=seq_len)
        return model, onnx_path, seq_len

    def test_export_produces_nonempty_file(self, exported_model):
        _, onnx_path, _ = exported_model
        assert onnx_path.exists()
        assert onnx_path.stat().st_size > 0

    @pytest.mark.parametrize("batch_size", [1, 2, 5, 16, 32])
    def test_onnx_runtime_matches_pytorch_across_batch_sizes(self, exported_model, batch_size):
        """Regression test for bug #2: the dynamo exporter baked a fixed
        batch size into an internal Gemm reshape, silently breaking every
        batch size except the one used at export time."""
        import onnxruntime as ort

        model, onnx_path, seq_len = exported_model
        sess = ort.InferenceSession(str(onnx_path))

        x = torch.randn(batch_size, 12, seq_len)
        with torch.no_grad():
            torch_out = model(x).numpy()
        onnx_out = sess.run(None, {"ecg_signal": x.numpy()})[0]

        assert onnx_out.shape == (batch_size, N_LABELS)
        assert np.abs(torch_out - onnx_out).max() < 1e-4
