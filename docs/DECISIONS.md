# LedgerLens — Decision Log

**Created:** 28 December 2026
**Last updated:** 29 December 2026 (Phase 1E security, privacy and data lifecycle hardening)
**Owner:** Project team (3 students, Parul University)
**Status:** Phases 1A–1E hardening completed on top of the Phase 2B/3/4 backend (`0.3.0`) and frontend (`0.4.0`). Native PDF extraction, three-way reconciliation, PDF evidence viewer, ReportLab PDF reports, job recovery/concurrency protection, browser verification, and local security/data-lifecycle controls are implemented. OCR remains unintegrated in the backend.

This file records the project decisions, the reason for each decision, and the
remaining open matters. `docs/PROJECT_BRIEF.md` holds the full agreed
specification. If this file and the brief disagree, tell the project owner and
fix both.

**How to read this file:**
- **CONFIRMED** = decided by the project owner. Do not change without a new instruction.
- **MEASURED** = an observed result from a test on this development machine.
- **UNRESOLVED** = still needs an owner answer.

> All dataset and OCR results in this file are measurements on **synthetic data**
> built by this project. They are not real-world accuracy claims.

---

## 1. Product and engineering decisions (28 December 2026, CONFIRMED)

| # | Area | Decision | Reason |
|---|---|---|---|
| 1 | On-screen results | Reconciliation results are shown on screen (P0) and are also exported as a PDF report. | The demo and the user workflow need results in the app, not only in a downloaded file. |
| 2 | Document deletion | The user can delete an uploaded document and the application-managed data linked to it (P0). The UI shows a confirmation step. Do not claim forensic or guaranteed permanent erasure. | Users need a simple way to remove a wrong or unwanted upload. A local delete cannot promise forensic erasure, so we do not claim it. |
| 3 | Confidence | Never invent numeric confidence scores. Preserve a genuine score when an extractor gives one. Otherwise store NULL. Use separate validation and review flags for suspicious or incomplete extraction. Do not label native PDF extraction as statistically high-confidence. | Invented scores look scientific but have no basis. Native text extraction does not produce a statistical confidence value, so we do not create one. |
| 4 | Duplicate invoices (P0) | Check invoices already stored in the local database. Primary indicators: supplier identifier and normalized invoice number. Supporting evidence: invoice date and total amount. Treat a duplicate as a potential alert that needs human review. P1: advanced content similarity and rescanned-document matching. | Duplicate billing is a real risk, and stored invoice headers give a deterministic check without extra tables or cloud services. A match is only a reason to look, not proof of wrongdoing. |
| 5 | Human review | Mark a finding as reviewed and record a reason. Classify the outcome as a false positive or an accepted exception. Keep the original finding and the full review history. Do not approve invoices or payments automatically. Do not treat an accepted exception as proof of fraud or compliance. | Review must be traceable and reversible in meaning. The system flags; a person decides. Recorded decisions are not legal findings. |
| 6 | Naming | LedgerLens stays the temporary working title. Keep the display name in one configurable place. Do not hardcode it across the codebase. | The team may need to rename the project without a wide search-and-replace. |
| 7 | Database and API naming | Use `findings` as the database table name and API resource name. Use `/api/findings/{id}` for review operations. | One name everywhere avoids confusion between the database, API and UI. |
| 8 | Dataset and testing | Start with 30 synthetic transaction sets. Target 50–100 sets if time permits. Reserve about 30% as held-out test data. Identify every test result as a measurement on synthetic data. | 30 sets cover all needed scenarios in the time available. A held-out split reduces tuning on the same data. Synthetic results must not be presented as real-world accuracy. |
| 9 | Required disclaimer | Use this exact text in the application and in every report: "LedgerLens identifies potential inconsistencies in business documents. All findings require human verification. The system does not determine fraud, approve payments, or guarantee the correctness of extracted information." Do not claim GST compliance. | The wording sets the limits of what the product does and does not do. The product checks arithmetic and formats, not GST law. |

### Earlier confirmed decisions still in force

Recorded in `docs/PROJECT_BRIEF.md` Section 18: React + TypeScript + Vite, Python 3.11 + FastAPI, SQLite + SQLAlchemy, PyMuPDF native text first, deterministic unit-tested rules with Python `Decimal`, ruleset `v1`, tolerance zero, INR only, English only, no login, actor "Local user", ReportLab reports, offline operation, no cloud services, no telemetry, no CDN assets, no LLM in the MVP. The only approved privacy claim is: "Your documents never leave your computer."

---

## 2. Phase 1 sample dataset decisions (28 December 2026)

| Topic | Decision |
|---|---|
| Generator | `tools/generate_samples.py` using ReportLab; shared exact arithmetic in `tools/sample_calc.py`. |
| Determinism | Fixed seed `20270128`. Same seed gives identical spec, PDF and ground-truth bytes. A different seed changes business data but keeps the same plan and shape. |
| Re-run safety | Before writing, the generator compares existing spec files with the deterministic plan. If any differ (or stray `txn_*.json` files exist), it stops with an error unless `--force` is given. Generated PDF and ground-truth files are replaced only by the generator itself. |
| Transaction sets | 30 sets (`TXN-0001` to `TXN-0030`). Each set has one PO, one GRN and one supplier Tax Invoice, except the two `missing_document` sets. |
| Primary PDFs | 88 PDFs are generated: 28 sets × 3 + 2 sets × 2. The original plan says 90 documents when every set has all three; the two intentionally missing documents reduce the real count to 88. |
| Templates | Three distinct layouts (A, B, C) rotated across PO, GRN and invoice. Each document type uses each template about 10 times across the plan. Layouts differ in field labels, table column order, party block placement, header/footer style, and page furniture. GRN and invoice row order is shuffled deterministically; the `row_order_different` sets reverse it. |
| Document marks | Every PDF shows "SAMPLE" and "DEMO DATA" in the body and footer, plus a diagonal watermark and the line "not a real business record". |
| Identities | Fictional buyer and supplier names with "Demo", "Sample" or "Test" in the name. Fictional PANs and GSTINs in valid format with a valid checksum, used only for format checks. No live GSTIN verification. |
| Dates and money | Indian date format `DD-MM-YYYY` in documents, ISO date in specs. INR only. 18% GST split as CGST 9% + SGST 9% for intra-state supply or IGST 18% for inter-state supply. |
| Arithmetic | Python `Decimal` only, rounded half up to paise at line amount, line tax, and totals level. Floats are rejected by the shared helpers. Never SQLite REAL. |
| Row-order rule | PO rows stay in canonical product order. GRN and invoice rows are shuffled for normal sets and reversed for `row_order_different`. Ground truth records the real row index for each product. |
| Ground truth location | `samples/specs/txn_NNNN.json` (input spec), `samples/ground_truth/txn_NNNN.json` (expected results), `samples/specs/distribution.json` (counts and plan). |
| Dataset split | Fixed held-out test sets: every third set, `TXN-0003, 0006, 0009, 0012, 0015, 0018, 0021, 0024, 0027` = 9 of 30 (30%). The remaining 21 sets are marked `train`. |
| Generated files in Git | Generated PDFs, specs, ground truth, databases, virtual environments and OCR models are ignored by `.gitignore`. |

### Scenario distribution (30 sets)

| Scenario | Sets | Variants / notes |
|---|---|---|
| clean_match | 6 | Financially clean; no findings; status `Matched`. |
| quantity_over_received | 3 | Invoice quantity exceeds GRN accepted quantity; invoice quantity equals PO ordered quantity. Rule `quantity_exceeds_received`. |
| quantity_over_ordered | 2 | GRN accepted and invoice quantity both exceed PO ordered quantity (receipt matches invoice). Rule `quantity_exceeds_ordered`. |
| unit_price_mismatch | 3 | Invoice unit price is 8% higher than the PO price, rounded to the nearest rupee, minimum Rs 2. Rule `unit_price_mismatch`. |
| missing_line_item | 2 | Last PO/GRN line is absent from the invoice. Rule `missing_invoice_line`. |
| extra_invoice_line | 2 | Invoice has one extra line with no PO/GRN line. Rule `extra_invoice_line`. |
| description_variation | 2 | Invoice line 0 has no SKU and uses the alternative product wording; fuzzy description match expected; status `Matched`. |
| row_order_different | 2 | GRN and invoice lines are reversed compared with the PO; status `Matched`. |
| arithmetic_total_error | 2 | `TXN-0023` (+Rs 750.00) and `TXN-0024` (+Rs 500.00): invoice stated total is above the recomputed total. Rule `invoice_total_arithmetic_error`. |
| duplicate_invoice | 2 | Pair `TXN-0025` (original, clean, `Matched`) and `TXN-0026` (potential duplicate, `Needs review`). Same supplier, invoice number, date, lines and total; different PO and GRN numbers. Rule `potential_duplicate_invoice`. |
| missing_document | 2 | `TXN-0027` has no GRN; `TXN-0028` has no invoice. Only two PDFs exist. Rule `missing_document`; status `Incomplete`. |
| incompatible_units | 2 | Invoice line 0 uses a different, incompatible unit (`BOX`, `SET` or `NOS`). Rule `incompatible_units`; status `Needs review`. |

