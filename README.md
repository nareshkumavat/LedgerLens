# LedgerLens

**Local-First Document Intelligence and Three-Way Business Reconciliation for MSMEs.**

LedgerLens is a local desktop web application that helps small and medium businesses verify whether a **Purchase Order (PO)**, a **Goods Received Note (GRN)**, and a **Supplier Tax Invoice** agree before approving payment.

> **Required Disclaimer:** LedgerLens identifies potential inconsistencies in business documents. All findings require human verification. The system does not determine fraud, approve payments, or guarantee the correctness of extracted information.

> **Privacy:** Your documents never leave your computer.

---

## 1. The Problem

Checking only a Purchase Order against a Supplier Tax Invoice misses gaps between what was **ordered** and what was **actually received and accepted**.

**Illustrative example:**

| Document | Quantity Recorded |
|---|---|
| Purchase Order (PO) | `100` units ordered |
| Goods Received Note (GRN) | `95` units accepted |
| Supplier Tax Invoice | `100` units billed |

A two-way check (PO vs. Invoice) shows `100 = 100` and misses the shortage. A three-way check includes the GRN, identifies that the billed quantity exceeds the recorded accepted quantity by **5 units**, and flags the item with rule `quantity_exceeds_received` for human review.

LedgerLens deliberately separates:

- **Document reading & matching (deterministic / heuristic):** Keyword-weighted document classification, layout-aware native PDF text/table parsing using PyMuPDF, and RapidFuzz description similarity during line matching. **No LLM or machine-learning model is currently integrated** (classification, extraction, and matching do not call ML models or external AI APIs).
- **Deterministic reconciliation (checking):** Pure, unit-tested business rules using Python `Decimal` arithmetic (never binary floating-point) to compare quantities, units, unit prices, line arithmetic, and document totals.

A flagged discrepancy means **review required**—it does not prove fraud, nor is an accepted exception treated as proof of compliance.

*(Note: `LedgerLens` is currently a working display title kept centralized in [`backend/app/config.py`](backend/app/config.py).)*

---

## 2. Implemented Capabilities

Only functionality present and verified in the current repository is listed below:

- **Document upload and validation:** Accepts `.pdf`, `.png`, `.jpg`, and `.jpeg` with file-signature checks, structural checks, size limits (10 MiB default), page limits (20 pages default), image pixel caps (40 MP default), and opaque random storage filenames.
- **Keyword document classification:** Predicts `purchase_order`, `goods_received_note`, `supplier_tax_invoice`, or `unknown` with recorded keyword evidence; users can manually override the type without overwriting the original prediction.
- **Native PDF extraction with provenance:** Extracts header fields and line items from selectable-text PDFs (including multi-page PDFs whose continuation pages repeat a known table header), storing raw and normalized values separately along with page number and bounding box (`[x0, y0, x1, y1]`). Native extraction always records `confidence = null` rather than inventing scores.
- **Optional offline OCR for scanned PDFs and images:** When a separate local `.venv-ocr` environment with `rapidocr-onnxruntime` (Apache-2.0, CPU-only PP-OCRv4 ONNX models) is installed, LedgerLens routes PNG/JPEG uploads and low-text PDF pages (`< 20` non-whitespace native characters) to an isolated local OCR worker subprocess. Native text PDFs never invoke OCR; mixed PDFs preserve native pages verbatim and OCR only scanned pages (`extraction_method = "mixed"`). Genuine RapidOCR recognition scores are preserved per field/line, and items below the threshold (default `0.85`) or without mapped boxes are flagged for human review. Peak worker memory is reclaimed by the OS when each job finishes.
- **Extraction review and correction conflicts:** Side-by-side editing for header fields and line items. Reprocessing preserves user corrections, flags unresolved conflicts (`correction_conflict` with exact `conflicting_field_keys`), and lets reviewers resolve conflicts explicitly.
- **Source evidence viewer:** Renders PDF pages locally as PNGs via PyMuPDF with page navigation, zoom/fit-width controls, original PDF download/access, and bounding-box highlight overlays linked to extracted fields and line items (PDF points for PDFs, image pixels for PNG/JPEG).
- **Three-way transaction association:** Groups one PO, one GRN, and one supplier invoice into a transaction, with PO-reference-based suggestions for unlinked GRNs and invoices.
- **Line matching and deterministic ruleset (`v1`):**
  - One-to-one matching in order: exact normalized SKU → exact normalized description → RapidFuzz `token_ratio` (default threshold `80.0`, ambiguity margin `5.0`) → manual review.
  - Checks: missing documents, unextracted documents, missing important fields, currency guard (INR only), incompatible units, ambiguous matches, extra/missing invoice lines, unmatched GRN lines, quantity over received/ordered, unit price mismatch, line and document total arithmetic, and invalid legacy numeric DB fields.
  - Deduplicates potentially affected exposure per line group so overlapping quantity and price findings are not double-counted.
