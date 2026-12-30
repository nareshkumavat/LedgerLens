import { formatINR } from './labels'
import type {
  EvidenceItem,
  ExtractionOut,
  ExtractedField,
  Finding,
  ItemMatch,
  LineItem,
  LineKey,
  ReconciliationResult,
} from './types'

export const NUMERIC_LINE_KEYS: LineKey[] = [
  'quantity',
  'ordered_qty',
  'received_qty',
  'accepted_qty',
  'rejected_qty',
  'unit_price',
  'line_amount',
  'tax_rate',
]

export const LINE_KEYS: LineKey[] = [
  'sku',
  'description',
  'unit',
  'quantity',
  'ordered_qty',
  'received_qty',
  'accepted_qty',
  'rejected_qty',
  'unit_price',
  'tax_rate',
  'line_amount',
]

function clean(value: string | null | undefined): string {
  if (value === null || value === undefined) return ''
  return String(value).trim()
}

export function fieldEffective(field: ExtractedField): string | null {
  const value = field.corrected_value ?? field.normalised_value ?? field.raw_value
  return value === null || value === undefined || String(value).trim() === '' ? null : String(value)
}

export function fieldEffectiveLabel(field: ExtractedField): string {
  return fieldEffective(field) ?? '-'
}

export function lineValue(item: LineItem, key: LineKey): string | null {
  const corrected = item[`${key}_corrected` as keyof LineItem] as string | null | undefined
  if (corrected !== null && corrected !== undefined && String(corrected).trim() !== '') {
    return String(corrected)
  }
  const norm = item[`${key}_norm` as keyof LineItem] as string | null | undefined
  if (norm !== null && norm !== undefined && String(norm).trim() !== '') return String(norm)
  const raw = item[`${key}_raw` as keyof LineItem] as string | null | undefined
  if (raw !== null && raw !== undefined && String(raw).trim() !== '') return String(raw)
  return null
}

export function lineRaw(item: LineItem, key: LineKey): string | null {
  return (item[`${key}_raw` as keyof LineItem] as string | null) ?? null
}

export function lineNorm(item: LineItem, key: LineKey): string | null {
  return (item[`${key}_norm` as keyof LineItem] as string | null) ?? null
}

export function lineCorrected(item: LineItem, key: LineKey): string | null {
  return (item[`${key}_corrected` as keyof LineItem] as string | null) ?? null
}

export function quantityKeyForDocument(documentType: string): LineKey {
  return documentType === 'goods_received_note' ? 'accepted_qty' : 'quantity'
}

export function correctedDiffersFromNorm(item: LineItem, key: LineKey): boolean {
  const corrected = lineCorrected(item, key)
  if (corrected === null || corrected.trim() === '') return false
  const norm = lineNorm(item, key)
  if (norm === null || norm.trim() === '') return true
  if (NUMERIC_LINE_KEYS.includes(key)) {
    const a = Number(String(corrected).replace(/,/g, ''))
    const b = Number(String(norm).replace(/,/g, ''))
    if (Number.isFinite(a) && Number.isFinite(b)) return a !== b
  }
  if (key === 'sku' || key === 'unit') {
    return corrected.toUpperCase().replace(/\s+/g, ' ').trim() !== norm.toUpperCase().replace(/\s+/g, ' ').trim()
  }
  return corrected.toLowerCase().replace(/\s+/g, ' ').trim() !== norm.toLowerCase().replace(/\s+/g, ' ').trim()
}

export function hasFlag(flags: string[] | null | undefined, flag: string): boolean {
  return Boolean(flags && flags.includes(flag))
}

export function conflictingFieldKeys(item: LineItem): LineKey[] {
  if (!hasFlag(item.validation_flags, 'correction_conflict')) return []
  if (!Array.isArray(item.conflicting_field_keys)) return []
  return item.conflicting_field_keys.filter((key): key is LineKey => LINE_KEYS.includes(key))
}

export function conflictingFields(fields: ExtractedField[]): ExtractedField[] {
  return fields.filter((field) => hasFlag(field.validation_flags, 'correction_conflict'))
}

export function findPreviousExtractedValue(
  history: { entity: string; entity_id: string; action: string; before_value: unknown; timestamp: string }[],
  entity: 'extracted_field' | 'line_item',
  entityId: number | string,
  key?: string,
): string | null {
  const action =
    entity === 'extracted_field'
      ? 'extraction_correction_conflict'
      : 'extraction_line_correction_conflict'
  const events = history.filter(
    (event) => event.entity === entity && String(event.entity_id) === String(entityId) && event.action === action,
  )
  if (!events.length) return null
  const event = events[events.length - 1]
  const before = event.before_value as Record<string, unknown> | null
  if (!before) return null
  if (entity === 'extracted_field') {
    const raw = before.raw_value
    const normalised = before.normalised_value
    return normalised !== null && normalised !== undefined ? String(normalised) : raw ? String(raw) : null
  }
  if (!key) return null
  const norm = before[`${key}_norm`]
  const raw = before[`${key}_raw`]
  return norm !== null && norm !== undefined ? String(norm) : raw ? String(raw) : null
}