### Rule IDs, statuses and amount conventions in ground truth

| Scenario | Expected rules | Expected status |
|---|---|---|
| clean_match, description_variation, row_order_different, duplicate original | none | `Matched` |
| quantity_over_received | `quantity_exceeds_received` | `Discrepancy` |
| quantity_over_ordered | `quantity_exceeds_ordered` | `Discrepancy` |
| unit_price_mismatch | `unit_price_mismatch` | `Discrepancy` |
| missing_line_item | `missing_invoice_line` | `Discrepancy` |
| extra_invoice_line | `extra_invoice_line` | `Discrepancy` |
| arithmetic_total_error | `invoice_total_arithmetic_error` | `Discrepancy` |
| duplicate_invoice copy | `potential_duplicate_invoice` | `Needs review` |
| incompatible_units | `incompatible_units` | `Needs review` |
| missing_document | `missing_document` | `Incomplete` |

Potentially affected amounts:
- Quantity over received or over ordered: excess units × PO unit price (taxable value).
- Unit price mismatch: price difference per unit × invoiced quantity (taxable value).
- Extra invoice line: the line taxable amount.
- Invoice total arithmetic error: stated total − recomputed total.
- Missing invoice line, incompatible units, duplicate alert, missing document: no amount (`null`). No billed exposure exists for a missing line; incompatible units need review before any amount; duplicate and missing-document alerts are not money claims.
- The two quantity faults are built so that only one quantity finding triggers per line. Overlap handling still needs a rule test in Phase 2.

### Intentional arithmetic faults and the consistency checker

- `TXN-0023` and `TXN-0024` carry a declared invoice total fault in the spec (`totals_fault`) and in ground truth (`injected_faults` and `expected_findings`).
- `tools/check_consistency.py` recomputes every document's line amounts, taxes and totals from the spec with `Decimal`.
- A stated total that differs from the recomputed total is a **DEFECT** unless the spec declares the fault. Declared faults are verified (difference, stated value, finding amount) and reported as **INTENTIONAL**, not as defects and never repaired silently.
- The checker also validates: spec plan and scenario counts, presence rules, date order, PO/GRN/invoice references, fictional GSTIN format and checksum, unique document numbers (except the declared duplicate pair), ground-truth header fields and line items, line-match row indices, finding rules and amounts, no float values in specs or ground truth, PDF existence, one page per PDF, selectable text, SAMPLE/DEMO DATA marks, document numbers, party names, descriptions, SKUs and formatted totals in the PDF text.

### Phase 1 verification results (measured on this machine, synthetic data)

- Commands: `.venv/Scripts/python.exe tools/generate_samples.py`, `.venv/Scripts/python.exe tools/check_consistency.py`, `.venv/Scripts/python.exe -m pytest tests -q`.
- Generated: 30 specs, 30 ground-truth files, 88 PDFs, 1 distribution file. Dataset split: 21 train / 9 held-out test.
- Consistency checker: 30 specs, 88 PDFs, 30 ground-truth files checked; 2 intentional arithmetic faults verified (`TXN-0023`, `TXN-0024`); **no defects**.
- Automated tests: **20 passed, 0 failed**.
- Three PDF layouts were rendered to images and checked by eye on 28 December 2026: no text overlap, totals visible, SAMPLE/DEMO DATA marks prominent.
- These are generator and checker correctness results, not extraction accuracy.

---

## 3. OCR feasibility investigation (Part D, 28 December 2026)

### 3.1 Test setup

| Item | Value |
|---|---|
| Machine | Windows AMD64, Ryzen 5 5600H (12 logical CPUs), 8 GB RAM (7.34 GB visible), Python 3.11.9 |
| Isolation | Separate virtual environment `.venv-ocr` (not committed). No package installed globally or in the system Python. |
| Probe tool | `tools/ocr_probe.py` (investigation helper, not an application module). |
| Probe pages (5) | `txn_0001_invoice` (Template A, clean invoice, CGST/SGST), `txn_0002_po` (Template C), `txn_0003_grn` (Template B), `txn_0015_invoice` (Template C, missing-line scenario), `txn_0012_po` (Template A, price-mismatch scenario). |
| Scan simulation | PDF page rendered at 150 DPI (1241 × 1754 px), rotated 0.6°, saved as JPEG quality 70. |
| Measurement | `RapidOCR()` default settings; engine construction timed once; each page timed with `time.perf_counter()`. |
| Quality check | 92 expected key values (document number, supplier and buyer name and GSTIN, stated total, taxable subtotal, line SKUs, descriptions and line amounts) checked for presence in the OCR text after removing whitespace. Mean recognition score is RapidOCR's own item score. |

### 3.2 Engine comparison

| Engine | Install footprint | CPU compatibility | Install requirements | Offline models | Time per page | Observed quality | Status |
|---|---|---|---|---|---|---|---|
| RapidOCR (`rapidocr_onnxruntime` 1.4.4, `onnxruntime` 1.32.0) | 310 MB for the whole `.venv-ocr` folder: `cv2` 127 MB, `onnxruntime` 54 MB, `numpy` 37 MB, `rapidocr_onnxruntime` 16 MB, `shapely` about 7 MB, other packages the rest. | Worked on this Windows AMD64 CPU with CPU-only onnxruntime. | `pip install rapidocr_onnxruntime` into an isolated venv. Python 3.11. No system binary and no admin rights needed. | Models are bundled in the wheel: `ch_PP-OCRv4_det_infer.onnx` 4.6 MB, `ch_PP-OCRv4_rec_infer.onnx` 11 MB, `ch_ppocr_mobile_v2.0_cls_infer.onnx` 572 KB. Probe run showed no download step. Not yet tested with Wi-Fi off. | Init 0.459 s. Pages: 7.507, 6.160, 6.095, 5.686, 5.230 s. Median 6.095 s, mean 6.136 s. | 92 of 92 checked key values found (after ignoring spaces). Mean engine score 0.9726–0.9800. Observed defects: missing spaces between words in many items (for example `TAXINVOICE`, `CauveryDemoHardwareDistributors`, `GateValve1inch`); OCR item order differs from visual reading order on Template A invoice (space-removed text similarity 0.0841 on that page against 0.6663–0.7678 on the others); rotated watermark text is also detected. | **Tested (MEASURED)** |
| Tesseract | Not measured. | Not tested. | **Not installed.** It needs a separate system-wide binary installer with admin rights (for example the UB Mannheim Windows build) plus language data. `pytesseract` alone is only a wrapper. Not installed because the task says to report a system-wide requirement first. | Not tested. | Not tested. | Not tested. | **NOT TESTED** |
| PaddleOCR | Not measured. | Not tested. | Not installed. Requires the PaddlePaddle framework in addition to PaddleOCR. | Not tested. | Not tested. | Not tested. | **NOT TESTED** — not attempted because its expected install and memory overhead on an 8 GB laptop are not justified for a bonus feature. No numbers were measured, so none are reported. |

### 3.3 Observed RapidOCR details

Per-page results (synthetic scanned pages):

| Page | Template | Time (s) | Text items | Mean engine score | Key-value checks | Space-removed similarity to native text |
|---|---|---|---|---|---|---|
| txn_0001_invoice | A | 7.507 | 65 | 0.9778 | 19/19 | 0.0841 |
| txn_0002_po | C | 6.160 | 56 | 0.9797 | 19/19 | 0.7329 |
| txn_0003_grn | B | 6.095 | 73 | 0.9730 | 19/19 | 0.6663 |
| txn_0015_invoice | C | 5.686 | 54 | 0.9726 | 16/16 | 0.7678 |
| txn_0012_po | A | 5.230 | 57 | 0.9800 | 19/19 | 0.7039 |

