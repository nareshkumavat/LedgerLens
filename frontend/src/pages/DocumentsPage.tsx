import * as React from 'react'
import { Link } from 'react-router-dom'
import {
  FileUp,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import {
  correctDocumentType,
  deleteDocument,
  getDocument,
  getJob,
  listDocuments,
  processDocument,
  uploadDocument,
} from '../lib/api'
import type { DocumentOut, DocumentType } from '../lib/types'
import {
  DOCUMENT_TYPE_LABELS,
  EXTRACTION_METHOD_LABELS,
  formatBytes,
  labelFor,
} from '../lib/labels'
import { useHealth } from '../components/AppContext'
import { Alert } from '../components/ui/alert'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card'
import { ConfirmDialog } from '../components/ui/confirm-dialog'
import { Progress, Spinner } from '../components/ui/progress'
import { ErrorState, LoadingState, PageHeader } from '../components/StateViews'
import {
  ExtractionStatusBadge,
  ProcessingStatusBadge,
} from '../components/StatusBadges'
import { useToast } from '../components/Toast'
import { cn } from '../lib/cn'

const DOCUMENT_TYPE_OPTIONS: DocumentType[] = [
  'purchase_order',
  'goods_received_note',
  'supplier_tax_invoice',
  'unknown',
]

const BUSY_STATES = new Set(['validating', 'extracting', 'reconciling'])

function isBusy(doc: DocumentOut): boolean {
  return BUSY_STATES.has(doc.processing_status)
}

function requiresOcrMessage(doc: DocumentOut): boolean {
  return doc.needs_ocr || doc.extraction_status === 'requires_ocr'
}

export function DocumentsPage() {
  const health = useHealth()
  const { notify } = useToast()
  const [docs, setDocs] = React.useState<DocumentOut[]>([])
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState<string | null>(null)
  const [focusDocId, setFocusDocId] = React.useState<number | null>(null)
  const [scrollDetailsRequest, setScrollDetailsRequest] = React.useState(0)

  const [dragActive, setDragActive] = React.useState(false)
  const [uploading, setUploading] = React.useState(false)
  const [uploadProgress, setUploadProgress] = React.useState(0)
  const [uploadError, setUploadError] = React.useState<string | null>(null)
  const fileInputRef = React.useRef<HTMLInputElement | null>(null)
  const detailsRef = React.useRef<HTMLDivElement | null>(null)

  const [activeJobs, setActiveJobs] = React.useState<Record<number, number | undefined>>({})
  const activeJobsRef = React.useRef<Record<number, number | undefined>>({})

  const [typeDraft, setTypeDraft] = React.useState<string>('unknown')
  const [savingType, setSavingType] = React.useState(false)
  const [typeError, setTypeError] = React.useState<string | null>(null)

  const [deleteTarget, setDeleteTarget] = React.useState<DocumentOut | null>(null)
  const [deleteReason, setDeleteReason] = React.useState('')
  const [deleting, setDeleting] = React.useState(false)
  const [deleteError, setDeleteError] = React.useState<string | null>(null)

  const focusDoc = React.useMemo(
    () => (focusDocId === null ? null : docs.find((doc) => doc.id === focusDocId) ?? null),
    [docs, focusDocId],
  )

  React.useEffect(() => {
    if (focusDoc) setTypeDraft(focusDoc.document_type)
  }, [focusDoc?.id, focusDoc?.document_type])

  React.useEffect(() => {
    if (scrollDetailsRequest === 0 || focusDocId === null) return
    const el = detailsRef.current
    if (!el) return
    const prefersReducedMotion =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    el.scrollIntoView?.({
      behavior: prefersReducedMotion ? 'auto' : 'smooth',
      block: 'nearest',
    })
  }, [scrollDetailsRequest, focusDocId])

  const load = React.useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await listDocuments()
      setDocs(data.items)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Documents could not be loaded.')
    } finally {
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    void load()
  }, [load])

  const refreshDoc = React.useCallback(async (docId: number) => {
    try {
      const updated = await getDocument(docId)
      setDocs((current) => current.map((doc) => (doc.id === docId ? updated : doc)))
    } catch {
      // The document may have been deleted in another tab.
    }
  }, [])

  const startProcessing = React.useCallback(
    async (docId: number) => {
      if (activeJobsRef.current[docId] !== undefined) return
      activeJobsRef.current = { ...activeJobsRef.current, [docId]: 0 }
      setActiveJobs({ ...activeJobsRef.current })
      try {
        const job = await processDocument(docId)
        let current = job
        activeJobsRef.current = { ...activeJobsRef.current, [docId]: current.id }
        setActiveJobs({ ...activeJobsRef.current })
        const terminal = new Set(['completed', 'failed'])
        let attempts = 0
        while (!terminal.has(current.state) && attempts < 90) {
          await new Promise((resolve) => setTimeout(resolve, 450))
          attempts += 1
          try {
            current = await getJob(job.id)
          } catch {
            break
          }
        }
      } catch (err) {
        setUploadError(err instanceof Error ? err.message : 'The document could not be processed.')
      } finally {
        const next = { ...activeJobsRef.current }
        delete next[docId]
        activeJobsRef.current = next
        setActiveJobs(next)
        await refreshDoc(docId)
      }
    },
    [refreshDoc],
  )

  const handleFile = React.useCallback(
    async (file: File | null | undefined) => {
      if (!file || uploading) return
      setUploadError(null)
      const lower = file.name.toLowerCase()
      const allowed = health.allowed_extensions.map((item) => item.toLowerCase())
      if (!allowed.some((ext) => lower.endsWith(ext))) {
        setUploadError('Unsupported file type. Use a PDF, PNG or JPEG file.')
        return
      }
      if (file.size === 0) {
        setUploadError('The selected file is empty.')
        return
      }
      if (file.size > health.max_upload_bytes) {
        const limit = (health.max_upload_bytes / (1024 * 1024)).toFixed(1)
        setUploadError(`The file is too large. The maximum size is ${limit} MB.`)
        return
      }
      setUploading(true)
      setUploadProgress(0)
      try {
        const created = await uploadDocument(file, (percent) => setUploadProgress(percent))
        setDocs((current) => [created, ...current.filter((doc) => doc.id !== created.id)])
        setFocusDocId(created.id)
        notify('success', 'File uploaded', `${created.original_filename} was stored locally.`)
        void startProcessing(created.id)
      } catch (err) {
        setUploadError(err instanceof Error ? err.message : 'The file could not be uploaded.')
      } finally {
        setUploading(false)
        setUploadProgress(0)
        if (fileInputRef.current) fileInputRef.current.value = ''
      }
    },
    [health.allowed_extensions, health.max_upload_bytes, notify, startProcessing, uploading],
  )

  const saveType = async () => {
    if (!focusDoc || typeDraft === focusDoc.document_type) return
    setSavingType(true)
    setTypeError(null)
    try {
      const updated = await correctDocumentType(focusDoc.id, typeDraft as DocumentType)
      setDocs((current) => current.map((doc) => (doc.id === updated.id ? updated : doc)))
      notify('success', 'Document type saved', `Document #${updated.id} is now ${labelFor(DOCUMENT_TYPE_LABELS, updated.document_type)}.`)
    } catch (err) {
      setTypeError(err instanceof Error ? err.message : 'The document type could not be saved.')
    } finally {
      setSavingType(false)
    }
  }

  const confirmDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    setDeleteError(null)
    try {
      await deleteDocument(deleteTarget.id, deleteReason)
      notify('success', 'Document removed', `${deleteTarget.original_filename} was removed from local storage.`)
      setDocs((current) => current.filter((doc) => doc.id !== deleteTarget.id))
      if (focusDocId === deleteTarget.id) setFocusDocId(null)
      setDeleteTarget(null)
      setDeleteReason('')
      await load()
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : 'The document could not be removed.')
    } finally {
      setDeleting(false)
    }
  }

  const processing = focusDoc ? activeJobs[focusDoc.id] !== undefined : false
  const canRetry = Boolean(
    focusDoc &&
      (focusDoc.processing_status === 'failed' || focusDoc.extraction_status === 'requires_ocr'),
  )
  const canStart = Boolean(
    focusDoc &&
      !processing &&
      !isBusy(focusDoc) &&
      (focusDoc.processing_status === 'uploaded' ||
        focusDoc.processing_status === 'failed' ||
        focusDoc.extraction_status === 'not_started' ||
        focusDoc.extraction_status === 'requires_ocr'),
  )

  return (
    <div>
      <PageHeader
        title="Documents"
        description="Upload purchase orders, goods receipt notes and supplier invoices. Files are stored locally and served only through the local API."
      />

      <div className="space-y-5">
        <Card>
          <CardHeader>
            <div>
              <CardTitle>Upload a document</CardTitle>
              <p className="mt-1 text-sm text-slate-500">
                PDF, PNG or JPEG up to {(health.max_upload_bytes / (1024 * 1024)).toFixed(1)} MB. Document type is predicted from the file and can be corrected.
              </p>
            </div>
          </CardHeader>
          <CardContent>
            <div
              onDragOver={(event) => {
                event.preventDefault()
                setDragActive(true)
              }}
              onDragLeave={() => setDragActive(false)}
              onDrop={(event) => {
                event.preventDefault()
                setDragActive(false)
                const file = event.dataTransfer?.files?.[0]
                void handleFile(file)
              }}
              className={cn(
                'relative flex flex-col items-center justify-center rounded-lg border-2 border-dashed px-4 py-6 text-center transition-colors',
                dragActive ? 'border-indigo-400 bg-indigo-50' : 'border-slate-300 bg-slate-50/60',
              )}
            >
              <FileUp className="mb-2 h-7 w-7 text-slate-400" aria-hidden="true" />
              <p className="text-sm font-medium text-slate-800">Drag and drop a PDF, PNG or JPEG here</p>
              <p className="mt-1 text-xs text-slate-600">or choose a file from this computer</p>
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
                className="sr-only"
                aria-label="Choose a document file"
                onChange={(event) => void handleFile(event.target.files?.[0])}
              />
              <Button className="mt-3" onClick={() => fileInputRef.current?.click()} disabled={uploading}>
                {uploading ? <Spinner /> : <Upload className="h-4 w-4" />}
                {uploading ? 'Uploading…' : 'Choose file'}
              </Button>
            </div>
            {uploading && (
              <div className="mt-3">
                <Progress value={uploadProgress} label={`Uploading… ${uploadProgress}%`} />
              </div>
            )}
            {uploadError && (
              <Alert variant="danger" title="Upload failed" className="mt-3">
                {uploadError}
              </Alert>
            )}
            <p className="mt-3 text-xs text-slate-600">
              After upload, processing starts automatically. Scanned PDFs and images use optional local offline OCR when .venv-ocr is installed.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div>
              <CardTitle>Stored documents</CardTitle>
              <p className="mt-1 text-sm text-slate-500">
                Processing status and extraction status are shown separately from any reconciliation status.
              </p>
            </div>
            <Button size="sm" variant="outline" onClick={() => void load()} disabled={loading}>
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
          </CardHeader>
          <CardContent className="px-0 pb-0 pt-0">
            {loading && (
              <div className="p-4">
                <LoadingState label="Loading documents…" />
              </div>
            )}
            {!loading && error && (
              <div className="p-4">
                <ErrorState message={error} onRetry={() => void load()} />
              </div>
            )}
            {!loading && !error && docs.length === 0 && (
              <div className="px-5 py-10 text-center text-sm text-slate-600">
                No documents are stored yet. Upload a PDF, PNG or JPEG to begin.
              </div>
            )}
            {!loading && !error && docs.length > 0 && (
              <div className="relative overflow-x-auto">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th className="px-2.5">File</th>
                      <th className="px-2.5">Type</th>
                      <th className="px-2.5">Processing</th>
                      <th className="px-2.5">Extraction</th>
                      <th className="px-2.5">Pages</th>
                      <th className="px-2.5">Transaction</th>
                      <th className="relative px-2.5">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {docs.map((doc) => {
                      const jobActive = activeJobs[doc.id] !== undefined || isBusy(doc)
                      const isSelected = focusDocId === doc.id
                      return (
                        <tr key={doc.id} className={isSelected ? 'bg-indigo-50/50' : undefined}>
                          <td className="px-2.5">
                            <p className="max-w-[210px] truncate font-medium text-slate-900" title={doc.original_filename}>
                              {doc.original_filename}
                            </p>
                            <p className="mt-0.5 text-xs text-slate-500">
                              ID {doc.id} · {formatBytes(doc.size_bytes)} · {doc.media_type.replace('application/', '').replace('image/', '').toUpperCase()}
                            </p>
                          </td>
                          <td className="whitespace-nowrap px-2.5">
                            <Badge tone={doc.doc_type_source === 'user' ? 'indigo' : 'slate'}>
                              {labelFor(DOCUMENT_TYPE_LABELS, doc.document_type)}
                            </Badge>
                            {doc.doc_type_source === 'user' && doc.predicted_document_type !== doc.document_type && (
                              <p className="mt-1 text-xs text-slate-500">
                                Corrected from {labelFor(DOCUMENT_TYPE_LABELS, doc.predicted_document_type)}
                              </p>
                            )}
                          </td>
                          <td className="whitespace-nowrap px-2.5">
                            <ProcessingStatusBadge status={doc.processing_status} />
                          </td>
                          <td className="whitespace-nowrap px-2.5">
                            <ExtractionStatusBadge status={doc.extraction_status} />
                            {doc.extraction_status === 'requires_ocr' ? (
                              <p className="mt-1 text-xs text-amber-800">OCR required</p>
                            ) : requiresOcrMessage(doc) ? (
                              <p className="mt-1 text-xs text-rose-700">No readable text</p>
                            ) : doc.extraction_method === 'ocr' || doc.extraction_method === 'mixed' ? (
                              <p className="mt-1 text-xs text-indigo-700">
                                {labelFor(EXTRACTION_METHOD_LABELS, doc.extraction_method)}
                              </p>
                            ) : null}
                          </td>
                          <td className="px-2.5 tabular-nums">{doc.page_count ?? '—'}</td>
                          <td className="whitespace-nowrap px-2.5">
                            {doc.transaction_id ? (
                              <Link to={`/transactions/${doc.transaction_id}`} className="link">
                                Transaction #{doc.transaction_id}
                              </Link>
                            ) : (
                              <span className="text-slate-600">Not linked</span>
                            )}
                          </td>
                          <td className="whitespace-nowrap px-2.5">
                            <div className="flex items-center justify-end gap-1">
                              <Button
                                size="sm"
                                variant="outline"
                                className="px-2.5"
                                onClick={() => {
                                  setFocusDocId(doc.id)
                                  setScrollDetailsRequest((count) => count + 1)
                                }}
                              >
                                Inspect
                              </Button>
                              {doc.extraction_status === 'extracted' && (
                                <Link
                                  to={`/documents/${doc.id}`}
                                  className="inline-flex h-8 items-center rounded-md border border-slate-300 bg-white px-2.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
                                >
                                  Review
                                </Link>
                              )}
                              {!jobActive &&
                                (doc.processing_status === 'uploaded' ||
                                  doc.processing_status === 'failed' ||
                                  doc.extraction_status === 'requires_ocr') && (
                                  <Button size="sm" variant="outline" className="px-2.5" onClick={() => void startProcessing(doc.id)}>
                                    {doc.processing_status === 'failed' || doc.extraction_status === 'requires_ocr' ? 'Retry' : 'Process'}
                                  </Button>
                                )}
                              <Button
                                size="sm"
                                variant="ghost"
                                aria-label={`Remove ${doc.original_filename}`}
                                className="px-2 text-rose-700 hover:bg-rose-50 hover:text-rose-800"
                                onClick={() => {
                                  setDeleteTarget(doc)
                                  setDeleteReason('')
                                  setDeleteError(null)
                                }}
                              >
                                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                Remove
                              </Button>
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

        {focusDoc && (
          <div ref={detailsRef}>
            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Document details</CardTitle>
                  <p className="mt-1 text-sm text-slate-500">
                    Metadata, type correction and processing status for the selected upload.
                  </p>
                </div>
                <Button size="sm" variant="ghost" onClick={() => setFocusDocId(null)} aria-label="Close document details">
                  <X className="h-4 w-4" aria-hidden="true" />
                  Close details
                </Button>
              </CardHeader>
              <CardContent className="space-y-4">
                <dl className="grid grid-cols-1 gap-x-5 gap-y-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
                  <div className="sm:col-span-2">
                    <dt className="field-label">Filename</dt>
                    <dd className="mt-0.5 break-all font-medium text-slate-900">{focusDoc.original_filename}</dd>
                  </div>
                  <div>
                    <dt className="field-label">Document ID</dt>
                    <dd className="mt-0.5 text-slate-800">#{focusDoc.id}</dd>
                  </div>
                  <div>
                    <dt className="field-label">File type</dt>
                    <dd className="mt-0.5 text-slate-800">{focusDoc.media_type}</dd>
                  </div>
                  <div>
                    <dt className="field-label">Predicted type</dt>
                    <dd className="mt-0.5 text-slate-800">
                      {labelFor(DOCUMENT_TYPE_LABELS, focusDoc.predicted_document_type)}
                    </dd>
                  </div>
                  <div>
                    <dt className="field-label">Corrected type</dt>
                    <dd className="mt-0.5 text-slate-800">
                      {focusDoc.doc_type_source === 'user'
                        ? labelFor(DOCUMENT_TYPE_LABELS, focusDoc.corrected_document_type || focusDoc.document_type)
                        : 'Not corrected'}
                    </dd>
                  </div>
                  <div>
                    <dt className="field-label">Processing status</dt>
                    <dd className="mt-1">
                      <ProcessingStatusBadge status={focusDoc.processing_status} />
                      {processing && <Spinner className="ml-1 inline h-3.5 w-3.5 text-slate-500" />}
                    </dd>
                  </div>
                  <div>
                    <dt className="field-label">Extraction status</dt>
                    <dd className="mt-1 flex flex-wrap items-center gap-1.5">
                      <ExtractionStatusBadge status={focusDoc.extraction_status} />
                      {focusDoc.extraction_method && (
                        <Badge tone={focusDoc.extraction_method === 'native' ? 'slate' : 'indigo'}>
                          {labelFor(EXTRACTION_METHOD_LABELS, focusDoc.extraction_method)}
                        </Badge>
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt className="field-label">Page count</dt>
                    <dd className="mt-0.5 text-slate-800">
                      {focusDoc.page_count !== null ? focusDoc.page_count : 'Not known yet'}
                    </dd>
                  </div>
                  <div>
                    <dt className="field-label">File size</dt>
                    <dd className="mt-0.5 text-slate-800">{formatBytes(focusDoc.size_bytes)}</dd>
                  </div>
                </dl>

                {focusDoc.classification_evidence && focusDoc.classification_evidence.length > 0 && (
                  <p className="text-xs leading-5 text-slate-600">
                    Type prediction used these keywords: {focusDoc.classification_evidence.join(', ')}.
                  </p>
                )}

                {requiresOcrMessage(focusDoc) && (
                  <Alert
                    variant="warning"
                    title={
                      focusDoc.extraction_status === 'requires_ocr'
                        ? 'Offline OCR is required for this file'
                        : 'Offline OCR could not extract readable text'
                    }
                  >
                    {focusDoc.error_message ||
                      'This file does not contain enough embedded text. Set up the local offline OCR environment (.venv-ocr) to extract text on your computer, then retry processing.'}
                  </Alert>
                )}

                {focusDoc.error_message && !requiresOcrMessage(focusDoc) && (
                  <Alert variant="danger" title="Processing failed">
                    {focusDoc.error_message}
                  </Alert>
                )}

                {focusDoc.corrected_document_type === null && focusDoc.doc_type_source === 'user' && (
                  <p className="text-xs text-slate-600">
                    The type was corrected by the local user. The original prediction is kept above.
                  </p>
                )}

                <div className="max-w-md rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <label htmlFor="document-type-select" className="field-label">
                    Correct document type
                  </label>
                  <div className="mt-1.5 flex gap-2">
                    <select
                      id="document-type-select"
                      className="select-base"
                      value={typeDraft}
                      onChange={(event) => setTypeDraft(event.target.value)}
                      disabled={savingType}
                    >
                      {DOCUMENT_TYPE_OPTIONS.map((value) => (
                        <option key={value} value={value}>
                          {DOCUMENT_TYPE_LABELS[value]}
                        </option>
                      ))}
                    </select>
                    <Button
                      size="sm"
                      onClick={() => void saveType()}
                      disabled={savingType || typeDraft === focusDoc.document_type}
                    >
                      {savingType && <Spinner />}
                      Save type
                    </Button>
                  </div>
                  {typeError && (
                    <Alert variant="danger" className="mt-2">
                      {typeError}
                    </Alert>
                  )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3">
                  <div className="flex flex-wrap gap-2">
                    {focusDoc.extraction_status === 'extracted' && (
                      <Link
                        to={`/documents/${focusDoc.id}`}
                        className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md bg-indigo-600 px-3.5 text-sm font-medium text-white hover:bg-indigo-700"
                      >
                        Review extracted data
                      </Link>
                    )}
                    {canStart && (
                      <Button variant="outline" onClick={() => void startProcessing(focusDoc.id)}>
                        <RefreshCw className="h-4 w-4" />
                        {focusDoc.processing_status === 'failed' ? 'Retry processing' : 'Process document'}
                      </Button>
                    )}
                    {canRetry && focusDoc.processing_status === 'failed' && !canStart && (
                      <Button variant="outline" onClick={() => void startProcessing(focusDoc.id)}>
                        Retry processing
                      </Button>
                    )}
                    <a
                      href={`/api/documents/${focusDoc.id}/file`}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex h-9 items-center justify-center rounded-md border border-slate-300 bg-white px-3.5 text-sm font-medium text-slate-800 hover:bg-slate-50"
                    >
                      Open original file
                    </a>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="text-rose-700 hover:bg-rose-50 hover:text-rose-800"
                    onClick={() => {
                      setDeleteTarget(focusDoc)
                      setDeleteReason('')
                      setDeleteError(null)
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Remove document
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>
        )}
      </div>

      <ConfirmDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !deleting) {
            setDeleteTarget(null)
            setDeleteReason('')
            setDeleteError(null)
          }
        }}
        title="Remove this document?"
        description={
          deleteTarget ? (
            <>
              <p>
                <span className="font-medium text-slate-900">{deleteTarget.original_filename}</span> (document ID{' '}
                {deleteTarget.id}) will be removed.
              </p>
              <ul className="list-disc space-y-1 pl-5">
                <li>The original stored file and derived page images are deleted.</li>
                <li>Extracted header fields, line items and their edit history are deleted.</li>
                <li>If it is linked to a transaction, the link is removed and the transaction becomes Incomplete.</li>
                <li>Earlier reconciliation runs and findings stay for history. Their source evidence for this document is shown as unavailable.</li>
              </ul>
              <p className="text-xs text-slate-500">
                This removes application-managed data for the document. It does not claim forensic or guaranteed permanent erasure.
              </p>
            </>
          ) : undefined
        }
        confirmLabel={deleting ? 'Removing…' : 'Remove document'}
        busy={deleting}
        onConfirm={() => void confirmDelete()}
      >
        <div className="mt-3">
          <label htmlFor="delete-reason" className="field-label">
            Reason (optional)
          </label>
          <textarea
            id="delete-reason"
            className="textarea-base mt-1"
            value={deleteReason}
            onChange={(event) => setDeleteReason(event.target.value)}
            placeholder="For example: wrong file uploaded"
            maxLength={500}
            disabled={deleting}
          />
        </div>
        {deleteError && (
          <Alert variant="danger" className="mt-3">
            {deleteError}
          </Alert>
        )}
      </ConfirmDialog>
    </div>
  )
}
