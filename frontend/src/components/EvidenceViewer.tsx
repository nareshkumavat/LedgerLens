import * as React from 'react'
import {
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileText,
  Minus,
  Plus,
  RotateCcw,
} from 'lucide-react'
import { apiUrl } from '../lib/api'
import { bboxToPercent, formatPercent, parsePageMeta, type PageMeta } from '../lib/evidence'
import { Alert } from './ui/alert'
import { Button } from './ui/button'
import { Spinner } from './ui/progress'

interface ViewerState {
  meta: PageMeta | null
  imageUrl: string | null
  loading: boolean
  error: string | null
}

export function EvidenceViewer({
  documentId,
  filename,
  initialPage = 1,
  bbox,
  highlightLabel,
}: {
  documentId: number
  filename?: string
  initialPage?: number
  bbox?: number[] | null
  highlightLabel?: string
}) {
  const clampedInitial = Math.max(1, initialPage)
  const [view, setView] = React.useState({
    documentId,
    page: clampedInitial,
    originPage: clampedInitial,
  })
  const [zoom, setZoom] = React.useState(100)
  const [state, setState] = React.useState<ViewerState>({
    meta: null,
    imageUrl: null,
    loading: true,
    error: null,
  })

  const page = view.documentId === documentId ? view.page : clampedInitial
  const originPage = view.documentId === documentId ? view.originPage : clampedInitial

  React.useEffect(() => {
    setView({ documentId, page: clampedInitial, originPage: clampedInitial })
  }, [clampedInitial, documentId])

  const setPage = React.useCallback(
    (updater: (current: number) => number) => {
      setView((current) => {
        const base = current.documentId === documentId ? current.page : clampedInitial
        const origin = current.documentId === documentId ? current.originPage : clampedInitial
        return { documentId, page: updater(base), originPage: origin }
      })
    },
    [clampedInitial, documentId],
  )

  React.useEffect(() => {
    const controller = new AbortController()
    let objectUrl: string | null = null
    setState((current) => ({ ...current, loading: true, error: null }))
    const load = async () => {
      try {
        const response = await fetch(apiUrl(`/api/documents/${documentId}/pages/${page}`), {
          signal: controller.signal,
        })
        if (!response.ok) {
          let message = `The page image could not be loaded (${response.status}).`
          try {
            const body = await response.json()
            if (body?.error?.message) message = body.error.message
          } catch {
            // Keep the generic message.
          }
          throw new Error(message)
        }
        const meta = parsePageMeta(response.headers)
        const blob = await response.blob()
        if (controller.signal.aborted) return
        if (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
          objectUrl = URL.createObjectURL(blob)
        }
        setState({ meta, imageUrl: objectUrl, loading: false, error: null })
      } catch (error) {
        if (controller.signal.aborted) return
        setState({
          meta: null,
          imageUrl: null,
          loading: false,
          error: error instanceof Error ? error.message : 'The page image could not be loaded.',
        })
      }
    }
    void load()
    return () => {
      controller.abort()
      if (objectUrl && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
        URL.revokeObjectURL(objectUrl)
      }
    }
  }, [documentId, page])

  const meta = state.meta
  const overlay =
    meta && bbox && page === originPage
      ? bboxToPercent(bbox, meta.pageWidth, meta.pageHeight)
      : null
  const totalPages = meta?.pageCount ?? 1

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2 text-sm text-slate-700">
          <FileText className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
          <span className="truncate font-medium" data-testid="evidence-filename">
            {filename ?? `Document ${documentId}`}
          </span>
        </div>
        <a
          href={apiUrl(`/api/documents/${documentId}/file`)}
          target="_blank"
          rel="noreferrer"
          className="link inline-flex items-center gap-1 text-xs"
        >
          Open original file
          <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
        </a>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2">
        <div className="flex items-center gap-1.5">
          <Button
            size="sm"
            variant="outline"
            aria-label="Previous page"
            disabled={page <= 1 || state.loading}
            onClick={() => setPage((current) => Math.max(1, current - 1))}
          >
            <ChevronLeft className="h-4 w-4" />
            Previous
          </Button>
          <span className="px-2 text-sm font-medium text-slate-700" data-testid="evidence-page">
            Page {page} of {totalPages}
          </span>
          <Button
            size="sm"
            variant="outline"
            aria-label="Next page"
            disabled={!meta || page >= totalPages || state.loading}
            onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
          >
            Next
            <ChevronRight className="h-4 w-4" />
          </Button>
        </div>
        <div className="flex items-center gap-1.5">
          <Button
            size="sm"
            variant="outline"
            aria-label="Zoom out"
            disabled={zoom <= 50}
            onClick={() => setZoom((current) => Math.max(50, current - 25))}
          >
            <Minus className="h-3.5 w-3.5" />
          </Button>
          <span className="min-w-[72px] text-center text-xs font-medium text-slate-700">
            {zoom === 100 ? 'Fit width' : `${zoom}%`}
          </span>
          <Button
            size="sm"
            variant="outline"
            aria-label="Zoom in"
            disabled={zoom >= 300}
            onClick={() => setZoom((current) => Math.min(300, current + 25))}
          >
            <Plus className="h-3.5 w-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setZoom(100)}
            aria-label="Reset zoom to fit width"
            disabled={zoom === 100}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Fit width
          </Button>
        </div>
      </div>

      {highlightLabel && bbox && (
        <div className="flex items-center gap-2 text-xs text-slate-600">
          <span className="inline-block h-3 w-5 rounded-sm border-2 border-rose-500 bg-rose-400/20" />
          Highlighted: {highlightLabel}
          {page !== originPage && ' (on a different page - go back to see the highlight)'}
        </div>
      )}

      {state.error && (
        <Alert variant="danger" title="Page image unavailable">
          {state.error}
        </Alert>
      )}

      {state.loading && (
        <div className="flex items-center justify-center gap-2 rounded-lg border border-slate-200 bg-slate-50 py-16 text-sm text-slate-600">
          <Spinner />
          Loading page {page}…
        </div>
      )}

      {!state.loading && !state.error && meta && (
        <div className="max-h-[65vh] overflow-auto rounded-lg border border-slate-200 bg-slate-100 p-2">
          <div
            className="relative mx-auto bg-white shadow-sm"
            style={{ width: `${zoom}%`, aspectRatio: `${meta.pageWidth} / ${meta.pageHeight}` }}
            data-testid="evidence-page-frame"
          >
            {state.imageUrl ? (
              <img
                src={state.imageUrl}
                alt={`${filename ?? `Document ${documentId}`} page ${page}`}
                className="block h-full w-full select-none"
                draggable={false}
              />
            ) : (
              <div className="flex h-full items-center justify-center text-xs text-slate-500">
                Page image not available for preview.
              </div>
            )}
            {overlay && (
              <div
                data-testid="evidence-highlight"
                aria-label={highlightLabel ?? 'Evidence highlight'}
                className="pointer-events-none absolute border-2 border-rose-500 bg-rose-400/15 shadow-[0_0_0_1px_rgba(255,255,255,0.8)]"
                style={{
                  left: formatPercent(overlay.left),
                  top: formatPercent(overlay.top),
                  width: formatPercent(overlay.width),
                  height: formatPercent(overlay.height),
                }}
              />
            )}
          </div>
        </div>
      )}

      {meta && (
        <p className="text-[11px] text-slate-500">
          Page size: {Math.round(meta.pageWidth)} x {Math.round(meta.pageHeight)} points in the original
          document. Rendered image: {meta.imageWidth} x {meta.imageHeight} px. Highlight boxes use the
          original page coordinates.
        </p>
      )}
    </div>
  )
}
