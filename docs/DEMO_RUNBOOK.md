# LedgerLens — Exhibition Demonstration Runbook

- **Target duration:** 5–8 minutes
- **Environment:** Isolated local demo directory (`demo_data/`, bound strictly to `http://127.0.0.1:8000`)
- **Sample source:** `samples/demo_clean/` (synthetic documents generated deterministically by `tools/generate_samples.py` — **never modify original sample files**)

> All documents shown in this demo are **synthetic demo data** marked `SAMPLE` / `DEMO DATA`. Every discrepancy is presented as a **review item**, never as proof of fraud.

---

## Pre-Demo Setup (Before Evaluators Arrive)

1. Confirm the repository is built and tested (see [`README.md`](../README.md)).
2. **On a fresh clone only** (generated PDFs under `samples/` are Git-ignored and absent after `git clone`), generate and verify the deterministic synthetic samples:
   ```powershell
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r tools\requirements.txt
   .venv\Scripts\python.exe tools\generate_samples.py
   .venv\Scripts\python.exe tools\check_consistency.py
   ```
3. Reset only the isolated demo environment (optional, if starting clean):
   ```powershell
   .\scripts\reset-demo.ps1 -ConfirmDemoReset
   ```
   This script refuses to touch `data/`, `samples/`, or any directory lacking `.ledgerlens-demo-marker.json`.
4. Start the demo server from the project root:
   ```powershell
   .\scripts\start-demo.ps1
   ```
   - Confirm the banner prints: `URL: http://127.0.0.1:8000`, `Bind address: 127.0.0.1`, and `Demo data dir: ...\demo_data`.
   - To use another port (for example `8080`): `.\scripts\start-demo.ps1 -Port 8080`.
5. Open **`http://127.0.0.1:8000`** in Chrome/Edge.
6. Keep File Explorer open to `samples\demo_clean\` so you can pick the exact files smoothly without switching directories during the live talk:
   - **Matched set (`TXN-0001`):** `txn_0001_po.pdf`, `txn_0001_grn.pdf`, `txn_0001_invoice.pdf`
   - **Discrepancy set (`TXN-0007`):** `txn_0007_po.pdf`, `txn_0007_grn.pdf`, `txn_0007_invoice.pdf`

---

## Selected Verified Demo Sets

Both sets have been verified end-to-end against the real backend API and ReportLab generator:

| Property | Clean Matched Set (`TXN-0001`) | Discrepancy Set (`TXN-0007`) |
|---|---|---|
| Files | `txn_0001_po.pdf`, `txn_0001_grn.pdf`, `txn_0001_invoice.pdf` | `txn_0007_po.pdf`, `txn_0007_grn.pdf`, `txn_0007_invoice.pdf` |
| Layouts shown | PO: Template B · GRN: Template C · Invoice: Template A | PO: Template B · GRN: Template C · Invoice: Template A |
| Supplier | Cauvery Demo Hardware Distributors (`33AAHFC3456P1Z5`) | Sahyadri Demo Metals Pvt. Ltd. (`27AAECS1234F1ZO`) |
| Tax type | Intra-state (CGST + SGST) | Inter-state (IGST) |
| PO / GRN / Invoice # | `PO-2026-1001` / `GRN-2026-2001` / `CDH/2026-27/001` | `PO-2026-1007` / `GRN-2026-2007` / `SDM/2026-27/007` |
| Totals | All `INR 43,317.80` | PO & Invoice `INR 88,004.40` · GRN `INR 85,101.60` |
| Reconciliation status | **`Matched`** | **`Discrepancy`** |
| Findings | `0` findings · `INR 0.00` exposure | `1` finding: `quantity_exceeds_received` (`high`) |
| Line matches | 4/4 `sku` · `auto` · score `100.00` | 4/4 `sku` · `auto` · score `100.00` (different row orders) |
| PDF report | 2 pages · includes disclaimer & `Matched` | 3 pages · includes disclaimer, `Discrepancy`, and `2460.00` |

---

## Live Demo Script (5–8 Minutes)

### Part 1 — Introduction (~45 sec)

- **UI screen:** `Overview` (`/`)
- **Action:** Point to the sidebar (`Local-first` box: *"Your documents never leave your computer."*) and the bottom disclaimer.
- **Presenter note:** *"Small and medium businesses receive three documents for every purchase: a Purchase Order (what they ordered), a Goods Received Note (what their receiving team actually accepted), and a Supplier Tax Invoice (what the supplier is billing). Checking only PO vs. Invoice misses short deliveries. LedgerLens reads all three locally and runs deterministic rules to flag inconsistencies for human review."*

---

### Part 2 — Upload & Extraction (~60–90 sec)

- **UI action:** Navigate to **`Documents`** (`/documents`). Upload the three `TXN-0001` PDFs one by one via **`Upload a document`**:
  - `txn_0001_po.pdf`
  - `txn_0001_grn.pdf`
  - `txn_0001_invoice.pdf`
- **API outcome:** Each upload returns `201 Created` (file-signature validated and saved under an opaque random filename in `demo_data/uploads/`), and **the UI automatically triggers `POST /api/documents/{id}/process` (`202 Accepted`)**—you do not need to click a separate `Process` button. (`Process` or `Retry` only appears if a document was left unprocessed or a non-OCR failure occurred.)
- **Expected visible result:**
  - `txn_0001_po.pdf` → `Purchase Order`, `Awaiting review` (`12` header fields, `4` line items)
  - `txn_0001_grn.pdf` → `Goods Receipt Note`, `Awaiting review` (`13` header fields, `4` line items)
  - `txn_0001_invoice.pdf` → `Supplier Tax Invoice`, `Awaiting review` (`14` header fields, `4` line items)
- **Optional safe correction demo (if time allows):** Open `txn_0001_grn.pdf` (`Review` button or `Inspect` → extraction review), explain that `raw`, `normalised`, and `corrected` values are stored separately, and note that native extraction leaves `confidence` empty instead of inventing a score. Avoid altering numeric totals or document numbers right before running the clean match—or use the `received_by` field (e.g., `Stores (Demo) - Dock A`) and click **`Save changes`** so reconciliation stays `Matched`.
- **Evaluator note:** *"The extractor never overwrites the original document text or raw values, and it never invents confidence percentages."*

---

### Part 3 — Source Evidence Viewer (~45–60 sec)

- **UI action:** Open **`Documents` → `txn_0001_invoice.pdf`** → **`Review`** (`/documents/{id}`).
- **Action:** Click a field's source-page button (for example, `View source page 1 for Document number`). Use **`Zoom in`**, **`Zoom out`**, and **`Fit width`**. (On a multi-page PDF, demonstrate **`Previous`** / **`Next`**.)
- **Expected visible result:** The locally rendered PNG page appears in the Source evidence dialog with a rose bounding-box overlay directly on the extracted text/row on page 1. Press `Escape` or click `×` when finished.
- **API outcome:** `GET /api/documents/{id}/pages/1` serves a cached PNG rendered by PyMuPDF with `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.
- **Evaluator note:** *"Every extracted value keeps its page number and exact coordinates. Reviewers can jump straight back to the original page instead of trusting a black box."*

