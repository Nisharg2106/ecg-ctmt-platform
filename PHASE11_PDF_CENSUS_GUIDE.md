# Phase 11 — PHI-Free PDF Census & Feasibility Guide
**Tool:** `backend/scripts/pdf_census.py`  
**Execution Environment:** Windows PowerShell (.venv Python 3.11)  
**Safety Classification:** Strictly Read-Only, Local, PHI-Free Audit Utility

---

## 1. Tool Purpose & Safety Objectives

The PDF Census CLI was designed to inspect and quantify local collections of cardiac PDF reports (e.g., fewer than 100 historical scans) **without uploading files to cloud endpoints, without exposing Protected Health Information (PHI), and without risking source file modification**.

### 1.1 Mandatory Privacy Restrictions Enforced
1. **Zero External Data Transmission:** Operates 100% locally using bundled `pypdfium2` and optional local `pytesseract`. Zero network, API, or cloud telemetry calls.
2. **Zero PHI Logging:** Never prints, stores, or extracts:
   - Patient names, initials, or hospital identifiers.
   - Dates of birth (DOBs), ages, or gender markers.
   - Addresses, phone numbers, or clinical notes.
   - Raw extracted text or full OCR text lines.
3. **Pseudonymous Document Tokens:** Files are referred to solely by anonymous pseudonyms (e.g. `DOC-0001-98b26077`). Filesystem paths and filenames that might contain patient names are strictly excluded from output summaries and JSON reports.
4. **Sanitized Error Reporting:** System and parser exceptions are categorized into standardized, non-leaking codes (`EMPTY_FILE`, `NON_PDF_HEADER`, `PASSWORD_ENCRYPTED`, `MALFORMED_OR_CORRUPT`, `IO_READ_FAILURE`).
5. **Strictly Read-Only:** Opens files using read-only binary handles (`open(..., "rb")`). Never alters file contents, renames files, or updates timestamps.
6. **Overwrite Protection:** Aborts safely if a target JSON report already exists, preventing accidental data loss unless `--overwrite` is explicitly specified.

---

## 2. Dual-Path Evidence Architecture

PDF collections in clinical environments typically consist of two distinct types of documents:
1. **Born-Digital / Vector PDFs:** Generated directly by modern electronic medical systems. These contain an embedded text layer and vector path lines.
2. **Scanned / Raster-Only PDFs:** Scanned paper prints or legacy bitmap captures. These consist of high-resolution images (`FPDF_PAGEOBJ_IMAGE`) with zero embedded vector text.

To handle both types safely and conservatively without guessing, `pdf_census.py` implements a dual-path evidence pipeline:

```
[Input PDF Page]
       |
       v
Check Embedded Text Layer?
       |
  +----+----+
  |         |
[Yes]      [No]
  |         |
  |    Is --ocr enabled?
  |         |
  |    +----+----+
  |    |         |
  |  [Yes]      [No]
  |    |         |
  |  Local OCR   Conservative Hold:
  |  (In-Memory) 'insufficient_text_requires_ocr'
  |    |         |
  +----+         |
       |         v
       v    Do NOT invent classification!
Apply Pattern Rules:
- Likely ECG Pattern
- Likely CTMT Pattern
- Mixed / Other Pattern
```

### 2.1 Conservative Rule: Handling Image-Only PDFs Without OCR
If a PDF page is a pure raster image and `--ocr` is NOT enabled:
- The tool **does not guess or invent a classification**.
- The page is tallied under `insufficient_text_requires_ocr`.
- The feasibility category is marked as `technically_inspectable` (since the image is renderable, but text evidence is absent).
- The user is provided with an explicit tip: `Run with --ocr to evaluate raster image pages using local Tesseract OCR.`

---

## 3. Conservative Technical Feasibility Classifications

> [!IMPORTANT]
> **Technical Feasibility vs. Clinical Extraction Accuracy:**  
> Feasibility classifications assess PDF document structure, raster/vector objects, and dimensions only. **They DO NOT establish or guarantee numerical ECG extraction accuracy, CTMT measurement validity, or clinical diagnostic reliability.**

The tool assigns pages to one of four cautious technical feasibility tiers:

| Feasibility Category | Technical Criteria | Interpretation & Extraction Readiness |
| :--- | :--- | :--- |
| **`potentially_suitable`** | Valid PDF containing standard dimensions (Letter/A4/Landscape), non-corrupt raster/vector structure, and identifiable ECG or CTMT cues. | Structural elements appear intact. Potentially suitable for downstream research experimentation, subject to Stage B/C evaluation. |
| **`technically_inspectable`** | Valid, renderable PDF with accessible dimensions ($\ge 300\text{ pt}$), but lacking clear modality cues (e.g. image-only without OCR) or possessing non-standard formatting. | The document can be opened and rasterized, but requires manual inspection or specialized layout heuristics. |
| **`limited_quality`** | Extremely small page dimensions ($<300\text{ pt}$), low-resolution content, or zero detectable vector/text/image objects. | High risk of signal degradation or illegibility. Unlikely to yield reliable numerical signal data without enhancement. |
| **`unreadable_or_unsupported`** | File could not be opened: zero-byte file, missing `%PDF-` header, password encrypted, or corrupt binary stream. | Unusable. Must be remediated or re-exported from source scanner. |

---

## 4. CLI Usage & Flags

### 4.1 Command-Line Syntax
```powershell
.venv\Scripts\python backend/scripts/pdf_census.py <directory_path> [--ocr] [--json <output_json>] [--overwrite] [--verbose]
```

