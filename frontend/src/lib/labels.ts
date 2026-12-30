export type Tone = 'slate' | 'blue' | 'indigo' | 'amber' | 'rose' | 'emerald' | 'orange'

export const DOCUMENT_TYPE_LABELS: Record<string, string> = {
  purchase_order: 'Purchase Order',
  goods_received_note: 'Goods Receipt Note',
  supplier_tax_invoice: 'Supplier Tax Invoice',
  unknown: 'Unknown',
}

export const ROLE_LABELS: Record<string, string> = {
  po: 'Purchase Order',
  grn: 'Goods Receipt Note',
  invoice: 'Supplier Tax Invoice',
  invoice_history: 'Earlier invoice (history)',
  duplicate_of: 'Duplicate match (history)',
}

export const ROLE_SHORT_LABELS: Record<string, string> = {
  po: 'PO',
  grn: 'GRN',
  invoice: 'Invoice',
}

export const ROLE_DOCUMENT_TYPE: Record<string, string> = {
  po: 'purchase_order',
  grn: 'goods_received_note',
  invoice: 'supplier_tax_invoice',
}

export const FIELD_LABELS: Record<string, string> = {
  document_number: 'Document number',
  document_date: 'Document date',
  delivery_date: 'Delivery date',
  po_reference: 'Purchase Order reference',
  grn_reference: 'GRN reference',
  received_by: 'Received by',
  place_of_supply: 'Place of supply',
  currency: 'Currency',
  supplier_name: 'Supplier name',
  supplier_gstin: 'Supplier identifier / GSTIN',
  buyer_name: 'Buyer name',
  buyer_gstin: 'Buyer identifier / GSTIN',
  taxable_subtotal: 'Subtotal (taxable)',
  cgst: 'CGST',
  sgst: 'SGST',
  igst: 'IGST',
  stated_total: 'Total amount',
  other_charges: 'Other charges',
  discounts: 'Discounts',
}

export const KEY_DOCUMENT_FIELDS = [
  'document_number',
  'supplier_name',
  'buyer_name',
  'supplier_gstin',
  'document_date',
  'po_reference',
  'taxable_subtotal',
  'cgst',
  'sgst',
  'igst',
  'stated_total',
]

export const LINE_FIELD_LABELS: Record<string, string> = {
  sku: 'SKU / product code',
  description: 'Item description',
  unit: 'Unit',
  quantity: 'Quantity',
  ordered_qty: 'Ordered quantity',
  received_qty: 'Received quantity',
  accepted_qty: 'Accepted quantity',
  rejected_qty: 'Rejected quantity',
  unit_price: 'Unit price',
  tax_rate: 'Tax rate',
  line_amount: 'Line amount',
}

export const PROCESSING_STATUS_LABELS: Record<string, string> = {
  uploaded: 'Uploaded',
  validating: 'Validating',
  extracting: 'Extracting',
  awaiting_review: 'Ready to check',
  ready_to_reconcile: 'Ready to reconcile',
  reconciling: 'Reconciling',
  completed: 'Completed',
  failed: 'Failed',
}

export const EXTRACTION_STATUS_LABELS: Record<string, string> = {
  not_started: 'Not started',
  extracted: 'Extracted',
  failed: 'Failed',
  requires_ocr: 'Requires OCR',
}

export const RECONCILIATION_STATUS_LABELS: Record<string, string> = {
  Matched: 'Matched',
  Discrepancy: 'Discrepancy',
  'Needs review': 'Needs review',
  Incomplete: 'Incomplete',
}

export const FINDING_CATEGORY_LABELS: Record<string, string> = {
  quantity_mismatch: 'Quantity mismatch',
  price_mismatch: 'Price mismatch',
  unmatched_item: 'Unmatched item',
  arithmetic: 'Arithmetic check',
  potential_duplicate: 'Potential duplicate invoice',
  missing_document: 'Missing document',
  missing_information: 'Missing information',
  unit_mismatch: 'Unit mismatch',
}