---

### Part 4 — Clean Matched Transaction (`TXN-0001`) (~60 sec)

- **UI action:** Go to **`Transactions`** → **`New transaction`** (`/transactions/new`).
  1. Select `txn_0001_po.pdf` in **Purchase Order (PO)**.
  2. LedgerLens automatically fetches suggestions (`po_reference` matches `PO-2026-1001`) and **auto-selects** `txn_0001_grn.pdf` and `txn_0001_invoice.pdf`.
  3. Click **`Create transaction`**.
  4. On the transaction detail page, click **`Run reconciliation`**.
- **API outcome:** `POST /api/transactions/{id}/reconcile` runs ruleset `v1` (`extractor_version: native-pdf-v1`) synchronously and stores a versioned run.
- **Expected visible result:**
  - Status badge: **`Matched`**
  - Findings: **`0`**
  - Total potentially affected amount: **`INR 0.00`**
  - Item matches: **4/4** matched by **`sku`** (`auto`, score `100.00`).
- **Evaluator note:** *"Notice the three documents use completely different layouts (Templates A, B, and C), yet LedgerLens matches all four products cleanly using SKU/text normalization—not raw page position."*

---

### Part 5 — Discrepancy Transaction (`TXN-0007`) (~90 sec)

- **UI action:** Go to **`Documents`** and upload (auto-processes in the background):
  - `txn_0007_po.pdf` (`11` fields, `4` line items)
  - `txn_0007_grn.pdf` (`12` fields, `4` line items)
  - `txn_0007_invoice.pdf` (`13` fields, `4` line items)
- **UI action:** Go to **`Transactions`** → **`New transaction`**, select `txn_0007_po.pdf` (LedgerLens auto-selects the matching GRN and Invoice via `PO-2026-1007`), click **`Create transaction`**, then click **`Run reconciliation`**.
- **Expected visible result:**
  - Status badge: **`Discrepancy`**
  - Findings: **`1` open finding** (`quantity_mismatch` / **`quantity_exceeds_received`**)
  - Item: **`CB-10MM`** (Copper Busbar 10 mm) — **matched across different row positions** (PO row `0`, GRN row `1`, Invoice row `2`).
  - Compared values:
    - Ordered (`PO`): **`72`** KG
    - Accepted (`GRN`): **`69`** KG
    - Invoiced (`Invoice`): **`72`** KG
    - Difference: **`3`** units
  - Potentially affected amount: **`INR 2460.00`** (`3 × 820.00` taxable value)
  - Exact explanation shown:
    > *"The invoice quantity (72) is higher than the accepted quantity recorded in the GRN (69) by 3 units. The PO ordered 72 units. Verify whether the excess quantity was received separately or is still pending. Potentially affected amount: INR 2460.00."*
  - Evidence links point directly to `txn_0007_po.pdf` (page 1), `txn_0007_grn.pdf` (page 1), and `txn_0007_invoice.pdf` (page 1).
