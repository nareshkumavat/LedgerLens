# LedgerLens — Exhibition Checklist

Use this checklist before travelling to the exhibition venue (TECH EXPO 2027, Parul University, PIET) and on the demo table.

> **Privacy note:** Keep only synthetic demo documents under `samples/demo_clean/` on the exhibition laptop. Do not load real supplier invoices or personal records into `demo_data/`.

---

## 1. Before Leaving for the Venue (Internet Needed Once)

- [ ] Pull or verify the intended Git commit on `main` (`git status -sb` clean).
- [ ] Confirm runtime versions installed (`Python >=3.11`, `Node.js ^22.22.2 || ^24.15.0 || >=26.0.0`; tested with `Python 3.11.9`, `Node.js v24.19.0`, `npm 11.16.0`).
- [ ] Backend virtual environment created and dependencies installed:
  ```powershell
  python -m venv .venv-backend
  .venv-backend\Scripts\python.exe -m pip install -r backend\requirements.txt
  ```
- [ ] Frontend dependencies installed from lockfile and production bundle built:
  ```powershell
  cd frontend
  npm ci
  npm run build
  cd ..
  ```
- [ ] Confirm `frontend\dist\index.html` exists.
- [ ] Sample tooling virtual environment installed, synthetic PDFs generated, and verified:
  ```powershell
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install -r tools\requirements.txt
  .venv\Scripts\python.exe tools\generate_samples.py
  .venv\Scripts\python.exe tools\check_consistency.py
  ```
- [ ] Confirm all six primary demo PDFs exist under `samples\demo_clean\`:
  - `txn_0001_po.pdf`, `txn_0001_grn.pdf`, `txn_0001_invoice.pdf` (Matched)
  - `txn_0007_po.pdf`, `txn_0007_grn.pdf`, `txn_0007_invoice.pdf` (Discrepancy)
- [ ] Initialize the isolated demo directory (optional reset if previously used):
  ```powershell
  .\scripts\reset-demo.ps1 -ConfirmDemoReset
  ```
- [ ] Rehearse both workflows (`TXN-0001` and `TXN-0007`) end-to-end in Chrome/Edge following [`docs/DEMO_RUNBOOK.md`](DEMO_RUNBOOK.md).
- [ ] Inspect both downloaded PDF reports (2 pages for `TXN-0001`, 3 pages for `TXN-0007`).
- [ ] Test offline behavior once with Wi-Fi **turned off** while the demo server is running.
- [ ] Verify laptop battery is charged and pack the **laptop charger** (plus HDMI/display adapter if needed).
- [ ] Keep a local backup copy of the repository folder and pre-generated sample PDFs on a USB drive or second team laptop (no secrets or real business data).

---

## 2. At the Venue (Offline Ready)

- [ ] Plug in laptop power and connect to display/projector (if used).
- [ ] Close unrelated browser tabs and distracting desktop notifications.
- [ ] Open File Explorer to `samples\demo_clean\` so files are one click away during upload.
- [ ] Start the isolated loopback demo server from the project root:
  ```powershell
  .\scripts\start-demo.ps1
  ```
- [ ] Confirm the banner prints:
  - `URL: http://127.0.0.1:8000`
  - `Bind address: 127.0.0.1`
  - `Demo data dir: ...\demo_data`
- [ ] Open `http://127.0.0.1:8000` in Chrome/Edge and verify the Overview screen loads with the privacy claim and disclaimer.
- [ ] Run one quick sanity check before evaluators arrive (upload/process/reconcile or inspect pre-loaded backup).
- [ ] Keep [`docs/DEMO_RUNBOOK.md`](DEMO_RUNBOOK.md) open on a second window or printed sheet for quick recovery steps.

---

## 3. Backup Plan (If Something Goes Wrong)

- **Port `8000` already in use:** Stop the old server terminal, or start on another port:
  ```powershell
  .\scripts\start-demo.ps1 -Port 8080
  ```
  Then open `http://127.0.0.1:8080`.
- **Missing `frontend\dist\index.html`:** Run `cd frontend; npm ci; npm run build; cd ..` (requires local `node_modules` or internet if running `npm ci` fresh).
- **Messy demo state between evaluator groups:** Press `Ctrl+C` to stop the server, then reset **only** `demo_data\`:
  ```powershell
  .\scripts\reset-demo.ps1 -ConfirmDemoReset
  .\scripts\start-demo.ps1
  ```
  *(Never delete `data\` or `samples\`.)*
- **Time-limited evaluator slot:** Keep `TXN-0001` and `TXN-0007` pre-processed locally in `demo_data\` and state honestly that *"these documents were processed locally earlier in this demo environment."* You can still re-click **`Run reconciliation again`** and **`Download PDF report`** live.
- **Pre-generated PDF report backup:** If a PDF viewer hangs, keep one previously generated sample report per case in a separate backup folder (clearly labeled as previously generated).
- **Browser reload fails after stopping server:** Expected—there is no service worker. Restart `.\scripts\start-demo.ps1` and refresh the page.
- **Clean shutdown at end of day:** Press `Ctrl+C` in the server PowerShell window and wait for Uvicorn to finish exiting before closing the laptop.
