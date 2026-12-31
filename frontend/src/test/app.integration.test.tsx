import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import App from '../App'
import * as api from '../lib/api'
import type { DocumentOut, ExtractionOut, ReconciliationResult, TransactionOut } from '../lib/types'
import { bboxToPercent, formatPercent, parsePageMeta } from '../lib/evidence'
import { summariseResult } from '../lib/extraction'
import { formatINR } from '../lib/labels'
import { TEST_BASE_URL, TEST_DATA_DIR, TEST_FIXTURE_DIR } from './testPaths'

const here = path.dirname(fileURLToPath(import.meta.url))
const projectRoot = path.resolve(here, '../../..')
const fixtureScript = path.join(here, 'helpers', 'fixture_tools.py')

const DISCLAIMER =
  'LedgerLens identifies potential inconsistencies in business documents. All findings require human verification. The system does not determine fraud, approve payments, or guarantee the correctness of extracted information.'

const requests: string[] = []
const originalFetch = globalThis.fetch
let originalXhrOpen: typeof XMLHttpRequest.prototype.open

function pythonPath(): string {
  if (process.env.LEDGERLENS_PYTHON) return process.env.LEDGERLENS_PYTHON
  const venv =
    process.platform === 'win32'
      ? path.join(projectRoot, '.venv-backend', 'Scripts', 'python.exe')
      : path.join(projectRoot, '.venv-backend', 'bin', 'python')
  return fs.existsSync(venv) ? venv : 'python'
}

function samplePath(txnNo: number, docKey: string): string {
  return path.join(projectRoot, 'samples', 'demo_clean', `txn_${String(txnNo).padStart(4, '0')}_${docKey}.pdf`)
}

function pdfFile(txnNo: number, docKey: string): File {
  const filePath = samplePath(txnNo, docKey)
  return new File([fs.readFileSync(filePath)], path.basename(filePath), { type: 'application/pdf' })
}

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function uploadProcessedFile(file: File): Promise<DocumentOut> {
  const doc = await api.uploadDocument(file)
  const job = await api.processDocument(doc.id)
  let current = job
  let attempts = 0
  while (current.state !== 'completed' && current.state !== 'failed' && attempts < 100) {
    await sleep(100)
    attempts += 1
    current = await api.getJob(job.id)
  }
  if (current.state !== 'completed') throw new Error(`Processing failed: ${current.last_error}`)
  return api.getDocument(doc.id)
}

async function uploadAndProcess(txnNo: number, docKey: string): Promise<number> {
  const doc = await uploadProcessedFile(pdfFile(txnNo, docKey))
  return doc.id
}

async function setupTransaction(txnNo: number, reference: string, docs = ['po', 'grn', 'invoice']) {
  const ids: Record<string, number> = {}
  for (const key of docs) ids[key] = await uploadAndProcess(txnNo, key)
  const created = await api.createTransaction({
    po_document_id: ids.po ?? null,
    grn_document_id: ids.grn ?? null,
    invoice_document_id: ids.invoice ?? null,
    reference,
  })
  return { transaction: created, ids }
}

function renderAt(pathname: string) {
  window.history.pushState({}, '', pathname)
  return render(<App />)
}

async function waitHeading(name: string | RegExp) {
  return screen.findByRole('heading', { level: 1, name }, { timeout: 10000 })
}

async function clickNav(user: ReturnType<typeof userEvent.setup>, name: string) {
  const navs = screen.getAllByRole('navigation', { name: 'Main navigation' })
  await user.click(within(navs[0]).getByRole('link', { name }))
}

function detailCard(title: string): HTMLElement {
  const heading = screen.getByText(title)
  const card = heading.closest('div.rounded-xl')
  if (!card) throw new Error(`Card for ${title} not found`)
  return card as HTMLElement
}

function transactionIdFromPath(): number {
  const match = /\/transactions\/(\d+)/.exec(window.location.pathname)
  if (!match) throw new Error(`No transaction id in path ${window.location.pathname}`)
  return Number(match[1])
}

function findingPanel(): HTMLElement {
  const heading = screen.getByRole('heading', { name: 'Finding details' })
  const card = heading.closest('div.rounded-xl')
  if (!card) throw new Error('Finding detail panel not found')
  return card as HTMLElement
}

beforeAll(() => {
  globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    requests.push(url)
    // jsdom provides its own AbortSignal class, which Node's fetch rejects.
    // Drop the signal in the jsdom test environment only; production browsers keep it.
    if (init && 'signal' in init) {
      const { signal: _signal, ...rest } = init
      return originalFetch(input, rest)
    }
    return originalFetch(input, init)
  }) as typeof fetch
  originalXhrOpen = XMLHttpRequest.prototype.open
  XMLHttpRequest.prototype.open = function (
    this: XMLHttpRequest,
    method: string,
    url: string | URL,
    ...rest: unknown[]
  ) {
    requests.push(String(url))
    return (originalXhrOpen as unknown as (...args: unknown[]) => void).call(this, method, url, ...rest)
  } as typeof XMLHttpRequest.prototype.open
})

afterAll(() => {
  globalThis.fetch = originalFetch
  if (originalXhrOpen) XMLHttpRequest.prototype.open = originalXhrOpen
})