export interface FindingsLink {
  findingIds: number[]
}

export function findingLineIds(finding: Finding): Set<number> {
  const ids = new Set<number>()
  const refs = finding.line_refs
  if (!refs || Array.isArray(refs)) return ids
  for (const key of ['po_line_id', 'grn_line_id', 'invoice_line_id']) {
    const value = refs[key]
    if (typeof value === 'number') ids.add(value)
  }
  return ids
}

export function matchLineIds(match: ItemMatch): Set<number> {
  const ids = new Set<number>()
  for (const value of [match.po_line_id, match.grn_line_id, match.invoice_line_id]) {
    if (typeof value === 'number') ids.add(value)
  }
  return ids
}

export function linkedFindings(match: ItemMatch, findings: Finding[]): Finding[] {
  const ids = matchLineIds(match)
  if (!ids.size) return []
  return findings.filter((finding) => {
    const fids = findingLineIds(finding)
    for (const id of fids) {
      if (ids.has(id)) return true
    }
    return false
  })
}

export function groupResultLabel(match: ItemMatch, findings: Finding[]): string {
  const linked = linkedFindings(match, findings)
  if (linked.some((finding) => finding.severity === 'high')) return 'Discrepancy'
  if (linked.length > 0) return 'Review'
  if (match.status === 'needs_review') return 'Review'
  if (match.status === 'unmatched' || !match.po || !match.invoice) return 'Unmatched'
  return 'Matched'
}

export interface ResultCounts {
  matchedLines: number
  discrepancyFindings: number
  unmatchedItems: number
  reviewFindings: number
}

export function summariseResult(result: ReconciliationResult): ResultCounts {
  let matchedLines = 0
  let unmatchedItems = 0
  for (const match of result.item_matches) {
    const label = groupResultLabel(match, result.findings)
    if (label === 'Matched') matchedLines += 1
    if (label === 'Unmatched') unmatchedItems += 1
  }
  return {
    matchedLines,
    discrepancyFindings: result.findings.filter((finding) => finding.severity === 'high').length,
    unmatchedItems,
    reviewFindings: result.findings.filter((finding) => finding.severity !== 'high').length,
  }
}

export function evidenceItems(finding: Finding): EvidenceItem[] {
  if (!finding.evidence) return []
  if (Array.isArray(finding.evidence)) return finding.evidence as EvidenceItem[]
  if (typeof finding.evidence === 'object') return [finding.evidence as EvidenceItem]
  return []
}

export function comparedEntries(finding: Finding): [string, unknown][] {
  const values = finding.compared_values
  if (!values || Array.isArray(values) || typeof values !== 'object') return []
  return Object.entries(values as Record<string, unknown>)
}

export function lineProductLabel(match: ItemMatch): { name: string; sku: string | null } {
  const source = match.invoice ?? match.po ?? match.grn
  const description =
    match.po?.description || source?.description || match.grn?.description || 'Unnamed line item'
  const sku = match.po?.sku || source?.sku || match.grn?.sku || null
  return { name: description, sku }
}

export function formatLineFindingHint(finding: Finding): string | null {
  const parts: string[] = []
  const values =
    finding.compared_values && !Array.isArray(finding.compared_values) && typeof finding.compared_values === 'object'
      ? (finding.compared_values as Record<string, unknown>)
      : null
  const diff = values?.difference
  const diffPerUnit = values?.difference_per_unit
  const hasDiff = diff !== undefined && diff !== null && String(diff).trim() !== ''
  const hasDiffPerUnit = diffPerUnit !== undefined && diffPerUnit !== null && String(diffPerUnit).trim() !== ''
  if (hasDiff) {
    parts.push(`Difference: ${String(diff).trim()}`)
  } else if (hasDiffPerUnit) {
    parts.push(`${formatINR(String(diffPerUnit).trim())} per unit`)
  }
  if (finding.potentially_affected_amount) {
    const formattedAmount = formatINR(finding.potentially_affected_amount)
    parts.push(hasDiffPerUnit && !hasDiff ? `Affected: ${formattedAmount}` : formattedAmount)
  }
  return parts.length ? parts.join(' · ') : null
}

export function extractionHasConflicts(extraction: { fields: ExtractedField[]; line_items: LineItem[] }): boolean {
  if (conflictingFields(extraction.fields).length > 0) return true
  return extraction.line_items.some((item) => conflictingFieldKeys(item).length > 0 || hasFlag(item.validation_flags, 'correction_source_missing'))
}

export type FieldDrafts = Record<string, string>
export type LineDrafts = Record<number, Record<string, string>>

export function initialFieldInput(field: ExtractedField): string {
  return field.corrected_value ?? field.normalised_value ?? field.raw_value ?? ''
}