- **Potential duplicate invoice detection:** Compares earlier stored supplier tax invoices using effective identity (`corrected_value` → `normalised_value` → `raw_value`) for supplier GSTIN and normalized invoice number, with invoice date and stated total as supporting indicators.
- **Human review and audit history:** Findings can be marked reviewed (`false_positive` or `accepted_exception` with a required reason for exceptions) while preserving the original finding and full append-only review history.
- **PDF reconciliation reports:** Generates downloadable ReportLab PDF reports including status, ruleset/extractor versions, line comparisons, findings, review decisions, and the required disclaimer.
- **Local reliability and cleanup:** Startup recovery for interrupted processing jobs, SQLite partial unique index preventing duplicate active jobs per document, coordinated in-process locks around delete/reconcile/report paths, and a fail-closed cleanup recovery command ([`backend/cleanup_pending.py`](backend/cleanup_pending.py)).

---

## 3. Architecture

All processing, storage, and static asset serving happen locally on the user's computer:

```text
Browser (React + TypeScript production build)
        |  HTTP on http://127.0.0.1:8000
        v
FastAPI backend (backend/run_local.py, single process)
  - Outer pure ASGI LocalSecurityMiddleware (loopback, Host, Origin, headers)
  - FastAPI BackgroundTasks for document processing
  - PyMuPDF native PDF extraction + PNG evidence rendering
  - Optional isolated .venv-ocr subprocess (RapidOCR / ONNX Runtime, CPU-only)
  - RapidFuzz line matching + deterministic ruleset v1 (Python Decimal)
  - ReportLab PDF report generation
        |
        +--> data/app.db       SQLite database (SQLAlchemy ORM)
        +--> data/uploads/     Uploaded files (opaque 32-hex filenames)
        +--> data/pages/       Cached rendered PNG pages for evidence view
        +--> data/reports/     Cached generated reconciliation PDF reports
```

There are no cloud APIs, no external LLM calls, no CDN assets, no browser storage (`localStorage`/`sessionStorage`/`indexedDB`), no service worker, and no telemetry.

---

## 4. Privacy and Security

