import * as React from 'react'
import { Link, useBlocker, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  CheckCircle2,
  FileText,
  RefreshCw,
  Save,
  Undo2,
} from 'lucide-react'
import {
  getDocument,
  getDocumentHistory,
  getExtraction,
  getJob,
  patchExtraction,
  processDocument,
  resolveConflict,
  type ExtractionPatchBody,
} from '../lib/api'
import type {
  DocumentHistoryOut,
  DocumentOut,
  ExtractionOut,
  ExtractedField,
  HistoryEvent,
  LineItem,
  LineKey,
} from '../lib/types'
import {
  DOCUMENT_TYPE_LABELS,
  EXTRACTION_METHOD_LABELS,
  FIELD_LABELS,
  KEY_DOCUMENT_FIELDS,
  LINE_FIELD_LABELS,
  VALIDATION_FLAG_LABELS,
  formatDateTime,
  formatINR,
  labelFor,
} from '../lib/labels'
import {
  buildFieldDrafts,
  buildLineDrafts,
  conflictingFieldKeys,
  conflictingFields,
  editableLineKeys,
  fieldEffective,
  findPreviousExtractedValue,
  getDirtyFields,
  getDirtyLines,
  hasFlag,
  initialFieldInput,
  initialLineInput,
  lineCorrected,
  lineNorm,
  lineRaw,
  lineValue,
  mergeDraftsAfterServerUpdate,
  quantityKeyForDocument,
  type FieldDrafts,
  type LineDrafts,
} from '../lib/extraction'
import { Alert } from '../components/ui/alert'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card'
import { ConfirmDialog } from '../components/ui/confirm-dialog'
import { Dialog, DialogContent } from '../components/ui/dialog'
import { Spinner } from '../components/ui/progress'
import { ErrorState, LoadingState, PageHeader } from '../components/StateViews'
import {
  ExtractionStatusBadge,
  ExtractionWarnings,
  FlagBadges,
  ProcessingStatusBadge,
} from '../components/StatusBadges'
import { EvidenceViewer } from '../components/EvidenceViewer'
import { useToast } from '../components/Toast'

interface EvidenceTarget {
  page: number
  bbox: number[] | null
  label: string
}

type SaveState = 'idle' | 'saving' | 'saved' | 'error'

function cloneLineDrafts(drafts: LineDrafts): LineDrafts {
  const copy: LineDrafts = {}
  for (const [id, row] of Object.entries(drafts)) {
    copy[Number(id)] = { ...row }
  }
  return copy
}

function fieldResolvedValue(field: ExtractedField, rawInput: string): string | null {
  const value = rawInput.trim()
  if (value === '') return null
  const extracted = (field.normalised_value ?? field.raw_value ?? '').trim()
  return value === extracted ? null : value
}

function lineResolvedValue(item: LineItem, key: LineKey, rawInput: string): string | null {
  const value = rawInput.trim()
  if (value === '') return null
  const extracted = (lineNorm(item, key) ?? lineRaw(item, key) ?? '').trim()
  return value === extracted ? null : value
}

function SourceButton({
  page,
  bbox,
  label,
  onOpen,
}: {
  page: number | null | undefined
  bbox: number[] | null | undefined
  label: string
  onOpen: (target: EvidenceTarget) => void
}) {
  if (!page) return <span className="text-xs text-slate-600">No page</span>
  return (
    <Button
      size="sm"
      variant="outline"
      onClick={() => onOpen({ page, bbox: bbox ?? null, label })}
      aria-label={`View source page ${page} for ${label}`}
    >
      <FileText className="h-3.5 w-3.5" />
      Page {page}
    </Button>
  )
}

function ExtractedNote({ raw, norm }: { raw: string | null; norm: string | null }) {
  if (!raw && !norm) return <p className="mt-1 text-[11px] text-slate-600">Not extracted</p>
  return (
    <p className="mt-1 text-[11px] leading-4 text-slate-500">
      Extracted: {norm ?? raw}
      {raw && norm && raw !== norm && raw !== '—' ? ` · Raw: ${raw}` : ''}
    </p>
  )
}

