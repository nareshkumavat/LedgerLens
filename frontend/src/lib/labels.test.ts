import { describe, expect, it } from 'vitest'
import {
  PROCESSING_STATUS_LABELS,
  RECONCILIATION_STATUS_LABELS,
  formatDateTime,
  formatMatchMethod,
} from './labels'

function expectedLocal(isoUtc: string): string {
  return new Date(isoUtc).toLocaleString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

describe('formatDateTime', () => {
  it('returns fallback for null, undefined, empty or whitespace values', () => {
    expect(formatDateTime(null)).toBe('-')
    expect(formatDateTime(undefined)).toBe('-')
    expect(formatDateTime('')).toBe('-')
    expect(formatDateTime('   ')).toBe('-')
  })

  it('interprets naive ISO datetime strings with T separator as UTC', () => {
    expect(formatDateTime('2026-12-30T08:51:00.123456')).toBe(expectedLocal('2026-12-30T08:51:00.123456Z'))
    expect(formatDateTime('2026-12-30T08:51:00')).toBe(expectedLocal('2026-12-30T08:51:00Z'))
    expect(formatDateTime('2026-12-30T08:51')).toBe(expectedLocal('2026-12-30T08:51Z'))
  })

  it('interprets naive SQLite space-separated datetime strings as UTC', () => {
    expect(formatDateTime('2026-12-30 08:51:00')).toBe(expectedLocal('2026-12-30T08:51:00Z'))
  })

  it('does not double-convert timezone-aware ISO timestamps', () => {
    expect(formatDateTime('2026-12-30T08:51:00Z')).toBe(expectedLocal('2026-12-30T08:51:00Z'))
    expect(formatDateTime('2026-12-30T14:21:00+05:30')).toBe(expectedLocal('2026-12-30T08:51:00Z'))
  })

  it('leaves date-only strings untouched without shifting across timezones', () => {
    expect(formatDateTime('2026-12-30')).toBe('2026-12-30')
  })

  it('returns invalid strings untouched', () => {
    expect(formatDateTime('not-a-date')).toBe('not-a-date')
  })
})

describe('status and match labels', () => {
  it('separates document processing status from transaction reconciliation status', () => {
    expect(PROCESSING_STATUS_LABELS.awaiting_review).toBe('Ready to check')
    expect(RECONCILIATION_STATUS_LABELS['Needs review']).toBe('Needs review')
    expect(PROCESSING_STATUS_LABELS.awaiting_review).not.toBe(RECONCILIATION_STATUS_LABELS['Needs review'])
  })

  it('maps backend match methods to plain-language labels', () => {
    expect(formatMatchMethod('sku')).toBe('Matched by SKU')
    expect(formatMatchMethod('desc_exact')).toBe('Matched by exact description')
    expect(formatMatchMethod('fuzzy')).toBe('Matched by similar description')
    expect(formatMatchMethod(null)).toBeNull()
    expect(formatMatchMethod(undefined)).toBeNull()
  })
})