### 4.2 Argument Reference
- `input_dir` *(required)*: Path to the local directory containing PDF files to scan recursively.
- `--ocr` *(optional)*: Enable local offline Tesseract OCR for image-only pages lacking an embedded text layer. Operates 100% locally; zero text is logged or stored.
- `--json <path>` *(optional)*: Write aggregate, PHI-free statistics to a structured JSON file.
- `--overwrite` *(optional)*: Permit overwriting an existing JSON report file.
- `--verbose` *(optional)*: Print anonymous progress tokens during directory traversal (`DOC-XXXX`).

---

## 5. Example PowerShell Commands & Actual Output

### 5.1 Running Census with Local Offline OCR
```powershell
.venv\Scripts\python backend/scripts/pdf_census.py backend/tests/fixtures/phase11/generated --json test_artifacts/census_with_ocr.json --overwrite --ocr
```
**Output:**
```
==============================================================================
      PHI-FREE LOCAL PDF CENSUS & EXTRACTION FEASIBILITY REPORT      
==============================================================================
Total PDF Files Scanned:       2
Total Valid Inspectable PDFs:  2
Total Unreadable / Errored:    0
Total Document Pages Scanned:  2
------------------------------------------------------------------------------
PAGE OBJECT & STRUCTURAL ANALYSIS:
  - Pages with Raster Images:      2
  - Pages with Vector Paths:       0
  - Pages with Embedded Text:      0
  - Pure Raster Pages:             2
  - Pure Vector Pages:             0
  - Hybrid (Vector + Raster):      0
------------------------------------------------------------------------------
TEXT EXTRACTION & OCR SOURCE BREAKDOWN:
  - Pages with Embedded Text:      0
  - Pages via Local Offline OCR:   2
  - Insufficient Text (Needs OCR): 0
------------------------------------------------------------------------------
CONSERVATIVE TECHNICAL FEASIBILITY CLASSIFICATIONS:
  - Potentially Suitable:          2
  - Technically Inspectable:       0
  - Limited Quality / Unknown:     0
  - Unreadable or Unsupported:     0
------------------------------------------------------------------------------
ESTIMATED MODALITY PATTERNS (NON-CLINICAL CUES):
  - Likely Ecg Pattern              : 1
  - Likely Ctmt Pattern             : 1
  - Mixed Or Multi Phase Pattern    : 0
  - Insufficient Text Requires Ocr  : 0
  - Other Or Unrecognized Pattern   : 0
------------------------------------------------------------------------------
PAGE GEOMETRY DISTRIBUTION:
  - Standard Letter Portrait        : 0
  - Standard Letter Landscape       : 1
  - Standard A4 Portrait            : 0
  - Standard A4 Landscape           : 0
  - Wide Aspect Strip               : 0
  - Other Custom Dimension          : 1
==============================================================================
NOTE: NOTICE: Feasibility classifications reflect technical document inspectability and structural properties only. They DO NOT establish or guarantee numerical ECG extraction accuracy, CTMT measurement validity, or clinical diagnostic reliability.
==============================================================================
```

### 5.2 Running Census Without OCR (Conservative Holding Mode)
```powershell
.venv\Scripts\python backend/scripts/pdf_census.py backend/tests/fixtures/phase11/generated --json test_artifacts/census_without_ocr.json --overwrite
```
**Output:**
```
------------------------------------------------------------------------------
TEXT EXTRACTION & OCR SOURCE BREAKDOWN:
  - Pages with Embedded Text:      0
  - Pages via Local Offline OCR:   0
  - Insufficient Text (Needs OCR): 2
    [TIP] Run with --ocr to evaluate raster image pages using local Tesseract OCR.
------------------------------------------------------------------------------
ESTIMATED MODALITY PATTERNS (NON-CLINICAL CUES):
  - Likely Ecg Pattern              : 0
  - Likely Ctmt Pattern             : 0
  - Mixed Or Multi Phase Pattern    : 0
  - Insufficient Text Requires Ocr  : 2
  - Other Or Unrecognized Pattern   : 0
------------------------------------------------------------------------------
```

---

## 6. Automated Privacy & Safety Tests

The privacy guarantees of `pdf_census.py` are tested in `backend/tests/test_phase11_stage_a.py`:
- `test_known_synthetic_fixtures_classification_with_ocr`: Verifies that image-only synthetic ECG and CTMT fixtures are recognized accurately when local OCR is enabled.
- `test_image_only_without_ocr_is_held_as_insufficient_text`: Verifies that when OCR is disabled, image-only pages are held as `insufficient_text_requires_ocr` and never guessed.
- `test_born_digital_embedded_text_classification_without_ocr`: Verifies that vector PDFs with embedded text layers are classified immediately without requiring OCR.
- `test_unrecognized_document_handling_no_false_positives`: Verifies that non-medical text documents are never falsely flagged as ECG or CTMT.
- `test_read_only_guarantee_no_source_modification`: Asserts that source files have identical SHA-256 hashes and modification timestamps before and after execution.
- `test_strict_phi_privacy_no_filenames_or_identifiers_stored`: Tests an intentionally PHI-simulated filename (`DOE_JOHN_MRN12345678_19800101.pdf`) and verifies that zero patient names, MRNs, or filename substrings appear in the generated JSON or console output.
- `test_overwrite_protection_cli_behavior`: Asserts that attempting to overwrite an existing JSON file without `--overwrite` exits with code 1 and leaves the file untouched.