- **Human review (optional 15 sec):** Click the finding → point out **`Mark reviewed`**, **`Accept exception`** (requires a written reason), and **`False positive`**. Explain that LedgerLens keeps the original finding untouched and appends review history.
- **Evaluator note:** *"A PO-vs-Invoice check would miss this because both say 72. Three-way matching catches that only 69 were accepted on the GRN. We deliberately separate extraction, matching, deterministic Decimal rules, and human review—and we never label a discrepancy as fraud."*

---

*Measured timing note (Phase 2.2 real Chrome rehearsal):* All automated browser steps across Parts A and B complete in **`~13.4s`** total machine execution (`upload/process ~1–2s` per 3-document set, `reconcile ~0.7–1.2s`, `PDF report download ~0.3s`), leaving generous room for narration and questions within the **5–8 minute** slot.

---

### Part 6 — Download PDF Reconciliation Report (~45 sec)

- **UI action:** On the `TXN-0007` transaction detail page, click **`Download PDF report`**.
- **API outcome:** `GET /api/reports/{run_id}` returns `application/pdf` (`attachment; filename="ledgerlens-report-run-<id>.pdf"`, `Cache-Control: private, no-store`).
- **Expected visible result:** Opens a **3-page** ReportLab PDF containing:
  - Status **`Discrepancy`**
  - Ruleset version `v1` and extractor version `native-pdf-v1`
  - Finding summary (`2460.00`) and document provenance
  - Exact required disclaimer (*"All findings require human verification..."*)
- *(For `TXN-0001`, the report is 2 pages with status `Matched`.)*

---

### Part 7 — Privacy & Architecture Wrap-Up (~30 sec)

- **Talking points:**
  - *"Everything ran on `127.0.0.1` right on this laptop—no cloud OCR, no LLM API, no external fonts or CDNs."*
  - *"Be transparent: the web UI is served by the local Python backend, so a full browser reload requires the local server to be running."*
  - *"Your documents stay inside the isolated local application folder (`demo_data/` for this demo, `data/` in normal use)."*
  - Stop the server later with `Ctrl+C` in the PowerShell window.

---

## Technical Q&A Cheat Sheet

- **How is money calculated?** Python `Decimal` only (rounded half up to paise) stored as decimal strings in SQLite—never binary floats or SQLite `REAL`.
- **Does it use an LLM?** No. Extraction uses PyMuPDF layout/text coordinates; line matching uses SKU/text normalization + RapidFuzz; reconciliation uses deterministic pure functions (`ruleset v1`).
- **What about scanned PDFs / images?** If the optional local `.venv-ocr` environment (`rapidocr-onnxruntime==1.4.4`, Apache-2.0) is installed, LedgerLens routes PNG/JPEG uploads and low-text PDF pages through an isolated CPU-only offline OCR subprocess (~4.3 s/page median on synthetic scans; zero cloud calls). Without `.venv-ocr`, files are stored safely and marked `requires_ocr`.
- **How are concurrent operations handled?** SQLite enforces one active job per document via a partial unique index (`uq_jobs_active_target_type`), startup fails leftover interrupted jobs, and in-process lock ordering (`transaction_lock → document_lock → sorted run_locks`) serializes reconciliation, report caching, and document deletion.
- **What happens if a document is deleted?** Confirmed deletion removes the file, cached page PNGs, extracted rows, jobs, content-bearing audit rows for that document, and cached reports for linked runs while preserving historical run records.

---

## Failure Recovery Steps

| Issue | Recovery |
|---|---|
| Port `8000` already in use | Run `.\scripts\start-demo.ps1 -Port 8080` and open `http://127.0.0.1:8080`. |
| Missing `frontend/dist/index.html` | Run `cd frontend; npm ci; npm run build; cd ..`, then restart `.\scripts\start-demo.ps1`. |
| Scanned PDF or image shows `Requires OCR` | Install the optional offline OCR environment: `python -m venv .venv-ocr; .venv-ocr\Scripts\python.exe -m pip install rapidocr-onnxruntime==1.4.4`, then click **Retry**. |
| Browser shows connection error after server stop | Restart `.\scripts\start-demo.ps1` and refresh the page (no service worker is used). |
| Wrong file uploaded or messy state | Delete the extra document via the UI (`Remove` + confirm), or stop the server (`Ctrl+C`), run `.\scripts\reset-demo.ps1 -ConfirmDemoReset`, and restart. |
| Leftover pending disk cleanup error | Run `.venv-backend\Scripts\python.exe backend\cleanup_pending.py` (with `$env:LEDGERLENS_DATA_DIR = "$PWD\demo_data"`). |

---

## Honest Backup Demo Sequence (If Live Processing Stalls)

If you need to save time between evaluator groups without misleading the audience:

1. Pre-load `TXN-0001` and `TXN-0007` through the **real** upload → process → reconcile flow **before** the session begins in `demo_data/`.
2. State clearly to evaluators: *"These two transactions were already processed locally earlier in this demo environment; I can re-run reconciliation or open the generated report live right now."*
3. Never present pre-processed rows or previously downloaded PDFs as live ingestion.
4. Keep the live **Reconcile** button and **Download PDF report** button ready as quick, sub-second live steps.
