"""ML assets are supplied at runtime (ML_ROOT), never silently assumed to sit next to the installed package."""
from app.core.config import Settings, get_settings
from app.services import multimodal_inference_service as svc


def test_ml_root_controls_weight_detection(tmp_path, monkeypatch):
    monkeypatch.setenv("ML_ROOT", str(tmp_path))
    get_settings.cache_clear()
    try:
        assert svc.checkpoint_file() == tmp_path / "checkpoints" / "pretrained_image_ecg_doc" / "model_fold0.ckpt"
        assert svc.are_weights_available() is False                      # missing -> reported, not assumed
        f = svc.checkpoint_file(); f.parent.mkdir(parents=True); f.write_bytes(b"")
        assert svc.are_weights_available() is False                      # empty file is not a checkpoint
        f.write_bytes(b"x")
        assert svc.are_weights_available() is True
    finally:
        get_settings.cache_clear()


def test_default_is_the_source_checkout_and_gate_stays_off():
    s = Settings(environment="dev")
    assert s.ml_root is None and s.clinical_predictions_enabled is False
