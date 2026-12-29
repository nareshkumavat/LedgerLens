# LedgerLens — Project Brief

**Status:** Agreed understanding. Updated 29 December 2026 with Phase 2B results. Phase 1 (decisions and synthetic document generation), Phase 2A (backend foundation, upload, native extraction, deletion, jobs) and Phase 2B (transactions, line matching, ruleset v1, duplicate lookup, finding review, reconciliation results) are done. No frontend, OCR or PDF report exists yet.
**Document owner:** Project team (3 students, Parul University).
**Created:** 28 December 2026.
**Purpose:** Single source of truth for all future development sessions. Decision rationale and OCR measurements are recorded in `docs/DECISIONS.md`.

**How to read this file:**
- **CONFIRMED** = decided by the project owner. Do not change without discussion.
- **ASSUMPTION** = a working belief that is not yet confirmed. Check it.
- **UNRESOLVED** = needs an answer. Listed again in Section 19.

> LedgerLens is a temporary working title. Keep the name in one configurable place (for example, a single app config value) so a rename does not need wide code changes.

---

## 1. Project overview and problem statement

**Working description:** "Local-First Document Intelligence and Three-Way Business Reconciliation for MSMEs."

LedgerLens helps small and medium businesses check whether three related purchasing documents agree before they approve a supplier invoice. It reads a Purchase Order (PO), a Goods Received Note (GRN) and a supplier invoice. It extracts header fields and line items. It links the documents to one transaction. It matches line items across the three documents. It applies deterministic rules. It produces an evidence-linked report of matches and exceptions, with a human-review path.

**Core principle:** Use OCR and rules to READ documents. Use deterministic, unit-tested code to COMPARE numbers.

**Positioning:** "Evidence-linked reconciliation". Not "AI does your accounting". Not an autonomous accounting platform. The MVP uses OCR-assisted extraction, keyword-based classification, fuzzy matching and deterministic reconciliation.

**Problem:** Accounts staff compare PO, GRN and invoice by hand. The same product has different descriptions. Line order differs. Documents may be scans. One PO may have several deliveries and invoices. An apparent mismatch may come from an extraction error, not a real business difference.

**Why three-way matching matters:** A PO-vs-invoice check can miss a gap between ordered and received goods. Example: PO 100, GRN accepted 95, invoice 100. PO vs invoice shows 100 = 100. The three-way match shows the invoice exceeds the accepted receipt by 5 units.

**Context only (UNVERIFIED by the team):** The original source document cites NITI Aayog's April 2026 DPI@2047 roadmap for MSME scale (about 6.3 crore enterprises, ~30% of GDP, 40%+ of exports). Use these figures for slide context only. They do not prove that invoice reconciliation is a universal pain point.

**Status:** Phase 1 (synthetic dataset), Phase 2A (backend foundation) and Phase 2B (three-way matching and reconciliation engine) are built. Frontend, OCR and PDF report are not built yet. All sample data and figures are illustrative.

---

## 2. Target users

| User | Main need |
|---|---|
| Accounts staff | Check invoice quantities, prices and totals before payment |
| Procurement staff | Compare invoices with purchase commitments |
| Receiving staff | Record received and accepted quantities |
| Business owner | See exceptions and potential exposure without reading every page |
| Auditor / reviewer | Trace an alert to the source and to the review history |

MVP is a single-user local application (CONFIRMED). All five roles are served by the same local user.

---

## 3. Document model and three-way matching

| Document | Created by | What it shows | Key fields |
|---|---|---|---|
| Purchase Order (PO) | Buyer | What was ordered and agreed | PO number, supplier, item, quantity, unit price, delivery terms |
| Goods Received Note (GRN) | Buyer / receiving team | What was received and accepted | GRN number, PO reference, receipt date, received quantity, accepted/rejected quantity |
| Supplier invoice (Tax Invoice) | Supplier | What is billed | Invoice number, date, item, billed quantity, price, tax, total |

**Document distinction:** A Delivery Challan is a supplier-side dispatch document. It is not a GRN. It is not proof that the buyer received and accepted goods. It may support the audit trail only.

**Three-way match:** Link the three documents to one transaction. Match each product line across PO (ordered), GRN (accepted) and invoice (billed). Compare quantities, prices and arithmetic. Show every result with source evidence.

**Demonstration example (illustrative synthetic data):**
- Steel Rod: PO 100 @ Rs 250; GRN accepted 95; invoice 100 @ Rs 250 → invoice exceeds recorded accepted receipt by 5 units. Potentially affected amount: 5 × Rs 250 = Rs 1,250.
- Copper Wire: PO 20, GRN accepted 20, invoice 20 → consistent.
- Aluminium Sheet: PO 50, GRN accepted 50, invoice 55 → invoice exceeds order and receipt by 5.
- Price example: PO unit price Rs 250, invoice Rs 280, difference Rs 30 per unit, Rs 3,000 for 100 units.

---

## 4. Requirements

### 4.1 Functional requirements (CONFIRMED)