Notes:
- "Missing spaces" is a real output defect. It did not hide any checked value once whitespace was ignored, but it means the OCR path must rebuild words and table rows from box positions, not from spaces in the text string.
- The low similarity score on `txn_0001_invoice` comes from different item order, not from missing words. Whole-text similarity is therefore not used as the accuracy measure.
- Mean engine scores are RapidOCR's own recognition scores on synthetic clean-ish renders. They are not an accuracy guarantee and are not stored as extraction confidence unless the OCR engine really supplies them.
- The test used light rotation and JPEG compression only. It did not test blur, heavy noise, folds, stamps, handwriting or real scanner output.

### 3.4 Phase 3.2 integration decision (CONFIRMED, 30 December 2026)

1. **Engine selected:** **RapidOCR** (`rapidocr-onnxruntime==1.4.4`, **Apache-2.0**, CPU-only `onnxruntime==1.32.0`, 15.44 MB bundled PP-OCRv4 ONNX models). Tesseract is not installed on Windows (requires a system-wide binary installer with admin rights); PaddleOCR requires the full PaddlePaddle framework and is not justified on an 8 GB RAM laptop.
2. **Isolation architecture:** Implemented as an isolated local subprocess adapter ([`backend/app/services/extract/ocr.py`](../backend/app/services/extract/ocr.py) + standalone [`backend/app/services/extract/ocr_worker.py`](../backend/app/services/extract/ocr_worker.py)) running inside the optional separate `.venv-ocr` environment (~298.5 MB on disk).
   - Native PDF text extraction always runs first; pure native PDFs never invoke OCR.
   - Mixed PDFs preserve native pages verbatim and run OCR only on low-text pages (`< 20` non-whitespace chars), storing `extraction_method = "mixed"`.
   - PNG/JPEG uploads run OCR in a virtual A4-width space (~595 pt) for layout extraction, then scale stored evidence bboxes back to exact original image pixels (with JPEG EXIF orientation handling).
   - Peak worker memory is reclaimed by the OS on subprocess exit; `tempfile.TemporaryDirectory` guarantees temp-file cleanup.
3. **Re-measured benchmark on this machine (synthetic 150 DPI, 0.6° skew, JPEG q70/q80):**
   - `tools/ocr_probe.py` (5 pages): init `0.265 s`, pages `5.887 / 3.966 / 4.394 / 4.254 / 3.640 s`, **median `4.254 s/page`**, mean `4.428 s/page`, **92/92** exact key-value checks (ignoring whitespace).
   - Cold-start vs warm page (single worker): init `0.258 s`, page 1 `6.607 s`, page 2 `3.672 s`, peak process-tree RSS **`498.6 MB`**.
   - Rotation checks (`txn_0001_invoice`): `rot90` (`7.898 s`, 63 items, mean score `0.9539`), `rot180` (`8.500 s`, 64 items, mean score `0.9725`), `skew25` (`7.291 s`, 64 items, mean score `0.9757`) — all detected `TAX` + `INV`.
   - No download step or external network access occurred; all models are bundled inside `rapidocr_onnxruntime`.
4. **Confidence and review policy:** Genuine RapidOCR scores are stored per field and line item (`method = "ocr"`). Native extraction stays `confidence = NULL`. Items scoring below `ocr_low_confidence_threshold` (default `0.85`) or missing valid bboxes are flagged (`low_ocr_confidence` / `ocr_evidence_unmapped`) and marked `needs_review = True`. OCR recognition scores are never presented as business-value accuracy probabilities.
5. **Failure semantics:** Missing `.venv-ocr` or `LEDGERLENS_OCR_ENABLED=false` returns `extraction_status = "requires_ocr"`. Worker timeouts, crashes, or blank OCR results (0 readable chars) return `extraction_status = "failed"` with `needs_ocr = True` and non-technical messages (no paths or tracebacks) — never silent empty success.
6. **Limitation:** Results are measured on synthetic scanned pages only, not real-world scans with blur, stamps, folds, or handwriting.

Raw probe files were written to a temporary folder outside the repository and were not committed. Re-run `tools/ocr_probe.py` to reproduce the probe numbers.

---

## 4. Phase 2A backend foundation decisions (28 December 2026)

### 4.1 Local-first and scope

- Backend only: no frontend build, no reconciliation engine, no OCR, no embeddings, no PDF report, no authentication, no telemetry, no cloud calls, no CDN assets. The only network address used is `127.0.0.1`.
- `LedgerLens` and the required disclaimer live in one place: `backend/app/config.py` (`DISCLAIMER`, `Settings.app_name`).
- Backend dependencies are pinned in `backend/requirements.txt`, separate from `tools/requirements.txt`. They are installed in a separate `.venv-backend` environment (ignored by `.gitignore`).
- The future React production build can be served by FastAPI if `frontend/dist/index.html` exists. API routes are registered first so `/api/*` is never shadowed. No frontend files were created.
- Every result in this phase is a measurement on this project's synthetic data. It is not a real-world accuracy claim.

### 4.2 Database schema decisions

SQLite with SQLAlchemy 2.1.10. Foreign-key enforcement is switched on with `PRAGMA foreign_keys=ON` for every connection. Tables are created by `init_db()` at start; no migration tool is used in Phase 2A.

| Table | Key design decisions |
|---|---|
| `transactions` | `status` holds the **reconciliation** status (`Matched`, `Discrepancy`, `Needs review`, `Incomplete`), default `Incomplete`. `tolerance_settings` JSON. One transaction can link several documents, so one PO can later have several GRNs and invoices. |
| `documents` | Integer primary key. `transaction_id` nullable FK (`ON DELETE SET NULL`). `file_hash` indexed. `storage_key` unique random file name. Processing state is `status` (separate vocabulary from reconciliation status). Extraction state is `extraction_status` (`not_started`, `extracted`, `requires_ocr`, `failed`), plus `needs_ocr`, `error_message`, `extractor_version`, `extraction_method`, `extraction_warnings`, and original `raw_text`. Classification keeps `predicted_document_type`, effective `document_type`, `corrected_document_type`, `doc_type_source` (`predicted`/`user`), `classification_method`, `classification_evidence` JSON. `supplier_identifier`, `document_number` and `document_number_norm` are filled after extraction for the future duplicate-invoice lookup, with a composite index `ix_documents_duplicate_lookup` (`document_type`, `supplier_identifier`, `document_number_norm`). No separate duplicate table was added. |
| `extracted_fields` | `document_id` FK (`ON DELETE CASCADE`). Separate `raw_value`, `normalised_value`, `corrected_value`. Provenance: `page`, `bbox` JSON `[x0, y0, x1, y1]`, `source_text`, `method` (`native` here). `confidence` is always NULL for native extraction (never invented). Separate `validation_flags` JSON and `needs_review` flag. `corrected_by`, `corrected_at`. Unique (`document_id`, `field_name`). |
| `line_items` | `document_id` FK (`ON DELETE CASCADE`). One row per printed line with `row_index` and unique (`document_id`, `row_index`). Every field keeps raw, normalised and corrected columns (`sku`, `description`, `unit`, `quantity`, `ordered_qty`, `received_qty`, `accepted_qty`, `rejected_qty`, `unit_price`, `tax_rate`, `line_amount`). `page`, `bbox`, `method`, `confidence` NULL, `validation_flags`, `needs_review`, `corrected_by`, `corrected_at`. |
| `reconciliation_runs` | `transaction_id` FK (`ON DELETE CASCADE`). `ruleset_version`, `extractor_version`, `status`, timestamps. No run behaviour yet. |
| `item_matches` | `run_id` FK (`ON DELETE CASCADE`). `po_line_id`, `grn_line_id`, `invoice_line_id` nullable FKs to `line_items` with `ON DELETE SET NULL`, so deleting a document keeps old runs readable but clears the deleted line reference. `method`, `status`, and `score` stored as a decimal string (not SQLite REAL). |
| `findings` | Confirmed name, never `discrepancies`. `run_id` FK (`ON DELETE CASCADE`). `category`, `rule_id`, `wording_key`, `line_refs` JSON, `compared_values` JSON, `potentially_affected_amount` decimal string or NULL, `evidence` JSON, review status/decision/reason/time/by. Review fields never overwrite the original finding values. |
| `audit_logs` | `entity`, `entity_id`, `action`, `before_value` JSON, `after_value` JSON, `actor` default `Local user`, `reason`, `timestamp`. Index (`entity`, `entity_id`). |
| `jobs` | `job_type`, `target_type`, `target_id`, `state` (`queued`/`running`/`completed`/`failed`), `attempts`, `last_error`, timestamps. Composite index (`target_type`, `target_id`, `state`) supports duplicate-job prevention. |

