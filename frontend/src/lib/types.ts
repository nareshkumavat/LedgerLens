export type DocumentType =
  | 'purchase_order'
  | 'goods_received_note'
  | 'supplier_tax_invoice'
  | 'unknown'

export type Role = 'po' | 'grn' | 'invoice'

export interface HealthOut {
  status: string
  app_name: string
  version: string
  database: string
  disclaimer: string
  privacy_claim: string
  max_upload_bytes: number
  allowed_extensions: string[]
}

export interface DocumentOut {
  id: number
  original_filename: string
  media_type: string
  size_bytes: number
  page_count: number | null
  file_hash: string
  document_type: string
  predicted_document_type: string
  doc_type_source: string
  corrected_document_type: string | null
  classification_method: string
  classification_evidence: string[] | null
  processing_status: string
  reconciliation_status: string | null
  extraction_status: string
  needs_ocr: boolean
  extractor_version: string | null
  extraction_method?: string | null
  error_message: string | null
  transaction_id: number | null
  created_at: string
  updated_at: string
}

export interface DocumentList {
  items: DocumentOut[]
  total: number
  limit: number
  offset: number
}

export interface ExtractedField {
  id: number
  field_name: string
  raw_value: string | null
  normalised_value: string | null
  corrected_value: string | null
  page: number | null
  bbox: number[] | null
  source_text: string | null
  method: string
  confidence: number | null
  validation_flags: string[] | null
  needs_review: boolean
  corrected_by: string | null
  corrected_at: string | null
}

export type LineKey =
  | 'sku'
  | 'description'
  | 'unit'
  | 'quantity'
  | 'ordered_qty'
  | 'received_qty'
  | 'accepted_qty'
  | 'rejected_qty'
  | 'unit_price'
  | 'tax_rate'
  | 'line_amount'

export type LineItem = {
  id: number
  row_index: number
  page: number | null
  bbox: number[] | null
  method: string
  confidence: number | null
  validation_flags: string[] | null
  needs_review: boolean
  corrected_by: string | null
  corrected_at: string | null
  conflicting_field_keys?: LineKey[]
} & {
  [K in LineKey as `${K}_raw`]: string | null
} & {
  [K in LineKey as `${K}_norm`]: string | null
} & {
  [K in LineKey as `${K}_corrected`]: string | null
}

export interface ExtractionOut {
  document_id: number
  document_type: string
  processing_status: string
  reconciliation_status: string | null
  extraction_status: string
  extractor_version: string | null
  extraction_method: string | null
  needs_ocr: boolean
  error_message: string | null
  extraction_warnings: string[] | null
  fields: ExtractedField[]
  line_items: LineItem[]
}

export interface HistoryEvent {
  id: number
  entity: string
  entity_id: string
  action: string
  before_value: Record<string, unknown> | unknown[] | null
  after_value: Record<string, unknown> | unknown[] | null
  reason: string | null
  actor: string
  timestamp: string
}

export interface DocumentHistoryOut {
  document_id: number
  events: HistoryEvent[]
}

export interface JobOut {
  id: number
  job_type: string
  target_type: string
  target_id: number
  state: string
  attempts: number
  last_error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  processing_status: string | null
  reconciliation_status: string | null
}

export interface RunSummary {
  id: number
  ruleset_version: string
  extractor_version: string | null
  status: string
  result_status: string | null
  summary: Record<string, unknown> | null
  created_at: string
  finished_at: string | null
}

export interface TransactionDocument {
  id: number
  original_filename: string
  document_type: string
  transaction_role: string | null
  processing_status: string
  extraction_status: string
  page_count: number | null
}

export interface TransactionOut {
  id: number
  reference: string | null
  status: string
  supplier_name: string | null
  tolerance_settings: Record<string, string>
  created_at: string
  updated_at: string
  po_document_id: number | null
  grn_document_id: number | null
  invoice_document_id: number | null
  missing_document_types: string[]
  documents: TransactionDocument[]
  latest_run: RunSummary | null
}

export interface TransactionList {
  items: TransactionOut[]
  total: number
  limit: number
  offset: number
}

export interface SuggestionOut {
  document_id: number
  original_filename: string
  document_type: string
  processing_status: string
  extraction_status: string
  basis: string
  extracted_reference: string | null
}

export interface SuggestionsOut {
  po_document_id: number
  po_number: string | null
  grn: SuggestionOut[]
  invoice: SuggestionOut[]
}

export interface OverviewOut {
  app_name: string
  total_transactions: number
  awaiting_review: number
  discrepancies: number
  matched: number
  incomplete: number
  total_documents: number
  recent_transactions: TransactionOut[]
}

export interface ReviewEvent {
  action: string
  before_value: Record<string, unknown> | unknown[] | null
  after_value: Record<string, unknown> | unknown[] | null
  reason: string | null
  actor: string
  timestamp: string
}

export interface Finding {
  id: number
  run_id: number
  category: string
  rule_id: string
  wording_key: string
  severity: string | null
  explanation: string
  line_refs: Record<string, unknown> | unknown[] | null
  compared_values: Record<string, unknown> | unknown[] | null
  potentially_affected_amount: string | null
  evidence: EvidenceItem[] | Record<string, unknown> | null
  review_status: string
  review_decision: string | null
  review_reason: string | null
  reviewed_at: string | null
  reviewed_by: string | null
  created_at: string
  review_history: ReviewEvent[]
}

export interface EvidenceItem {
  role?: string
  document_id?: number | null
  page?: number | null
  bbox?: number[] | null
  line_id?: number | null
  row_index?: number | null
  field_name?: string | null
  source_available?: boolean
  source_filename?: string | null
}

export interface MatchedLine {
  line_id: number
  document_id: number
  role: string | null
  row_index: number
  sku: string | null
  description: string | null
  unit: string | null
  quantity: string | null
  unit_price: string | null
  line_amount: string | null
  page: number | null
  bbox: number[] | null
}

export interface ItemMatch {
  id: number
  po_line_id: number | null
  grn_line_id: number | null
  invoice_line_id: number | null
  method: string | null
  score: string | null
  status: string
  po_row: number | null
  grn_row: number | null
  invoice_row: number | null
  po: MatchedLine | null
  grn: MatchedLine | null
  invoice: MatchedLine | null
}

export interface ResultSummary {
  total_findings: number
  open_findings: number
  reviewed_findings: number
  by_category: Record<string, number>
  total_potentially_affected_amount: string
}

export interface ReconciliationResult {
  transaction: TransactionOut
  run_id: number
  ruleset_version: string
  extractor_version: string | null
  status: string
  created_at: string
  finished_at: string | null
  disclaimer: string
  summary: ResultSummary
  findings: Finding[]
  item_matches: ItemMatch[]
  missing_source_document_ids: number[]
}
