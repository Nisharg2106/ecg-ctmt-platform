# Phase 4: model-interface contracts (no models, no training, no clinical output)

Package `backend/app/ml_contracts/`; tests `backend/tests/ml_contracts/` (synthetic fixtures only; run with
`python -m unittest tests.ml_contracts.test_contracts` from `backend/`).

| Module | Contract |
|---|---|
| `common` | `Availability` (available / unavailable_no_model / unavailable_no_input / unsupported_input / invalid_input / disabled), `ModelInfo` (version, weights SHA-256, licence, preprocessing, I/O contract, training-data ref, validation status, clinical approval), `EncounterRef` |
| `page_classifier` | `PageInput` -> `PageOutput` (never serialises text/images; `score_is_calibrated=False`); `RuleBaselineClassifier` wraps the existing rules; `VisualClassifierAdapter` reports `unavailable_no_model` until a backend exists |
| `ecg_encoder` | `EcgInputSpec` (no defaults: an unevaluated model has no known requirements), `EcgWaveformInput` validation (leads, order, sampling rate, duration, NaN/dtype), `EcgReportImageInput` always `unsupported_input` |
| `ctmt_encoder` | `StageCrop`/`StageSequence` (strictly ordered, original page numbers kept), shared `StageBackbone`, `SequenceAggregator`; unusable stages are excluded and traced; unverified order refused |
| `fusion` | `fuse()` returns a prediction only when both embeddings are real, same encounter, dimensions match, the head is clinically validated AND approved, and `clinical_predictions_enabled` is true; missing modalities are reported in `modality_mask`, never zero-filled |
| `registry` | `model-registry/1` (ships EMPTY); missing/undeclared/mismatched checksum => unavailable; approval without clinical validation => rejected |

Status: interfaces only. 33 contract tests pass; 10 deliberate code mutations were each caught by at least one test. Nothing here is wired into the
API or workers, and nothing claims model accuracy.