Money rule: every financial value is stored as a decimal string (rounded half up to paise where a value is normalised) and never in a SQLite REAL column. Python helpers in `backend/app/utils/money.py` reject binary floats. Datetimes are stored in UTC (`DateTime(timezone=True)`); SQLite returns naive values, which is acceptable for this local app. JSON columns hold JSON text through SQLAlchemy `JSON`.

### 4.3 Upload validation defaults and reasons

| Setting | Default | Reason |
|---|---|---|
| Max upload size | **10 MiB** (`LEDGERLENS_MAX_UPLOAD_BYTES` override) | Synthetic PDFs are about 3–5 KB. 10 MiB accepts reasonable scanned images with a simple in-memory read. The file is read in 1 MiB chunks and rejected as soon as the limit is crossed (HTTP 413). |
| Max PDF pages | **20** (`LEDGERLENS_MAX_PDF_PAGES` override) | Synthetic documents have 1 page; real PO/GRN/invoice bundles are short. 20 pages protects the 8 GB CPU-only laptop from very large files. |
| Allowed extensions | `.pdf`, `.png`, `.jpg`, `.jpeg` | Confirmed MVP allow-list. |
| Data folders | `data/app.db`, `data/uploads/`, `data/pages/` (`LEDGERLENS_DATA_DIR` override) | Private local storage, never served directly. The uploads folder is not mounted as static content. |
| Internal file name | `secrets.token_hex(16)` + canonical extension (32 hex characters) | Random name, no user-controlled path. Original filename is display-only metadata, reduced to its base name (max 255 chars). |

Validation order: filename present → extension allow-list → empty file → size limit → real file signature (`%PDF-`, PNG 8-byte signature, JPEG `FF D8 FF`) → extension must match signature → structural check. PDFs are opened with PyMuPDF; encrypted, empty, corrupt, or over-page-limit PDFs are rejected. PNG checks the IHDR chunk, non-zero size and IEND chunk. JPEG checks marker structure, frame size and end marker. Browser MIME type is ignored. Errors return `{"error": {"code", "message"}}` with no stack trace and no path. Generic multipart-level errors (for example an empty filename) are rejected by FastAPI before the route with HTTP 422.

### 4.4 Classification, extraction and provenance

- Classification is keyword-weighted (`backend/app/services/classify.py`), with no ML. It stores `predicted_document_type`, method `keyword`, and the matched evidence keywords. The user can correct the type with `PATCH /api/documents/{id}`; the original prediction stays, `doc_type_source` becomes `user`, and an audit row is written. Processing never overwrites a user-corrected type.
- Native extraction uses PyMuPDF (`get_text("text")` and `get_text("words")`) and stores the page number and `[x0, y0, x1, y1]` bbox for every field and line row. The original page text is stored in `documents.raw_text` with form-feed page separators. Method is `native`. Confidence is NULL.
- A PDF with fewer than 20 non-whitespace native characters is **not** treated as an empty successful extraction. It is marked `extraction_status = requires_ocr`, `needs_ocr = true`, processing status `failed`, with a clear message that OCR or manual handling is required. Image uploads behave the same way when processed because OCR is out of scope in Phase 2A.
- Field extraction (`services/extract/fields.py`) uses per-document-type label maps for the twelve synthetic label variants (templates A/B/C), party-block geometry for supplier/buyer name, GSTIN and buyer state (used as invoice place of supply), and the totals box for subtotal, CGST/SGST/IGST and stated total. It records `value_not_available` when the PDF says "Not available" (for example a missing GRN reference), keeping the raw text and setting the normalised value to NULL.
- Table extraction (`services/extract/tables.py`) recognises the three synthetic table header layouts, maps columns by known widths and field keys, assigns words by x-coordinate, groups rows by y-coordinate, and stops at the totals box. A new layout is added as one LAYOUTS entry. Unrecognised layouts return header fields where possible, empty line items, and the warning `line_items_not_found`.
- Extractor version string: `native-pdf-v1`.
- Reprocessing replaces extracted rows and clears earlier corrections. This is a known Phase 2A limitation; preserving corrections across reprocessing is deferred.

### 4.5 API route choices

| Route | Choice |
|---|---|
| `GET /api/health` | Returns app name, version, database status, exact disclaimer and privacy claim. |
| `POST /api/documents/upload` | Multipart field `file`. Returns 201 with document metadata: id, hash, type, processing status. Does not start processing automatically. |
| `GET /api/documents` | Wrapped paginated list: `{items, total, limit, offset}` with `limit` 1–200 (default 50). |
| `GET /api/documents/{id}` | Metadata, processing status and reconciliation status (NULL when not linked to a transaction). No storage key or path. |
| `PATCH /api/documents/{id}` | Added to support the required manual document-type correction, since no route was listed for it. Body `{document_type, reason?}`. |
| `POST /api/documents/{id}/process` | Creates a queued job and schedules a BackgroundTask; returns 202 and the job. If an active (`queued`/`running`) job exists for the document, returns that job instead and does not schedule a second one. A new job is allowed after a terminal state (retry path). |
| `GET /api/documents/{id}/extraction` | Returns document type, statuses, extractor version, warnings, header fields and line items with provenance. |
| `PATCH /api/documents/{id}/extraction` | Body `{fields: [{field_name, corrected_value}], line_items: [{id, ...}], reason?}`. Stores user corrections only in `*_corrected` columns; raw and normalised values never change. Each change writes an audit row. `null` or an empty value clears a correction. Invalid numeric corrections return 422; unknown field or line ids return 404. |
| `DELETE /api/documents/{id}` | Requires `confirm=true` (query parameter; optional `reason`). Returns 204. Without confirmation returns 400 `confirmation_required`. |
| `GET /api/jobs/{id}` | Returns job state, attempts, error, plus separate `processing_status` (document) and `reconciliation_status` (linked transaction, or NULL). |

### 4.6 Deletion behaviour

With confirmation, deletion removes: the stored original file, derived page images folder `data/pages/<storage-key-stem>/`, extracted fields and line items (DB cascade), jobs for that document, and earlier audit rows for that document, its extracted fields and its line items (because those audit rows can contain extracted content). It then writes one `document_deleted` audit row with non-sensitive metadata only: document type, media type, size, page count, and counts of removed fields and line items. `transaction_id` on documents is not applicable after deletion; `item_matches` line references become NULL through `ON DELETE SET NULL`; runs and transactions stay. A missing stored file is handled gracefully. No forensic-erasure claim is made.

### 4.7 Phase 2A verification results (measured on this machine, synthetic data)

- `.venv-backend/Scripts/python.exe -m pytest backend/tests -q` (run from `backend/`): **39 passed, 0 failed**, 1 third-party deprecation warning (`httpx` with Starlette TestClient).
- `.venv/Scripts/python.exe -m pytest tests -q`: **20 passed, 0 failed** (Phase 1 tests still pass).
- `.venv/Scripts/python.exe tools/check_consistency.py`: exit 0, no defects, 2 intentional faults verified.
- `compileall` for `backend/app`, `tools` and `tests`: exit 0.
- Native extraction and classification were checked against all 30 ground-truth files and all 88 sample PDFs: 88/88 classified correctly; header fields, totals and line items matched ground truth for all 88 documents (including row order and all three templates × three document types).
- Live server smoke test on `127.0.0.1:8765` with a temporary data folder: `GET /api/health` 200; upload of `txn_0001_po.pdf` 201; process 202; job completed; extraction returned 12 fields and 4 line items, method `native`, first field confidence NULL.
- Test artefacts were never written to the original `samples/` files; tests use temporary SQLite databases and temporary storage folders.

### 4.8 Known Phase 2A limitations