| ID | Requirement | Acceptance condition |
|---|---|---|
| FR-01 | Upload documents | Accept PDF, PNG, JPEG. Reject invalid or oversized files. Check the real file signature, not just the extension. |
| FR-02 | Classify document | Predict PO, GRN, invoice or unknown by keyword and layout rules. The user can correct the type. |
| FR-03 | Extract content | Extract header fields and line items with page-level evidence. |
| FR-04 | Review extracted data | The user can correct fields and line rows before reconciliation. The audit log records each change. |
| FR-05 | Group transaction | The user selects PO, GRN and invoice for one transaction. The system suggests based on the PO reference. |
| FR-06 | Match line items | Match by exact SKU, then normalised description, then fuzzy score. Show uncertain matches for review. |
| FR-07 | Reconcile | Run configurable (versioned) quantity, unit-price, arithmetic and duplicate checks. |
| FR-08 | Explain issues | Show compared values, difference, rule and source references. |
| FR-09 | Generate report | Produce a downloadable PDF report with status and supporting evidence. |
| FR-10 | Audit changes | Record who changed a field or reviewed an issue, and when. Actor is "Local user". |

### 4.2 Non-functional requirements (CONFIRMED unless marked)

- **Privacy:** Local-first. Documents never leave the computer. The only approved claim is "Your documents never leave your computer."
- **Security:** No login in MVP. File validation and private storage are still required. Do not claim the app is "secure".
- **Reliability:** Explicit processing states, a retry path, and error records.
- **Explainability:** Every alert shows the values, the rule and the source evidence.
- **Performance:** Long jobs show status. OCR does not block normal requests.
- **Maintainability:** Separate extraction, normalisation, matching, rules and reporting. Rules are pure functions.
- **Portability:** No Docker required. Works on Windows, CPU-only, 8 GB RAM.
- **Accessibility:** Readable tables, keyboard-accessible actions, clear status labels.
- **Offline:** Works with Wi-Fi off after initial setup.

### 4.3 Wording rules (CONFIRMED)

- Never label a mismatch as fraud. Use "potential discrepancy", "invoice exceeds recorded receipt", "requires review".
- Show "potentially affected amount", never "confirmed loss".
- Do not double-count overlapping issues on the same line.
- Required disclaimer (CONFIRMED, Prompt 3), shown in the application and in every report: "LedgerLens identifies potential inconsistencies in business documents. All findings require human verification. The system does not determine fraud, approve payments, or guarantee the correctness of extracted information."
- Do not claim GST compliance, live GSTIN verification or government portal integration.
- An accepted exception is a recorded human decision. It does not prove fraud and does not prove compliance.

---

## 5. Local-first architecture

```
Browser (React build served by FastAPI on localhost)
        │  HTTP on 127.0.0.1
        ▼
FastAPI backend (single process, BackgroundTasks for jobs)
        │
        ├── SQLite database        data/app.db
        ├── Private upload storage data/uploads/   (never served directly)
        ├── Derived page images    data/pages/     (for evidence view)
        ├── Local OCR models       models/         (OCR path only)
        └── PDF reports            data/reports/
```

**Mandatory rules (CONFIRMED):**
- All processing happens on the user's own computer.
- No cloud OCR, no cloud LLM, no external embedding APIs.
- No telemetry or analytics.
- No CDN assets at runtime. Fonts, JavaScript and CSS are bundled locally.
- Uploaded files, extracted values, the database and reports stay local.
- The app works with Wi-Fi disabled after initial setup.
- OCR model files must be available locally (in `models/`).
- The optional LLM layer is removed from the MVP. Explanations come from deterministic templates filled with real values.

**Components may be combined** in a simple local prototype.

---

## 6. Technology stack and reasons

| Layer | Choice (CONFIRMED) | Reason |
|---|---|---|
| Frontend | React + TypeScript + Vite | Type-safe UI; fast build; static build served by FastAPI |
| Styling | Tailwind CSS + shadcn/ui (ASSUMPTION from source design; not separately reconfirmed) | Consistent components; bundled at build time |
| Backend | Python 3.11 + FastAPI | Simple REST API; good for a Python extraction stack |
| Schema validation | Pydantic | Strict typed extraction and API models |
| PDF native extraction | PyMuPDF | Fast text and word coordinates; renders pages for evidence |
| Table extraction | PyMuPDF word coordinates + custom grouping | Avoids extra heavy dependencies; same logic works for OCR boxes |
| OCR (P1) | RapidOCR first. Compare with Tesseract and PaddleOCR on install size, CPU speed and accuracy before final selection. | CPU-only; pip install; local models |
| Text matching | RapidFuzz | Light, fast fuzzy matching |
| Database | SQLite + SQLAlchemy | No server; single local file; ORM allows a later move to PostgreSQL |
| Background jobs | FastAPI BackgroundTasks + job status table; UI polls | No Celery or Redis needed for a local prototype |
| Report | ReportLab | Deterministic, offline PDF generation |
| Money | Python `Decimal` | Exact arithmetic. Never floating point. |
| Money storage | Decimal strings (or integer paise) | Never SQLite REAL |
| Docker | Skipped for expo MVP | Less overhead on 8 GB Windows laptops |
| LLM | Not in MVP | Deterministic templates are safer and testable |
| Cloud services | Not allowed | Local-first requirement |