- **Local binding:** The canonical launcher ([`backend/run_local.py`](backend/run_local.py)) binds Uvicorn strictly to `127.0.0.1`. It does not expose a flag to bind to `0.0.0.0` or LAN interfaces.
- **Request protections:** `LocalSecurityMiddleware` checks that the peer socket is loopback, requires exactly one valid local `Host` header, blocks cross-site/untrusted/missing `Origin` headers on state-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`), and sets `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer` on responses (including `400`/`403`/`500` errors).
- **Storage safety:** Opaque random storage keys, strict containment checks (`is_relative_to`) before reading/writing/deleting under `data/`, atomic write-and-replace for cached pages and reports, and `Cache-Control: private, no-store` on document, page, and report endpoints.
- **Document deletion:** Confirmed `DELETE /api/documents/{id}?confirm=true` deletes the stored file, cached page PNGs, extracted fields/line items, jobs, content-bearing audit rows for that document, and cached PDF reports for linked runs. Reconciliation runs and findings are preserved intentionally for history. Any post-commit disk cleanup failure logs an opaque `document_cleanup_incomplete` audit event and can be retried with:

  ```powershell
  .venv-backend\Scripts\python.exe backend\cleanup_pending.py
  ```

  Cached-report cleanup retries require a valid explicit `affected_run_ids` allow-list of positive integers and fail closed when metadata is missing or malformed.

**Explicit security boundaries:** LedgerLens is a single-user local application without login or role-based access control. It does **not** claim zero risk, forensic or permanent erasure from disk media/OS caches/backups/SQLite free pages, or protection against malware running as the same operating-system user.

---

## 5. Known Limitations

- **Optional separate OCR environment:** Offline OCR is **not** bundled inside `.venv-backend`. To process scanned PDFs or PNG/JPEG uploads automatically, install the optional `.venv-ocr` environment (~299 MB on disk). Without `.venv-ocr` (or with `LEDGERLENS_OCR_ENABLED=false`), scanned PDFs and image uploads are accepted, stored safely, and marked `requires_ocr`.
- **OCR limits and scores:** RapidOCR works best on clean printed English scans and may omit word spaces on dense layouts. RapidOCR recognition scores reflect text-reading scores only—not business-value accuracy guarantees—so flagged values require human verification. Handwritten, heavily blurred, stamped, or skewed scans may fail or require manual correction.
- **Single-user, single-process deployment:** No authentication. Startup job recovery and in-process lock registries assume **one backend process per SQLite database file**.
- **Currency, language, and date scope:** INR only (non-INR documents are flagged and downgraded to `Needs review`); English only; synthetic document parsing expects Indian `DD-MM-YYYY` dates.
- **Template limitations:** Native and OCR table extraction supports the project's three synthetic layout families (A, B, and C). Arbitrary external invoice templates may yield partial header fields and a `line_items_not_found` warning. Multi-page extraction requires continuation pages to repeat a recognized table header.
- **No unit conversion engine:** Unit comparison uses exact normalized equality; different units (e.g., `NOS` vs `BOX`) produce `incompatible_units` (`Needs review`).
- **Offline reload behavior:** Assets and API routes work offline while the local backend is running. Because there is no service worker, reloading the browser after stopping the server will fail to connect.
- **SQLite journaling:** Uses default `journal_mode=delete` rather than WAL mode.

---

## 6. Technology Stack

| Layer | Packages / Tools |
|---|---|
| Backend runtime | Python 3.11, FastAPI `0.169.1`, Uvicorn `0.58.0`, Pydantic `2.14.4` |
| Database | SQLite, SQLAlchemy `2.1.10` (`PRAGMA foreign_keys=ON`) |
| Document & rules | PyMuPDF `2.3`, RapidFuzz `4.0.1`, ReportLab `5.2.0`, Python `Decimal` |
| Optional offline OCR | Separate `.venv-ocr`: `rapidocr-onnxruntime` `1.4.4` (Apache-2.0), CPU-only `onnxruntime` `1.32.0`, bundled PP-OCRv4 ONNX models (~15.4 MB) |
| Backend testing | Pytest `9.2.0`, httpx `0.29.0` |
| Frontend | React `18.3.1`, TypeScript `5.7.2`, Vite `7.3.8`, `@vitejs/plugin-react` `4.7.0`, PostCSS `8.5.35`, Tailwind CSS `3.4.16`, Radix Dialog `1.1.4`, Lucide icons `0.468.0`, React Router `7.18.8` |
| Frontend testing | Vitest `4.1.12`, Testing Library, jsdom `31.3.0`, `@types/node` `22.20.8` |

Exact pinned versions live in [`backend/requirements.txt`](backend/requirements.txt), [`tools/requirements.txt`](tools/requirements.txt), and [`frontend/package.json`](frontend/package.json) / [`frontend/package-lock.json`](frontend/package-lock.json).

---

## 7. Windows Installation & Launch (PowerShell)

### Prerequisites

| Tool | Declared minimum | Tested version (Windows AMD64) |
|---|---|---|
| Python | `>=3.11` (from `fastapi`, `uvicorn`, `sqlalchemy`, `pymupdf`, `python-multipart`, `rapidfuzz` metadata) | `Python 3.11.9` |
| Node.js | `^22.22.2 \|\| ^24.15.0 \|\| >=26.0.0` (from `jsdom 31.3.0`; `vite 7.3.8` requires `^20.19.0 \|\| >=22.12.0`, `vitest 4.1.12` requires `^20 \|\| ^22 \|\| >=24`) | `Node.js v24.19.0` |
| npm | bundled with Node.js | `npm 11.16.0` |
| Git | optional if downloading an archive | `git 2.45.2.windows.1` |
| Shell | Windows PowerShell 5.1+ | Windows PowerShell |

### Fresh Installation

Run from the repository root (`LedgerLens\`):

```powershell
# 1. Clone the repository (if not already present)
git clone https://github.com/nareshkumavat/LedgerLens.git
cd LedgerLens

# 2. Create and populate the backend virtual environment
python -m venv .venv-backend
.venv-backend\Scripts\python.exe -m pip install -r backend\requirements.txt

