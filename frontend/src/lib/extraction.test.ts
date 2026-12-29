import { describe, expect, it } from 'vitest'
import {
  bboxToPercent,
  bboxToImagePixels,
} from './evidence'
import {
  conflictingFieldKeys,
  correctedDiffersFromNorm,
  fieldEffective,
  findPreviousExtractedValue,
  groupResultLabel,
  lineValue,
  summariseResult,
} from './extraction'
import { PROCESSING_STATUS_LABELS, RECONCILIATION_STATUS_LABELS, formatINR } from './labels'
import type { ExtractedField, Finding, ItemMatch, LineItem, ReconciliationResult } from './types'

describe('extraction helpers', () => {
  it('keeps raw, normalised and corrected values separate', () => {
    const field = {
      id: 1,
      field_name: 'supplier_name',
      raw_value: 'Raw Supplier',
      normalised_value: 'Raw Supplier',
      corrected_value: 'Corrected Supplier',
    } as ExtractedField
    expect(fieldEffective(field)).toBe('Corrected Supplier')
    expect(field.raw_value).toBe('Raw Supplier')
    expect(field.normalised_value).toBe('Raw Supplier')
    expect(field.corrected_value).toBe('Corrected Supplier')
    expect(fieldEffective({ ...field, corrected_value: null })).toBe('Raw Supplier')
  })

  it('compares a corrected line value with the normalised value', () => {
    const item = {
      id: 1,
      quantity_raw: '5',
      quantity_norm: '5',
      quantity_corrected: '6',
      unit_price_raw: '100.00',
      unit_price_norm: '100.00',
      unit_price_corrected: '100',
    } as unknown as LineItem
    expect(lineValue(item, 'quantity')).toBe('6')
    expect(correctedDiffersFromNorm(item, 'quantity')).toBe(true)
    expect(correctedDiffersFromNorm(item, 'unit_price')).toBe(false)
  })

  it('finds the previous extracted value from a conflict history event', () => {
    const history = [
      {
        entity: 'extracted_field',
        entity_id: '7',
        action: 'extraction_correction_conflict',
        before_value: { raw_value: 'Old Name', normalised_value: 'Old Name' },
        timestamp: '2027-01-01T00:00:00Z',
      },
    ]
    expect(findPreviousExtractedValue(history, 'extracted_field', 7)).toBe('Old Name')
    expect(findPreviousExtractedValue(history, 'extracted_field', 8)).toBeNull()
  })

  it('labels line results and counts findings from a saved result', () => {
    const match = {
      id: 1,
      po_line_id: 10,
      grn_line_id: 20,
      invoice_line_id: 30,
      status: 'auto',
      po: { line_id: 10 },
      grn: { line_id: 20 },
      invoice: { line_id: 30 },
    } as unknown as ItemMatch
    const finding = {
      id: 1,
      severity: 'high',
      line_refs: { po_line_id: 10, grn_line_id: 20, invoice_line_id: 30 },
    } as unknown as Finding
    const cleanFinding = { ...finding, id: 2, severity: 'medium' }

    expect(groupResultLabel(match, [])).toBe('Matched')
    expect(groupResultLabel(match, [cleanFinding])).toBe('Review')
    expect(groupResultLabel(match, [finding])).toBe('Discrepancy')
    expect(
      groupResultLabel({ ...match, po: null, po_line_id: null, status: 'unmatched' }, []),
    ).toBe('Unmatched')

    const matchedMatch = {
      ...match,
      id: 3,
      po_line_id: 40,
      grn_line_id: 50,
      invoice_line_id: 60,
    }
    const result = {
      findings: [finding, cleanFinding],
      item_matches: [
        match,
        { ...match, id: 2, po: null, po_line_id: null, grn_line_id: null, invoice_line_id: null, status: 'unmatched' },
        matchedMatch,
      ],
    } as unknown as ReconciliationResult
    expect(summariseResult(result)).toEqual({
      matchedLines: 1,
      discrepancyFindings: 1,
      unmatchedItems: 1,
      reviewFindings: 1,
    })
  })

  it('keeps processing status separate from reconciliation status', () => {
    expect(Object.keys(PROCESSING_STATUS_LABELS)).toContain('awaiting_review')
    expect(Object.keys(RECONCILIATION_STATUS_LABELS)).toEqual(
      expect.arrayContaining(['Matched', 'Discrepancy', 'Needs review', 'Incomplete']),
    )
    expect(Object.keys(PROCESSING_STATUS_LABELS)).not.toContain('Matched')
    expect(Object.keys(RECONCILIATION_STATUS_LABELS)).not.toContain('awaiting_review')
  })

  it('formats money with Indian grouping', () => {
    expect(formatINR('2460.00')).toBe('INR 2,460.00')
    expect(formatINR('1234567.50')).toBe('INR 12,34,567.50')
    expect(formatINR(null)).toBe('-')
  })

  it('uses the same PDF-to-pixel transform for 2x rendered pages', () => {
    const meta = {
      page: 1,
      pageCount: 1,
      pageWidth: 595,
      pageHeight: 842,
      imageWidth: 1190,
      imageHeight: 1684,
      renderScale: 2,
    }
    const pct = bboxToPercent([59.5, 84.2, 178.5, 168.4], meta.pageWidth, meta.pageHeight)!
    const px = bboxToImagePixels([59.5, 84.2, 178.5, 168.4], meta)!
    expect(pct.left).toBeCloseTo(10, 5)
    expect(pct.top).toBeCloseTo(10, 5)
    expect(px.left).toBeCloseTo(119, 5)
    expect(px.top).toBeCloseTo(168.4, 5)
    expect(px.left / meta.imageWidth).toBeCloseTo(pct.left / 100, 6)
  })

  it('uses exact backend conflicting_field_keys instead of guessing from value differences', () => {
    const base = {
      id: 1,
      quantity_raw: '99',
      quantity_norm: '99',
      quantity_corrected: '40',
      unit_price_raw: '750.00',
      unit_price_norm: '750.00',
      unit_price_corrected: '500.00',
      validation_flags: ['correction_conflict'],
    } as unknown as LineItem

    // Quantity conflict only.
    expect(conflictingFieldKeys({ ...base, conflicting_field_keys: ['quantity'] })).toEqual(['quantity'])

    // Quantity deliberately kept (still differs from norm), unit_price unresolved -> unit_price ONLY.
    expect(conflictingFieldKeys({ ...base, conflicting_field_keys: ['unit_price'] })).toEqual(['unit_price'])
    expect(correctedDiffersFromNorm(base, 'quantity')).toBe(true)

    // All conflicts resolved -> empty list.
    expect(conflictingFieldKeys({ ...base, conflicting_field_keys: [] })).toEqual([])
    expect(
      conflictingFieldKeys({ ...base, validation_flags: null, conflicting_field_keys: ['unit_price'] }),
    ).toEqual([])

    // Never guess from value differences when conflicting_field_keys is absent.
    expect(conflictingFieldKeys(base)).toEqual([])
  })
})
