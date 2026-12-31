# Model candidates: status = NOT EVALUATED

No candidate has been downloaded, licensed, benchmarked or integrated. The sandbox used for this work has no network, so nothing
below was verified; statements about what a model "is" are deliberately omitted. Each row must be completed from the model's
**primary sources** (paper, model card, licence file, weight checksum) before any code integrates it. `backend/model_registry.json`
ships empty and the registry refuses weights whose SHA-256 is undeclared or mismatched.

| Candidate | Intended use | Licence (verify) | Weights obtainable + SHA-256 | Input spec (leads / Hz / seconds / units / normalisation) | Output dim | Hardware & latency | Checked on OUR data |
|---|---|---|---|---|---|---|---|
| ECG-FM | digital 1-D ECG waveform encoder | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NO (we have no waveforms) |
| ECGFounder | alternative waveform encoder | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NO |
| EfficientNet-B0 (ImageNet) | page classifier / per-stage image features | NOT VERIFIED | NOT VERIFIED | image size/normalisation NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NO |
| ResNet-50 (ImageNet) | comparison backbone | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NO |

Rules that follow from the data we actually have: our ECGs are **report images/scans, not waveforms**, so a waveform encoder cannot be
used on them (the contract returns `unsupported_input`); digitising a trace yields an approximation, never an original waveform.
ImageNet features are generic image features, not CTMT-trained diagnostic representations. Selection happens only after the checklist is
complete and a comparison on human-verified data exists.