# 3. Install frontend dependencies from the committed lockfile and build
cd frontend
npm ci
npm run build
cd ..
```

### Optional Offline OCR Setup (`.venv-ocr`)

Only needed if you want to extract text automatically from scanned PDFs or PNG/JPEG uploads. Everything runs locally on CPU with no API keys or cloud uploads:

```powershell
python -m venv .venv-ocr
.venv-ocr\Scripts\python.exe -m pip install rapidocr-onnxruntime==1.4.4
```

LedgerLens auto-detects `.venv-ocr\Scripts\python.exe` at runtime. Optional environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `LEDGERLENS_OCR_ENABLED` | `true` | Set to `false` to disable offline OCR (scanned/image files become `requires_ocr`). |
| `LEDGERLENS_OCR_PYTHON` | auto-detected `.venv-ocr` | Custom path to a Python executable with `rapidocr-onnxruntime` installed. |
| `LEDGERLENS_OCR_DPI` | `150` | PDF render DPI for scanned pages (`72`–`300`). |
| `LEDGERLENS_OCR_TIMEOUT_SECONDS` | `120` | Per-document OCR subprocess timeout (`5`–`600`). |
| `LEDGERLENS_OCR_LOW_CONFIDENCE_THRESHOLD` | `0.85` | Items scoring below this receive the `low_ocr_confidence` review flag (`0.0`–`1.0`). |

### Generate Synthetic Demo Samples (Required on a Fresh Clone for the Exhibition Demo)

Generated PDFs, specs, and ground-truth JSON files under `samples/` are **ignored by Git** and are absent on a fresh clone. Install `tools\requirements.txt` into `.venv` and run the deterministic generator:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r tools\requirements.txt
.venv\Scripts\python.exe tools\generate_samples.py
.venv\Scripts\python.exe tools\check_consistency.py
```

This creates 30 transaction specs, 88 selectable-text PDFs in `samples/demo_clean/`, and 30 ground-truth files in `samples/ground_truth/` (fixed seed `20270128`).

### Normal Startup and Shutdown

Start LedgerLens from the project root using the canonical loopback-only launcher:

```powershell
.venv-backend\Scripts\python.exe backend\run_local.py
```

- Opens on: **`http://127.0.0.1:8000`**
- Serves both `/api/*` and the built React frontend from `frontend/dist/`.
- Uploading a file through the UI automatically queues background processing (the `Process` or `Retry` button appears only for unprocessed or retryable failed documents).
- Optional port override: `--port 8080` or `$env:LEDGERLENS_PORT = "8080"`.
- **Do not** run `uvicorn --host 0.0.0.0`.
- **Shutdown:** Press `Ctrl+C` in the terminal running `run_local.py` and wait for Uvicorn to exit.

### Environment Variables

All overrides are validated strictly in [`backend/app/config.py`](backend/app/config.py):

| Variable | Default | Purpose |
|---|---|---|
| `LEDGERLENS_DATA_DIR` | `data/` | Local directory for SQLite DB, uploads, page PNGs, and reports |
| `LEDGERLENS_PORT` | `8000` | Loopback TCP port (`1–65535`) used by `backend/run_local.py` |
| `LEDGERLENS_MAX_UPLOAD_BYTES` | `10485760` (10 MiB) | Max upload size (`1` to `104857600`) |
| `LEDGERLENS_MAX_PDF_PAGES` | `20` | Max PDF pages (`1–500`) |
| `LEDGERLENS_MAX_IMAGE_PIXELS` | `40000000` (40 MP) | Max decoded image pixels (`1–200000000`) |
| `LEDGERLENS_MAX_PDF_PAGE_POINTS` | `2500.0` | Max PDF side length in points (`> 0` to `20000`) |
| `LEDGERLENS_ALLOWED_ORIGINS` | `127.0.0.1`/`localhost`/`[::1]` on `8000` and `5173` | Comma-separated trusted origins |
| `LEDGERLENS_FUZZY_THRESHOLD` | `80.0` | RapidFuzz description match threshold (`0–100`) |
| `LEDGERLENS_FUZZY_MARGIN` | `5.0` | Minimum score gap before ambiguity (`0–100`) |

### Common Windows Troubleshooting

- **Blank page or API JSON only at `/`:** `frontend/dist/index.html` is missing. Run `cd frontend; npm ci; npm run build; cd ..` and restart `run_local.py`.
- **Port already in use:** Pass a different port (e.g., `--port 8080`) or stop the existing `run_local.py` terminal.
- **Invalid environment configuration error on startup:** Check any `LEDGERLENS_*` variables in your current PowerShell session (`Get-ChildItem Env:LEDGERLENS_*`).
- **Database already exists:** `init_db()` safely preserves existing data, adds any post-Phase-2A columns in place, ensures the active-job unique index, and fails leftover `queued`/`running` jobs from a crashed previous process.
- **Permission error / locked DB on Windows:** Ensure only one backend process is using the target data directory. Do not disable `LocalSecurityMiddleware` or origin checks as a workaround.
- **Paths with spaces:** Quote paths in PowerShell when passing `--data-dir` or custom environment variables.