export function initialLineInput(item: LineItem, key: LineKey): string {
  return lineCorrected(item, key) ?? lineNorm(item, key) ?? lineRaw(item, key) ?? ''
}

export function editableLineKeys(documentType: string): LineKey[] {
  return ['description', 'sku', quantityKeyForDocument(documentType), 'unit', 'unit_price', 'line_amount']
}

export function buildFieldDrafts(extraction: ExtractionOut): FieldDrafts {
  const next: FieldDrafts = {}
  for (const field of extraction.fields) next[field.field_name] = initialFieldInput(field)
  return next
}

export function buildLineDrafts(extraction: ExtractionOut): LineDrafts {
  const keys = editableLineKeys(extraction.document_type)
  const next: LineDrafts = {}
  for (const item of extraction.line_items) {
    const row: Record<string, string> = {}
    for (const key of keys) row[key] = initialLineInput(item, key)
    next[item.id] = row
  }
  return next
}

export function getDirtyFields(extraction: ExtractionOut, fieldDrafts: FieldDrafts): ExtractedField[] {
  return extraction.fields.filter(
    (field) => (fieldDrafts[field.field_name] ?? initialFieldInput(field)) !== initialFieldInput(field),
  )
}

export function getDirtyLines(extraction: ExtractionOut, lineDrafts: LineDrafts): { item: LineItem; key: LineKey }[] {
  const keys = editableLineKeys(extraction.document_type)
  const dirty: { item: LineItem; key: LineKey }[] = []
  for (const item of extraction.line_items) {
    const draft = lineDrafts[item.id] ?? {}
    for (const key of keys) {
      const current = draft[key] ?? initialLineInput(item, key)
      if (current !== initialLineInput(item, key)) dirty.push({ item, key })
    }
  }
  return dirty
}

export interface DraftMergeOptions {
  nextExtraction: ExtractionOut
  prevExtraction: ExtractionOut
  currentFieldDrafts: FieldDrafts
  currentLineDrafts: LineDrafts
  sentFieldDrafts?: FieldDrafts
  sentLineDrafts?: LineDrafts
  savedFieldNames?: Iterable<string>
  savedLineTargets?: Iterable<{ id: number; key: LineKey }>
}

/**
 * Advance the persisted baseline to ``nextExtraction`` while preserving any
 * newer user edit made either before or during an in-flight request.
 */
export function mergeDraftsAfterServerUpdate(options: DraftMergeOptions): {
  fieldDrafts: FieldDrafts
  lineDrafts: LineDrafts
} {
  const {
    nextExtraction,
    prevExtraction,
    currentFieldDrafts,
    currentLineDrafts,
    sentFieldDrafts,
    sentLineDrafts,
    savedFieldNames,
    savedLineTargets,
  } = options

  const savedFields = new Set(savedFieldNames ?? [])
  const savedLines = new Set<string>()
  for (const target of savedLineTargets ?? []) {
    savedLines.add(`${target.id}:${target.key}`)
  }

  const prevFieldsByName = new Map(prevExtraction.fields.map((field) => [field.field_name, field]))
  const prevLinesById = new Map(prevExtraction.line_items.map((item) => [item.id, item]))

  const nextFieldDrafts: FieldDrafts = {}
  for (const field of nextExtraction.fields) {
    const name = field.field_name
    const prevField = prevFieldsByName.get(name)
    const prevValue = prevField ? initialFieldInput(prevField) : initialFieldInput(field)
    const nextValue = initialFieldInput(field)
    const current = currentFieldDrafts[name] ?? prevValue
    if (savedFields.has(name)) {
      const sent = sentFieldDrafts?.[name] ?? prevValue
      nextFieldDrafts[name] = current !== sent ? current : nextValue
    } else {
      nextFieldDrafts[name] = current !== prevValue ? current : nextValue
    }
  }

  const keys = editableLineKeys(nextExtraction.document_type)
  const nextLineDrafts: LineDrafts = {}
  for (const item of nextExtraction.line_items) {
    const prevItem = prevLinesById.get(item.id)
    const currentRow = currentLineDrafts[item.id] ?? {}
    const sentRow = sentLineDrafts?.[item.id] ?? {}
    const nextRow: Record<string, string> = {}
    for (const key of keys) {
      const prevValue = prevItem ? initialLineInput(prevItem, key) : initialLineInput(item, key)
      const nextValue = initialLineInput(item, key)
      const current = currentRow[key] ?? prevValue
      if (savedLines.has(`${item.id}:${key}`)) {
        const sent = sentRow[key] ?? prevValue
        nextRow[key] = current !== sent ? current : nextValue
      } else {
        nextRow[key] = current !== prevValue ? current : nextValue
      }
    }
    nextLineDrafts[item.id] = nextRow
  }

  return { fieldDrafts: nextFieldDrafts, lineDrafts: nextLineDrafts }
}