- No OCR: PNG/JPEG uploads and PDFs with no native text are marked `requires_ocr`; there is no manual extraction-entry UI/API yet.
- Only page 1 is used for field/table extraction. Multi-page PDFs are accepted up to the page limit.
- Layout support covers the three synthetic templates. Other layouts get label-based fields where labels match and a `line_items_not_found` warning.
- No reconciliation engine, transaction API, findings API, duplicate lookup, report export, file/pages serving routes or frontend yet. Schema tables exist for later phases.
- Reprocessing clears earlier corrections.
- No authentication (confirmed single-user local design). CORS is not configured because the frontend will be served from the same localhost origin.

Phase 2B fixes two of these limitations: multi-page native extraction and correction-preserving reprocessing (Section 5.1). The rest stay open for later phases.

---

## 5. Phase 2B matching, rules and review decisions (29 December 2026)

### 5.1 Scope, module boundaries and Phase 2A fixes

- Backend only. No frontend, no OCR, no embeddings, no cloud calls, no telemetry. Still local-first and CPU-only. `rapidfuzz==4.0.1` (description similarity) and `reportlab==5.2.0` (in-memory multi-page PDF fixtures for tests only) were added to `backend/requirements.txt`. Backend version is `0.3.0`.
- Pure deterministic engines: `backend/app/services/matching.py` (line matching), `backend/app/services/rules/` (ruleset `v1`: `models`, `wording`, `engine`) and `backend/app/services/duplicates.py`. No database access inside the engines. No LLM decides any result.
- Persistence and API glue: `backend/app/services/reconcile.py` (stores each run), `transactions.py`, `results.py`; routes in `backend/app/api/transactions.py` and `backend/app/api/findings.py`; schemas in `backend/app/schemas/transaction.py` and `reconciliation.py`.
- Ruleset version `v1`, default tolerances `quantity_tolerance = 0` and `price_tolerance = 0`, INR only, English only, actor "Local user".
- **Multi-page native extraction:** each page is checked for a known table layout. The first page with a layout sets the main document type and template. Pages whose table belongs to a different document type are ignored and add the warning `unrelated_page_ignored`. Header fields are merged across pages: the first real value wins (page 1 wins over repeats), and a later totals box fills only fields that page 1 lacked. Rows from every matching page get continuous `row_index` and keep page and bbox. Layout detection compares header text with spaces removed so PyMuPDF label merging does not hide a header row.
- **Correction-preserving reprocessing:** raw and normalised extraction values are rebuilt from the file, but stored user corrections and audit history are never deleted. Field rows are paired by `field_name`. Line rows are paired by effective SKU, then effective description (unless SKUs conflict), then same `row_index` for a corrected row. A conflict is raised only when the new extraction value differs from the previous extraction value and also differs from the user correction: the row gets the flag `correction_conflict`, `needs_review = True`, and an audit row (`extraction_correction_conflict` / `extraction_line_correction_conflict`). Resolved conflicts clear the flag and write `..._conflict_resolved`. A corrected row that has no source in the new extraction is kept, moved after the new rows, flagged `correction_source_missing`, and audited. Row IDs of matched rows are preserved.
- **Limitation:** continuation pages must repeat the table header row. Header-only page 1 followed by an unlabelled table on page 2 works only because page 2 repeats the table header (it does in the fixtures).

### 5.2 Line matching (`matching.py`)

- One-to-one matching in this order: exact normalised SKU -> exact normalised description -> RapidFuzz fuzzy description -> manual review. No embeddings, no Hungarian algorithm.
- SKU comparison is trimmed and uppercased. Description normalisation: lowercase, punctuation to space, letter/digit joins split (`12mm` -> `12 mm`), extra whitespace collapsed. Fuzzy score uses `rapidfuzz.fuzz.token_ratio` on the normalised descriptions.
- **Threshold 80.0 and ambiguity margin 5.0 (MEASURED, training data only):** on the training descriptions, the two true variation pairs score 84.21 and 85.71; the highest scoring non-equivalent pair scores 65.00. 80.0 sits between the two groups, and 5.0 marks candidates that are too close to call. Both values are configurable (`Settings.fuzzy_threshold`, `Settings.fuzzy_margin`; env `LEDGERLENS_FUZZY_THRESHOLD`, `LEDGERLENS_FUZZY_MARGIN`). The test data was not used to choose the threshold.
- Conflicting non-empty SKUs block description and fuzzy matching. A pair with conflicting SKUs becomes `needs_review` with `method = null`; it never overrides the SKU conflict.
- Duplicate keys on both sides or close fuzzy candidates (score difference within the margin) become `needs_review`. A single description candidate with a different unit also becomes `needs_review`. Exact SKU pairs stay `auto` even when the units differ; the rules engine then reports `incompatible_units` for that line.
- Score is stored as a decimal string: `"100.00"` for exact matches; fuzzy score formatted 0-100 with 2 decimals. This is a similarity score, not a confidence value.
- `ItemMatch` rows: one row per PO line (with matched GRN and invoice links when present; missing invoice gives `method = null`, status `unmatched`), one unmatched row per extra invoice line, and one unmatched row per unmatched GRN line.

### 5.3 Ruleset `v1` (`services/rules/`)

- Missing document: only `missing_document` findings (both missing slots get one), status `Incomplete`; no line matching.
- Document not extracted: `document_not_extracted`, status `Needs review`.
- Required header fields: `missing_important_field`. Currency guard: INR only; a non-INR document adds `currency_mismatch`, downgrades quantity and price checks to `Needs review`, and skips total comparisons.
- Line groups: ambiguous match -> `ambiguous_item_match`; extra invoice line -> `extra_invoice_line` (amount = line amount); missing invoice line -> `missing_invoice_line` (amount `null`); GRN line with no PO match -> `missing_grn_line` (`Needs review`); incompatible units -> `incompatible_units` (`Needs review`, quantity and price checks skipped); invoice quantity over accepted -> `quantity_exceeds_received`; over ordered -> `quantity_exceeds_ordered` (both only when the difference is greater than the quantity tolerance); price difference above the price tolerance -> `unit_price_mismatch` (amount is the positive difference only; a negative difference gives `null`); line arithmetic -> `line_amount_arithmetic_error` (rounded half up); document totals -> `invoice_total_arithmetic_error`, `po_total_arithmetic_error`, `grn_total_arithmetic_error` (difference = stated minus recomputed, so a lower stated total is negative); duplicate -> `potential_duplicate_invoice` (`Needs review`).
- **Potentially affected amount (no double counting):** per line group `max(0, invoiced_qty * invoiced_price - min(invoiced_qty, ordered_qty, accepted_qty) * po_price)`, rounded half up. The full amount is assigned once to the first finding in this order: `quantity_exceeds_received`, `quantity_exceeds_ordered`, `unit_price_mismatch`. Other findings in the same group get `null` plus `compared_values["amount_reported_under"]` and `amount_not_repeated: true`. This reproduces every ground-truth amount.
- Status precedence: `Incomplete` > `Discrepancy` > `Needs review` > `Matched`. Severity is `high` for `Discrepancy` findings and `medium` otherwise.
- Wording: fixed templates in `wording.py` filled only with real compared values. No fraud claim, no "confirmed loss"; amounts are always "potentially affected amount".
- Duplicate check: compares only with an earlier-stored invoice (`Document.id < current.id`) that has the same `supplier_identifier` and `document_number_norm` and is not in the same transaction. Supporting indicators add "invoice date" and "total amount" when those normalised values are equal. `duplicate_of_transaction` uses the earlier transaction `reference` when present, else `Transaction N` / `Document N`. No file hashes are used.

### 5.4 Transactions, reconciliation results and human review API

| Route | Behaviour |
|---|---|
| `POST /api/transactions` | Link up to one PO, one GRN and one invoice (MVP). Status starts as `Incomplete`. Supplier name is taken from the invoice when not given. Tolerances are normalised strings. Optional `reference`. Audit `transaction_created`. |
| `GET /api/transactions` | Paginated list (`limit` 1-200). |
| `GET /api/transactions/{id}` | Transaction with role document IDs, missing document types, tolerance settings and latest run summary. |
| `GET /api/transactions/suggestions?po_document_id=` | Unlinked GRN and invoice documents whose effective `po_reference` normalises equal to the PO number. Wrong type 422 `document_type_mismatch`; unknown 404. |
| `PATCH /api/transactions/{id}` | Change links, reference, supplier, tolerance settings. Omitted fields keep their value; `null` removes a link. Status returns to `Incomplete` on a link change or while a document is missing. Audit `transaction_updated` with before/after. |
| `POST /api/transactions/{id}/reconcile` | Runs synchronously and returns 200 with the full result. Each run stores a new `ReconciliationRun` with `ruleset_version`, `extractor_version`, `result_status` and `summary`. Older runs and findings stay readable. Audit `reconciliation_completed`. |
| `GET /api/transactions/{id}/results?run_id=` | Latest run, or the given run of this transaction. 404 `reconciliation_run_not_found` when no run exists; 404 `transaction_not_found` for an unknown transaction. |
| `PATCH /api/findings/{id}` | Body `{reviewed: true, decision: "false_positive" \| "accepted_exception" \| null, reason?}`. Only review fields change; original finding values never change. A reason is required for `accepted_exception` (422 `reason_required`; blank reason rejected). Omitted `decision` or `reason` keeps the stored value. Audit `finding_reviewed` stores before/after. `review_history` is read from these audit rows. Review does not change transaction status. |

