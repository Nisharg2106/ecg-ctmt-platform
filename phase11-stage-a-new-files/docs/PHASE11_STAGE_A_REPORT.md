# Phase 11 — Stage A report: synthetic fixtures and PHI-free PDF census

**Status: Stage A COMPLETE and tested. Stage B has NOT been started.**
No application code, database, migration, configuration, Docker, CI or AWS file was modified. `CLINICAL_PREDICTIONS_ENABLED=false` is untouched.
Everything below is about **synthetic** data. Nothing here is a statement about real-world or clinical accuracy.

## 1. Scope delivered (your first task)

| Requested | Delivered | File |
|---|---|---|
| Synthetic 12-lead ECG report generator | 4 layouts, 4 paper styles, speeds/gains, degradations, defects | `ml/datasets/synthetic_ecg_report.py` |
| Known numerical ground-truth signals | 12 consistent leads with exact reference samples per panel | same |
| Synthetic CTMT report generator | 3 invented vendor styles, known values, missing-data injection, distractors | `ml/datasets/synthetic_ctmt_report.py` |
| Shared PDF/raster rendering (vector, lossless raster, JPEG raster) | one drawing → three PDF flavours | `ml/datasets/synthetic_render.py` |
| PHI-free, read-only PDF census CLI | aggregate-only report, optional classification | `backend/scripts/pdf_census.py` |
| Tests | 115 new tests | `ml/tests/test_synthetic_{ecg,ctmt}_report.py`, `backend/tests/test_synthetic_fixtures_pdf.py`, `backend/tests/test_pdf_census.py` |

## 2. Housekeeping you should know about

* **Sandbox reset.** Midway through Stage A my working environment was reset and my uncommitted files were lost. I restored the baseline from the
  **delivered Phase 8 zip** (327 tracked files, identical content), recreated the Git checkpoint, and re-created every Stage A file (with all fixes) from
  my record of them, then re-ran all tests. The checkpoint history in my sandbox therefore starts from that restored baseline; your own repository is the
  authoritative history.
* **Phase 9 / Phase 10 reconciliation (your requirement A).** No newer tree or Phase 9/10 artefact exists in my environment, so I could not reconcile them.
  Stage A only **adds** eight new paths, so it cannot overwrite newer work; before unpacking please check that none of these paths already exist in your tree
  (the file list is in §3). If your tree has diverged, share it and I will re-audit before Stage B.
* **Git:** branch `phase11/stage-a`, tag `phase11-baseline-phase8` (the starting point). `git diff --name-status phase11-baseline-phase8 HEAD` shows
  **8 added files (plus this report and one evidence file), 0 modified, 0 deleted.**

## 3. Files (all new)

```
ml/datasets/synthetic_render.py            shared scene -> raster / vector PDF / raster PDF renderer
ml/datasets/synthetic_ecg_report.py        12-lead ECG report generator + exact ground truth
ml/datasets/synthetic_ctmt_report.py       CTMT report generator + exact ground truth
backend/scripts/pdf_census.py              PHI-free read-only census CLI
ml/tests/test_synthetic_ecg_report.py      48 tests
ml/tests/test_synthetic_ctmt_report.py     22 tests
backend/tests/test_synthetic_fixtures_pdf.py  28 tests
backend/tests/test_pdf_census.py           17 tests
docs/PHASE11_STAGE_A_REPORT.md             this report
docs/phase11_evidence/stage_a_census_example_SYNTHETIC.json   example census output format (synthetic corpus)
```
Modified existing files: **none**.

## 4. What the fixtures provide

**ECG reports** (`make_report(...)`): layouts `3x4_rhythm`, `3x4`, `6x2`, `12x1`; paper `pink|gray|green|blue_on_blue`; any speed/gain; DPI 50–600;
optional calibration text / calibration pulse / grid / lead labels / column separators / fake PHI-like header lines; degradations (rotation with an exact
affine map to the truth, blur, noise, JPEG, contrast); defects (omitted leads, trace breaks, high-gain overlap with the overflow recorded); header text size.
Output: the image, a **vector PDF**, a **lossless raster PDF**, a **JPEG raster PDF**, and `truth` = reference samples per panel, panel geometry, true
calibration, what the page actually prints, and `trace_points_px()` (exact ground-truth trace pixels in the final image).
Calibration honesty is built in: with `print_calibration_text=False, calibration_pulse=False` the page reveals neither speed nor gain; the truth still
knows them, so Stage B can be scored on whether it correctly says **unknown** instead of guessing.