---

## 8. Project Structure

```text
LedgerLens/
├── backend/
│   ├── app/
│   │   ├── api/            # REST routes (health, documents, jobs, transactions, findings, overview, reports)
│   │   ├── models/         # SQLAlchemy ORM models
│   │   ├── schemas/        # Pydantic request/response schemas
│   │   ├── services/       # ingest, extract/, matching, rules/, duplicates, reconcile, report, evidence, storage, cleanup, locks
│   │   ├── config.py       # Central app name, disclaimer, privacy claim, Settings.from_env()
│   │   ├── database.py     # SQLite engine, foreign keys, idempotent schema/index setup
│   │   └── main.py         # FastAPI app factory, LocalSecurityMiddleware, SPAStaticFiles
│   ├── tests/              # Backend unit, API, security, ground-truth, and demo-env tests
│   ├── cleanup_pending.py  # Safe retry CLI for incomplete document deletion cleanups
│   ├── demo_env.py         # Isolated demo directory init/reset/start CLI
│   ├── requirements.txt    # Pinned backend Python dependencies
│   └── run_local.py        # Canonical 127.0.0.1-only Uvicorn launcher
├── frontend/
│   ├── src/
│   │   ├── components/     # Layout, EvidenceViewer, StatusBadges, Toast, ui/
│   │   ├── lib/            # API client, TypeScript types, labels, extraction helpers
│   │   ├── pages/          # Overview, Documents, ExtractionReview, Transactions, NewTransaction, TransactionDetail
│   │   └── test/           # Vitest setup and integration tests
│   ├── package.json
│   ├── package-lock.json
│   └── vite.config.ts
├── scripts/
│   ├── start-demo.ps1      # PowerShell wrapper for isolated demo startup
│   └── reset-demo.ps1      # PowerShell wrapper for confirmed demo reset
├── tools/                  # Synthetic dataset generator, consistency checker, OCR probe
├── samples/                # Generated synthetic PDFs, specs, and ground truth (Git-ignored)
├── docs/
│   ├── DECISIONS.md        # Engineering decision log and measured results
│   ├── PROJECT_BRIEF.md    # Product specification
│   └── DEMO_RUNBOOK.md     # 5–8 minute live exhibition demonstration guide
├── tests/                  # Phase 1 synthetic generator tests
└── README.md
```

---

## 9. Testing and Verification

Run from the repository root:

```powershell
# Backend test suite
.venv-backend\Scripts\python.exe -m pytest backend\tests -q

# Synthetic sample consistency checker (requires .venv and generated samples)
.venv\Scripts\python.exe tools\check_consistency.py

# Frontend checks
cd frontend
npm run test:unit
npm run test:integration
npm run typecheck
npm run build
cd ..
```

All dataset accuracy and matching measurements in [`docs/DECISIONS.md`](docs/DECISIONS.md) come from **synthetic data** generated by this project, not real-world business accuracy claims.

---

## 10. Exhibition Demonstration

See **[`docs/DEMO_RUNBOOK.md`](docs/DEMO_RUNBOOK.md)** for the full 5–8 minute live exhibition walkthrough, exact verified sample sets (`TXN-0001` matched and `TXN-0007` discrepancy), presenter notes, failure recovery, and backup sequence. See **[`docs/EXHIBITION_CHECKLIST.md`](docs/EXHIBITION_CHECKLIST.md)** for the pre-venue, venue, and backup checklist.

Quick demo launch (uses isolated `demo_data/`, never touches `data/` or `samples/`):

```powershell
# Start isolated demo server on http://127.0.0.1:8000
.\scripts\start-demo.ps1

# Reset ONLY demo_data/ (requires explicit confirmation switch)
.\scripts\reset-demo.ps1 -ConfirmDemoReset
```

---

## 11. License and Contributing

No `LICENSE` file is currently present in this repository. All rights remain with the project authors; do not redistribute or deploy outside the exhibition/review context without explicit permission from the team.

This project is developed as a university software engineering exhibition project (TECH EXPO 2027, Parul University, PIET). If you find issues or review notes, keep changes local-first, avoid introducing cloud services or floating-point money math, and run the verification suite in Section 9.
