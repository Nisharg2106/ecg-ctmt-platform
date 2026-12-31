"""Phase 4: typed model-interface contracts (NOT models).

Nothing here trains, downloads or bundles weights, and nothing emits a clinical prediction.
Every component reports an explicit `Availability`; a missing waveform, model, modality or approval
yields an `unavailable_*` / `disabled` result, never a fabricated value.
"""