- Link validation: 409 `document_already_linked`, 422 `document_type_mismatch`, 422 `duplicate_document_selection`, 404 `document_not_found`. Unlinking sets the document's `transaction_id` to `NULL`.
- Result response includes `transaction`, `run_id`, versions, `status`, disclaimer, `summary` (totals, open and reviewed counts, by category, total potentially affected amount), `findings` with evidence and `review_history`, and `item_matches` with the matched line values and provenance.

### 5.5 Schema changes and compatibility

- Added columns: `transactions.reference VARCHAR(64)`, `findings.severity VARCHAR(16)`, `reconciliation_runs.result_status VARCHAR(32)`, `reconciliation_runs.summary JSON`.
- Existing local SQLite databases get these columns on start through a small `ALTER TABLE` helper in `init_db()`. No migration tool was added.
- SQLAlchemy and SQLite stay unchanged. Money stays a decimal string.

### 5.6 Phase 2B verification results (measured on this machine, synthetic data)

- Backend tests (`cd backend && ../.venv-backend/Scripts/python.exe -m pytest tests -q`): **82 passed, 0 failed**, 1 third-party deprecation warning (`httpx` with Starlette TestClient). New tests cover multi-page extraction fixtures, correction-preserving reprocessing and conflicts, matching unit tests, rules unit tests, transactions API, reconciliation results and run history, finding review, and the full ground-truth evaluation.
- Ground-truth test (`tests/test_ground_truth.py`, real API on all 30 sample sets and 88 PDFs):
  - Reconciliation status: **30/30** match ground truth.
  - Findings: 19 expected, 19 actual, TP 19, FP 0, FN 0. Precision **1.0000**, recall **1.0000**.
  - Train split (21 sets, 13 findings): precision 1.0000, recall 1.0000. Held-out test split (9 sets, 6 findings): precision 1.0000, recall 1.0000.
  - Total potentially affected amount: expected INR **69743.00**, actual INR **69743.00**.
  - Manual-review cases (`Needs review`): `TXN-0026`, `TXN-0029`, `TXN-0030`.
  - All line matches match ground truth rows, method and status (including two fuzzy `auto` matches on `TXN-0019` / `TXN-0020` with score >= 80.0 and four `unmatched` groups).
  - Every finding has evidence items with role and document ID.
- Phase 1 checks still pass: `.venv/Scripts/python.exe -m pytest tests -q` **20 passed**; `.venv/Scripts/python.exe tools/check_consistency.py` exit 0, no defects, 2 intentional faults verified; `compileall` for `backend/app` exit 0.
- These are results on synthetic data built by this project. They are not real-world accuracy claims. The ground-truth test is an evaluation of our own generator and backend, not independent benchmark data.

### 5.7 Known Phase 2B limitations

- Multi-page support depends on continuation pages repeating the table header row. A table page without any known header is not read.
- MVP arithmetic uses one GRN and one invoice per transaction (the first linked document of each type). The schema still allows several.
- Quantity rules use accepted quantity only; rejected quantities, returns, amendments and multiple GRNs are out of MVP scope.
- Unit compatibility is exact normalised equality. No conversion factors exist; a different unit goes to review or gives `incompatible_units`.
- Duplicate lookup uses stored invoice header keys only. No file hash and no content similarity.
- Correction conflicts on reprocessing are flagged and audited, but the UI to resolve them does not exist yet.
- Review decisions, results and review history are available through the API only. No frontend, OCR or PDF report yet.
- Non-INR documents are flagged and downgraded; no conversion or multi-currency support.

### 5.8 Phase 2B files

| File | Purpose |
|---|---|
| `backend/app/services/matching.py` | Pure line matching and text normalisation. |
| `backend/app/services/rules/{models,wording,engine,__init__}.py` | Pure ruleset `v1`, fixed wording templates, result models. |
| `backend/app/services/duplicates.py` | Earlier-stored-invoice duplicate lookup. |
| `backend/app/services/reconcile.py` | Loads data, runs matching and rules, stores runs/findings/matches. |
| `backend/app/services/transactions.py` | Role helpers, tolerance normalisation, suggestions, transaction output. |
| `backend/app/services/results.py` | Result, finding and item-match output builders. |
| `backend/app/api/transactions.py`, `backend/app/api/findings.py` | Transaction, reconciliation, results and finding review routes. |
| `backend/app/schemas/transaction.py`, `backend/app/schemas/reconciliation.py` | Pydantic request/response models. |
| `backend/app/services/extract/tables.py` | Header-row detection ignores spaces between merged labels; row start index. |
| `backend/app/services/ingest.py` | Multi-page extraction, correction-preserving reprocessing, conflict flags and audit events. |
| `backend/tests/pdf_fixtures.py` | In-memory multi-page ReportLab fixtures for tests. |
| `backend/tests/test_multipage_extraction.py`, `test_reprocessing.py`, `test_matching.py`, `test_rules.py`, `test_transactions_api.py`, `test_reconciliation_api.py`, `test_findings_review.py`, `test_ground_truth.py` | Phase 2B automated tests. |

---

## 6. Phase 1 files

| File | Purpose |
|---|---|
| `docs/PROJECT_BRIEF.md` | Updated with all Prompt 3 decisions (Sections 4.3, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 18, 19). |
| `docs/DECISIONS.md` | This decision log. |
| `.gitignore` | Ignores virtual environments, local data, OCR models, generated sample outputs, databases and caches. |
| `tools/sample_calc.py` | Decimal money arithmetic, Indian number formatting, GSTIN checksum helpers. |
| `tools/generate_samples.py` | Deterministic spec builder, three ReportLab templates, ground-truth builder, conflict-safe writer. |
| `tools/check_consistency.py` | Independent consistency checker separating defects from intentional faults. |
| `tools/ocr_probe.py` | OCR feasibility probe: prepare scan images, run RapidOCR, evaluate results. |
| `tools/requirements.txt` | Pinned Phase 1 tool versions: reportlab 5.2.0, pymupdf 2.3, pytest 9.2.0. |
| `samples/specs/` | 30 transaction specs + `distribution.json` (generated). |
| `samples/demo_clean/` | 88 selectable-text PDFs (generated). |
| `samples/ground_truth/` | 30 ground-truth JSON files (generated). |
| `tests/test_sample_generator.py` | 20 automated tests for Phase 1. |

Generated sample files are reproducible from the generator and are ignored by Git.

---

## 7. Remaining risks and unresolved matters

| Item | Status | Notes |
|---|---|---|
| Other two team laptops (OS, RAM, Python, Node) | UNRESOLVED | Do not assume they match the development machine. |
| Team availability and January examinations | UNRESOLVED | Needed to set realistic work hours for January. |
| Expo logistics (duration, projector, Wi-Fi, presenter) | UNRESOLVED | Needed for rehearsal and offline setup. |
| Demo laptop | UNRESOLVED | Must run the offline test on the demo machine before the expo. |
| Scanned-document support and OCR engine choice | UNRESOLVED | Recommendation above; owner approval pending. |
| OCR offline test with Wi-Fi disabled | Pending | Bundled model files were verified, but the probe was not run with the network disabled. |
| OCR quality on real scans, blur, skew, noise | Not tested | Only 5 synthetic lightly degraded pages were measured. |
| Variation recording as a separate P0 review action | UNRESOLVED | May be covered by an accepted-exception note with a reason. |
| Application library version pins | Partly resolved | Backend pins are in `backend/requirements.txt` (Phase 2A). Frontend library pins are UNRESOLVED until the frontend build starts. |
| Event-specific label on UI/report | UNRESOLVED | LedgerLens remains the working display name. |
| Reprocessing and multi-page limitations from Phase 2A | Resolved in Phase 2B | Corrections are preserved on reprocessing with conflict flags; multi-page native extraction works when continuation pages repeat the table header (Section 5.1). |
| Frontend, report export, file/pages serving routes | Not built yet | Next phase (Phase 3) after owner approval. No Phase 3 work was started. |
| Timeline risk | Risk | About 31 days remain from 28 December 2026 to the expo. Phase 1 finished on day 1; Phase 2B finished on 29 December 2026. P0 UI features and offline testing still need the January plan. Do not add OCR or P1 extras before P0 is stable. |