**Deferred (not in MVP):** Sentence Transformers embeddings, Hungarian algorithm, scikit-learn classifier, Celery + Redis, PostgreSQL, Docker.

**Version pins:** Backend versions are pinned in `backend/requirements.txt` (Phase 2A, 28 December 2026; rapidfuzz 4.0.1 and reportlab 5.2.0 added in Phase 2B, 29 December 2026): fastapi 0.169.1, uvicorn 0.58.0, sqlalchemy 2.1.10, pydantic 2.14.4, pymupdf 2.3, python-multipart 0.0.37, rapidfuzz 4.0.1, reportlab 5.2.0, pytest 9.2.0, httpx 0.29.0. Phase 1 tool versions are in `tools/requirements.txt`. Frontend versions are UNRESOLVED until the frontend build starts.

---

## 7. Processing pipeline and module responsibilities

| # | Step | Module | Input → Output | Key failure modes |
|---|---|---|---|---|
| 1 | Upload and validate | A | File → stored file + document row | Spoofed extension; corrupt PDF; oversized file; huge page count; path traversal |
| 2 | Classify type | B | First-page text → predicted type + keywords; user can correct | Keyword in wrong context; unknown layout → `unknown` → manual choice |
| 3 | Native text or OCR | C | Page → text + word boxes + method | Garbled text layer; mixed PDF; OCR model missing; slow OCR |
| 4 | Structured extraction | D | Text and boxes → typed header fields + line items | Different label wording; wrapped descriptions; Indian digit grouping; totals row read as item |
| 5 | Keep provenance | D | Field → page, source text, bbox, method | Wrong bbox; wrong page |
| 6 | Normalise | E | Raw → raw + normalised values | Unknown unit; date format ambiguity; lost raw value |
| 7 | Link documents | F | Three docs → one transaction | Wrong auto-suggestion; missing PO reference |
| 8 | Match line items | F | Lines → matched groups + method + score | Duplicate names; conflicting SKU; no candidate found |
| 9 | Apply rules | G | Normalised values + ruleset v1 → findings | Tolerance undecided; overlap double-count; float arithmetic; missing field |
| 10 | Human review | H | Findings and fields → decisions + audit rows | Correction erases original; re-run loses correction; no reason recorded |
| 11 | Report and audit | I | Run results → PDF report + audit trail | Stale run shown; missing ruleset version; fraud wording |

**Module details:**
- **A — Upload validation:** Allow-list PDF, PNG, JPEG. Verify real file signature and parseability. Enforce max size, page count and processing time. Generate own storage filename. Store outside any publicly served folder.
- **B — Classification:** Transparent keyword and layout heuristics ("Purchase Order", "GRN", "Goods Received", "Tax Invoice", "Invoice No."). Always show the prediction and let the user change it. ML classifier deferred.
- **C — Text / OCR:** Native extraction first. OCR only pages with no usable text. Cache OCR per page. Mixed PDFs use native on readable pages and OCR on the rest. Corrupt file → clear error. Do not OCR every page. P1 only.
- **D — Structured extraction:** Deterministic patterns for dates, invoice numbers, tax-like identifiers. Table recognition for line items. Validate against a strict Pydantic schema. Keep field-level provenance. Confidence is preserved only when the extractor provides a real score; otherwise it is NULL. Never invent scores, and do not label native PDF extraction as statistically high-confidence. Separate validation and review flags mark suspicious or incomplete extraction.
- **E — Normalisation:** Keep raw and normalised values. Canonical dates, decimal money, unit handling, cleaned descriptions. SKU matches are stored separately from text similarity. A similar description never overrides a conflicting SKU.
- **F — Matching:** Document-level: user selects documents; system suggests link by PO reference, supplier and dates. Line-level order: exact SKU → normalised exact description → RapidFuzz fuzzy score. Ambiguous or low-score candidates go to review. Unit compatibility is part of the candidate check. No embeddings, no Hungarian in MVP.
- **G — Reconciliation engine:** Deterministic. Pure functions. Versioned (`v1`). Configurable tolerances. No LLM decides whether numbers match.
- **H — Human review (CONFIRMED scope):** Mark a finding as reviewed and record a reason. Classify the outcome as a false positive or an accepted exception. Correct a field, approve or reject a proposed line match, and request a re-run. Preserve the original finding and the full review history (decision, actor, time, reason). Never silently erase the original observation. Do not approve invoices or payments automatically. A review decision does not prove fraud or compliance. Whether an authorised variation is a separate review action is UNRESOLVED (Section 19).
- **I — Reporting:** Document identifiers, summary status, matched/unmatched items, discrepancies, calculations, source page references, review decisions, ruleset version, extractor version, and a disclaimer that alerts need human verification.

**Jobs:** API returns a job id. A background task updates state. The UI polls status. Duplicate jobs for the same target are blocked by status check. OCR work runs in a thread pool so requests are not blocked (ASSUMPTION on implementation detail).