export const RULE_LABELS: Record<string, string> = {
  quantity_exceeds_received: 'Invoice quantity exceeds accepted quantity',
  quantity_exceeds_ordered: 'Invoice quantity exceeds ordered quantity',
  unit_price_mismatch: 'Unit price differs from PO price',
  missing_invoice_line: 'PO item missing from invoice',
  extra_invoice_line: 'Extra invoice line',
  invoice_total_arithmetic_error: 'Invoice total arithmetic',
  po_total_arithmetic_error: 'PO total arithmetic',
  grn_total_arithmetic_error: 'GRN total arithmetic',
  line_amount_arithmetic_error: 'Line amount arithmetic',
  incompatible_units: 'Incompatible units',
  potential_duplicate_invoice: 'Potential duplicate invoice',
  missing_document: 'Missing document',
  ambiguous_item_match: 'Line match needs confirmation',
  missing_grn_line: 'GRN line missing',
  unmatched_grn_line: 'Unmatched GRN line',
  missing_important_field: 'Important field missing',
  document_not_extracted: 'Document not extracted',
  missing_line_value: 'Line value missing',
  currency_mismatch: 'Currency not supported for comparison',
}

export const REVIEW_STATUS_LABELS: Record<string, string> = {
  open: 'Open',
  reviewed: 'Reviewed',
}

export const DECISION_LABELS: Record<string, string> = {
  false_positive: 'False positive',
  accepted_exception: 'Accepted exception',
}

export const SEVERITY_LABELS: Record<string, string> = {
  high: 'Discrepancy',
  medium: 'Requires review',
}

export const COMPARED_VALUE_LABELS: Record<string, string> = {
  ordered_qty: 'Ordered quantity (PO)',
  accepted_qty: 'Accepted quantity (GRN)',
  invoiced_qty: 'Invoiced quantity',
  unbilled_accepted_qty: 'Accepted quantity not billed',
  difference: 'Calculated difference',
  difference_per_unit: 'Difference per unit (INR)',
  po_unit_price: 'PO unit price (INR)',
  invoice_unit_price: 'Invoice unit price (INR)',
  unit_price: 'Unit price (INR)',
  line_amount: 'Printed line amount (INR)',
  expected_line_amount: 'Expected line amount (INR)',
  stated_total: 'Stated total (INR)',
  correct_total: 'Recomputed total (INR)',
  taxable_subtotal: 'Taxable subtotal (INR)',
  total_tax: 'Total tax (INR)',
  other_charges: 'Other charges (INR)',
  discounts: 'Discounts (INR)',
  po_unit: 'PO unit',
  grn_unit: 'GRN unit',
  invoice_unit: 'Invoice unit',
  po_row: 'PO row',
  grn_row: 'GRN row',
  invoice_row: 'Invoice row',
  product_key: 'Product key',
  po_sku: 'PO SKU',
  invoice_sku: 'Invoice SKU',
  po_description: 'PO description',
  invoice_description: 'Invoice description',
  supplier_name: 'Supplier name',
  supplier_gstin: 'Supplier identifier (GSTIN)',
  invoice_number: 'Invoice number',
  invoice_date: 'Invoice date',
  duplicate_of_transaction: 'Earlier transaction',
  supporting_indicators: 'Supporting indicators',
  missing_document_type: 'Missing document',
  present_document_types: 'Present documents',
  field_name: 'Field name',
  document_role: 'Document',
  document_type: 'Document type',
  reason: 'Reason',
  detail: 'Missing value',
  missing_fields: 'Missing fields',
  currencies: 'Currencies',
  quantity: 'Quantity',
  amount_reported_under: 'Amount reported under rule',
  amount_not_repeated: 'Amount not repeated on this finding',
  sku: 'SKU',
  description: 'Description',
}