**Change rule:** change a CONFIRMED decision only with an explicit owner instruction, and record the date, the change and the reason in this file.

---

## 8. Phases 1A–1E hardening and security decisions (29 December 2026)

### 8.1 Completed hardening summary

| Phase | Scope | Commit |
|---|---|---|
| Phase 1A–1A.3 | Reconciliation correctness: document-role attribution, unit-mismatch separation from ambiguous identity, missing-value wording without literal `None`, and independent per-document arithmetic checks on ambiguous, missing-invoice, and standalone GRN lines. | `614b772e97fb10a8bb303ba061c84d132a18d995` |
| Phase 1B.1–1B.1.1 | Preservation of unresolved header and line-item correction conflicts across repeated reprocessing, plus exact `conflicting_field_keys` API field and frontend display. | `67f6aa417831908f44677857b957b1ff` |
| Phase 1B.2–1B.2.1 | Duplicate detection synchronized to effective invoice identity (`corrected_value` → `normalised_value` → `raw_value`), clearing stale lookup columns on field disappearance and covering historical stale documents. | `59759e1d7634e1fc6960957ad97c36221bc573c4` |
| Phase 1C.1–1C.1.1 | Startup recovery of interrupted `queued`/`running` jobs (`recover_stale_jobs()`), terminal-state protection against uncertain commits, accurate failure messages, and documented single-instance assumption per SQLite file. | `c912d80faafc265126e42c5bc5e144c6c2abfade` |
| Phase 1C.2 | Atomic job enqueue via SQLite partial unique index `uq_jobs_active_target_type` on `(target_type, target_id, job_type)` where `state IN ('queued', 'running')`. | `0ad7f492ee1089a4aa3d2e5340703476e95468b9` |
| Phase 1D.1–1D.2 | Stabilized document deletion integration flow, fixed evidence viewer abort/stale-page issues, added inline SVG favicon, set `X-Content-Type-Options: nosniff` and `RENDER_SCALE`, and ran headless Chrome CDP verification. | `317a7a83817011cef94b9578e1be56241e1a3cfc`, `1ebdd70c207b67e7e71c26a6573d8a6bb108d545` |
| Phase 1E | Security, privacy, input-validation, resource-cap, and data-lifecycle hardening documented below. | `fc66901e7a9ea8166dc9f64aff7bdcb522a1977f` |
| Phase 1E.2 | Adversarial audit corrections: canonical `127.0.0.1` launcher (`backend/run_local.py`), outer pure ASGI `LocalSecurityMiddleware` (loopback client check, strict single Host/Origin, missing Origin fail-closed, guaranteed security headers on 400/403/500), numeric header validation, multi-SOF JPEG & header-first image caps, finite PDF dims, isolated deletion cleanup with `document_cleanup_incomplete` audit, report/delete locking, strict `parse_decimal()` & `tolerance_settings`, and non-vacuous audit deletion tests. | `337e122dbfe5dccc5c2c4af6343e631d36ec22b1` |
| Phase 1E.3.1 | Eager shared lock registries (`backend/app/services/locks.py`) with strict `transaction_lock -> document_lock -> sorted run_locks` hierarchy closing reconcile/delete race, explicit `invalid_numeric_field` review findings for legacy invalid DB numeric values, durable retryable cleanup recovery (`backend/app/services/cleanup.py`, `backend/cleanup_pending.py`), strict `Settings.from_env()` bounds validation, and deterministic barrier-based concurrency tests. | `eff7f853f3b22a7cf58f121ce9eb3bdc048d3917` |

### 8.2 Threat model and Phase 1E / 1E.2 / 1E.3.1 controls

Assumed deployment model: single-user local desktop app bound to loopback (`127.0.0.1`). Multi-user authentication and remote/LAN hosting are out of scope for the MVP.

| Threat | Control implemented |
|---|---|
| Accidental LAN exposure & non-loopback access | Canonical launcher `backend/run_local.py` binds Uvicorn strictly to `127.0.0.1` (port configurable via `--port`/`LEDGERLENS_PORT`, validated `1-65535`, no public host option). Defense-in-depth `LocalSecurityMiddleware` also verifies the ASGI peer address (`scope["client"]`) is an IPv4/IPv6 loopback address (`ipaddress.ip_address()`, unwrapping IPv4-mapped loopback) and rejects non-loopback clients with `403 non_local_client` regardless of `Host` or forwarded headers. (`testclient` is only accepted when `allow_test_client=True` in test suites.) Note: ASGI middleware cannot stop a listening socket from binding to `0.0.0.0` if launched directly without `run_local.py`. |
| DNS rebinding against local backend | `LocalSecurityMiddleware` reads raw ASGI `host` headers, requires exactly one valid `Host` header (rejecting missing, duplicate, comma-joined, user-info, encoded, trailing-dot, malformed, or out-of-range ports), checks against `Settings.allowed_hosts` (`127.0.0.1`, `localhost`, `::1` — `testserver` removed from production defaults), ignores `X-Forwarded-Host`, and returns `400 invalid_host`. |
| Cross-origin browser CSRF against state-changing APIs | On `POST`, `PUT`, `PATCH`, and `DELETE`, `LocalSecurityMiddleware` rejects `Sec-Fetch-Site: cross-site`, rejects missing `Origin` (`403 missing_origin` when `require_origin_for_mutations=True`, the production default), rejects duplicate/null/comma/userinfo/path/query/fragment `Origin` headers, and allows only exact request same-origin or explicitly configured `Settings.allowed_origins` (`127.0.0.1`/`localhost`/`[::1]` on ports `8000` and `5173`, overridable via `LEDGERLENS_ALLOWED_ORIGINS`). No wildcard CORS headers are emitted. |
| Path traversal or symlink escape in local storage/cache/report paths | `validate_storage_key()` uses `\A...\Z` (`fullmatch`), `ensure_contained()` resolves and checks `is_relative_to()` strictly inside the root directory (blocks Windows NTFS junctions/symlinks pre-access), `pages_dir_for()` never falls back to `self.pages_dir`, `page_cache_path()` validates both storage key and `page_number >= 1`, `get_document_page()` re-checks containment on cache hits, and `report_path()` enforces containment inside `data/reports/`. |
| Partial/corrupted writes on page cache and report PDFs | `atomic_write_bytes()` writes to a sibling `.tmp-*.part` file and commits with `os.replace()`, cleaning up the temp file on failure. |
| Image/PDF decompression bombs and huge pixmap allocation | `DEFAULT_MAX_IMAGE_PIXELS = 40_000_000` (`LEDGERLENS_MAX_IMAGE_PIXELS`) and `DEFAULT_MAX_PDF_PAGE_POINTS = 2500.0` (`LEDGERLENS_MAX_PDF_PAGE_POINTS`) are enforced in upload validation (`validate.py`) and rendering (`evidence.py`), and `Settings.from_env()` strictly validates all numeric limits (`1..100 MiB`, `1..500` pages, `1..200 MP`, finite `0 < pts <= 20000`, `0..100` fuzzy bounds). `read_jpeg_dimensions()` checks every SOF marker and rejects multiple SOF headers (while allowing single-frame progressive `SOF2` JPEGs). `_image_dimensions()` inspects PNG/JPEG header dimensions before constructing `pymupdf.Pixmap(data)`. PDF `page.rect` dimensions require `math.isfinite()` before comparisons and `int()` casts. |
| Unexpected request fields and invalid/non-finite numeric input | `ConfigDict(extra="forbid")` added to `DocumentTypePatch`, `FieldCorrection`, `LineItemPatch`, `ExtractionPatch`, `ConflictResolution`, `TransactionCreate`, `TransactionPatch`, and `FindingReviewPatch`; `max_length` added to `LineItemPatch` strings. Numeric header corrections (`taxable_subtotal`, `cgst`, `sgst`, `igst`, `stated_total`, `other_charges`, `discounts`) are validated via `normalize_money()` so invalid values return `422` and cannot suppress reconciliation rules. Pre-existing legacy unparseable numeric header values emit an explicit `invalid_numeric_field` (`Needs review`) finding so reconciliation cannot report `Matched`. `parse_decimal()` enforces strict ASCII/western/Indian grouping, at most one trailing `%`, non-finite rejection, `abs <= 1e15`, and exponent bounds `[-100, 15]` (including zero). `normalize_tolerance_settings()` rejects unknown keys, non-strings, and values >32 chars. |
| Sensitive leakage via headers or unhandled errors | Outer pure ASGI `LocalSecurityMiddleware` wraps outside `ServerErrorMiddleware` and guarantees `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer` on all HTTP responses including `400`, `403`, `404`, `422`, and `500` without buffering response bodies. File, page, and report routes send `Cache-Control: private, no-store`. `unhandled_error_handler` returns generic `500 internal_error` JSON with no paths or tracebacks. |