**Two separate status vocabularies (do not mix in UI):**
- Processing state: `uploaded`, `validating`, `extracting`, `awaiting_review`, `ready_to_reconcile`, `reconciling`, `completed`, `failed`.
- Reconciliation status: `Matched`, `Discrepancy`, `Needs review`, `Incomplete`.

---

## 8. Data model and database structure

All business-owned tables include a business-style scope if added later; MVP has one local workspace. The schema must allow multiple GRNs and multiple invoices per PO, even though the MVP demo uses one of each.

| Table | Purpose | Key fields |
|---|---|---|
| transactions | Workflow group | id, status, supplier_name, tolerance settings (JSON), created_at, updated_at |
| documents | Uploaded files | id, transaction_id (nullable), doc_type, doc_type_source (`predicted`/`user`), file_hash, storage_key, page_count, status, error_message, extractor_version, created_at |
| extracted_fields | Field values + provenance | id, document_id, field_name, raw_value, normalised_value, corrected_value, page, bbox (JSON), method (`native`/`ocr`/`pattern`/`user`), confidence (or null), corrected_by, corrected_at |
| line_items | Extracted rows | id, document_id, row_index, description_raw, description_norm, sku_raw, sku_norm, quantity (decimal text), unit, unit_price, line_amount, tax_rate, tax_amount, page, bbox, method, corrected_value fields as needed |
| item_matches | Line match links | id, run_id, po_line_id, grn_line_id, invoice_line_id, method (`sku`/`desc_exact`/`fuzzy`/`manual`), score, status (`auto`/`needs_review`/`approved`/`rejected`) |
| reconciliation_runs | Versioned execution | id, transaction_id, ruleset_version, extractor_version, status, created_at, finished_at |
| findings | Findings (CONFIRMED name) | id, run_id, category, rule_id, wording_key, line_refs (JSON), compared_values (JSON), affected_amount, evidence (JSON: document, page, bbox), review_status, review_decision (`false_positive` / `accepted_exception` / null), review_reason, reviewed_at, reviewed_by |
| audit_logs | Change history | id, entity, entity_id, action, before_value, after_value, actor ("Local user"), reason, timestamp |
| jobs | Background task state | id, target_type, target_id, state, attempts, last_error, timestamps |

**Data design rules (CONFIRMED safeguards):**
- Preserve original file bytes and original extracted text.
- Store raw, normalised and corrected values separately.
- Retain page and coordinates for every important field.
- Confidence (CONFIRMED): never invent numeric confidence scores. If an extractor provides a genuine confidence score, preserve it. If no score exists, store NULL. Do not label native PDF extraction as statistically high-confidence. Use separate validation and review flags to identify suspicious or incomplete extraction.
- Review history (CONFIRMED): keep the original finding and append every review decision (actor, time, reason, false positive or accepted exception). Never overwrite the original finding.
- Version rules so a report can be reproduced.
- Money stored as decimal strings (or integer paise), never REAL.
- Duplicate-invoice index is built from invoices already stored in the local database (extracted fields and document records); no separate table is required for P0 (ASSUMPTION on implementation).
- Document deletion (CONFIRMED P0): deleting a document removes its stored file, derived page images, extracted fields, line items and other application-managed data for that document. The UI shows a confirmation step. Do not claim forensic or guaranteed permanent erasure.

---

## 9. API outline

