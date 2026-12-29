export interface PageMeta {
  page: number
  pageCount: number
  pageWidth: number
  pageHeight: number
  imageWidth: number
  imageHeight: number
  renderScale: number
}

export interface OverlayPercent {
  left: number
  top: number
  width: number
  height: number
}

export interface ImagePixelRect {
  left: number
  top: number
  width: number
  height: number
}

/**
 * Read page geometry from the page-image response headers.
 * pageWidth/pageHeight are in the original document coordinate system
 * (PDF points for PDFs, pixels for images). imageWidth/imageHeight are the
 * rendered PNG pixels.
 */
export function parsePageMeta(headers: Headers): PageMeta {
  const readNumber = (name: string, fallback = 0) => {
    const raw = headers.get(name)
    const value = raw === null ? NaN : Number(raw)
    return Number.isFinite(value) ? value : fallback
  }
  return {
    page: readNumber('X-Page-Number', 1),
    pageCount: readNumber('X-Page-Count', 1),
    pageWidth: readNumber('X-Page-Width-Points'),
    pageHeight: readNumber('X-Page-Height-Points'),
    imageWidth: readNumber('X-Image-Width-Px'),
    imageHeight: readNumber('X-Image-Height-Px'),
    renderScale: readNumber('X-Page-Render-Scale', 1),
  }
}

function normaliseBBox(bbox: number[] | null | undefined, pageWidth: number, pageHeight: number) {
  if (!bbox || bbox.length !== 4 || pageWidth <= 0 || pageHeight <= 0) return null
  const values = bbox.map((value) => Number(value))
  if (values.some((value) => !Number.isFinite(value))) return null
  const [rawX0, rawY0, rawX1, rawY1] = values
  const x0 = Math.max(0, Math.min(pageWidth, Math.min(rawX0, rawX1)))
  const y0 = Math.max(0, Math.min(pageHeight, Math.min(rawY0, rawY1)))
  const x1 = Math.max(0, Math.min(pageWidth, Math.max(rawX0, rawX1)))
  const y1 = Math.max(0, Math.min(pageHeight, Math.max(rawY0, rawY1)))
  if (x1 <= x0 || y1 <= y0) return null
  return { x0, y0, x1, y1 }
}

/** Convert a PDF/page-point bbox to percentage positions for an overlay box. */
export function bboxToPercent(
  bbox: number[] | null | undefined,
  pageWidth: number,
  pageHeight: number,
): OverlayPercent | null {
  const rect = normaliseBBox(bbox, pageWidth, pageHeight)
  if (!rect) return null
  return {
    left: (rect.x0 / pageWidth) * 100,
    top: (rect.y0 / pageHeight) * 100,
    width: ((rect.x1 - rect.x0) / pageWidth) * 100,
    height: ((rect.y1 - rect.y0) / pageHeight) * 100,
  }
}

/**
 * Convert a page-point bbox to pixel coordinates in the rendered page image.
 * This is the exact transform from PDF points to rendered PNG pixels.
 */
export function bboxToImagePixels(
  bbox: number[] | null | undefined,
  meta: PageMeta,
): ImagePixelRect | null {
  const rect = normaliseBBox(bbox, meta.pageWidth, meta.pageHeight)
  if (!rect || meta.imageWidth <= 0 || meta.imageHeight <= 0) return null
  const scaleX = meta.imageWidth / meta.pageWidth
  const scaleY = meta.imageHeight / meta.pageHeight
  return {
    left: rect.x0 * scaleX,
    top: rect.y0 * scaleY,
    width: (rect.x1 - rect.x0) * scaleX,
    height: (rect.y1 - rect.y0) * scaleY,
  }
}

export function formatPercent(value: number): string {
  // Keep enough precision for small boxes while readable in inline styles.
  return `${Number(value.toFixed(4))}%`
}