### 8.3 Data lifecycle and deletion policy

All runtime artifacts stay under `Settings.data_dir` (default `data/`), excluded from Git. No document content is sent to external services, and no browser storage (`localStorage`, `sessionStorage`, `indexedDB`, or service worker) is used.

| Artifact | Location | On confirmed `DELETE /api/documents/{id}?confirm=true` |
|---|---|---|
| Original uploaded PDF/image | `data/uploads/<32-hex>.<ext>` | Deleted from disk. |
| Cached rendered page PNGs | `data/pages/<32-hex>/` | Directory removed recursively (`delete_derived_pages()` now surfaces `OSError`). |
| Extracted header fields & line items | SQLite `extracted_fields`, `line_items` | Deleted via DB cascade (`item_matches` line FKs set to `NULL`). |
| Processing jobs | SQLite `jobs` | Deleted for that document. |
| Content-bearing audit rows | SQLite `audit_logs` (document, field, line entities) | Deleted; one non-sensitive `document_deleted` metadata row is recorded. |
| Reconciliation runs & findings | SQLite `reconciliation_runs`, `findings` | **Preserved** intentionally for audit/history traceability; linked transaction returns to `Incomplete`. |
| Cached generated PDF reports | `data/reports/<app>-report-run-<id>.pdf` | **Deleted** for all runs of the linked transaction under coordinated `transaction_lock -> document_lock -> sorted run_locks` (eagerly initialized in `backend/app/services/locks.py`), preventing concurrent reconciliation or report generation from leaving a stale cached copy. Calling `GET /api/reports/{run_id}` later regenerates the report from DB history with `"Deleted after this run"` / `"Deleted - evidence unavailable"`. |

If any post-commit disk cleanup step raises `OSError`/`PermissionError`, remaining independent steps still run, a durable `document_cleanup_incomplete` audit entry records opaque identifiers only (`document_id`, `storage_key`, `affected_run_ids`, `failed_artifacts` — no absolute OS paths), and the route returns `500 cleanup_incomplete`. Run `.venv-backend/Scripts/python.exe backend/cleanup_pending.py` to retry pending cleanups safely and idempotently (records `document_cleanup_retry` / `document_cleanup_completed` and rejects invalid/traversal identifiers). Cached-report cleanup retries require a valid explicit `affected_run_ids` allow-list of positive integers and fail closed when that metadata is missing or malformed. Deletion removes application-managed files and rows only; as required by Decision #2, LedgerLens does **not** claim forensic or guaranteed permanent erasure from disk media, OS caches, backups, or SQLite free pages.

### 8.4 Offline behaviour, package versions, and remaining limitations

- **Offline distinction:** While the local FastAPI backend is running on `127.0.0.1`, all application routes, assets, evidence rendering, reconciliation, and report downloads work without internet access or external URLs. However, there is no service worker; reloading the browser when the local backend server is stopped fails to load the app.
- **Package versions:** Backend version `0.3.0` (`backend/app/config.py`) and frontend version `0.4.0` (`frontend/package.json`) are maintained independently as separate package versions.
- **Remaining limitations:**
  - Single-user local design with no login/authentication.
  - Startup job recovery and in-process `transaction_lock`/`document_lock`/`run_locks` registries assume a single backend process per SQLite database file (documented in `backend/app/main.py`; not enforced by an OS file lock). Lock dictionaries retain entries for process lifetime (bounded by single-user desktop entity counts; avoids unsafe refcounted eviction races).
  - Pre-access `ensure_contained()` validation does not protect against TOCTOU path replacement by malicious software running as the same OS user.
  - File-backed SQLite runs in `journal_mode=WAL` with `busy_timeout=15000` (so concurrent reads do not block behind writers); sibling `-wal` / `-shm` files appear alongside `app.db` while open.
  - Offline OCR (`rapidocr-onnxruntime==1.4.4`) is optional and isolated in a separate `.venv-ocr` environment (~298.5 MB); without `.venv-ocr`, scanned PDFs and image uploads remain `requires_ocr`.
  - Root `README.md` and `docs/DEMO_RUNBOOK.md` now document installation, architecture, privacy limits, and exhibition demo procedures alongside `docs/DECISIONS.md` and `docs/PROJECT_BRIEF.md`.
  - No `LICENSE` file exists at the repository root yet.
  - `validate_pdf()` still extracts page 0 native text without capping embedded PDF image object counts inside a valid-dimension PDF.

---

## 9. Phase 3.3 / 3.3.1 Extraction Generalization & Evaluation Methodology (30 December 2026)

- **Corpus source:** All Phase 3.3 evaluation fixtures (`tools/eval_corpus_gen.py`, `corpus_version = "eval-v1"`) are **independently designed synthetic documents** with fictional entities and checksum-valid fictional GSTINs. Ground truth is derived directly from fixture specs using Python `Decimal` (`ROUND_HALF_UP`), never from LedgerLens extractors. These are **not** real-world supplier accuracy claims.
- **Layout-family split:** Separated strictly by layout family (not random file splits) to test unseen layout generalization:
  - `dev` (4 families, 8 docs): `D1_gst_boxed_invoice`, `D2_two_column_po`, `D3_warehouse_grn`, `D4_multipage_gst_invoice`.
  - `held_out` (3 unseen families, 7 docs): `H1_compact_tally_invoice`, `H2_corporate_po`, `H3_receiving_voucher_grn`.
- **4-state ground-truth taxonomy (Phase 3.3.1):** Every header field and line-item property is explicitly classified as:
  1. `expected_present` — printed on the source document and included in the applicable denominator.
  2. `explicitly_absent` — not printed on the source document (e.g., `D3_warehouse_grn` `ordered_qty`, blank/`-` SKU rows, unprinted `tax_rate` columns); excluded from applicable failure denominators and audited separately for hallucinations (`absent_hallucinated`).
  3. `not_applicable` — does not apply to that document type (e.g., `quantity` on a GRN, `accepted_qty` on an invoice/PO, `place_of_supply` on PO/GRN).
  4. `expected_missing` — assigned at evaluation time when an `expected_present` field or property (including properties of missed line-item rows) is missing from extraction output.
- **Ground-truth correction log:** `D3_warehouse_grn` `ordered_qty` was reclassified from expected to `explicitly_absent` (`not_printed_in_source_document`) because `D3` prints only `Challan Qty` (`received_qty`), `Accepted`, and `Rejected`. No expected value was altered to inflate extraction accuracy.
- **Strict text & row metrics:**
  - Row detection (`detected_rows`, `missing_rows`, `extra_rows`) is reported separately from complete row correctness (`complete_exact_rows`, `complete_ws_collapsed_rows`, `complete_financial_rows`).
  - Property accuracy across **all applicable expected rows** (counting missed rows as `expected_missing`) separates `exact_match`, `exact_raw_match`, `ws_only_diff` (OCR dropped spaces kept visible), and `content_error` (genuine character substitutions or wrong values).
- **Evidence metrics:** `in_bounds_bbox_coverage` checks only that bbox coordinates lie within original page bounds — it is **not** treated as proof of visual alignment. `visually_verified_alignment` counts only documents/fields actually inspected in Chrome screenshots.
- **OCR score semantics:** RapidOCR recognition scores (`high>=0.85` vs `low<0.85`) are evaluated across **both** header fields and line-item properties and are never presented as business-value accuracy probabilities.
