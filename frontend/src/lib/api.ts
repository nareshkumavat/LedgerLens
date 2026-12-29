import type {
  DocumentHistoryOut,
  DocumentList,
  DocumentOut,
  DocumentType,
  ExtractionOut,
  Finding,
  HealthOut,
  JobOut,
  OverviewOut,
  ReconciliationResult,
  SuggestionsOut,
  TransactionList,
  TransactionOut,
} from './types'

export class ApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

function apiBase(): string {
  const override = (globalThis as { __LEDGERLENS_API_BASE__?: string }).__LEDGERLENS_API_BASE__
  if (override) return override.replace(/\/$/, '')
  if (typeof window !== 'undefined' && window.location?.origin && window.location.origin !== 'null') {
    return window.location.origin
  }
  return 'http://127.0.0.1:8000'
}

export function apiUrl(path: string): string {
  return `${apiBase()}${path}`
}

async function parseError(response: Response): Promise<ApiError> {
  let code = 'request_failed'
  let message = `The request failed (${response.status}).`
  try {
    const body = await response.json()
    if (body?.error?.message) {
      code = body.error.code ?? code
      message = body.error.message
    } else if (typeof body?.detail === 'string') {
      message = body.detail
    } else if (Array.isArray(body?.detail)) {
      message = body.detail.map((item: { msg?: string }) => item.msg ?? 'Invalid value').join('. ')
    }
  } catch {
    // Keep the generic message when the response is not JSON.
  }
  return new ApiError(response.status, code, message)
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(apiUrl(path), options)
  } catch {
    throw new ApiError(
      0,
      'network_error',
      'Could not reach the local LedgerLens server. Check that the application is running.',
    )
  }
  if (!response.ok) throw await parseError(response)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

function jsonOptions(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

export function getHealth(): Promise<HealthOut> {
  return request<HealthOut>('/api/health')
}

export function getOverview(): Promise<OverviewOut> {
  return request<OverviewOut>('/api/overview')
}

export function listDocuments(limit = 200): Promise<DocumentList> {
  return request<DocumentList>(`/api/documents?limit=${limit}&offset=0`)
}

export function getDocument(id: number): Promise<DocumentOut> {
  return request<DocumentOut>(`/api/documents/${id}`)
}

export function uploadDocument(file: File, onProgress?: (percent: number) => void): Promise<DocumentOut> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', apiUrl('/api/documents/upload'))
    xhr.responseType = 'text'
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.max(1, Math.min(99, Math.round((event.loaded / event.total) * 100))))
      }
    }
    xhr.onerror = () => {
      reject(
        new ApiError(
          0,
          'network_error',
          'Could not reach the local LedgerLens server. Check that the application is running.',
        ),
      )
    }
    xhr.onload = () => {
      let body: { error?: { code?: string; message?: string } } | DocumentOut | null = null
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null
      } catch {
        body = null
      }
      if (xhr.status >= 200 && xhr.status < 300 && body) {
        onProgress?.(100)
        resolve(body as DocumentOut)
      } else {
        const error = (body as { error?: { code?: string; message?: string } } | null)?.error
        reject(
          new ApiError(
            xhr.status,
            error?.code ?? 'upload_failed',
            error?.message ?? 'The file could not be uploaded.',
          ),
        )
      }
    }
    const form = new FormData()
    form.append('file', file)
    xhr.send(form)
  })
}

export function processDocument(id: number): Promise<JobOut> {
  return request<JobOut>(`/api/documents/${id}/process`, { method: 'POST' })
}

export function getJob(jobId: number): Promise<JobOut> {
  return request<JobOut>(`/api/jobs/${jobId}`)
}

export function correctDocumentType(
  id: number,
  documentType: DocumentType,
  reason?: string,
): Promise<DocumentOut> {
  return request<DocumentOut>(
    `/api/documents/${id}`,
    jsonOptions('PATCH', { document_type: documentType, reason: reason || null }),
  )
}

export function getExtraction(id: number): Promise<ExtractionOut> {
  return request<ExtractionOut>(`/api/documents/${id}/extraction`)
}

export interface ExtractionPatchBody {
  fields?: { field_name: string; corrected_value: string | null }[]
  line_items?: ({ id: number } & Record<string, string | number | null>)[]
  reason?: string | null
}

export function patchExtraction(id: number, body: ExtractionPatchBody): Promise<ExtractionOut> {
  return request<ExtractionOut>(`/api/documents/${id}/extraction`, jsonOptions('PATCH', body))
}

export interface ConflictResolutionBody {
  target: 'field' | 'line_item'
  field_name?: string
  line_item_id?: number
  key?: string
  decision: 'keep_correction' | 'accept_extraction'
  reason?: string
}

export function resolveConflict(id: number, body: ConflictResolutionBody): Promise<ExtractionOut> {
  return request<ExtractionOut>(
    `/api/documents/${id}/conflicts/resolve`,
    jsonOptions('POST', body),
  )
}

export function getDocumentHistory(id: number): Promise<DocumentHistoryOut> {
  return request<DocumentHistoryOut>(`/api/documents/${id}/history`)
}

export function deleteDocument(id: number, reason?: string): Promise<void> {
  const params = new URLSearchParams({ confirm: 'true' })
  if (reason && reason.trim()) params.set('reason', reason.trim())
  return request<void>(`/api/documents/${id}?${params.toString()}`, { method: 'DELETE' })
}

export function listTransactions(limit = 200): Promise<TransactionList> {
  return request<TransactionList>(`/api/transactions?limit=${limit}&offset=0`)
}

export function getTransaction(id: number): Promise<TransactionOut> {
  return request<TransactionOut>(`/api/transactions/${id}`)
}

export interface TransactionCreateBody {
  po_document_id?: number | null
  grn_document_id?: number | null
  invoice_document_id?: number | null
  supplier_name?: string | null
  reference?: string | null
}

export function createTransaction(body: TransactionCreateBody): Promise<TransactionOut> {
  return request<TransactionOut>('/api/transactions', jsonOptions('POST', body))
}

export function getSuggestions(poDocumentId: number): Promise<SuggestionsOut> {
  return request<SuggestionsOut>(`/api/transactions/suggestions?po_document_id=${poDocumentId}`)
}

export function reconcileTransaction(id: number): Promise<ReconciliationResult> {
  return request<ReconciliationResult>(`/api/transactions/${id}/reconcile`, { method: 'POST' })
}

export function getResults(id: number, runId?: number): Promise<ReconciliationResult> {
  const suffix = runId ? `?run_id=${runId}` : ''
  return request<ReconciliationResult>(`/api/transactions/${id}/results${suffix}`)
}

export interface ReviewBody {
  reviewed?: boolean
  decision?: 'false_positive' | 'accepted_exception' | null
  reason?: string | null
}

export function reviewFinding(id: number, body: ReviewBody): Promise<Finding> {
  return request<Finding>(`/api/findings/${id}`, jsonOptions('PATCH', body))
}

export async function downloadReport(runId: number): Promise<{ blob: Blob; filename: string }> {
  let response: Response
  try {
    response = await fetch(apiUrl(`/api/reports/${runId}`))
  } catch {
    throw new ApiError(
      0,
      'network_error',
      'Could not reach the local LedgerLens server. Check that the application is running.',
    )
  }
  if (!response.ok) throw await parseError(response)
  const blob = await response.blob()
  const disposition = response.headers.get('content-disposition') ?? ''
  const match = /filename="([^"]+)"/.exec(disposition)
  return { blob, filename: match?.[1] ?? `ledgerlens-report-run-${runId}.pdf` }
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  if (typeof URL.revokeObjectURL === 'function') {
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}
