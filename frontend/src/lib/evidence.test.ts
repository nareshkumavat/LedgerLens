import { describe, expect, it } from 'vitest'
import { bboxToImagePixels, bboxToPercent, formatPercent, parsePageMeta } from './evidence'

describe('evidence coordinate helpers', () => {
  it('reads page geometry from response headers', () => {
    const headers = new Headers({
      'X-Page-Number': '2',
      'X-Page-Count': '3',
      'X-Page-Width-Points': '595.28',
      'X-Page-Height-Points': '841.89',
      'X-Image-Width-Px': '1191',
      'X-Image-Height-Px': '1684',
      'X-Page-Render-Scale': '2.0',
    })
    expect(parsePageMeta(headers)).toEqual({
      page: 2,
      pageCount: 3,
      pageWidth: 595.28,
      pageHeight: 841.89,
      imageWidth: 1191,
      imageHeight: 1684,
      renderScale: 2,
    })
  })

  it('converts a PDF point bbox to percentage overlay positions', () => {
    const result = bboxToPercent([100, 200, 300, 400], 600, 800)
    expect(result).not.toBeNull()
    expect(result!.left).toBeCloseTo(16.6667, 3)
    expect(result!.top).toBeCloseTo(25, 3)
    expect(result!.width).toBeCloseTo(33.3333, 3)
    expect(result!.height).toBeCloseTo(25, 3)
    expect(formatPercent(result!.left)).toBe('16.6667%')
  })

  it('converts PDF points to rendered image pixels without treating points as pixels', () => {
    const meta = {
      page: 1,
      pageCount: 1,
      pageWidth: 595.28,
      pageHeight: 841.89,
      imageWidth: 1191,
      imageHeight: 1684,
      renderScale: 2,
    }
    const rect = bboxToImagePixels([40, 60, 140, 110], meta)
    expect(rect).not.toBeNull()
    // 2x scale: 40 points becomes about 80 pixels, not 40 pixels.
    expect(rect!.left).toBeCloseTo((40 / 595.28) * 1191, 4)
    expect(rect!.top).toBeCloseTo((60 / 841.89) * 1684, 4)
    expect(rect!.width).toBeCloseTo((100 / 595.28) * 1191, 4)
    expect(rect!.height).toBeCloseTo((50 / 841.89) * 1684, 4)
    expect(rect!.left).toBeGreaterThan(79)
    expect(rect!.left).toBeLessThan(81)
  })

  it('clamps boxes to the page and rejects empty or invalid values', () => {
    const clamped = bboxToPercent([-10, -10, 700, 900], 600, 800)
    expect(clamped).toEqual({ left: 0, top: 0, width: 100, height: 100 })
    // Reversed coordinates are normalised.
    const reversed = bboxToPercent([300, 400, 100, 200], 600, 800)
    expect(reversed!.left).toBeCloseTo(16.6667, 3)
    expect(reversed!.top).toBeCloseTo(25, 3)
    expect(bboxToPercent([100, 100, 100, 200], 600, 800)).toBeNull()
    expect(bboxToPercent(null, 600, 800)).toBeNull()
    expect(bboxToPercent([10, 10, 20, 20], 0, 800)).toBeNull()
    expect(bboxToPercent([Number.NaN, 10, 20, 20], 600, 800)).toBeNull()
  })
})
