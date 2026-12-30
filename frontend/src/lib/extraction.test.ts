import { describe, expect, it } from 'vitest'
import {
  bboxToPercent,
  bboxToImagePixels,
} from './evidence'
import {
  buildFieldDrafts,
  buildLineDrafts,
  conflictingFieldKeys,
  correctedDiffersFromNorm,
  fieldEffective,
  findPreviousExtractedValue,
  formatLineFindingHint,
  getDirtyFields,
  getDirtyLines,
  groupResultLabel,
  lineValue,
  mergeDraftsAfterServerUpdate,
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

  it('formats concise line-comparison finding hints for quantity and unit price mismatches', () => {
    const qtyFinding = {
      id: 1,
      rule_id: 'quantity_exceeds_received',
      compared_values: { ordered_qty: '72', accepted_qty: '69', invoiced_qty: '72', difference: '3' },
      potentially_affected_amount: '2460.00',
    } as unknown as Finding
    expect(formatLineFindingHint(qtyFinding)).toBe('Difference: 3 · INR 2,460.00')

    const priceFindingWithExposure = {
      id: 2,
      rule_id: 'unit_price_mismatch',
      compared_values: { po_unit_price: '100.00', invoice_unit_price: '105.00', difference_per_unit: '5.00', invoiced_qty: '100' },
      potentially_affected_amount: '500.00',
    } as unknown as Finding
    expect(formatLineFindingHint(priceFindingWithExposure)).toBe('INR 5.00 per unit · Affected: INR 500.00')

    const priceFindingNoExposure = {
      id: 3,
      rule_id: 'unit_price_mismatch',
      compared_values: { difference_per_unit: '12.50' },
      potentially_affected_amount: null,
    } as unknown as Finding
    expect(formatLineFindingHint(priceFindingNoExposure)).toBe('INR 12.50 per unit')

    const exposureOnly = {
      id: 4,
      rule_id: 'extra_invoice_line',
      compared_values: null,
      potentially_affected_amount: '750.00',
    } as unknown as Finding
    expect(formatLineFindingHint(exposureOnly)).toBe('INR 750.00')

    const emptyFinding = {
      id: 5,
      rule_id: 'missing_grn_line',
      compared_values: [],
      potentially_affected_amount: null,
    } as unknown as Finding
    expect(formatLineFindingHint(emptyFinding)).toBeNull()

    const blankDiffPerUnit = {
      id: 6,
      rule_id: 'unit_price_mismatch',
      compared_values: { difference_per_unit: '   ' },
      potentially_affected_amount: null,
    } as unknown as Finding
    expect(formatLineFindingHint(blankDiffPerUnit)).toBeNull()
  })

  it('tracks dirty fields accurately and clears dirty state on revert', () => {
    const extraction = {
      document_id: 1,
      document_type: 'supplier_tax_invoice',
      fields: [
        { id: 1, field_name: 'supplier_name', raw_value: 'Raw Co', normalised_value: 'Norm Co', corrected_value: null },
        { id: 2, field_name: 'document_number', raw_value: 'INV-1', normalised_value: 'INV-1', corrected_value: 'INV-001' },
      ],
      line_items: [
        {
          id: 10,
          row_index: 0,
          description_raw: 'Bolt',
          description_norm: 'Bolt',
          description_corrected: null,
          sku_raw: 'B1',
          sku_norm: 'B1',
          sku_corrected: null,
          quantity_raw: '5',
          quantity_norm: '5',
          quantity_corrected: null,
          unit_raw: 'NOS',
          unit_norm: 'NOS',
          unit_corrected: null,
          unit_price_raw: '10.00',
          unit_price_norm: '10.00',
          unit_price_corrected: null,
          line_amount_raw: '50.00',
          line_amount_norm: '50.00',
          line_amount_corrected: null,
        },
      ],
    } as unknown as Parameters<typeof buildFieldDrafts>[0]

    const fieldDrafts = buildFieldDrafts(extraction)
    const lineDrafts = buildLineDrafts(extraction)
    expect(getDirtyFields(extraction, fieldDrafts)).toEqual([])
    expect(getDirtyLines(extraction, lineDrafts)).toEqual([])

    const editedFields = { ...fieldDrafts, supplier_name: 'Edited Co' }
    const editedLines = { ...lineDrafts, 10: { ...lineDrafts[10], unit_price: '12.00' } }
    expect(getDirtyFields(extraction, editedFields).map((f) => f.field_name)).toEqual(['supplier_name'])
    expect(getDirtyLines(extraction, editedLines).map((e) => `${e.item.id}:${e.key}`)).toEqual(['10:unit_price'])

    // Reverting to persisted values (including an existing corrected_value) clears dirty state.
    const revertedFields = { ...editedFields, supplier_name: 'Norm Co', document_number: 'INV-001' }
    const revertedLines = { ...editedLines, 10: { ...editedLines[10], unit_price: '10.00' } }
    expect(getDirtyFields(extraction, revertedFields)).toEqual([])
    expect(getDirtyLines(extraction, revertedLines)).toEqual([])
  })

  it('preserves newer in-flight edits and unrelated unsaved edits during server merges', () => {
    const prev = {
      document_id: 1,
      document_type: 'supplier_tax_invoice',
      fields: [
        { id: 1, field_name: 'supplier_name', raw_value: 'Raw Co', normalised_value: 'Norm Co', corrected_value: null },
        { id: 2, field_name: 'document_number', raw_value: 'INV-1', normalised_value: 'INV-1', corrected_value: null },
      ],
      line_items: [
        {
          id: 10,
          row_index: 0,
          description_raw: 'Bolt',
          description_norm: 'Bolt',
          description_corrected: null,
          sku_raw: 'B1',
          sku_norm: 'B1',
          sku_corrected: null,
          quantity_raw: '5',
          quantity_norm: '5',
          quantity_corrected: null,
          unit_raw: 'NOS',
          unit_norm: 'NOS',
          unit_corrected: null,
          unit_price_raw: '10.00',
          unit_price_norm: '10.00',
          unit_price_corrected: null,
          line_amount_raw: '50.00',
          line_amount_norm: '50.00',
          line_amount_corrected: null,
        },
      ],
    } as unknown as Parameters<typeof buildFieldDrafts>[0]

    const next = {
      ...prev,
      fields: [
        { id: 1, field_name: 'supplier_name', raw_value: 'Raw Co', normalised_value: 'Norm Co', corrected_value: 'Saved v1' },
        { id: 2, field_name: 'document_number', raw_value: 'INV-1', normalised_value: 'INV-1', corrected_value: null },
      ],
      line_items: [
        {
          ...prev.line_items[0],
          unit_price_corrected: '12.00',
        },
      ],
    } as unknown as Parameters<typeof buildFieldDrafts>[0]

    const sentFields = { ...buildFieldDrafts(prev), supplier_name: 'Saved v1' }
    const sentLines = { 10: { ...buildLineDrafts(prev)[10], unit_price: '12' } }
    // While PATCH is in flight, user edits supplier_name again AND edits document_number.
    const currentFields = { ...sentFields, supplier_name: 'Newer v2', document_number: 'INV-DRAFT' }
    const currentLines = sentLines

    const mergedAfterSave = mergeDraftsAfterServerUpdate({
      nextExtraction: next,
      prevExtraction: prev,
      currentFieldDrafts: currentFields,
      currentLineDrafts: currentLines,
      sentFieldDrafts: sentFields,
      sentLineDrafts: sentLines,
      savedFieldNames: ['supplier_name'],
      savedLineTargets: [{ id: 10, key: 'unit_price' }],
    })
    // Same field edited in flight keeps newer draft and stays dirty.
    expect(mergedAfterSave.fieldDrafts.supplier_name).toBe('Newer v2')
    // Unrelated field edited in flight keeps draft and stays dirty.
    expect(mergedAfterSave.fieldDrafts.document_number).toBe('INV-DRAFT')
    // Saved line field not edited in flight adopts server-normalized baseline ('12.00').
    expect(mergedAfterSave.lineDrafts[10].unit_price).toBe('12.00')
    expect(getDirtyFields(next, mergedAfterSave.fieldDrafts).map((f) => f.field_name)).toEqual([
      'supplier_name',
      'document_number',
    ])
    expect(getDirtyLines(next, mergedAfterSave.lineDrafts)).toEqual([])

    // Conflict resolution on supplier_name must keep an unrelated unsaved edit on document_number.
    const preExistingDraftFields = { ...buildFieldDrafts(prev), document_number: 'INV-PRE-EXISTING' }
    const mergedAfterResolve = mergeDraftsAfterServerUpdate({
      nextExtraction: next,
      prevExtraction: prev,
      currentFieldDrafts: preExistingDraftFields,
      currentLineDrafts: buildLineDrafts(prev),
      sentFieldDrafts: preExistingDraftFields,
      sentLineDrafts: buildLineDrafts(prev),
      savedFieldNames: ['supplier_name'],
    })
    expect(mergedAfterResolve.fieldDrafts.supplier_name).toBe('Saved v1')
    expect(mergedAfterResolve.fieldDrafts.document_number).toBe('INV-PRE-EXISTING')
  })
})