Local REST API on 127.0.0.1. No authentication in MVP.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/documents/upload` | Upload a file; validate; create record |
| GET | `/api/documents/{id}` | Metadata + processing status |
| GET | `/api/documents/{id}/file` | Serve original file via API only |
| GET | `/api/documents/{id}/pages/{n}` | Page image for evidence view |
| POST | `/api/documents/{id}/process` | Start or retry processing |
| GET | `/api/documents/{id}/extraction` | Get extracted fields and line items |
| PATCH | `/api/documents/{id}/extraction` | Correct fields or rows; write audit rows |
| POST | `/api/transactions` | Create a transaction and select documents |
| GET | `/api/transactions` | List transactions |
| GET | `/api/transactions/{id}` | Get one transaction with linked documents and latest run summary |
| PATCH | `/api/transactions/{id}` | Change links, reference, supplier or tolerances |
| GET | `/api/transactions/suggestions?po_document_id=` | Suggest unlinked GRN and invoice documents whose PO reference matches |
| POST | `/api/transactions/{id}/reconcile` | Run reconciliation |
| GET | `/api/transactions/{id}/results` | Latest or specified (`run_id`) run results |
| DELETE | `/api/documents/{id}` | Delete an uploaded document and its application-managed data (confirmation step in UI) |
| PATCH | `/api/findings/{id}` | Record review decision: reviewed, reason, false positive or accepted exception (CONFIRMED resource name `findings`) |
| GET | `/api/reports/{id}` | Download PDF report |
| GET | `/api/jobs/{id}` | Poll job status (if polling is per job) |

**API rules (CONFIRMED from source design):**
- Validation errors must not leak file paths or stack traces.
- Paginate lists when they can grow.
- Protect against duplicate jobs.
- Record ruleset version and extractor version per run.
- `findings` is the confirmed table name and API resource name. Do not use `discrepancies`.
- Results must be available on screen (`/api/transactions/{id}/results` and the results UI) as well as in the PDF export.
- The exact required disclaimer text is included in the application and in every report (Section 4.3).

---

## 10. Reconciliation rules and edge cases

**Ruleset version `v1` (CONFIRMED). Default tolerance: zero.**

- **Quantity (MVP, single GRN):**
  - `quantity_over_received = invoice_qty − accepted_received_qty`
  - `quantity_over_ordered = invoice_qty − ordered_qty`
  - Flag each if greater than `allowed_tolerance`.
  - The MVP ignores multiple GRNs, returns, rejected quantities, cancellations and amendments. That is V2.
- **Price:** Compare invoice unit price with agreed PO unit price. Difference per unit × quantity = potentially affected amount. Do not call it overcharge when an approved variation exists (variation recording is part of review, not automatic rules).
- **Arithmetic:** Line amount = quantity × unit price (subject to discount/rounding). Document level: subtotal + taxes + other charges − discounts must equal stated total. Arithmetic only. No legal GST conclusion.
- **Duplicate invoice (CONFIRMED P0 scope):** Check invoices already stored in the local database. Primary indicators: supplier identifier and normalized invoice number. Supporting evidence: invoice date and total amount. Treat a candidate as a potential alert that requires human review. A file hash only finds byte-identical files. P1 (only if P0 is stable): advanced content-similarity and rescanned-document matching.
- **Missing document:** If PO, GRN or invoice is missing → status `Incomplete`.
- **Low confidence:** Important field has low confidence → `Needs review`.
- **Categories:** quantity mismatch; price mismatch; unmatched item; extra/missing item; tax/total arithmetic; potential duplicate; missing document; low extraction confidence.
- **Potentially affected amount:** Computed once per line group. Do not double-count overlapping quantity and price issues on the same line.

**Phase 2B implementation notes (details in `docs/DECISIONS.md` Section 5):** The ruleset is implemented as pure functions in `backend/app/services/rules/`. The exposure formula is `max(0, invoiced_qty * invoiced_price - min(invoiced_qty, ordered_qty, accepted_qty) * po_price)` per line group, rounded half up, and is assigned once to the first finding in the order `quantity_exceeds_received`, `quantity_exceeds_ordered`, `unit_price_mismatch`. Other findings in the group keep `null` and point to the finding that reports the amount. Status precedence is `Incomplete` > `Discrepancy` > `Needs review` > `Matched`. Duplicate lookup checks only earlier-stored invoices by supplier identifier and normalised invoice number (supporting indicators: invoice date, total amount) and never uses file hashes.

**Edge cases and known limitations:**
- Multiple GRNs or invoices per PO: supported in schema, not in MVP arithmetic.
- Returns and rejected goods: model has fields, MVP uses accepted only.
- Approved amendment: V2. MVP may record a variation as review decision only.
- Unit mismatch: requires explicit conversion factors. MVP compares only compatible units; incompatible units → `Needs review`.
- GST: extraction, format and arithmetic only.
- Poor scans: low confidence → review. Not in MVP unless OCR passes.
- Ambiguous product names: need SKU or human confirmation.
- Rescanned duplicate: caught by content keys, not hash.
- Foreign currency and rounding: INR only. Never compare unlike currencies.

---

## 11. AI / OCR strategy

- **Layer 1 (MVP core):** Deterministic rules for quantities, prices, arithmetic, dates, duplicate keys and tolerances.
- **Layer 2 (MVP, limited):** OCR (P1 only), keyword classification, deterministic field patterns, table grouping, RapidFuzz matching.
- **Layer 3 (removed from MVP):** LLM explanations are replaced by fixed templates with real values.
- **Deferred:** embeddings, Hungarian algorithm, ML classifier.

**Confidence rule (CONFIRMED):** Preserve a confidence score only when the extractor provides a real one. If no score exists, store NULL. Never invent numeric scores. Do not treat native text extraction as statistically high-confidence. Use separate validation and review flags for suspicious or incomplete extraction.

**Explanation format (template example):**
Input: ordered 100, accepted 95, invoiced 100, rule `invoice_exceeds_accepted_receipt`, difference 5, sources PO-101/GRN-101/INV-101 page 1.
Output: "The invoice quantity is 5 units higher than the accepted quantity recorded in the GRN. Verify whether the remaining quantity was received separately or is still pending."

**OCR feasibility gate (CONFIRMED process):** Before choosing RapidOCR, compare RapidOCR, Tesseract and PaddleOCR on: install size, CPU speed (seconds per page) and accuracy on our own scanned samples. Time-box the test. Record the result in `docs/DECISIONS.md`. Scanned-document support is a bonus feature and must not delay P0.

---

## 12. Security and privacy requirements

- Local-first is a mandatory product requirement.
- File type validation by signature and parseability.
- Private storage: uploads and derived files are served only through the API.
- No telemetry, analytics, CDN or external calls at runtime.
- No training on customer files. No customer files are sent anywhere.
- Deletion (CONFIRMED P0): the user can delete an uploaded document and its associated application-managed data. Show a confirmation step. Do not claim forensic or guaranteed permanent erasure. The local `data/` folder can still be cleared manually.
- Audit log records edits, review decisions and report generation with actor "Local user".
- Avoid logging full invoice contents or sensitive identifiers in logs.
- Approved claim only: "Your documents never leave your computer." Do not say "secure".
- Expo documents are synthetic. Real business documents may be used only with permission, kept local.

---

## 13. MVP scope and exclusions

**P0 — required for the exhibition demo (CONFIRMED):**
1. Upload PO, GRN and invoice.
2. File validation and private storage.
3. Document classification with manual correction.
4. Native PDF text extraction.
5. Header and line-item extraction.
6. Field correction.
7. Document linking.
8. Line-item matching.
9. Quantity and price reconciliation.
10. Arithmetic checks.
11. Duplicate invoice alerts.
12. Evidence-linked results.
13. Human review and audit trail.
14. Downloadable reconciliation report.
15. Offline operation.
16. On-screen reconciliation results in addition to the PDF report.
17. Delete an uploaded document and its associated application-managed data, with a confirmation step.

**P1 — only if P0 is stable:**
- Scanned-document OCR if the feasibility test passes.
- Advanced duplicate detection: content similarity and rescanned-document matching. (P0 already checks stored invoices by supplier identifier, normalized invoice number, date and total.)
- Additional report polish.

**P2 — out of MVP:**
Embeddings; Hungarian matching; ML document classifier; ERP integrations; multi-user accounts; multi-GRN reconciliation arithmetic; supplier analytics; cloud deployment. Also out of scope from the source design: ERP/accounting replacement; automatic payment or invoice approval; legal fraud determination; full GST compliance engine; contract clause interpretation; government portal integrations; guaranteed extraction of every layout or language.

**Change rule:** Do not add features outside this scope without discussing their impact on the remaining time.

---

## 14. Testing and evaluation strategy

- **Primary test data:** synthetic transaction sets (PO + GRN + invoice) with ground truth.
- **Target size (CONFIRMED):** start with 30 synthetic transaction sets. Target 50–100 sets if time permits. Reserve approximately 30% as held-out test data. Phase 1 marks 9 of 30 sets as held-out (every third set: 3, 6, 9, …, 27).
- **Test categories:** clean match; quantity exception; price exception; missing/extra line; description variation ("SS Rod" vs "Stainless Steel Rod"); different row order; partial delivery (data model only); duplicate invoice; scanned image-only PDF; low-confidence extraction; unit mismatch (box vs piece, kg vs gram).
- **Metrics:**
  - Field extraction exact match.
  - Classification accuracy.
  - Line-match precision and recall.
  - Discrepancy precision = TP / (TP + FP); recall = TP / (TP + FN).
  - Processing time, with hardware context.
  - Human-review rate.
- **Unit tests:** rules engine (most important), normalisation, matching, table grouping, money arithmetic with Decimal.
- **Honesty rule:** These tests measure our pipeline on our own generator, not real-world accuracy. Clearly identify all test results as measurements on synthetic data. Never claim an accuracy figure without the metric, sample size, test set and hardware.
- **Experiment (only if time allows):** compare exact/SKU vs RapidFuzz on the held-out set. Embeddings deferred.

---

## 15. Synthetic sample document strategy (CONFIRMED direction)

- Indian-style documents: INR, Indian date formats, fictional supplier and buyer names, GSTIN-format test values, 18% GST examples, PO / GRN / Tax Invoice titles.
- Every generated document prominently displays **SAMPLE** or **DEMO DATA**.
- **One JSON spec per transaction** with supplier, numbers, dates, lines (SKU, description, qty, unit, price, tax rate) and a list of injected faults.
- **Generator:** Python script with ReportLab. Three visually different templates (label wording, column order, row order) so the extractor does not fit only one layout.
- **Consistency check:** recompute subtotal, tax and total from lines with Decimal. Fail the build on any mismatch. Prevents the source document's 25,000 vs 34,000 inconsistency.
- **Ground truth per set:** expected fields per document, expected line matches, expected findings.
- **Fault injection:** clean match, quantity over received, price difference, extra line, missing line, description variation, row shuffle, total arithmetic error, duplicate invoice, missing document.
- **Scanned variants (P1 only):** render pages to images, add light rotation, blur/noise and lower JPEG quality, save as image-only PDF. Same ground truth. 5–10 variants.
- GSTIN-format values are fictional and for format checks only. No live verification.
- **Phase 1 implementation (CONFIRMED):** 30 deterministic sets, seed `20270128`, three templates (A, B, C) rotated across PO, GRN and invoice. Each set has one PO, one GRN and one invoice, except the two `missing_document` sets. That gives 88 primary PDFs; 90 exist only if every document is present. Files: `tools/generate_samples.py`, `tools/sample_calc.py`, `tools/check_consistency.py`, `samples/specs/`, `samples/demo_clean/`, `samples/ground_truth/`, `tests/test_sample_generator.py`.
- **Ground-truth JSON per set:** expected documents (presence, type, file, template, stated and correct totals), expected header fields, expected line items, expected line matches, expected findings with rule id, category, compared values and potentially affected amount, injected fault types, and expected reconciliation status.
- **Scenario distribution (30 sets):** clean match 6; invoice quantity over received 3; invoice quantity over ordered 2; unit price mismatch 3; missing invoice line 2; extra invoice line 2; description variation 2; different row order 2; invoice total arithmetic error 2; duplicate invoice 2 (one original + one potential duplicate); missing document 2 (one missing GRN, one missing invoice); incompatible units 2. Counts are written to `samples/specs/distribution.json` on each run.
- **Intentional arithmetic faults:** TXN-0023 and TXN-0024 have an invoice stated total above the correctly recomputed total. The generator declares the fault in the spec and ground truth, and the consistency checker verifies it as intentional instead of treating it as a defect. No intentional discrepancy is silently repaired.

---

## 16. Development timeline and milestones

**Today:** 28 December 2026. **Expo:** 28–29 January 2027. About 31 days. Phase 1 and Phase 2A are built; Phase 2B (matching, ruleset v1, review API) finished on 29 December 2026. Team of 3.

**Primary dev environment (CONFIRMED target):** Windows AMD64, Ryzen 5 5600H, 8 GB RAM, Python 3.11.9, Node 24.19, npm 11.16. Other team laptops are UNRESOLVED. Do not assume they match.

| Period | Goal | Exit check |
|---|---|---|
| Dec 28–31 (4 days) | Approve brief; resolve open questions; define schema; sample generator with 30 sets + ground truth; OCR spike (half day) | Phase 1: 30 sets and 88 PDFs generated; consistency check and tests pass; OCR engine chosen or dropped (see `docs/DECISIONS.md`) |
| Jan 1–6 | Backend skeleton; DB; upload + validation; job states; classification; native extraction on templates; unit tests for tables and normalise | 3 PDFs through API produce stored valid extraction |
| Jan 7–13 | Correction API; linking; matching; rules engine; 30+ rule unit tests; frontend skeleton in parallel | Reconcile runs on all synthetic sets and matches ground truth |
| Jan 14–20 | Results UI with evidence crops; review actions + audit; report export; scanned path only if spike passed; duplicate history check | Full demo flow works end to end in browser |
| Jan 21–27 | **Feature freeze Jan 21.** Offline test (Wi-Fi off); setup script on second laptop; fallback dataset + "Load demo transaction"; recorded fallback video; 3 rehearsals; blockers only | Clean start from scratch works offline |
| Jan 28–29 | Expo | — |

Suggested split (not fixed): one on extraction + backend API; one on rules, matching, tests, report; one on frontend and samples/demo. All three rehearse the demo.

---

## 17. Demonstration workflow and fallback plan

**Demo scenario (synthetic):**
1. Upload three sample PDFs: PO, GRN, invoice (Steel Rod, 100 @ Rs 250; GRN accepted 95; invoice 100 @ Rs 250).
2. Show predicted types and key fields; show correction option.
3. Link the three documents into one transaction.
4. Show Steel Rod matched across all three.
5. Show 100 − 95 = 5 → "Invoice quantity exceeds recorded accepted receipt by 5 units."
6. Show source evidence (page and crop) for each value.
7. Review: user records a decision with a reason; audit row is written.
8. Download the report.

**Fallbacks:**
- Extraction fails live → "Load demo transaction" seeds the database with the fallback dataset.
- OCR weak or slow → show digital PDFs only; mention scans as a planned extra.
- Frontend breaks → working zip copy on USB + recorded demo video.
- Backup laptop → test setup script on it in week 4, not on expo day.
- Keep a fallback local dataset in case network is unavailable.

**Demo quality bar:** A small, complete, reliable workflow beats a broad unfinished dashboard.

---

## 18. Confirmed technical decisions (summary table)

| Area | Decision |
|---|---|
| Frontend | React + TypeScript + Vite |
| Backend | Python + FastAPI |
| Database | SQLite + SQLAlchemy |
| Digital PDFs | Primary supported workflow |
| Scanned PDFs | Bonus feature, only if OCR passes the feasibility test; must not delay P0 |
| OCR | Start with RapidOCR; compare install size, CPU speed and accuracy before final selection (Phase 1 result in `docs/DECISIONS.md`) |
| PDF extraction | PyMuPDF, native text first |
| Table extraction | PyMuPDF word coordinates and custom grouping |
| Matching | Exact SKU → normalized description → RapidFuzz |
| Embeddings | Deferred |
| Hungarian algorithm | Deferred |
| Document linking | User selects PO, GRN and invoice; system suggests based on PO reference |
| Reconciliation | Deterministic, unit-tested Python rules |
| Money calculations | Python Decimal; never floating-point |
| Money storage | Decimal strings or integer paise; never SQLite REAL |
| Currency | INR only for MVP |
| Language | English only |
| Default tolerance | Zero for MVP |
| Ruleset | Version v1 |
| Duplicate detection | P0: invoices already stored in the local database; supplier identifier + normalized invoice number primary, date and total supporting; alerts need review. P1: content similarity and rescans |
| Confidence | Never invented; preserve a real extractor score, else NULL; separate validation and review flags |
| On-screen results | P0 confirmed, in addition to the PDF export |
| Document deletion | P0 confirmed, with a confirmation step; no forensic-erasure claim |
| Human review | P0: mark reviewed, reason, false positive or accepted exception; keep original finding and history; no automatic approval or payment |
| API naming | `findings` table and `/api/findings/{id}` resource |
| Dataset | 30 synthetic sets to start; 50–100 if time permits; ~30% held-out test data; all results measured on synthetic data |
| Required disclaimer | "LedgerLens identifies potential inconsistencies in business documents. All findings require human verification. The system does not determine fraud, approve payments, or guarantee the correctness of extracted information." |
| Authentication | No login; single-user local application |
| Audit actor | "Local user" |
| Background jobs | FastAPI BackgroundTasks and a lightweight job-status mechanism |
| Report generation | ReportLab |
| Frontend serving | Production frontend build served by FastAPI on localhost |
| Docker | Skip for the expo MVP |
| Cloud services | Not allowed |
| LLM | Not included in MVP |
| Telemetry and analytics | Not allowed |
| Privacy claim | "Your documents never leave your computer." Only. |
| Project name | LedgerLens (temporary working title; keep in one configurable place) |

---

## 19. Unresolved questions and assumptions

### Resolved by the Prompt 3 decisions (28 December 2026)
- On-screen results: P0 confirmed (also PDF export).
- Document deletion: P0 confirmed, with a confirmation step; no forensic-erasure claim.
- Confidence: never invented; preserve a real extractor score, else NULL; validation and review flags separate; native PDF text is not labelled statistically high-confidence.
- Duplicate invoices: P0 checks stored invoices in the local database (supplier identifier + normalized invoice number primary; date and total supporting; alert requires review).
- Human review: mark reviewed, reason, false positive or accepted exception; history preserved; no automatic approval or payment.
- Naming: `findings` table and `/api/findings/{id}`.
- Dataset: 30 sets to start, 50–100 if time permits, ~30% held-out, results measured on synthetic data.
- Disclaimer: exact required text in Section 4.3; no GST compliance claim.
- Application name: LedgerLens remains a temporary working title in one configurable place.

### Unresolved questions (need owner answers)
1. **Other team laptops:** OS, RAM, Python and Node versions of the other two members.
2. **Team availability and examinations:** hours per day for each member; January examination schedules or other deadlines.
3. **Expo logistics:** presentation duration; projector; available Wi-Fi; who presents.
4. **Demo laptop:** confirm which machine runs the demo.
5. **Variation recording:** is recording an authorised variation a separate review action in P0, or is it covered by an accepted-exception note with a reason?
6. **Pinned application library versions:** Phase 1 tooling is pinned in `tools/requirements.txt` (reportlab 5.2.0, pymupdf 2.3, pytest 9.2.0). Backend versions are pinned in `backend/requirements.txt` (Phase 2A, plus rapidfuzz 4.0.1 and reportlab 5.2.0 in Phase 2B). Frontend versions are pinned when the frontend build starts.
7. **OCR engine decision:** Phase 1 measured RapidOCR; see `docs/DECISIONS.md` for the recommendation. Owner approval is pending. Tesseract was not tested because it needs a system-wide binary, and PaddleOCR was not tested because of its heavy CPU footprint. Confirm whether scanned-document support stays in the expo plan.
8. **Event-specific label:** confirm whether any event-specific label is needed on the UI or report. LedgerLens remains the working display name.

### Assumptions
- The expo uses synthetic documents only. Real documents are optional and need permission.
- Held-out split is fixed at 9 of 30 sets (every third set: 3, 6, …, 27), about 30%.
- GSTIN values are format-valid, checksummed, fictional test values generated from fictional PANs. No live verification.
- Tailwind + shadcn/ui are used for styling (from source design; not separately reconfirmed).
- Duplicate-invoice comparison for P0 uses stored invoice header data (supplier identifier, normalized invoice number, date, total). Advanced content similarity and rescans are P1.
- Implementation detail: sync OCR work runs in a thread pool under BackgroundTasks.
- Single-currency INR per transaction; mixed currency rejected or warned.

### Known issues inherited from the source document (for reference)
1. Section 6.4 sample invoice JSON is inconsistent (line 25,000; subtotal 34,000; tax 6,120; total 40,120). Treated as truncated; our generator enforces consistency.
2. "Single business workspace" conflicts with tenant isolation. Resolved by the local single-user decision.
3. Original schedule and pilot validation are outdated. Replaced by Section 16.
4. MSME statistics are unverified context.
5. Synthetic tests measure our own generator, not real-world accuracy.
6. GSTIN-like patterns appear in extraction while GST compliance is out of scope.