let txn7State: { transaction: TransactionOut; ids: Record<string, number> } | null = null

describe.sequential('LedgerLens UI integration with the real backend', () => {
  it('1. loads the application and shows an honest empty state', async () => {
    renderAt('/')
    await waitHeading('Overview')
    await screen.findByText('No transactions yet')
    expect(screen.getAllByRole('link', { name: 'Upload documents' }).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Your documents never leave your computer.').length).toBeGreaterThan(0)
    expect(screen.getByText(DISCLAIMER)).toBeInTheDocument()
    const overview = await api.getOverview()
    expect(overview.total_transactions).toBe(0)
  })

  it('2. uploads a document, shows errors, processes it, corrects the type and extraction values', async () => {
    const user = userEvent.setup()
    renderAt('/')
    await waitHeading('Overview')
    await clickNav(user, 'Documents')
    await waitHeading('Documents')

    // Upload error handling: invalid file signature from the real backend.
    const badFile = new File(['this is not a pdf'], 'fake.pdf', { type: 'application/pdf' })
    const input = screen.getByLabelText('Choose a document file')
    await user.upload(input, badFile)
    const uploadAlert = await screen.findByText('Upload failed')
    expect(uploadAlert).toBeInTheDocument()
    expect(
      await screen.findByText('The file content is not a supported PDF, PNG or JPEG file.'),
    ).toBeInTheDocument()

    // Valid upload through the UI.
    await user.upload(screen.getByLabelText('Choose a document file'), pdfFile(1, 'invoice'))
    const details = await waitFor(() => detailCard('Document details'), { timeout: 10000 })
    await within(details).findByText('txn_0001_invoice.pdf', {}, { timeout: 10000 })
    expect(within(details).getByText('application/pdf')).toBeInTheDocument()
    await within(details).findByText('Ready to check', {}, { timeout: 15000 })
    await user.click(within(details).getByRole('button', { name: 'Close document details' }))
    await waitFor(() => expect(screen.queryByText('Document details')).not.toBeInTheDocument())
    const uploadedRow = (await screen.findByText('txn_0001_invoice.pdf', {}, { timeout: 10000 })).closest('tr') as HTMLElement
    await user.click(within(uploadedRow).getByRole('button', { name: 'Inspect' }))
    const reopenedDetails = await waitFor(() => detailCard('Document details'), { timeout: 10000 })
    expect(within(reopenedDetails).getByText('txn_0001_invoice.pdf')).toBeInTheDocument()
    expect(within(reopenedDetails).getByText('application/pdf')).toBeInTheDocument()
    expect(within(reopenedDetails).getByText('Ready to check')).toBeInTheDocument()
    expect(within(reopenedDetails).getByText('Extracted')).toBeInTheDocument()
    expect(within(reopenedDetails).getAllByText('1').length).toBeGreaterThan(0)
    await waitFor(() => {
      const select = within(reopenedDetails).getByLabelText('Correct document type') as HTMLSelectElement
      expect(select.value).toBe('supplier_tax_invoice')
      expect(within(reopenedDetails).getByText('Predicted type').parentElement).toHaveTextContent('Supplier Tax Invoice')
    }, { timeout: 10000 })

    // Document-type correction, then restore the correct type.
    const typeSelect = within(reopenedDetails).getByLabelText('Correct document type')
    await user.selectOptions(typeSelect, 'goods_received_note')
    await user.click(within(reopenedDetails).getByRole('button', { name: 'Save type' }))
    await waitFor(() => {
      const select = within(reopenedDetails).getByLabelText('Correct document type') as HTMLSelectElement
      expect(select.value).toBe('goods_received_note')
      expect(within(reopenedDetails).getByText('Corrected type').parentElement).toHaveTextContent('Goods Receipt Note')
    }, { timeout: 10000 })
    expect(screen.getByText(/Corrected from Supplier Tax Invoice/)).toBeInTheDocument()
    await user.selectOptions(within(reopenedDetails).getByLabelText('Correct document type'), 'supplier_tax_invoice')
    await user.click(within(reopenedDetails).getByRole('button', { name: 'Save type' }))
    await waitFor(() => {
      const select = within(reopenedDetails).getByLabelText('Correct document type') as HTMLSelectElement
      expect(select.value).toBe('supplier_tax_invoice')
      expect(within(reopenedDetails).getByText('Corrected type').parentElement).toHaveTextContent('Supplier Tax Invoice')
    }, { timeout: 10000 })
    expect(screen.queryByText(/Corrected from/)).not.toBeInTheDocument()

    const docs = await api.listDocuments()
    const invoiceDoc = docs.items.find((doc) => doc.original_filename === 'txn_0001_invoice.pdf')
    expect(invoiceDoc).toBeTruthy()
    const beforeExtraction = await api.getExtraction(invoiceDoc!.id)
    const beforeSupplier = beforeExtraction.fields.find((field) => field.field_name === 'supplier_name')!
    const beforeLine = beforeExtraction.line_items[0]
    const originalSupplier = beforeSupplier.normalised_value ?? beforeSupplier.raw_value ?? ''
    const originalPrice = beforeLine.unit_price_norm ?? beforeLine.unit_price_raw ?? ''
    const originalDescriptionRaw = beforeLine.description_raw ?? ''
    expect(originalSupplier.length).toBeGreaterThan(0)

    // Open the extraction review screen.
    await user.click(within(reopenedDetails).getByRole('link', { name: 'Review extracted data' }))
    await waitHeading('txn_0001_invoice.pdf')
    const supplierInput = (await screen.findByLabelText('Supplier name value')) as HTMLInputElement
    await waitFor(() => expect(supplierInput.value).toBe(originalSupplier))
    const descriptionInput = screen.getByLabelText('Row 1 description') as HTMLInputElement
    const originalDescription = descriptionInput.value

    await user.clear(supplierInput)
    await user.type(supplierInput, 'Verified Supplier Name')
    await user.clear(descriptionInput)
    await user.type(descriptionInput, originalDescription + ' checked')

    const saveButton = screen.getByRole('button', { name: 'Save changes' })
    await waitFor(() => expect(saveButton).toBeEnabled())
    await user.click(saveButton)
    await screen.findByText('Corrections saved')
    await waitFor(() => expect(screen.getByLabelText('Supplier name value')).toHaveValue('Verified Supplier Name'))
    expect(screen.getByLabelText('Row 1 description')).toHaveValue(originalDescription + ' checked')
    if (originalDescriptionRaw) {
      expect(screen.getAllByText(new RegExp(originalDescriptionRaw.slice(0, 12))).length).toBeGreaterThan(0)
    }
    expect(screen.getAllByText(/Saved correction: Verified Supplier Name/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/extracted field corrected/i).length).toBeGreaterThan(0)

    // The backend kept raw, normalised and corrected values separately.
    const afterSave = await api.getExtraction(invoiceDoc!.id)
    const savedSupplier = afterSave.fields.find((field) => field.field_name === 'supplier_name')!
    expect(savedSupplier.raw_value).toBe(beforeSupplier.raw_value)
    expect(savedSupplier.normalised_value).toBe(beforeSupplier.normalised_value)
    expect(savedSupplier.corrected_value).toBe('Verified Supplier Name')
    const savedLine = afterSave.line_items.find((item) => item.id === beforeLine.id)!
    expect(savedLine.description_norm).toBe(beforeLine.description_norm)
    expect(savedLine.description_corrected).toBe(originalDescription + ' checked')

    // API validation errors are shown to the user and no partial save happens.
    const priceInput = screen.getByLabelText('Row 1 unit price') as HTMLInputElement
    expect(priceInput.value).toBe(originalPrice)
    await user.clear(priceInput)
    await user.type(priceInput, 'abc')
    await screen.findByText('1 unsaved change')
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Corrections were not saved')
    expect(screen.getByText(/Invalid correction/i)).toBeInTheDocument()
    // Failed save keeps edited value and dirty state so retry works without re-entering.
    expect(screen.getByLabelText('Row 1 unit price')).toHaveValue('abc')
    expect(screen.getByText('1 unsaved change')).toBeInTheDocument()
    // Cancel discard keeps the edit; confirming discard restores the last persisted value.
    await user.click(screen.getByRole('button', { name: 'Discard changes' }))
    const discardDialog = await screen.findByRole('dialog')
    expect(within(discardDialog).getByText('Discard unsaved changes?')).toBeInTheDocument()
    await user.click(within(discardDialog).getByRole('button', { name: 'Keep editing' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByLabelText('Row 1 unit price')).toHaveValue('abc')
    await user.click(screen.getByRole('button', { name: 'Discard changes' }))
    const confirmDiscardDialog = await screen.findByRole('dialog')
    await user.click(within(confirmDiscardDialog).getByRole('button', { name: 'Discard changes' }))
    await waitFor(() => expect(screen.getByLabelText('Row 1 unit price')).toHaveValue(originalPrice))
    expect(screen.queryByText('1 unsaved change')).not.toBeInTheDocument()
  })

  it('3. shows a reprocessing conflict and requires a deliberate decision', async () => {
    // Make two PDFs with the same layout and different supplier values.
    fs.rmSync(TEST_FIXTURE_DIR, { recursive: true, force: true })
    execFileSync(pythonPath(), [fixtureScript, 'make', TEST_FIXTURE_DIR])
    const fileA = new File([fs.readFileSync(path.join(TEST_FIXTURE_DIR, 'fixture_a.pdf'))], 'fixture_a.pdf', {
      type: 'application/pdf',
    })
    const doc = await uploadProcessedFile(fileA)
    let extraction = await api.getExtraction(doc.id)
    const supplier = extraction.fields.find((field) => field.field_name === 'supplier_name')!
    expect(supplier.normalised_value).toBe('Sample Fixture Traders')
    await api.patchExtraction(doc.id, {
      fields: [{ field_name: 'supplier_name', corrected_value: 'My Corrected Supplier' }],
      reason: 'Initial correction',
    })
    // Replace the stored local file to simulate changed source content on reprocess.
    execFileSync(pythonPath(), [
      fixtureScript,
      'replace-upload',
      TEST_DATA_DIR,
      String(doc.id),
      path.join(TEST_FIXTURE_DIR, 'fixture_b.pdf'),
    ])

    const user = userEvent.setup()
    renderAt(`/documents/${doc.id}`)
    await waitHeading('fixture_a.pdf')
    await screen.findByLabelText('Supplier name value')
    await user.click(screen.getByRole('button', { name: 'Reprocess document' }))

    await screen.findAllByText('Reprocessing conflict', {}, { timeout: 15000 })
    expect(screen.getAllByText('Previously extracted value').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Sample Fixture Traders').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Changed Fixture Traders').length).toBeGreaterThan(0)
    expect(screen.getAllByText('My Corrected Supplier').length).toBeGreaterThan(0)
    expect(screen.getAllByText(/Your saved correction/).length).toBeGreaterThan(0)

    // Source evidence is available from the conflict panel.
    const conflictHeading = screen.getAllByText('Reprocessing conflict')[0]
    const conflictCard = conflictHeading.closest('div.rounded-xl') as HTMLElement
    await user.click(within(conflictCard).getByRole('button', { name: 'View source page 1 for Supplier name' }))
    const dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(within(dialog).getByTestId('evidence-highlight')).toBeInTheDocument(), {
      timeout: 10000,
    })
    await user.click(within(dialog).getByRole('button', { name: 'Close dialog' }))

    await user.click(within(conflictCard).getByRole('button', { name: 'Keep my correction' }))
    await screen.findAllByText('Correction kept')
    await waitFor(() =>
      expect(screen.queryAllByText('Reprocessing conflict')).toHaveLength(0),
    )
    expect(screen.getByLabelText('Supplier name value')).toHaveValue('My Corrected Supplier')

    extraction = await api.getExtraction(doc.id)
    const resolved = extraction.fields.find((field) => field.field_name === 'supplier_name')!
    expect(resolved.corrected_value).toBe('My Corrected Supplier')
    expect(resolved.normalised_value).toBe('Changed Fixture Traders')
    expect(resolved.validation_flags ?? []).not.toContain('correction_conflict')
  })

  it('4. creates a transaction from suggestions, reconciles, downloads the PDF report, and handles missing documents', async () => {
    const txn2Po = await uploadProcessedFile(pdfFile(2, 'po'))
    const txn2Grn = await uploadProcessedFile(pdfFile(2, 'grn'))
    const txn2Invoice = await uploadProcessedFile(pdfFile(2, 'invoice'))
    const txn27Po = await uploadProcessedFile(pdfFile(27, 'po'))
    const poExtraction = await api.getExtraction(txn2Po.id)
    const poNumberField = poExtraction.fields.find((field) => field.field_name === 'document_number')!
    const expectedPoNumber = poNumberField.corrected_value ?? poNumberField.normalised_value ?? ''

    const user = userEvent.setup()
    renderAt('/transactions/new')
    await waitHeading('New transaction')
    await user.selectOptions(await screen.findByLabelText('Purchase Order (PO)'), String(txn2Po.id))

    await screen.findByText(/Suggestions based on PO reference/, {}, { timeout: 10000 })
    expect(screen.getAllByText(/Suggested from PO reference/).length).toBe(2)
    await waitFor(() => expect(screen.getByLabelText('Goods Receipt Note')).toHaveValue(String(txn2Grn.id)))
    await waitFor(() => expect(screen.getByLabelText('Supplier Tax Invoice')).toHaveValue(String(txn2Invoice.id)))

    const selectedCard = await waitFor(() => detailCard('Selected documents'))
    await within(selectedCard).findByText(expectedPoNumber)
    expect(within(selectedCard).getAllByText('Extracted').length).toBeGreaterThanOrEqual(3)

    // A document already linked to another transaction is disabled in the selector.
    await user.type(screen.getByLabelText('Transaction reference (optional)'), 'UI-TXN-0002')
    await user.click(screen.getByRole('button', { name: 'Create transaction' }))
    await waitHeading('UI-TXN-0002')
    const transactionId = transactionIdFromPath()
    expect(screen.getAllByText('Incomplete').length).toBeGreaterThan(0)
    expect(await screen.findByText('txn_0002_po.pdf')).toBeInTheDocument()

    // Run reconciliation from the UI.
    const runButtons = screen.getAllByRole('button', { name: 'Run reconciliation' })
    await user.click(runButtons[0])
    await screen.findByText('Reconciliation run', {}, { timeout: 15000 })
    const result = await api.getResults(transactionId)
    expect(result.status).toBe('Matched')
    expect(result.findings).toHaveLength(0)
    await screen.findByText('Line comparison')
    expect(screen.getAllByText('Matched').length).toBeGreaterThan(0)
    expect(result.item_matches[0].po?.description).toBeTruthy()
    if (result.item_matches[0].po?.description) {
      expect(screen.getAllByText(result.item_matches[0].po.description).length).toBeGreaterThan(0)
    }
    expect(screen.getAllByText('INR 0.00').length).toBeGreaterThan(0)

    // PDF report download through the real report endpoint.
    const captured: Blob[] = []
    const createSpy = vi.spyOn(URL, 'createObjectURL').mockImplementation((object: Blob | MediaSource) => {
      if (object instanceof Blob) captured.push(object)
      return 'blob:captured'
    })
    captured.length = 0
    await user.click(screen.getByRole('button', { name: 'Download PDF report' }))
    await screen.findByText('Report downloaded', {}, { timeout: 10000 })
    await waitFor(() => expect(captured.length).toBeGreaterThan(0), { timeout: 10000 })
    const blobBytes = (blob: Blob): Promise<Uint8Array> => {
      if (typeof blob.arrayBuffer === 'function') {
        return blob.arrayBuffer().then((buffer) => new Uint8Array(buffer))
      }
      return new Promise((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer))
        reader.onerror = () => reject(reader.error)
        reader.readAsArrayBuffer(blob)
      })
    }
    let pdfFound = false
    for (const blob of captured) {
      const buffer = await blobBytes(blob)
      const head = new TextDecoder().decode(buffer.slice(0, 5))
      if (head === '%PDF-') pdfFound = true
    }
    expect(pdfFound).toBe(true)
    createSpy.mockRestore()

    // New transaction page: linked documents are disabled; missing documents are clearly Incomplete.
    await clickNav(user, 'Transactions')
    await waitHeading('Transactions')
    await user.click(screen.getByRole('link', { name: 'New transaction' }))
    await waitHeading('New transaction')
    const linkedOption = (await screen.findByLabelText('Purchase Order (PO)', {}, { timeout: 10000 })) as HTMLSelectElement
    const linkedOptionElement = Array.from(linkedOption.options).find(
      (option) => option.value === String(txn2Po.id),
    )
    expect(linkedOptionElement?.disabled).toBe(true)

    await waitFor(() =>
      expect(
        Array.from((screen.getByLabelText('Purchase Order (PO)') as HTMLSelectElement).options).some(
          (option) => option.value === String(txn27Po.id),
        ),
      ).toBe(true),
    )
    await user.selectOptions(screen.getByLabelText('Purchase Order (PO)'), String(txn27Po.id))
    await waitFor(() => expect(screen.getAllByText(/Missing: GRN, Invoice/).length).toBeGreaterThan(0), {
      timeout: 10000,
    })
    await user.type(screen.getByLabelText('Transaction reference (optional)'), 'UI-MISSING-GRN')
    await user.click(screen.getByRole('button', { name: 'Create transaction' }))
    await waitHeading('UI-MISSING-GRN')
    const missingTxnId = transactionIdFromPath()
    expect(screen.getAllByText('Incomplete').length).toBeGreaterThan(0)
    await user.click(screen.getAllByRole('button', { name: 'Run reconciliation' })[0])
    await screen.findByText('Reconciliation run', {}, { timeout: 15000 })
    const missingResult = await api.getResults(missingTxnId)
    expect(missingResult.status).toBe('Incomplete')
    expect(screen.getAllByText('Missing document').length).toBeGreaterThan(0)
    expect(screen.getByText(/A required grn document is missing/)).toBeInTheDocument()
    expect(screen.getAllByText('Not available').length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: /A required grn document is missing/ }))
    const missingPanel = findingPanel()
    expect(within(missingPanel).getAllByText(/missing_document/).length).toBeGreaterThan(0)
    expect(within(missingPanel).getAllByText(/Not calculated for this finding/).length).toBeGreaterThan(0)
  })

  it('5. shows findings, verifies evidence coordinates, and records review decisions', async () => {
    txn7State = await setupTransaction(7, 'TXN-0007-UI')
    const transactionId = txn7State.transaction.id
    const user = userEvent.setup()
    renderAt(`/transactions/${transactionId}`)
    await waitHeading('TXN-0007-UI')
    await user.click(screen.getAllByRole('button', { name: 'Run reconciliation' })[0])
    await screen.findByText('Reconciliation run', {}, { timeout: 15000 })

    const result = await api.getResults(transactionId)
    expect(result.status).toBe('Discrepancy')
    expect(result.findings).toHaveLength(1)
    const finding = result.findings[0]
    const counts = summariseResult(result)
    expect(counts.matchedLines).toBe(3)
    expect(counts.discrepancyFindings).toBe(1)
    expect(screen.getByText('Result summary')).toBeInTheDocument()
    expect(screen.getAllByText(formatINR(result.summary.total_potentially_affected_amount)).length).toBeGreaterThan(0)
    expect(screen.getByText('GRN accepted')).toBeInTheDocument()
    expect(screen.getAllByText(/Matched by SKU/).length).toBeGreaterThan(0)
    expect(screen.queryByText(/match: sku/i)).not.toBeInTheDocument()
    const matchTable = screen.getByText('Line comparison').closest('div.rounded-xl') as HTMLElement
    const matchTechSummary = within(matchTable).getAllByText('Technical details')[0]
    const matchTechDetails = matchTechSummary.closest('details') as HTMLDetailsElement
    expect(matchTechDetails.open).toBe(false)
    await user.click(matchTechSummary)
    expect(matchTechDetails.open).toBe(true)
    expect(within(matchTechDetails).getByText(/Match method:/)).toBeInTheDocument()
    expect(within(matchTechDetails).getByText('sku')).toBeInTheDocument()
    expect(within(matchTechDetails).getByText(/Score:/)).toBeInTheDocument()
    expect(within(matchTechDetails).getByText('100.00')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: `Open finding ${finding.id}` }))
    const panel = findingPanel()
    expect(within(panel).getByText('Quantity mismatch')).toBeInTheDocument()
    const techSummary = within(panel).getByText('Technical details')
    const techDetails = techSummary.closest('details') as HTMLDetailsElement
    expect(techDetails).not.toBeNull()
    expect(techDetails.open).toBe(false)
    await user.click(techSummary)
    expect(techDetails.open).toBe(true)
    expect(within(techDetails).getByText('quantity_exceeds_received')).toBeInTheDocument()
    expect(within(panel).getByText('Ordered quantity (PO)')).toBeInTheDocument()
    expect(within(panel).getByText('Accepted quantity (GRN)')).toBeInTheDocument()
    expect(within(panel).getByText('Calculated difference')).toBeInTheDocument()
    expect(within(panel).getAllByText('72').length).toBeGreaterThan(0)
    expect(within(panel).getAllByText('69').length).toBeGreaterThan(0)
    expect(within(panel).getAllByText('3').length).toBeGreaterThan(0)
    expect(within(panel).getAllByText('INR 2,460.00').length).toBeGreaterThan(0)
    expect(within(panel).getByText(/higher than the accepted quantity/)).toBeInTheDocument()
    expect(within(panel).getAllByText(/txn_0007_invoice.pdf/).length).toBeGreaterThan(0)
    expect(within(panel).getByText(/not a confirmed loss/)).toBeInTheDocument()

    // Evidence viewer: open the invoice evidence and check the coordinate scaling.
    const invoiceEvidence = (finding.evidence as { role?: string; document_id?: number; page?: number; bbox?: number[] }[]).find(
      (item) => item.role === 'invoice',
    )
    expect(invoiceEvidence).toBeTruthy()
    const viewButtons = within(panel).getAllByRole('button', { name: 'View evidence' })
    await user.click(viewButtons[viewButtons.length - 1])
    const dialog = await screen.findByRole('dialog')
    const highlight = await within(dialog).findByTestId('evidence-highlight', {}, { timeout: 10000 })
    const pageResponse = await originalFetch(
      `${TEST_BASE_URL}/api/documents/${invoiceEvidence!.document_id}/pages/${invoiceEvidence!.page}`,
    )
    expect(pageResponse.status).toBe(200)
    const meta = parsePageMeta(pageResponse.headers)
    expect(meta.pageWidth).toBeGreaterThan(590)
    const expected = bboxToPercent(invoiceEvidence!.bbox ?? null, meta.pageWidth, meta.pageHeight)!
    await waitFor(() => {
      expect(highlight.style.left).toBe(formatPercent(expected.left))
      expect(highlight.style.top).toBe(formatPercent(expected.top))
      expect(highlight.style.width).toBe(formatPercent(expected.width))
      expect(highlight.style.height).toBe(formatPercent(expected.height))
    })
    expect(within(dialog).getByTestId('evidence-page')).toHaveTextContent('Page 1 of 1')
    expect(within(dialog).getByTestId('evidence-filename')).toHaveTextContent('txn_0007_invoice.pdf')
    await user.click(within(dialog).getByRole('button', { name: 'Close dialog' }))

    // Review: a decision needs a reason, then accept an exception.
    const activePanel = findingPanel()
    await user.click(within(activePanel).getByRole('button', { name: 'Accept exception' }))
    expect(await within(activePanel).findByText('Enter a reason before recording this decision.')).toBeInTheDocument()
    const reasonBox = within(activePanel).getByLabelText('Review reason')
    await user.type(reasonBox, 'Accepted after supplier call')
    await user.click(within(activePanel).getByRole('button', { name: 'Accept exception' }))
    await screen.findByText('Accepted exception recorded')
    await waitFor(() => {
      const updatedPanel = findingPanel()
      expect(within(updatedPanel).getByText('Recorded reason')).toBeInTheDocument()
      expect(within(updatedPanel).getAllByText(/Accepted after supplier call/).length).toBeGreaterThan(0)
      expect(within(updatedPanel).getAllByText(/Accepted exception/).length).toBeGreaterThan(0)
      expect(within(updatedPanel).getByText(/does not approve an invoice or trigger payment/)).toBeInTheDocument()
    })
    let reviewed = await api.getResults(transactionId)
    let reviewedFinding = reviewed.findings[0]
    expect(reviewedFinding.review_status).toBe('reviewed')
    expect(reviewedFinding.review_decision).toBe('accepted_exception')
    expect(reviewedFinding.review_reason).toBe('Accepted after supplier call')
    expect(reviewedFinding.review_history).toHaveLength(1)
    expect(reviewedFinding.compared_values).toMatchObject({ difference: '3' })
    expect(reviewedFinding.potentially_affected_amount).toBe(finding.potentially_affected_amount)

    // Change to false positive with a reason; history keeps both decisions.
    const panelForSecond = findingPanel()
    const reasonBox2 = within(panelForSecond).getByLabelText('Review reason')
    await user.type(reasonBox2, 'Supplier confirmed the extra billing was corrected')
    await user.click(within(panelForSecond).getByRole('button', { name: 'Mark as false positive' }))
    await screen.findByText('False positive recorded')
    await waitFor(async () => {
      const fresh = await api.getResults(transactionId)
      expect(fresh.findings[0].review_decision).toBe('false_positive')
      expect(fresh.findings[0].review_history).toHaveLength(2)
    })
    reviewed = await api.getResults(transactionId)
    reviewedFinding = reviewed.findings[0]
    expect(reviewedFinding.review_history[0].after_value).toMatchObject({ review_decision: 'accepted_exception' })
    expect(reviewedFinding.review_history[1].after_value).toMatchObject({ review_decision: 'false_positive' })
    expect(reviewedFinding.potentially_affected_amount).toBe(finding.potentially_affected_amount)
    expect(reviewedFinding.compared_values).toMatchObject({ difference: '3' })
    const updatedPanel = findingPanel()
    expect(within(updatedPanel).getAllByText(/Supplier confirmed the extra billing was corrected/).length).toBeGreaterThan(0)
  })

  it('6. deletes a document after confirmation and marks earlier evidence unavailable', async () => {
    expect(txn7State).not.toBeNull()
    const { transaction, ids } = txn7State!
    const user = userEvent.setup()
    renderAt('/documents')
    await waitHeading('Documents')
    const fileCell = await screen.findByText('txn_0007_invoice.pdf')
    const row = fileCell.closest('tr') as HTMLElement
    await user.click(within(row).getByRole('button', { name: 'Remove txn_0007_invoice.pdf' }))
    let dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Remove this document?')).toBeInTheDocument()
    expect(within(dialog).getByText(/forensic or guaranteed permanent erasure/)).toBeInTheDocument()
    expect(within(dialog).getByText(/Earlier reconciliation runs and findings stay for history/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByText('txn_0007_invoice.pdf')).toBeInTheDocument()

    await user.click(within(row).getByRole('button', { name: 'Remove txn_0007_invoice.pdf' }))
    dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Reason (optional)'), 'Wrong upload')
    await user.click(within(dialog).getByRole('button', { name: 'Remove document' }))
    await screen.findByText('Document removed', {}, { timeout: 10000 })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(screen.queryByText('txn_0007_invoice.pdf')).not.toBeInTheDocument())

    await clickNav(user, 'Transactions')
    await waitHeading('Transactions')
    await user.click(await screen.findByRole('link', { name: 'TXN-0007-UI' }, { timeout: 10000 }))
    await waitHeading('TXN-0007-UI')
    await screen.findByText('Incomplete transaction', {}, { timeout: 15000 })
    await screen.findByText('Source documents were deleted after this run')
    const afterDelete = await api.getResults(transaction.id)
    expect(afterDelete.missing_source_document_ids).toContain(ids.invoice)
    const finding = afterDelete.findings[0]
    await user.click(screen.getByRole('button', { name: `Open finding ${finding.id}` }))
    const panel = findingPanel()
    expect(within(panel).getAllByText(/Source document deleted/).length).toBeGreaterThan(0)
    expect(within(panel).getAllByText('Evidence unavailable').length).toBeGreaterThan(0)
    // Only the two surviving source documents still offer the evidence viewer.
    expect(within(panel).getAllByRole('button', { name: 'View evidence' }).length).toBe(2)

    // Overview shows real counts and recent transactions.
    await clickNav(user, 'Overview')
    await waitHeading('Overview')
    const overview = await api.getOverview()
    expect(overview.total_transactions).toBeGreaterThanOrEqual(3)
    expect(screen.getByText('Total transactions')).toBeInTheDocument()
    expect(screen.getByText('Needs review')).toBeInTheDocument()
    expect(screen.getByText('Recent transactions')).toBeInTheDocument()
    expect(screen.getAllByText(String(overview.total_transactions)).length).toBeGreaterThan(0)
    expect(screen.getAllByText('TXN-0007-UI').length).toBeGreaterThan(0)
    expect(screen.getAllByText(String(overview.discrepancies)).length).toBeGreaterThan(0)
  })

  it('7. protects unsaved edits on navigation, refresh, failed save retry, and in-flight edits', async () => {
    const doc = await uploadProcessedFile(pdfFile(1, 'po'))
    const initial = await api.getExtraction(doc.id)
    const supplier = initial.fields.find((field) => field.field_name === 'supplier_name')!
    const origSupplier = supplier.corrected_value ?? supplier.normalised_value ?? supplier.raw_value ?? ''
    expect(origSupplier.length).toBeGreaterThan(0)

    const user = userEvent.setup()
    renderAt(`/documents/${doc.id}`)
    await waitHeading('txn_0001_po.pdf')
    const supplierInput = (await screen.findByLabelText('Supplier name value')) as HTMLInputElement
    await waitFor(() => expect(supplierInput.value).toBe(origSupplier))

    // Navigation with no unsaved changes proceeds without blocking.
    const cleanUnload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(cleanUnload)
    expect(cleanUnload.defaultPrevented).toBe(false)
    await clickNav(user, 'Documents')
    await waitHeading('Documents')
    expect(screen.queryByText('Leave with unsaved changes?')).not.toBeInTheDocument()

    // Reopen extraction review, edit, verify dirty state & beforeunload active.
    const row = (await screen.findByText('txn_0001_po.pdf')).closest('tr') as HTMLElement
    await user.click(within(row).getByRole('link', { name: 'Review' }))
    await waitHeading('txn_0001_po.pdf')
    const input = (await screen.findByLabelText('Supplier name value')) as HTMLInputElement
    await waitFor(() => expect(input.value).toBe(origSupplier))

    await user.clear(input)
    await user.type(input, 'Draft Supplier A')
    await screen.findByText('1 unsaved change')
    const dirtyUnload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(dirtyUnload)
    expect(dirtyUnload.defaultPrevented).toBe(true)

    // Reverting to persisted value clears dirty state and unregisters beforeunload.
    await user.clear(input)
    await user.type(input, origSupplier)
    await waitFor(() => expect(screen.queryByText('1 unsaved change')).not.toBeInTheDocument())
    const revertedUnload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(revertedUnload)
    expect(revertedUnload.defaultPrevented).toBe(false)

    // Edit again and block in-app navigation -> Stay preserves edit -> Discard and leave navigates.
    await user.clear(input)
    await user.type(input, 'Draft Supplier B')
    await screen.findByText('1 unsaved change')
    await clickNav(user, 'Documents')
    let navDialog = await screen.findByRole('dialog')
    expect(within(navDialog).getByText('Leave with unsaved changes?')).toBeInTheDocument()
    await user.click(within(navDialog).getByRole('button', { name: 'Stay on page' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByLabelText('Supplier name value')).toHaveValue('Draft Supplier B')

    await clickNav(user, 'Documents')
    navDialog = await screen.findByRole('dialog')
    await user.click(within(navDialog).getByRole('button', { name: 'Discard and leave' }))
    await waitHeading('Documents')

    // Verify backend persisted value was untouched by discarding.
    const afterLeave = await api.getExtraction(doc.id)
    expect(afterLeave.fields.find((f) => f.field_name === 'supplier_name')?.corrected_value).toBeNull()

    // Reopen, edit while PATCH is in flight, verify stale response never overwrites newer edit.
    const row2 = (await screen.findByText('txn_0001_po.pdf')).closest('tr') as HTMLElement
    await user.click(within(row2).getByRole('link', { name: 'Review' }))
    await waitHeading('txn_0001_po.pdf')
    const input2 = (await screen.findByLabelText('Supplier name value')) as HTMLInputElement
    await waitFor(() => expect(input2.value).toBe(origSupplier))

    await user.clear(input2)
    await user.type(input2, 'Inflight v1')

    let releasePatch!: () => void
    const patchGate = new Promise<void>((resolve) => {
      releasePatch = resolve
    })
    let interceptedOnce = false
    const currentFetch = globalThis.fetch
    globalThis.fetch = (async (reqInput: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof reqInput === 'string' ? reqInput : reqInput instanceof URL ? reqInput.toString() : reqInput.url
      const method = (init?.method ?? 'GET').toUpperCase()
      if (!interceptedOnce && method === 'PATCH' && url.includes(`/api/documents/${doc.id}/extraction`)) {
        interceptedOnce = true
        const resp = await currentFetch(reqInput, init)
        await patchGate
        return resp
      }
      return currentFetch(reqInput, init)
    }) as typeof fetch

    try {
      await user.click(screen.getByRole('button', { name: 'Save changes' }))
      await screen.findAllByText('Saving…')
      // Type newer edit while the v1 PATCH response is still in flight.
      await user.clear(input2)
      await user.type(input2, 'Newer v2')
      releasePatch()
      await waitFor(() => expect(screen.queryAllByText('Saving…')).toHaveLength(0))
    } finally {
      globalThis.fetch = currentFetch
    }

    expect(screen.getByLabelText('Supplier name value')).toHaveValue('Newer v2')
    expect(screen.getByText('1 unsaved change')).toBeInTheDocument()

    // Save the newer value and confirm clean navigation proceeds without warning.
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(screen.getByText(/Saved ·/)).toBeInTheDocument())
    const savedExtraction = await api.getExtraction(doc.id)
    expect(savedExtraction.fields.find((f) => f.field_name === 'supplier_name')?.corrected_value).toBe('Newer v2')
    const afterSaveUnload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(afterSaveUnload)
    expect(afterSaveUnload.defaultPrevented).toBe(false)
    await clickNav(user, 'Documents')
    await waitHeading('Documents')
    expect(screen.queryByText('Leave with unsaved changes?')).not.toBeInTheDocument()
  })

  it('8. made no external network requests', () => {
    expect(requests.length).toBeGreaterThan(0)
    const external = requests.filter((url) => {
      if (url.startsWith('blob:') || url.startsWith('data:')) return false
      if (url.startsWith('/')) return false
      return !url.startsWith(TEST_BASE_URL)
    })
    expect(external).toEqual([])
  })
})