export function ExtractionReviewPage() {
  const params = useParams()
  const docId = Number(params.documentId)
  const { notify } = useToast()

  const [doc, setDoc] = React.useState<DocumentOut | null>(null)
  const [extraction, setExtraction] = React.useState<ExtractionOut | null>(null)
  const [history, setHistory] = React.useState<DocumentHistoryOut | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [loadError, setLoadError] = React.useState<string | null>(null)

  const [fieldDrafts, setFieldDrafts] = React.useState<FieldDrafts>({})
  const [lineDrafts, setLineDrafts] = React.useState<LineDrafts>({})

  const [reason, setReason] = React.useState('')
  const [saveState, setSaveState] = React.useState<SaveState>('idle')
  const [lastSavedAt, setLastSavedAt] = React.useState<string | null>(null)
  const [saveError, setSaveError] = React.useState<string | null>(null)

  const [reprocessing, setReprocessing] = React.useState(false)
  const [processError, setProcessError] = React.useState<string | null>(null)

  const [conflictBusy, setConflictBusy] = React.useState<string | null>(null)
  const [conflictError, setConflictError] = React.useState<string | null>(null)

  const [discardConfirmOpen, setDiscardConfirmOpen] = React.useState(false)
  const [reprocessConfirmOpen, setReprocessConfirmOpen] = React.useState(false)

  const [evidenceTarget, setEvidenceTarget] = React.useState<EvidenceTarget | null>(null)

  const mountedRef = React.useRef(true)
  const saveInFlightRef = React.useRef(false)
  const latestExtractionRef = React.useRef<ExtractionOut | null>(null)
  const latestFieldDraftsRef = React.useRef<FieldDrafts>({})
  const latestLineDraftsRef = React.useRef<LineDrafts>({})
  const latestReasonRef = React.useRef('')

  React.useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const applyExtraction = React.useCallback((data: ExtractionOut) => {
    const nextFields = buildFieldDrafts(data)
    const nextLines = buildLineDrafts(data)
    latestExtractionRef.current = data
    latestFieldDraftsRef.current = nextFields
    latestLineDraftsRef.current = nextLines
    setExtraction(data)
    setFieldDrafts(nextFields)
    setLineDrafts(nextLines)
  }, [])

  const updateFieldDraft = React.useCallback((fieldName: string, value: string) => {
    const next = { ...latestFieldDraftsRef.current, [fieldName]: value }
    latestFieldDraftsRef.current = next
    setFieldDrafts(next)
    setSaveState((current) => (current === 'saved' ? 'idle' : current))
  }, [])

  const updateLineDraft = React.useCallback((itemId: number, key: LineKey, value: string) => {
    const prevRow = latestLineDraftsRef.current[itemId] ?? {}
    const next = {
      ...latestLineDraftsRef.current,
      [itemId]: { ...prevRow, [key]: value },
    }
    latestLineDraftsRef.current = next
    setLineDrafts(next)
    setSaveState((current) => (current === 'saved' ? 'idle' : current))
  }, [])

  const updateReason = React.useCallback((value: string) => {
    latestReasonRef.current = value
    setReason(value)
  }, [])

  const loadAll = React.useCallback(async () => {
    if (!Number.isFinite(docId)) {
      setLoadError('Invalid document ID.')
      setLoading(false)
      return
    }
    setLoading(true)
    setLoadError(null)
    try {
      const [docData, extractionData, historyData] = await Promise.all([
        getDocument(docId),
        getExtraction(docId),
        getDocumentHistory(docId),
      ])
      if (!mountedRef.current) return
      setDoc(docData)
      applyExtraction(extractionData)
      setHistory(historyData)
      latestReasonRef.current = ''
      setReason('')
      setSaveState('idle')
      setSaveError(null)
      setLastSavedAt(null)
    } catch (err) {
      if (!mountedRef.current) return
      setLoadError(err instanceof Error ? err.message : 'The document could not be loaded.')
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [applyExtraction, docId])

  React.useEffect(() => {
    void loadAll()
  }, [loadAll])

  const dirtyFields = React.useMemo(
    () => (extraction ? getDirtyFields(extraction, fieldDrafts) : []),
    [extraction, fieldDrafts],
  )
  const dirtyLines = React.useMemo(
    () => (extraction ? getDirtyLines(extraction, lineDrafts) : []),
    [extraction, lineDrafts],
  )
  const dirtyCount = dirtyFields.length + dirtyLines.length
  const hasUnsavedChanges = dirtyCount > 0
  const saving = saveState === 'saving'

  // Clear stale error banner if the user manually reverts every field back to baseline.
  React.useEffect(() => {
    if (!hasUnsavedChanges && saveState === 'error') {
      setSaveState('idle')
      setSaveError(null)
    }
  }, [hasUnsavedChanges, saveState])

  // Block in-app navigation and browser back/forward only when unsaved edits exist.
  const shouldBlockNavigation = React.useCallback(
    ({
      currentLocation,
      nextLocation,
    }: {
      currentLocation: { pathname: string; search: string }
      nextLocation: { pathname: string; search: string }
    }) =>
      hasUnsavedChanges &&
      (currentLocation.pathname !== nextLocation.pathname || currentLocation.search !== nextLocation.search),
    [hasUnsavedChanges],
  )
  const blocker = useBlocker(shouldBlockNavigation)

  // Register browser refresh / tab close warning only while changes are unsaved.
  React.useEffect(() => {
    if (!hasUnsavedChanges) return
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', handleBeforeUnload)
    return () => {
      window.removeEventListener('beforeunload', handleBeforeUnload)
    }
  }, [hasUnsavedChanges])

  const refreshHistory = async () => {
    try {
      const nextHistory = await getDocumentHistory(docId)
      if (!mountedRef.current) return
      setHistory(nextHistory)
    } catch {
      // History refresh is not critical for the current view.
    }
  }

  if (loading) {
    return (
      <div>
        <PageHeader title="Extraction review" backTo="/documents" backLabel="Back to documents" />
        <LoadingState label="Loading extracted data…" />
      </div>
    )
  }

  if (loadError || !doc || !extraction) {
    return (
      <div>
        <PageHeader title="Extraction review" backTo="/documents" backLabel="Back to documents" />
        <ErrorState message={loadError ?? 'The document could not be loaded.'} onRetry={() => void loadAll()} />
      </div>
    )
  }

  const events: HistoryEvent[] = history?.events ?? []
  const qtyKey = quantityKeyForDocument(extraction.document_type)
  const lineKeys = editableLineKeys(extraction.document_type)

  const keyFields = KEY_DOCUMENT_FIELDS.map((name) =>
    extraction.fields.find((field) => field.field_name === name),
  ).filter((field): field is ExtractedField => Boolean(field))
  const taxFields = ['cgst', 'sgst', 'igst']
    .map((name) => extraction.fields.find((field) => field.field_name === name))
    .filter((field): field is ExtractedField => Boolean(field))
  const taxTotal = (() => {
    if (!taxFields.length) return null
    let total = 0
    for (const field of taxFields) {
      const value = Number(String(fieldEffective(field) ?? '').replace(/,/g, ''))
      if (!Number.isFinite(value)) return null
      total += value
    }
    return total.toFixed(2)
  })()
  const otherFields = extraction.fields.filter((field) => !KEY_DOCUMENT_FIELDS.includes(field.field_name))

  const fieldConflicts = conflictingFields(extraction.fields)
  const sourceMissingFields = extraction.fields.filter((field) =>
    hasFlag(field.validation_flags, 'correction_source_missing'),
  )
  const lineConflicts = extraction.line_items.flatMap((item) =>
    conflictingFieldKeys(item).map((key) => ({ item, key })),
  )
  const sourceMissingLines = extraction.line_items.filter((item) =>
    hasFlag(item.validation_flags, 'correction_source_missing'),
  )
  const hasConflicts =
    fieldConflicts.length + lineConflicts.length + sourceMissingFields.length + sourceMissingLines.length > 0

  const saveCorrections = async () => {
    if (dirtyCount === 0 || saveInFlightRef.current) return
    saveInFlightRef.current = true
    setSaveState('saving')
    setSaveError(null)

    const sentExtraction = extraction
    const sentFieldDrafts: FieldDrafts = { ...latestFieldDraftsRef.current }
    const sentLineDrafts: LineDrafts = cloneLineDrafts(latestLineDraftsRef.current)
    const sentReasonRaw = latestReasonRef.current
    const savedFieldNames = dirtyFields.map((field) => field.field_name)
    const savedLineTargets = dirtyLines.map((entry) => ({ id: entry.item.id, key: entry.key }))

    try {
      const body: ExtractionPatchBody = {
        fields: dirtyFields.map((field) => ({
          field_name: field.field_name,
          corrected_value: fieldResolvedValue(field, sentFieldDrafts[field.field_name] ?? initialFieldInput(field)),
        })),
        line_items: [],
        reason: sentReasonRaw.trim() || null,
      }
      const byItem = new Map<number, { id: number } & Record<string, string | number | null>>()
      for (const entry of dirtyLines) {
        const draftValue = sentLineDrafts[entry.item.id]?.[entry.key] ?? initialLineInput(entry.item, entry.key)
        const payload = byItem.get(entry.item.id) ?? { id: entry.item.id }
        payload[entry.key] = lineResolvedValue(entry.item, entry.key, draftValue)
        byItem.set(entry.item.id, payload)
      }
      body.line_items = Array.from(byItem.values())

      const updated = await patchExtraction(docId, body)
      if (!mountedRef.current) return

      // Merge response against the latest live drafts so edits typed while the
      // save request was in flight are never overwritten by an older snapshot.
      const merged = mergeDraftsAfterServerUpdate({
        nextExtraction: updated,
        prevExtraction: sentExtraction,
        currentFieldDrafts: latestFieldDraftsRef.current,
        currentLineDrafts: latestLineDraftsRef.current,
        sentFieldDrafts,
        sentLineDrafts,
        savedFieldNames,
        savedLineTargets,
      })
      latestExtractionRef.current = updated
      latestFieldDraftsRef.current = merged.fieldDrafts
      latestLineDraftsRef.current = merged.lineDrafts
      setExtraction(updated)
      setFieldDrafts(merged.fieldDrafts)
      setLineDrafts(merged.lineDrafts)

      if (latestReasonRef.current === sentReasonRaw) {
        latestReasonRef.current = ''
        setReason('')
      }

      const remainingDirty =
        getDirtyFields(updated, merged.fieldDrafts).length +
        getDirtyLines(updated, merged.lineDrafts).length
      setLastSavedAt(new Date().toISOString())
      setSaveState(remainingDirty > 0 ? 'idle' : 'saved')

      await refreshHistory()
      if (!mountedRef.current) return
      notify(
        'success',
        'Corrections saved',
        remainingDirty > 0
          ? 'Submitted corrections were saved. Your newer unsaved edits were kept.'
          : 'Extracted values were updated. Original values are preserved.',
      )
    } catch (err) {
      if (!mountedRef.current) return
      setSaveState('error')
      setSaveError(err instanceof Error ? err.message : 'The corrections could not be saved.')
    } finally {
      saveInFlightRef.current = false
    }
  }

  const discardChanges = () => {
    applyExtraction(extraction)
    latestReasonRef.current = ''
    setReason('')
    setSaveError(null)
    setSaveState('idle')
    setDiscardConfirmOpen(false)
  }

  const requestDiscard = () => {
    if (dirtyCount === 0 || saving) return
    setDiscardConfirmOpen(true)
  }

  const performReprocess = async () => {
    if (reprocessing || saveInFlightRef.current) return
    setReprocessConfirmOpen(false)
    setReprocessing(true)
    setProcessError(null)
    setConflictError(null)
    try {
      const job = await processDocument(docId)
      let current = job
      let attempts = 0
      while (current.state !== 'completed' && current.state !== 'failed' && attempts < 90) {
        await new Promise((resolve) => setTimeout(resolve, 450))
        if (!mountedRef.current) return
        attempts += 1
        current = await getJob(job.id)
      }
      const [docData, extractionData, historyData] = await Promise.all([
        getDocument(docId),
        getExtraction(docId),
        getDocumentHistory(docId),
      ])
      if (!mountedRef.current) return
      setDoc(docData)
      applyExtraction(extractionData)
      setHistory(historyData)
      latestReasonRef.current = ''
      setReason('')
      setSaveError(null)
      setSaveState('idle')
      if (current.state === 'completed') {
        notify('success', 'Reprocessing complete', 'New extraction values were loaded. Saved corrections were kept.')
      } else {
        setProcessError(current.last_error || docData.error_message || 'Processing failed.')
      }
    } catch (err) {
      if (!mountedRef.current) return
      setProcessError(err instanceof Error ? err.message : 'The document could not be processed.')
    } finally {
      if (mountedRef.current) setReprocessing(false)
    }
  }

  const requestReprocess = () => {
    if (reprocessing || saving) return
    if (hasUnsavedChanges) {
      setReprocessConfirmOpen(true)
      return
    }
    void performReprocess()
  }

  const resolve = async (
    busyKey: string,
    body: {
      target: 'field' | 'line_item'
      field_name?: string
      line_item_id?: number
      key?: string
      decision: 'keep_correction' | 'accept_extraction'
    },
  ) => {
    if (conflictBusy !== null || saving) return
    setConflictBusy(busyKey)
    setConflictError(null)

    const prevExtraction = latestExtractionRef.current ?? extraction
    const sentFieldDrafts: FieldDrafts = { ...latestFieldDraftsRef.current }
    const sentLineDrafts: LineDrafts = cloneLineDrafts(latestLineDraftsRef.current)
    const savedFieldNames =
      body.target === 'field' && body.field_name ? [body.field_name] : []
    const savedLineTargets =
      body.target === 'line_item' && body.line_item_id !== undefined && body.key
        ? [{ id: body.line_item_id, key: body.key as LineKey }]
        : []

    try {
      const updated = await resolveConflict(docId, {
        ...body,
        reason: body.decision === 'keep_correction' ? 'Kept the saved user correction.' : 'Accepted the new extracted value.',
      })
      if (!mountedRef.current) return

      // Preserve any unsaved edits on unrelated fields/lines (or edited in flight).
      const merged = mergeDraftsAfterServerUpdate({
        nextExtraction: updated,
        prevExtraction,
        currentFieldDrafts: latestFieldDraftsRef.current,
        currentLineDrafts: latestLineDraftsRef.current,
        sentFieldDrafts,
        sentLineDrafts,
        savedFieldNames,
        savedLineTargets,
      })
      latestExtractionRef.current = updated
      latestFieldDraftsRef.current = merged.fieldDrafts
      latestLineDraftsRef.current = merged.lineDrafts
      setExtraction(updated)
      setFieldDrafts(merged.fieldDrafts)
      setLineDrafts(merged.lineDrafts)

      await refreshHistory()
      if (!mountedRef.current) return
      notify(
        'success',
        body.decision === 'keep_correction' ? 'Correction kept' : 'Extracted value used',
        body.decision === 'keep_correction'
          ? 'Your saved correction stays in place.'
          : 'The correction was replaced with the new extracted value.',
      )
    } catch (err) {
      if (!mountedRef.current) return
      setConflictError(err instanceof Error ? err.message : 'The conflict decision could not be saved.')
    } finally {
      if (mountedRef.current) setConflictBusy(null)
    }
  }

  const busyProcessing = reprocessing || ['validating', 'extracting'].includes(extraction.processing_status)
  const ocrUnavailable = extraction.extraction_status === 'requires_ocr'
  const ocrUsed = extraction.extraction_method === 'ocr' || extraction.extraction_method === 'mixed'
  const notProcessed = extraction.extraction_status === 'not_started'
  const extractionMethodLabel = extraction.extraction_method
    ? labelFor(EXTRACTION_METHOD_LABELS, extraction.extraction_method)
    : null

  return (
    <div>
      <PageHeader
        title={doc.original_filename}
        backTo="/documents"
        backLabel="Back to documents"
        description={
          <>
            Document ID {doc.id} · {labelFor(DOCUMENT_TYPE_LABELS, doc.document_type)}
            {doc.doc_type_source === 'user' && (
              <> (corrected from {labelFor(DOCUMENT_TYPE_LABELS, doc.predicted_document_type)})</>
            )}
          </>
        }
        actions={
          <>
            <ProcessingStatusBadge status={doc.processing_status} />
            <ExtractionStatusBadge status={doc.extraction_status} />
            {extractionMethodLabel && (
              <Badge tone={ocrUsed ? 'indigo' : 'slate'}>{extractionMethodLabel}</Badge>
            )}
            <a
              href={`/api/documents/${doc.id}/file`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 text-sm font-medium text-slate-800 hover:bg-slate-50"
            >
              <FileText className="h-4 w-4" />
              Original file
            </a>
            <Button variant="outline" onClick={requestReprocess} disabled={busyProcessing || saving}>
              {busyProcessing ? <Spinner /> : <RefreshCw className="h-4 w-4" />}
              {busyProcessing ? 'Processing…' : ocrUnavailable ? 'Retry with OCR' : 'Reprocess document'}
            </Button>
          </>
        }
      />

      <div className="space-y-5">
        {ocrUnavailable && (
          <Alert
            variant="warning"
            title="Offline OCR is required for this file"
            actions={
              <Button size="sm" variant="outline" onClick={requestReprocess} disabled={busyProcessing || saving}>
                Retry processing
              </Button>
            }
          >
            {extraction.error_message ||
              'This document does not contain enough embedded text. Set up the local offline OCR environment (.venv-ocr) to extract text on your computer, then retry processing.'}
          </Alert>
        )}
        {!ocrUnavailable && extraction.processing_status === 'failed' && (
          <Alert variant="danger" title="Processing failed">
            {extraction.error_message || 'The document could not be extracted.'}
            <div className="mt-2">
              <Button size="sm" variant="outline" onClick={requestReprocess} disabled={busyProcessing || saving}>
                Retry processing
              </Button>
            </div>
          </Alert>
        )}
        {notProcessed && !ocrUnavailable && (
          <Alert
            variant="info"
            title="This document has not been processed yet"
            actions={
              <Button size="sm" onClick={requestReprocess} disabled={busyProcessing || saving}>
                Process document
              </Button>
            }
          >
            Process the document to extract header fields and line items.
          </Alert>
        )}
        {processError && (
          <Alert variant="danger" title="Reprocessing did not complete">
            {processError}
          </Alert>
        )}
        {extraction.extraction_status === 'extracted' && (
          <Alert variant="info" title="How to review extracted data">
            Correct any value that the extractor read incorrectly, then use <span className="font-medium">Save changes</span>.
            Original extracted values, normalised values and your corrections stay separate, and each change is recorded in
            the audit history.{' '}
            {ocrUsed
              ? 'This document used local offline OCR. Any OCR recognition score shown is an engine text-reading score, not a guarantee of business-value accuracy—please verify values against the original file.'
              : 'Native extraction does not produce a statistical confidence score; review flags mark missing or unusual values instead.'}
          </Alert>
        )}
        {extraction.extraction_warnings && extraction.extraction_warnings.length > 0 && (
          <Alert variant="warning" title="Extraction notes">
            <ExtractionWarnings warnings={extraction.extraction_warnings} />
          </Alert>
        )}

        {hasConflicts && (
          <Card className="border-amber-300">
            <CardHeader>
              <div>
                <CardTitle className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-amber-600" />
                  Reprocessing conflict
                </CardTitle>
                <p className="mt-1 text-sm text-slate-600">
                  Reprocessing extracted a value that differs from your saved correction. Your correction was kept and is
                  not replaced automatically. Choose what to use for each conflict.
                </p>
              </div>
            </CardHeader>
            <CardContent className="space-y-3">
              {conflictError && (
                <Alert variant="danger" title="Decision not saved">
                  {conflictError}
                </Alert>
              )}
              {fieldConflicts.map((field) => {
                const key = `field-${field.field_name}`
                const previous = findPreviousExtractedValue(events, 'extracted_field', field.id)
                const newValue = field.normalised_value ?? field.raw_value
                return (
                  <div key={key} className="rounded-lg border border-amber-200 bg-amber-50/40 p-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-semibold text-slate-900">
                        Field: {labelFor(FIELD_LABELS, field.field_name)}
                      </h3>
                      <SourceButton
                        page={field.page}
                        bbox={field.bbox}
                        label={labelFor(FIELD_LABELS, field.field_name)}
                        onOpen={setEvidenceTarget}
                      />
                    </div>
                    <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-2 text-sm sm:grid-cols-3">
                      <div>
                        <dt className="field-label">Previously extracted value</dt>
                        <dd className="mt-0.5 break-words font-medium text-slate-800">{previous ?? 'Not recorded'}</dd>
                      </div>
                      <div>
                        <dt className="field-label">New extraction value</dt>
                        <dd className="mt-0.5 break-words font-medium text-slate-800">{newValue ?? '—'}</dd>
                      </div>
                      <div>
                        <dt className="field-label">Your saved correction</dt>
                        <dd className="mt-0.5 break-words font-medium text-indigo-800">{field.corrected_value ?? '—'}</dd>
                      </div>
                    </dl>
                    <p className="mt-2 text-xs leading-5 text-slate-600">
                      The new extraction changed this value after your correction was saved. Keep your correction if it
                      reflects the real document, or use the new extracted value if the correction is no longer right.
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={conflictBusy !== null || saving}
                        onClick={() => void resolve(key, { target: 'field', field_name: field.field_name, decision: 'keep_correction' })}
                      >
                        {conflictBusy === key && <Spinner />}
                        Keep my correction
                      </Button>
                      <Button
                        size="sm"
                        disabled={conflictBusy !== null || saving}
                        onClick={() => void resolve(key, { target: 'field', field_name: field.field_name, decision: 'accept_extraction' })}
                      >
                        Use new extracted value
                      </Button>
                    </div>
                  </div>
                )
              })}

              {lineConflicts.map(({ item, key }) => {
                const busyKey = `line-${item.id}-${key}`
                const previous = findPreviousExtractedValue(events, 'line_item', item.id, key)
                return (
                  <div key={busyKey} className="rounded-lg border border-amber-200 bg-amber-50/40 p-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-semibold text-slate-900">
                        Line {item.row_index + 1} · {labelFor(LINE_FIELD_LABELS, key)}
                      </h3>
                      <SourceButton
                        page={item.page}
                        bbox={item.bbox}
                        label={`line ${item.row_index + 1} ${labelFor(LINE_FIELD_LABELS, key)}`}
                        onOpen={setEvidenceTarget}
                      />
                    </div>
                    <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-2 text-sm sm:grid-cols-3">
                      <div>
                        <dt className="field-label">Previously extracted value</dt>
                        <dd className="mt-0.5 break-words font-medium text-slate-800">{previous ?? 'Not recorded'}</dd>
                      </div>
                      <div>
                        <dt className="field-label">New extraction value</dt>
                        <dd className="mt-0.5 break-words font-medium text-slate-800">
                          {lineNorm(item, key) ?? lineRaw(item, key) ?? '—'}
                        </dd>
                      </div>
                      <div>
                        <dt className="field-label">Your saved correction</dt>
                        <dd className="mt-0.5 break-words font-medium text-indigo-800">{lineCorrected(item, key) ?? '—'}</dd>
                      </div>
                    </dl>
                    <p className="mt-2 text-xs leading-5 text-slate-600">
                      Line {item.row_index + 1} ({lineValue(item, 'description') ?? 'no description'}) has a saved correction
                      that differs from the new extraction. Choose which value to use.
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={conflictBusy !== null || saving}
                        onClick={() =>
                          void resolve(busyKey, {
                            target: 'line_item',
                            line_item_id: item.id,
                            key,
                            decision: 'keep_correction',
                          })
                        }
                      >
                        {conflictBusy === busyKey && <Spinner />}
                        Keep my correction
                      </Button>
                      <Button
                        size="sm"
                        disabled={conflictBusy !== null || saving}
                        onClick={() =>
                          void resolve(busyKey, {
                            target: 'line_item',
                            line_item_id: item.id,
                            key,
                            decision: 'accept_extraction',
                          })
                        }
                      >
                        Use new extracted value
                      </Button>
                    </div>
                  </div>
                )
              })}

              {sourceMissingFields.length + sourceMissingLines.length > 0 && (
                <Alert variant="warning" title="Saved corrections with no new source row">
                  The new extraction no longer contains these items. The corrections were kept and marked for review.
                  {sourceMissingFields.length > 0 && (
                    <p className="mt-1">
                      Fields: {sourceMissingFields.map((field) => labelFor(FIELD_LABELS, field.field_name)).join(', ')}
                    </p>
                  )}
                  {sourceMissingLines.length > 0 && (
                    <p className="mt-1">
                      Lines: {sourceMissingLines.map((item) => `Line ${item.row_index + 1}`).join(', ')}
                    </p>
                  )}
                </Alert>
              )}
            </CardContent>
          </Card>
        )}

        {extraction.extraction_status === 'extracted' ? (
          <>
            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Document header fields</CardTitle>
                  <p className="mt-1 text-sm text-slate-500">
                    Only fields found by extraction are shown. Edit a value to add a correction; the extracted value stays
                    visible below it.
                  </p>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                {keyFields.length === 0 && otherFields.length === 0 && (
                  <Alert variant="warning">No header fields were extracted from this document.</Alert>
                )}
                {keyFields.length > 0 && (
                  <div className="grid grid-cols-1 gap-x-5 gap-y-4 md:grid-cols-2">
                    {keyFields.map((field) => (
                      <FieldEditor
                        key={field.field_name}
                        field={field}
                        draft={fieldDrafts[field.field_name] ?? initialFieldInput(field)}
                        onChange={(value) => updateFieldDraft(field.field_name, value)}
                        onOpenEvidence={setEvidenceTarget}
                      />
                    ))}
                    {taxTotal !== null && (
                      <div>
                        <p className="field-label">Total tax (derived)</p>
                        <p className="mt-1 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-800">
                          {formatINR(taxTotal)}
                        </p>
                        <p className="mt-1 text-[11px] text-slate-500">
                          Sum of extracted CGST, SGST and IGST values. Not a separate stored field.
                        </p>
                      </div>
                    )}
                  </div>
                )}
                {otherFields.length > 0 && (
                  <div className="border-t border-slate-100 pt-4">
                    <h3 className="mb-3 text-sm font-semibold text-slate-800">Additional extracted fields</h3>
                    <div className="grid grid-cols-1 gap-x-5 gap-y-4 md:grid-cols-2">
                      {otherFields.map((field) => (
                        <FieldEditor
                          key={field.field_name}
                          field={field}
                          draft={fieldDrafts[field.field_name] ?? initialFieldInput(field)}
                          onChange={(value) => updateFieldDraft(field.field_name, value)}
                          onOpenEvidence={setEvidenceTarget}
                        />
                      ))}
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Line items</CardTitle>
                  <p className="mt-1 text-sm text-slate-500">
                    {extraction.line_items.length} line item{extraction.line_items.length === 1 ? '' : 's'} extracted.
                    Correct descriptions, codes, quantities, units, prices or amounts. Source page opens the page image with
                    the row highlighted.
                  </p>
                </div>
              </CardHeader>
              <CardContent className="px-0 pb-0 pt-0">
                {extraction.line_items.length === 0 ? (
                  <p className="px-5 py-8 text-center text-sm text-slate-500">
                    No line items were extracted from this document.
                  </p>
                ) : (
                  <div className="relative overflow-x-auto">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th className="w-12">Row</th>
                          <th className="min-w-[190px]">Item description</th>
                          <th className="min-w-[110px]">SKU / code</th>
                          <th className="min-w-[100px]">
                            {qtyKey === 'accepted_qty' ? 'Accepted quantity' : 'Quantity'}
                          </th>
                          <th className="min-w-[80px]">Unit</th>
                          <th className="min-w-[100px]">Unit price</th>
                          <th className="min-w-[110px]">Line amount</th>
                          <th>Source page</th>
                          <th className="min-w-[130px]">Review indicators</th>
                        </tr>
                      </thead>
                      <tbody>
                        {extraction.line_items.map((item) => {
                          const draft = lineDrafts[item.id] ?? {}
                          const labelBase = `Row ${item.row_index + 1}`
                          const rowDirty = lineKeys.some(
                            (key) => (draft[key] ?? initialLineInput(item, key)) !== initialLineInput(item, key),
                          )
                          const cellProps = (key: LineKey) => {
                            const value = draft[key] ?? initialLineInput(item, key)
                            const changed = value !== initialLineInput(item, key)
                            return {
                              value,
                              changed,
                              className: `input-base${changed ? ' border-indigo-400 bg-indigo-50/30' : ''}`,
                            }
                          }
                          const desc = cellProps('description')
                          const sku = cellProps('sku')
                          const qty = cellProps(qtyKey)
                          const unit = cellProps('unit')
                          const price = cellProps('unit_price')
                          const amount = cellProps('line_amount')
                          return (
                            <tr key={item.id} className={rowDirty ? 'bg-indigo-50/20' : undefined}>
                              <td className="align-top text-slate-600">
                                {item.row_index + 1}
                                <span className="block text-[11px]">ID {item.id}</span>
                              </td>
                              <td>
                                <input
                                  className={desc.className}
                                  aria-label={`${labelBase} description`}
                                  value={desc.value}
                                  onChange={(event) => updateLineDraft(item.id, 'description', event.target.value)}
                                />
                                <ExtractedNote raw={lineRaw(item, 'description')} norm={lineNorm(item, 'description')} />
                                {desc.changed && <p className="mt-0.5 text-[11px] font-medium text-indigo-700">Unsaved</p>}
                              </td>
                              <td>
                                <input
                                  className={sku.className}
                                  aria-label={`${labelBase} SKU`}
                                  value={sku.value}
                                  onChange={(event) => updateLineDraft(item.id, 'sku', event.target.value)}
                                />
                                <ExtractedNote raw={lineRaw(item, 'sku')} norm={lineNorm(item, 'sku')} />
                                {sku.changed && <p className="mt-0.5 text-[11px] font-medium text-indigo-700">Unsaved</p>}
                              </td>
                              <td>
                                <input
                                  className={qty.className}
                                  aria-label={`${labelBase} ${qtyKey === 'accepted_qty' ? 'accepted quantity' : 'quantity'}`}
                                  value={qty.value}
                                  onChange={(event) => updateLineDraft(item.id, qtyKey, event.target.value)}
                                />
                                <ExtractedNote raw={lineRaw(item, qtyKey)} norm={lineNorm(item, qtyKey)} />
                                {qty.changed && <p className="mt-0.5 text-[11px] font-medium text-indigo-700">Unsaved</p>}
                                {qtyKey === 'accepted_qty' && (
                                  <p className="mt-1 text-[11px] text-slate-500">
                                    Received: {lineValue(item, 'received_qty') ?? '—'} · Ordered:{' '}
                                    {lineValue(item, 'ordered_qty') ?? '—'} · Rejected:{' '}
                                    {lineValue(item, 'rejected_qty') ?? '—'}
                                  </p>
                                )}
                              </td>
                              <td>
                                <input
                                  className={unit.className}
                                  aria-label={`${labelBase} unit`}
                                  value={unit.value}
                                  onChange={(event) => updateLineDraft(item.id, 'unit', event.target.value)}
                                />
                                <ExtractedNote raw={lineRaw(item, 'unit')} norm={lineNorm(item, 'unit')} />
                                {unit.changed && <p className="mt-0.5 text-[11px] font-medium text-indigo-700">Unsaved</p>}
                              </td>
                              <td>
                                <input
                                  className={price.className}
                                  aria-label={`${labelBase} unit price`}
                                  value={price.value}
                                  onChange={(event) => updateLineDraft(item.id, 'unit_price', event.target.value)}
                                />
                                <ExtractedNote raw={lineRaw(item, 'unit_price')} norm={lineNorm(item, 'unit_price')} />
                                {price.changed && <p className="mt-0.5 text-[11px] font-medium text-indigo-700">Unsaved</p>}
                              </td>
                              <td>
                                <input
                                  className={amount.className}
                                  aria-label={`${labelBase} line amount`}
                                  value={amount.value}
                                  onChange={(event) => updateLineDraft(item.id, 'line_amount', event.target.value)}
                                />
                                <ExtractedNote raw={lineRaw(item, 'line_amount')} norm={lineNorm(item, 'line_amount')} />
                                {amount.changed && <p className="mt-0.5 text-[11px] font-medium text-indigo-700">Unsaved</p>}
                              </td>
                              <td>
                                <SourceButton
                                  page={item.page}
                                  bbox={item.bbox}
                                  label={`line ${item.row_index + 1}`}
                                  onOpen={setEvidenceTarget}
                                />
                              </td>
                              <td>
                                <div className="space-y-1">
                                  <FlagBadges flags={item.validation_flags} />
                                  {rowDirty && <Badge tone="indigo">Unsaved</Badge>}
                                  {item.needs_review && !(item.validation_flags && item.validation_flags.length > 0) && (
                                    <Badge tone="amber">Needs review</Badge>
                                  )}
                                  {item.method === 'ocr' && item.confidence !== null && (
                                    <p
                                      className="text-[11px] text-slate-600"
                                      title="Engine text-recognition score, not a business-value accuracy probability."
                                    >
                                      OCR score: {Math.round(item.confidence * 100)}%
                                    </p>
                                  )}
                                  {item.corrected_by && (
                                    <p className="text-[11px] text-slate-500">Corrected by {item.corrected_by}</p>
                                  )}
                                  {!rowDirty && !item.needs_review && !(item.validation_flags && item.validation_flags.length > 0) && (
                                    <span className="text-xs text-slate-600">No flags</span>
                                  )}
                                </div>
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </CardContent>
            </Card>

            <Card
              className={`sticky bottom-2 z-20 bg-white shadow-md ${
                dirtyCount > 0
                  ? 'border-amber-300'
                  : saveState === 'error'
                    ? 'border-rose-300'
                    : 'border-slate-200'
              }`}
            >
              <CardContent className="space-y-2.5 px-4 py-3">
                {saveError && (
                  <Alert variant="danger" title="Corrections were not saved">
                    {saveError}
                  </Alert>
                )}
                <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-sm font-semibold text-slate-900">Save corrections</h2>
                      <span aria-live="polite" className="inline-flex items-center">
                        {saving ? (
                          <Badge tone="blue">Saving…</Badge>
                        ) : dirtyCount > 0 ? (
                          <Badge tone="amber">
                            {dirtyCount} unsaved change{dirtyCount === 1 ? '' : 's'}
                          </Badge>
                        ) : saveState === 'saved' ? (
                          <Badge tone="emerald">
                            Saved{lastSavedAt ? ` · ${formatDateTime(lastSavedAt)}` : ''}
                          </Badge>
                        ) : null}
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs text-slate-600">
                      {saving
                        ? 'Saving your corrections to local storage…'
                        : saveState === 'error'
                          ? 'Your edited values were kept. Review the error above and retry.'
                          : dirtyCount > 0
                            ? 'Changes are stored only when you save.'
                            : saveState === 'saved'
                              ? 'All corrections saved. Original extracted values remain preserved.'
                              : 'No unsaved changes.'}
                    </p>
                  </div>
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                    <div className="sm:w-64">
                      <label htmlFor="correction-reason" className="sr-only">
                        Reason for changes (optional)
                      </label>
                      <input
                        id="correction-reason"
                        type="text"
                        className="input-base h-9 text-xs"
                        value={reason}
                        onChange={(event) => updateReason(event.target.value)}
                        placeholder="Reason for changes (optional)"
                        maxLength={500}
                        disabled={saving}
                      />
                    </div>
                    <div className="flex items-center gap-2">
                      <Button size="sm" onClick={() => void saveCorrections()} disabled={saving || dirtyCount === 0}>
                        {saving ? <Spinner /> : <Save className="h-3.5 w-3.5" aria-hidden="true" />}
                        {saving ? 'Saving…' : 'Save changes'}
                      </Button>
                      <Button size="sm" variant="outline" onClick={requestDiscard} disabled={saving || dirtyCount === 0}>
                        <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />
                        Discard changes
                      </Button>
                    </div>
                  </div>
                </div>
              </CardContent>
            </Card>
          </>
        ) : (
          !ocrUnavailable &&
          !notProcessed && (
            <Card>
              <CardContent className="py-8 text-center text-sm text-slate-600">
                No extracted fields or line items are available yet.
              </CardContent>
            </Card>
          )
        )}

        {events.length > 0 && (
          <Card>
            <CardHeader>
              <div>
                <CardTitle>Document history</CardTitle>
                <p className="mt-1 text-sm text-slate-500">
                  Audit events for this document, its fields and its line items. Actor: Local user.
                </p>
              </div>
            </CardHeader>
            <CardContent>
              <ol className="space-y-2.5">
                {events
                  .slice()
                  .reverse()
                  .slice(0, 12)
                  .map((event) => (
                    <li key={event.id} className="flex gap-2.5 text-sm">
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                      <div>
                        <p className="font-medium text-slate-800">{event.action.replace(/_/g, ' ')}</p>
                        <p className="text-xs text-slate-600">
                          {formatDateTime(event.timestamp)} · {event.actor}
                          {event.reason ? ` · ${event.reason}` : ''}
                        </p>
                      </div>
                    </li>
                  ))}
              </ol>
            </CardContent>
          </Card>
        )}
      </div>

      <ConfirmDialog
        open={discardConfirmOpen}
        onOpenChange={(open) => {
          if (!open) setDiscardConfirmOpen(false)
        }}
        title="Discard unsaved changes?"
        description={`You have ${dirtyCount} unsaved change${dirtyCount === 1 ? '' : 's'}. Discarding restores the last saved values. Previously saved corrections and unresolved conflicts are not affected.`}
        confirmLabel="Discard changes"
        cancelLabel="Keep editing"
        destructive
        onConfirm={discardChanges}
      />

      <ConfirmDialog
        open={reprocessConfirmOpen}
        onOpenChange={(open) => {
          if (!open) setReprocessConfirmOpen(false)
        }}
        title="Discard unsaved changes and reprocess?"
        description={`You have ${dirtyCount} unsaved change${dirtyCount === 1 ? '' : 's'}. Reprocessing reloads extracted data from the file and will discard your unsaved edits. Previously saved corrections are kept.`}
        confirmLabel="Discard and reprocess"
        cancelLabel="Cancel"
        destructive
        onConfirm={() => void performReprocess()}
      />

      <ConfirmDialog
        open={blocker.state === 'blocked'}
        onOpenChange={(open) => {
          if (!open && blocker.state === 'blocked') blocker.reset()
        }}
        title="Leave with unsaved changes?"
        description={`You have ${dirtyCount} unsaved change${dirtyCount === 1 ? '' : 's'}. Leaving this page discards your unsaved edits. Previously saved corrections remain safe.`}
        confirmLabel="Discard and leave"
        cancelLabel="Stay on page"
        destructive
        onConfirm={() => {
          if (blocker.state === 'blocked') blocker.proceed()
        }}
      />

      <Dialog
        open={evidenceTarget !== null}
        onOpenChange={(open) => {
          if (!open) setEvidenceTarget(null)
        }}
      >
        {evidenceTarget && (
          <DialogContent
            wide
            title="Source evidence"
            description={`Page ${evidenceTarget.page} of ${doc.original_filename}`}
          >
            <EvidenceViewer
              documentId={doc.id}
              filename={doc.original_filename}
              initialPage={evidenceTarget.page}
              bbox={evidenceTarget.bbox}
              highlightLabel={evidenceTarget.label}
            />
          </DialogContent>
        )}
      </Dialog>
    </div>
  )
}

function FieldEditor({
  field,
  draft,
  onChange,
  onOpenEvidence,
}: {
  field: ExtractedField
  draft: string
  onChange: (value: string) => void
  onOpenEvidence: (target: EvidenceTarget) => void
}) {
  const label = labelFor(FIELD_LABELS, field.field_name)
  const inputId = `field-${field.field_name}`
  const changed = draft !== initialFieldInput(field)
  const flags = field.validation_flags ?? []
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label htmlFor={inputId} className="field-label">
          {label}
        </label>
        <div className="flex flex-wrap items-center gap-1.5">
          {changed && <Badge tone="indigo">Unsaved</Badge>}
          <FlagBadges flags={field.validation_flags} />
          {field.needs_review && flags.length === 0 && <Badge tone="amber">Needs review</Badge>}
          {field.page && (
            <SourceButton page={field.page} bbox={field.bbox} label={label} onOpen={onOpenEvidence} />
          )}
        </div>
      </div>
      <input
        id={inputId}
        aria-label={`${label} value`}
        className={`input-base mt-1.5 ${changed ? 'border-indigo-400 bg-indigo-50/30' : ''}`}
        value={draft}
        placeholder="Not extracted"
        onChange={(event) => onChange(event.target.value)}
      />
      <ExtractedNote raw={field.raw_value} norm={field.normalised_value} />
      {field.method === 'ocr' && field.confidence !== null && (
        <p
          className="mt-0.5 text-[11px] text-slate-600"
          title="Engine text-recognition score, not a business-value accuracy probability."
        >
          Offline OCR score: {Math.round(field.confidence * 100)}% (text recognition score)
        </p>
      )}
      {field.corrected_value !== null && (
        <p className="mt-0.5 text-[11px] text-indigo-700">
          Saved correction: {field.corrected_value}
          {field.corrected_by ? ` (${field.corrected_by})` : ''}
        </p>
      )}
      {field.validation_flags && field.validation_flags.some((flag) => !VALIDATION_FLAG_LABELS[flag]) && (
        <p className="mt-0.5 text-[11px] text-amber-800">{field.validation_flags.join(', ')}</p>
      )}
    </div>
  )
}