export const VALIDATION_FLAG_LABELS: Record<string, string> = {
  correction_conflict: 'Reprocessing conflict',
  correction_source_missing: 'Correction source missing',
  low_ocr_confidence: 'Low OCR score',
  ocr_evidence_unmapped: 'Evidence box unavailable',
  missing_value: 'Missing value',
  value_not_available: 'Value not available',
  date_unparsed: 'Date not parsed',
  amount_unparsed: 'Amount not parsed',
  currency_from_currency_marker: 'Currency from marker',
  missing_description: 'Missing description',
  quantity_unparsed: 'Quantity not parsed',
  unit_price_unparsed: 'Unit price not parsed',
  line_amount_unparsed: 'Line amount not parsed',
  tax_rate_unparsed: 'Tax rate not parsed',
}

export const EXTRACTION_METHOD_LABELS: Record<string, string> = {
  native: 'Native text',
  ocr: 'Offline OCR',
  mixed: 'Mixed (native + OCR)',
}

export const EXTRACTION_WARNING_LABELS: Record<string, string> = {
  line_items_not_found: 'No line-item table was found in this document.',
  no_recognized_fields: 'No header fields were recognised.',
  no_pages: 'The document has no pages.',
  unrelated_page_ignored: 'A page for a different document type was ignored.',
  document_type_detected_from_layout: 'The document type was detected from the table layout.',
  layout_document_type_mismatch: 'The table layout does not match the selected document type.',
  ocr_low_confidence: 'Some OCR-read values had low recognition scores. Verify them carefully against the original file.',
  ocr_evidence_unmapped: 'Some OCR text could not be mapped to a highlight box on the page. Check the original file.',
}

export function processingStatusTone(status: string): Tone {
  if (status === 'failed') return 'rose'
  if (status === 'awaiting_review') return 'amber'
  if (status === 'ready_to_reconcile' || status === 'completed') return 'emerald'
  if (status === 'validating' || status === 'extracting' || status === 'reconciling') return 'blue'
  return 'slate'
}

export function extractionStatusTone(status: string): Tone {
  if (status === 'extracted') return 'emerald'
  if (status === 'requires_ocr') return 'amber'
  if (status === 'failed') return 'rose'
  return 'slate'
}

export function reconciliationStatusTone(status: string): Tone {
  if (status === 'Matched') return 'emerald'
  if (status === 'Discrepancy') return 'rose'
  if (status === 'Needs review') return 'amber'
  if (status === 'Incomplete') return 'orange'
  return 'slate'
}

export function findingSeverityTone(severity: string | null): Tone {
  return severity === 'high' ? 'rose' : 'amber'
}

export function labelFor(map: Record<string, string>, key: string | null | undefined): string {
  if (!key) return '-'
  return map[key] ?? key.replace(/_/g, ' ')
}

export function findRuleLabel(ruleId: string): string {
  return RULE_LABELS[ruleId] ?? ruleId.replace(/_/g, ' ')
}

export function formatINR(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '-'
  const numeric = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(numeric)) return `INR ${value}`
  const formatted = numeric.toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
  return `INR ${formatted}`
}

export const MATCH_METHOD_LABELS: Record<string, string> = {
  sku: 'Matched by SKU',
  desc_exact: 'Matched by exact description',
  fuzzy: 'Matched by similar description',
}

export function formatMatchMethod(method: string | null | undefined): string | null {
  if (!method) return null
  return MATCH_METHOD_LABELS[method] ?? `Matched (${method.replace(/_/g, ' ')})`
}

const DATE_ONLY_RE = /^\d{4}-\d{2}-\d{2}$/
const NAIVE_ISO_DATETIME_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '-'
  const trimmed = value.trim()
  if (!trimmed) return '-'
  if (DATE_ONLY_RE.test(trimmed)) return trimmed
  const normalised = NAIVE_ISO_DATETIME_RE.test(trimmed)
    ? `${trimmed.replace(' ', 'T')}Z`
    : trimmed
  const date = new Date(normalised)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' })
}

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes && bytes !== 0) return '-'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function formatComparedValue(value: unknown): string {
  if (value === null || value === undefined) return '-'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (Array.isArray(value)) return value.length ? value.join(', ') : '-'
  if (typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>)
      .map(([key, item]) => `${key}: ${String(item ?? '-')}`)
      .join('; ')
  }
  const text = String(value).trim()
  return text || '-'
}