**CTMT reports** (`make_report(style=alpha|beta|gamma, ...)`): known summary fields and a 13-phase stage table, different labels/units (km/h vs mph), split vs
combined BP, combined cells, ruled vs shaded tables, one or two pages, explicit **missing / not-applicable** fields, number-like **distractors**
("Page 1/2", "Rev 03/11", "25 mm/s"), and per-field truth: printed text, unit, page, bounding box. **No clinical label of any kind is produced** (the older
generator's `ischemic_label` is never exposed; conclusion/ST strings are neutral placeholders that say they are synthetic).

**Census** (`python backend/scripts/pdf_census.py PATH... --out census.json [--classify] [--per-document] [--suppress-below K]`): reports, in aggregate,
vector vs raster pages, text-layer presence, effective image DPI / filters / colourspace, waveform-path candidates, lead-label counts, printed speed/gain
(allow-listed values only), page sizes, software family, and optionally the existing classifier's page types. Exit codes: 0 ok, 2 usage, 3 nothing readable.

## 5. Test results — NEW Phase 11 Stage A tests (kept separate from historical tests)

| Suite | Tests | Passed | Failed | Skipped |
|---|---|---|---|---|
| `ml/tests/test_synthetic_ecg_report.py` | 48 | 48 | 0 | 0 |
| `ml/tests/test_synthetic_ctmt_report.py` | 22 | 22 | 0 | 0 |
| `backend/tests/test_synthetic_fixtures_pdf.py` | 28 | 28 | 0 | 0 |
| `backend/tests/test_pdf_census.py` | 17 | 17 | 0 | 0 |
| **Stage A total** | **115** | **115** | **0** | **0** |

What they prove (synthetic only):
* Known signals satisfy Einthoven/Goldberger exactly; R-peaks and a requested ST shift are exactly where specified; seeds are deterministic.
* **Ground truth lands on the ink**: for every lead, in all layouts and paper styles, ≥ 98 % of exact trace positions fall on dark pixels in the raster
  render **and** in pdfium's render of the vector PDF; rotation affines map the truth onto the rotated trace (≥ 93 %); grid period, bold/fine contrast,
  calibration-pulse size (1 mV, 0.2 s), baseline-on-grid, time axis vs paper speed, omitted leads and trace breaks are all verified against pixels.
* CTMT: every present field's printed text is in the PDF text layer; missing fields print `--`/nothing; bounding boxes sit on real ink; no clinical label or
  diagnostic wording exists anywhere in the truth; styles differ as intended.
* Census: correct counts for every PDF flavour; **no file name, folder name, producer string, page text or fake PHI appears in any output or console text**;
  output is independent of file names/layout; input files are byte-, size- and mtime-identical afterwards and no file is created beside them; refuses output
  inside an input folder / over an input / over an existing file; directory symlinks are not followed; **no socket activity** (monkeypatched to fail) and no
  network imports in the module; deterministic; limits are reported.

**Historical Phase 8 tests (regression, run separately):** the complete backend suite on the Stage A tree, with a throw-away PostgreSQL 16 + Redis:
**370 passed, 0 failed, 0 skipped** (= the 325 Phase 8 tests + the 45 new Stage A backend tests; one earlier attempt was discarded because my sandbox's database had been recycled mid-run, and the suite was re-run in full). Existing non-database suites (packaging, readiness checker, PDF pipeline, ML contracts, security) were also run separately: 166 passed.
**Not re-run in this session** (nothing they cover was touched; zero existing files changed): the frontend suite (30), the ML/torch suite (180), the migration
matrix (21) and the browser E2E (21) from Phase 8. Lint: ruff safe-fixes applied to the new files; 23 cosmetic notes remain (`int(round(x))` etc.), non-blocking in CI.

## 6. Findings made while building Stage A (all MEASURED on synthetic data)

1. **Raster PDF pages must be read at native resolution, not re-rendered.** pdfium renders the test page one pixel taller than the embedded image and
   resamples it, so thin lines drift up to ~1 px. Extracting the embedded image object returns the **exact pixels** (lossless PDFs) or the JPEG-decoded pixels.
2. **Vector ECG PDFs are exactly recoverable in principle**: each lead trace is a single long path object (13 paths ≥ 200 segments on a 3×4+rhythm page, the
   longest > 4000 segments). If your PDFs are vector, Stage B can read the waveform without any image tracing.
3. **Existing classifier is conservative on raster ECG pages.** It OCRs at 110 DPI; on synthetic raster pages with ~9 pt header text it reads **0 confident
   words** and returns `uncertain` / review-required (it fails safe). With ≥ ~13 pt header text it returns `ecg`. At 200 DPI the pink grid reduces confident OCR
   words from 25 to 3. Whether real reports behave like this is unknown until the census / real data say so. (Locked in as a characterization test.)
4. **Colour is discarded before extraction** (pipeline renders grayscale) — relevant because grid-vs-trace separation is much easier in colour.
5. The census lead-label hint is a hint, not a classifier: CTMT pages mention `V1`/`V5` in "ST" columns, so the buckets `1-4` vs `9+` are what separate them.
6. Stage values from the older CTMT generator are rule-shaped, **not physiological over time** (e.g. heart rate rises through recovery). Fine for extraction
   tests; not realistic data.

## 7. Limitations — what Stage A does NOT establish

* Not real data: morphology is a crude template; vendors, layouts and fonts are invented; real reports will be messier (photos, perspective, stamps,
  handwriting, multi-page bundles, vendor-specific vector structure). Success on these fixtures is **not** real-world or clinical accuracy.
* Four ECG layouts only (no Cabrera, 6-lead, or 2.5 s + rhythm variants); no perspective distortion; no coloured-trace-on-coloured-background overlap beyond one style.
* CTMT bounding boxes on vector pages are approximate (PDF base-14 font metrics differ from the raster font); units conversion truth (mph→km/h) carries ±0.09 rounding.
* The census has been verified for privacy on synthetic corpora with deliberately identifying-looking names and metadata; real PDFs may contain unusual
  producer strings or structures. **Review the JSON before sharing it**, and treat `--classify` as slower (local OCR).
* Real-world ECG extraction validation: **NOT STARTED** (no real references).

## 8. How to run the census on your real pilot PDFs (locally, nothing leaves your machine)

```bash
cd backend && source <your venv>                       # needs pypdfium2; --classify also needs Tesseract + the app package
python scripts/pdf_census.py /path/to/pilot_pdfs --out /somewhere/else/census.json              # --out must be OUTSIDE the PDF folder
python scripts/pdf_census.py /path/to/pilot_pdfs --out /somewhere/else/census_cls.json --classify   # optional, slower
```
It never writes beside your PDFs, never overwrites without `--overwrite`, emits no names/paths/text/metadata, and needs no network. Share the JSON only if you
choose to; it would tell me whether your ECG traces are vector or raster, their DPI, which calibration values are printed, and how the classifier sees your pages.

## 9. Implications for Stage B (proposal — nothing started; waiting for your go-ahead)

* Per-page strategy by content mode: **vector** → read the path objects; **raster-only** → take the embedded image at native resolution (no re-render);
  keep re-render only for mixed pages.
* Grid/trace separation in **colour**, calibration from measured grid period (fine vs bold discriminated) combined with printed speed/gain; no defaults.
* Header/calibration OCR on a dedicated higher-resolution, grid-suppressed crop rather than the 110-DPI analysis render; add visual evidence (grid + long
  traces) so raster ECG pages are not left `uncertain` solely for lack of text.
* Evaluate against these fixtures per degradation condition with the metrics agreed in the audit; report synthetic and (later) real-world results separately.

## 10. Governance checklist for this stage

Clinical predictions: unchanged (`false`) · no model training · no clinical probability or label generated (asserted by tests) · no real patient data created or
used · no PDF sent anywhere · no database or migration change · no AWS/Terraform/Docker change · original PDFs untouched by every tool here (fixture writers refuse to overwrite;
the census is read-only) · every fixture page is stamped "SYNTHETIC TEST FIXTURE - NOT A REAL RECORD - NOT FOR CLINICAL USE".

## 11. Needed from you before Stage B

1. Approval to start **Stage B** (ECG extraction engine; no database change in it — schema work stays in Stage D under your migration safeguards).
2. Optional but valuable: the census JSON from your real pilot PDFs (or just the vector/raster split and DPI), and the ECG layouts / CTMT vendor names.
3. Confirmation about Phase 9/10 changes (see §2).
