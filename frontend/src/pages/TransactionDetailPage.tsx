import * as React from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Download,
  FileText,
  Info,
  Play,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react'
import {
  ApiError,
  downloadReport,
  getResults,
  getTransaction,
  reconcileTransaction,
  reviewFinding,
  triggerBlobDownload,
  type ReviewBody,
} from '../lib/api'
import type {
  Finding,
  ReconciliationResult,
  TransactionOut,
} from '../lib/types'
import {
  COMPARED_VALUE_LABELS,
  DECISION_LABELS,
  FIELD_LABELS,
  FINDING_CATEGORY_LABELS,
  REVIEW_STATUS_LABELS,
  ROLE_LABELS,
  SEVERITY_LABELS,
  findRuleLabel,
  formatComparedValue,
  formatDateTime,
  formatINR,
  formatMatchMethod,
  labelFor,
  reconciliationStatusTone,
} from '../lib/labels'
import {
  comparedEntries,
  evidenceItems,
  formatLineFindingHint,
  groupResultLabel,
  lineProductLabel,
  linkedFindings,
  summariseResult,
} from '../lib/extraction'
import { Alert } from '../components/ui/alert'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card'
import { Dialog, DialogContent } from '../components/ui/dialog'
import { Spinner } from '../components/ui/progress'
import { ErrorState, LoadingState, PageHeader } from '../components/StateViews'
import {
  ExtractionStatusBadge,
  ProcessingStatusBadge,
  ReconciliationStatusBadge,
  ReviewStatusBadge,
} from '../components/StatusBadges'
import { EvidenceViewer } from '../components/EvidenceViewer'
import { useToast } from '../components/Toast'
import { cn } from '../lib/cn'

const ROLE_ORDER = ['po', 'grn', 'invoice'] as const

interface EvidenceTarget {
  documentId: number
  filename: string | null
  page: number
  bbox: number[] | null
  label: string
}

const RESULT_TONES: Record<string, 'emerald' | 'rose' | 'amber' | 'orange' | 'slate'> = {
  Matched: 'emerald',
  Discrepancy: 'rose',
  Review: 'amber',
  Unmatched: 'orange',
}

function resultTone(label: string) {
  return RESULT_TONES[label] ?? 'slate'
}

function SummaryMetric({
  label,
  value,
  helper,
  accent,
}: {
  label: string
  value: string | number
  helper: string
  accent?: string
}) {
  return (
    <div className={cn('rounded-lg border border-slate-200 bg-white px-3.5 py-2.5', accent)}>
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-1 text-lg font-semibold tabular-nums text-slate-900 xl:text-xl">{value}</p>
      <p className="mt-0.5 text-xs leading-4 text-slate-500">{helper}</p>
    </div>
  )
}

function pairLabel(role: string | undefined, item: { field_name?: string | null; row_index?: number | null }) {
  const roleLabel = labelFor(ROLE_LABELS, role)
  if (item.field_name) return `${roleLabel} · ${labelFor(FIELD_LABELS, item.field_name)}`
  if (item.row_index !== null && item.row_index !== undefined) return `${roleLabel} · row ${item.row_index + 1}`
  return roleLabel
}

export function TransactionDetailPage() {
  const params = useParams()
  const transactionId = Number(params.transactionId)
  const { notify } = useToast()

  const [transaction, setTransaction] = React.useState<TransactionOut | null>(null)
  const [result, setResult] = React.useState<ReconciliationResult | null>(null)
  const [resultMissing, setResultMissing] = React.useState(false)
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState<string | null>(null)
  const [resultsError, setResultsError] = React.useState<string | null>(null)

  const [reconciling, setReconciling] = React.useState(false)
  const [actionError, setActionError] = React.useState<string | null>(null)
  const [downloading, setDownloading] = React.useState(false)

  const [selectedFindingId, setSelectedFindingId] = React.useState<number | null>(null)
  const [focusFindingRequest, setFocusFindingRequest] = React.useState(0)
  const pendingFocusFindingRef = React.useRef(false)
  const findingPanelRef = React.useRef<HTMLDivElement | null>(null)
  const [reviewReason, setReviewReason] = React.useState('')
  const [reviewError, setReviewError] = React.useState<string | null>(null)
  const [reviewBusy, setReviewBusy] = React.useState<string | null>(null)

  const [evidenceTarget, setEvidenceTarget] = React.useState<EvidenceTarget | null>(null)
  const [docEvidence, setDocEvidence] = React.useState<EvidenceTarget | null>(null)

  const loadResults = React.useCallback(
    async (id: number, runId?: number) => {
      setResultsError(null)
      try {
        const data = await getResults(id, runId)
        setResult(data)
        setResultMissing(false)
        setTransaction(data.transaction)
        return data
      } catch (err) {
        if (err instanceof ApiError && err.code === 'reconciliation_run_not_found') {
          setResultMissing(true)
          setResult(null)
          return null
        }
        setResultsError(err instanceof Error ? err.message : 'Results could not be loaded.')
        return null
      }
    },
    [],
  )

  const load = React.useCallback(async () => {
    if (!Number.isFinite(transactionId)) {
      setError('Invalid transaction ID.')
      setLoading(false)
      return
    }
    setLoading(true)
    setError(null)
    setActionError(null)
    setResultMissing(false)
    try {
      const txn = await getTransaction(transactionId)
      setTransaction(txn)
      await loadResults(transactionId)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The transaction could not be loaded.')
    } finally {
      setLoading(false)
    }
  }, [loadResults, transactionId])

  React.useEffect(() => {
    void load()
  }, [load])

  React.useEffect(() => {
    setReviewReason('')
    setReviewError(null)
    setReviewBusy(null)
  }, [selectedFindingId])

  React.useEffect(() => {
    if (!pendingFocusFindingRef.current || selectedFindingId === null) return
    pendingFocusFindingRef.current = false
    const el = findingPanelRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const inComfortableView =
      rect.top >= 0 && rect.top <= window.innerHeight * 0.6 && rect.bottom <= window.innerHeight
    if (!inComfortableView) {
      const prefersReducedMotion =
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches
      el.scrollIntoView?.({
        behavior: prefersReducedMotion ? 'auto' : 'smooth',
        block: 'start',
      })
    }
    el.focus?.({ preventScroll: true })
  }, [focusFindingRequest, selectedFindingId])

  if (loading) {
    return (
      <div>
        <PageHeader title="Transaction" backTo="/transactions" backLabel="Back to transactions" />
        <LoadingState label="Loading transaction…" />
      </div>
    )
  }

  if (error || !transaction) {
    return (
      <div>
        <PageHeader title="Transaction" backTo="/transactions" backLabel="Back to transactions" />
        <ErrorState message={error ?? 'The transaction could not be loaded.'} onRetry={() => void load()} />
      </div>
    )
  }

  const reference = transaction.reference || `Transaction #${transaction.id}`
  const selectedFinding = result?.findings.find((finding) => finding.id === selectedFindingId) ?? null

  const reconcile = async () => {
    if (reconciling) return
    setReconciling(true)
    setActionError(null)
    try {
      const data = await reconcileTransaction(transaction.id)
      setResult(data)
      setResultMissing(false)
      setTransaction(data.transaction)
      setSelectedFindingId(null)
      notify('success', 'Reconciliation complete', `Overall status: ${data.status}.`)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Reconciliation failed.')
    } finally {
      setReconciling(false)
    }
  }

  const downloadPdf = async () => {
    if (!result || downloading) return
    setDownloading(true)
    setActionError(null)
    try {
      const { blob, filename } = await downloadReport(result.run_id)
      triggerBlobDownload(blob, filename)
      notify('success', 'Report downloaded', filename)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'The report could not be downloaded.')
    } finally {
      setDownloading(false)
    }
  }

  const submitReview = async (mode: 'reviewed' | 'accepted_exception' | 'false_positive' | 'reopen') => {
    if (!selectedFinding || reviewBusy) return
    setReviewError(null)
    const reason = reviewReason.trim()
    if ((mode === 'accepted_exception' || mode === 'false_positive') && !reason) {
      setReviewError('Enter a reason before recording this decision.')
      return
    }
    let body: ReviewBody
    if (mode === 'reopen') {
      body = { reviewed: false, decision: null, reason: reason || null }
    } else if (mode === 'reviewed') {
      body = { reviewed: true }
      if (reason) body.reason = reason
    } else {
      body = { reviewed: true, decision: mode, reason }
    }
    setReviewBusy(mode)
    try {
      const updated = await reviewFinding(selectedFinding.id, body)
      setReviewReason('')
      if (mode === 'reopen') {
        notify('success', 'Finding reopened', 'The finding is open for review again.')
      } else if (mode === 'accepted_exception') {
        notify('success', 'Accepted exception recorded', 'This is a recorded decision. It does not approve an invoice or trigger payment.')
      } else if (mode === 'false_positive') {
        notify('success', 'False positive recorded', 'The finding stays in history with your decision.')
      } else {
        notify('success', 'Finding marked as reviewed', 'The review decision was recorded.')
      }
      if (result?.run_id) {
        const fresh = await getResults(transaction.id, result.run_id)
        setResult(fresh)
        setTransaction(fresh.transaction)
      } else {
        setResult((current) =>
          current
            ? {
                ...current,
                findings: current.findings.map((finding) => (finding.id === updated.id ? updated : finding)),
              }
            : current,
        )
      }
    } catch (err) {
      setReviewError(err instanceof Error ? err.message : 'The review decision could not be saved.')
    } finally {
      setReviewBusy(null)
    }
  }

  const hasMissingDocs =
    transaction.missing_document_types.length > 0 ||
    !transaction.po_document_id ||
    !transaction.grn_document_id ||
    !transaction.invoice_document_id

  return (
    <div>
      <PageHeader
        title={reference}
        backTo="/transactions"
        backLabel="Back to transactions"
        description={
          <span>
            Transaction ID {transaction.id}
            {transaction.supplier_name ? ` · ${transaction.supplier_name}` : ''} · Updated{' '}
            {formatDateTime(transaction.updated_at)}
          </span>
        }
        actions={
          <>
            <Badge tone={reconciliationStatusTone(transaction.status)}>{transaction.status}</Badge>
            <Button onClick={() => void reconcile()} disabled={reconciling}>
              {reconciling ? <Spinner /> : <Play className="h-4 w-4" />}
              {reconciling ? 'Reconciling…' : result ? 'Run reconciliation again' : 'Run reconciliation'}
            </Button>
            <Button
              variant="outline"
              onClick={() => void downloadPdf()}
              disabled={!result || downloading}
            >
              {downloading ? <Spinner /> : <Download className="h-4 w-4" />}
              {downloading ? 'Preparing PDF…' : 'Download PDF report'}
            </Button>
          </>
        }
      />

      <div className="space-y-5">
        {actionError && (
          <Alert variant="danger" title="Action failed">
            {actionError}
          </Alert>
        )}
        {hasMissingDocs && (
          <Alert variant="warning" title="Incomplete transaction">
            Required documents are missing: {ROLE_ORDER.filter((role) => !roleDoc(transaction, role)).map((role) => ROLE_LABELS[role]).join(', ')}. Reconciliation
            reports missing documents and sets the status to Incomplete.
          </Alert>
        )}
        {!result && resultMissing && (
          <Card>
            <CardContent className="flex flex-col items-start gap-3 py-6">
              <div className="flex items-center gap-2 text-base font-semibold text-slate-900">
                <Info className="h-4 w-4 text-slate-500" />
                No reconciliation has run for this transaction yet
              </div>
              <p className="max-w-2xl text-sm leading-6 text-slate-600">
                The transaction starts as Incomplete after creation. Run reconciliation to compare quantities, unit prices,
                arithmetic and duplicate invoice records. Every finding keeps its source page evidence.
              </p>
              <Button onClick={() => void reconcile()} disabled={reconciling}>
                {reconciling ? <Spinner /> : <Play className="h-4 w-4" />}
                Run reconciliation
              </Button>
            </CardContent>
          </Card>
        )}
        {resultsError && <ErrorState message={resultsError} onRetry={() => void loadResults(transaction.id)} />}

        {result && transaction.status !== result.status && (
          <Alert variant="warning" title={`Current transaction status: ${transaction.status}`}>
            This saved run recorded status {result.status}. The transaction changed after the run (for example, a
            linked document was deleted or links changed). Run reconciliation again to update the status.
          </Alert>
        )}
        {result && result.missing_source_document_ids.length > 0 && (
          <Alert variant="warning" title="Source documents were deleted after this run">
            Document ID{result.missing_source_document_ids.length > 1 ? 's' : ''}{' '}
            {result.missing_source_document_ids.join(', ')} no longer exist. Findings and amounts stay in history, but
            page evidence for those documents is no longer available.
          </Alert>
        )}

        {result && (
          <>
            <div>
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-base font-semibold text-slate-900">Result summary</h2>
                <p className="text-xs text-slate-600">
                  Findings: {result.summary.total_findings} total · {result.summary.open_findings} open ·{' '}
                  {result.summary.reviewed_findings} reviewed
                </p>
              </div>
              <ResultSummaryCards result={result} />
            </div>

            <div>
              <h2 className="mb-3 text-base font-semibold text-slate-900">Findings</h2>
              {result.findings.length === 0 ? (
                <Card>
                  <CardContent className="flex items-center gap-2 py-6 text-sm text-slate-600">
                    <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />
                    No findings were recorded for this run. The compared line items were consistent under ruleset{' '}
                    {result.ruleset_version}.
                  </CardContent>
                </Card>
              ) : (
                <div className="grid grid-cols-1 gap-5 xl:grid-cols-5">
                  <div className="space-y-2.5 xl:col-span-2">
                    {result.findings.map((finding) => {
                      const active = finding.id === selectedFindingId
                      return (
                        <button
                          key={finding.id}
                          type="button"
                          onClick={() => setSelectedFindingId(finding.id)}
                          className={cn(
                            'w-full rounded-lg border bg-white p-3.5 text-left transition-colors',
                            active
                              ? 'border-indigo-400 ring-2 ring-indigo-100'
                              : 'border-slate-200 hover:border-slate-300 hover:bg-slate-50/60',
                          )}
                          aria-pressed={active}
                        >
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge tone={finding.severity === 'high' ? 'rose' : 'amber'}>
                              {labelFor(SEVERITY_LABELS, finding.severity ?? 'medium')}
                            </Badge>
                            <ReviewStatusBadge status={finding.review_status} />
                            {finding.potentially_affected_amount && (
                              <span className="text-xs font-medium text-slate-700">
                                {formatINR(finding.potentially_affected_amount)}
                              </span>
                            )}
                          </div>
                          <p className="mt-2 text-sm font-semibold text-slate-900">
                            {labelFor(FINDING_CATEGORY_LABELS, finding.category)}
                          </p>
                          <p className="mt-0.5 text-xs text-slate-600">
                            {findRuleLabel(finding.rule_id)}
                          </p>
                          <p className="mt-1.5 line-clamp-2 text-xs leading-5 text-slate-600">{finding.explanation}</p>
                        </button>
                      )
                    })}
                  </div>

                  <div
                    ref={findingPanelRef}
                    tabIndex={-1}
                    className="scroll-mt-4 rounded-xl focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 xl:col-span-3"
                  >
                    {selectedFinding ? (
                      <FindingDetailPanel
                        finding={selectedFinding}
                        onOpenEvidence={setEvidenceTarget}
                        reviewReason={reviewReason}
                        setReviewReason={setReviewReason}
                        reviewError={reviewError}
                        reviewBusy={reviewBusy}
                        onSubmit={submitReview}
                      />
                    ) : (
                      <Card>
                        <CardContent className="flex flex-col items-center justify-center py-10 text-center">
                          <ShieldAlert className="mb-2 h-7 w-7 text-slate-300" aria-hidden="true" />
                          <p className="text-sm font-medium text-slate-700">Select a finding to open its details</p>
                          <p className="mt-1 max-w-sm text-xs leading-5 text-slate-600">
                            Each finding shows the explanation, compared values, calculated difference, potentially affected
                            amount, source documents and review history.
                          </p>
                        </CardContent>
                      </Card>
                    )}
                  </div>
                </div>
              )}
            </div>

            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Line comparison</CardTitle>
                  <p className="mt-1 text-sm text-slate-500">
                    Values come from the saved run. The result shows why a line is marked Matched, Review, Discrepancy or
                    Unmatched.
                  </p>
                </div>
              </CardHeader>
              <CardContent className="px-0 pb-0 pt-0">
                {result.item_matches.length === 0 ? (
                  <p className="px-5 py-8 text-center text-sm text-slate-600">
                    No line comparison was made for this run. Check the findings above for missing or unextracted documents.
                  </p>
                ) : (
                  <div className="relative overflow-x-auto">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Product</th>
                          <th>PO</th>
                          <th>GRN accepted</th>
                          <th>Invoice</th>
                          <th>Result</th>
                          <th>Finding</th>
                        </tr>
                      </thead>
                      <tbody>
                        {result.item_matches.map((match) => {
                          const label = groupResultLabel(match, result.findings)
                          const linked = linkedFindings(match, result.findings)
                          const product = lineProductLabel(match)
                          const methodLabel = formatMatchMethod(match.method)
                          const hasScore = match.score !== null && match.score !== undefined && match.score !== ''
                          const hasMatchTech = Boolean(match.method || hasScore)
                          return (
                            <tr
                              key={match.id}
                              className={cn(
                                selectedFindingId !== null &&
                                  linked.some((finding) => finding.id === selectedFindingId) &&
                                  'bg-indigo-50/50',
                              )}
                            >
                              <td>
                                <p className="font-medium text-slate-900">{product.name}</p>
                                <p className="mt-0.5 text-xs text-slate-500">
                                  {product.sku ? `SKU ${product.sku}` : 'No SKU'}
                                  {methodLabel ? ` · ${methodLabel}` : ''}
                                </p>
                                {hasMatchTech && (
                                  <details className="mt-1 text-xs text-slate-600">
                                    <summary className="cursor-pointer select-none font-medium text-slate-600 hover:text-slate-900">
                                      Technical details
                                    </summary>
                                    <dl className="mt-1 space-y-0.5 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono text-[11px] text-slate-700">
                                      <div>
                                        <dt className="inline text-slate-500">Match method: </dt>
                                        <dd className="inline">{match.method ?? 'None'}</dd>
                                      </div>
                                      {hasScore && (
                                        <div>
                                          <dt className="inline text-slate-500">Score: </dt>
                                          <dd className="inline">{match.score}</dd>
                                        </div>
                                      )}
                                    </dl>
                                  </details>
                                )}
                              </td>
                              <td>
                                <p className="font-medium tabular-nums text-slate-800">{match.po?.quantity ?? '—'}</p>
                                <p className="text-xs text-slate-500">
                                  {match.po ? `${match.po.quantity ?? '—'} ${match.po.unit ?? ''} @ ${match.po.unit_price ?? '—'}` : 'No PO line'}
                                </p>
                              </td>
                              <td>
                                <p className="font-medium tabular-nums text-slate-800">{match.grn?.quantity ?? '—'}</p>
                                <p className="text-xs text-slate-500">{match.grn?.unit ?? (match.grn ? '' : 'No GRN line')}</p>
                              </td>
                              <td>
                                <p className="font-medium tabular-nums text-slate-800">{match.invoice?.quantity ?? '—'}</p>
                                <p className="text-xs text-slate-500">
                                  {match.invoice
                                    ? `${match.invoice.quantity ?? '—'} ${match.invoice.unit ?? ''} @ ${match.invoice.unit_price ?? '—'}`
                                    : 'No invoice line'}
                                </p>
                              </td>
                              <td>
                                <Badge tone={resultTone(label)}>{label}</Badge>
                              </td>
                              <td className="max-w-[260px]">
                                {linked.length === 0 ? (
                                  <span className="text-xs text-slate-600">No finding</span>
                                ) : (
                                  <div className="space-y-2">
                                    {linked.map((finding) => {
                                      const hint = formatLineFindingHint(finding)
                                      return (
                                        <div key={finding.id}>
                                          <p className="text-xs font-medium text-slate-800">
                                            {findRuleLabel(finding.rule_id)}
                                          </p>
                                          {hint && (
                                            <p className="mt-0.5 text-xs text-slate-600">{hint}</p>
                                          )}
                                          <Button
                                            size="sm"
                                            variant="outline"
                                            className="mt-1"
                                            aria-label={`Open finding ${finding.id}`}
                                            onClick={() => {
                                              pendingFocusFindingRef.current = true
                                              setSelectedFindingId(finding.id)
                                              setFocusFindingRequest((count) => count + 1)
                                            }}
                                          >
                                            Finding details
                                            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                                          </Button>
                                        </div>
                                      )
                                    })}
                                  </div>
                                )}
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
          </>
        )}

        <Card>
          <CardHeader>
            <div>
              <CardTitle>Linked documents</CardTitle>
              <p className="mt-1 text-sm text-slate-500">
                Processing status is a document state. Reconciliation status is shown separately above.
              </p>
            </div>
          </CardHeader>
          <CardContent className="px-0 pb-0 pt-0">
            <div className="relative overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Role</th>
                    <th>Document</th>
                    <th>Processing status</th>
                    <th>Extraction status</th>
                    <th>Pages</th>
                    <th className="relative">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {ROLE_ORDER.map((role) => {
                    const doc = roleDoc(transaction, role)
                    if (!doc) {
                      return (
                        <tr key={role}>
                          <td className="font-medium text-slate-700">{ROLE_LABELS[role]}</td>
                          <td colSpan={5}>
                            <Badge tone="orange">Missing</Badge>
                            <span className="ml-2 text-xs text-slate-600">
                              This role has no linked document. Link one to complete the transaction.
                            </span>
                          </td>
                        </tr>
                      )
                    }
                    return (
                      <tr key={role}>
                        <td className="font-medium text-slate-700">{ROLE_LABELS[role]}</td>
                        <td>
                          <Link to={`/documents/${doc.id}`} className="link">
                            {doc.original_filename}
                          </Link>
                          <p className="mt-0.5 text-xs text-slate-500">Document ID {doc.id}</p>
                        </td>
                        <td className="whitespace-nowrap">
                          <ProcessingStatusBadge status={doc.processing_status} />
                        </td>
                        <td className="whitespace-nowrap">
                          <ExtractionStatusBadge status={doc.extraction_status} />
                        </td>
                        <td className="tabular-nums">{doc.page_count ?? '—'}</td>
                        <td className="whitespace-nowrap">
                          <div className="flex flex-wrap gap-1.5">
                            <Link
                              to={`/documents/${doc.id}`}
                              className="inline-flex h-8 items-center rounded-md border border-slate-300 bg-white px-3 text-xs font-medium text-slate-800 hover:bg-slate-50"
                            >
                              Review extraction
                            </Link>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() =>
                                setDocEvidence({
                                  documentId: doc.id,
                                  filename: doc.original_filename,
                                  page: 1,
                                  bbox: null,
                                  label: 'First page',
                                })
                              }
                            >
                              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                              View source
                            </Button>
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>

        {result && (
          <>
            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Reconciliation run</CardTitle>
                  <p className="mt-1 text-sm text-slate-500">
                    Saved run details and overall status. A new run is stored each time; earlier runs stay in history.
                  </p>
                </div>
                <Badge tone={reconciliationStatusTone(result.status)} className="text-sm">
                  {result.status}
                </Badge>
              </CardHeader>
              <CardContent>
                <dl className="grid grid-cols-2 gap-x-5 gap-y-3 text-sm md:grid-cols-3 xl:grid-cols-6">
                  <div>
                    <dt className="field-label">Transaction reference</dt>
                    <dd className="mt-0.5 font-medium text-slate-900">
                      {result.transaction.reference || `Transaction #${result.transaction.id}`}
                    </dd>
                  </div>
                  <div>
                    <dt className="field-label">Overall reconciliation status</dt>
                    <dd className="mt-1">
                      <ReconciliationStatusBadge status={result.status} />
                    </dd>
                  </div>
                  <div>
                    <dt className="field-label">Reconciliation run ID</dt>
                    <dd className="mt-0.5 font-medium text-slate-900">#{result.run_id}</dd>
                  </div>
                  <div>
                    <dt className="field-label">Run date</dt>
                    <dd className="mt-0.5 text-slate-800">{formatDateTime(result.finished_at || result.created_at)}</dd>
                  </div>
                  <div>
                    <dt className="field-label">Ruleset version</dt>
                    <dd className="mt-0.5 font-medium text-slate-900">{result.ruleset_version}</dd>
                  </div>
                  <div>
                    <dt className="field-label">Extractor version</dt>
                    <dd className="mt-0.5 font-medium text-slate-900">{result.extractor_version ?? '—'}</dd>
                  </div>
                </dl>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Important notice</CardTitle>
                </div>
              </CardHeader>
              <CardContent>
                <p className="text-sm leading-6 text-slate-700">{result.disclaimer}</p>
                <p className="mt-2 text-xs leading-5 text-slate-600">
                  Potentially affected amount is an estimate for verification. It is not a confirmed loss. Accepting an
                  exception records a human decision and does not approve an invoice or trigger payment.
                </p>
              </CardContent>
            </Card>
          </>
        )}
      </div>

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
            description={`Page ${evidenceTarget.page} · ${evidenceTarget.filename ?? `Document ${evidenceTarget.documentId}`}`}
          >
            <EvidenceViewer
              documentId={evidenceTarget.documentId}
              filename={evidenceTarget.filename ?? undefined}
              initialPage={evidenceTarget.page}
              bbox={evidenceTarget.bbox}
              highlightLabel={evidenceTarget.label}
            />
          </DialogContent>
        )}
      </Dialog>

      <Dialog
        open={docEvidence !== null}
        onOpenChange={(open) => {
          if (!open) setDocEvidence(null)
        }}
      >
        {docEvidence && (
          <DialogContent
            wide
            title="Source document"
            description={`${docEvidence.filename ?? `Document ${docEvidence.documentId}`} · page ${docEvidence.page}`}
          >
            <EvidenceViewer
              documentId={docEvidence.documentId}
              filename={docEvidence.filename ?? undefined}
              initialPage={docEvidence.page}
              bbox={null}
            />
          </DialogContent>
        )}
      </Dialog>
    </div>
  )
}

function roleDoc(transaction: TransactionOut, role: string) {
  return transaction.documents.find((doc) => doc.transaction_role === role) ?? null
}

function ResultSummaryCards({ result }: { result: ReconciliationResult }) {
  const counts = summariseResult(result)
  const total = result.summary.total_potentially_affected_amount
  const showAmount = total !== '0.00' || result.status !== 'Incomplete'
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-5">
      <SummaryMetric
        label="Matched line items"
        value={counts.matchedLines}
        helper="Line groups with no finding"
      />
      <SummaryMetric
        label="Discrepancies"
        value={counts.discrepancyFindings}
        helper="Findings that need correction or explanation"
      />
      <SummaryMetric
        label="Unmatched items"
        value={counts.unmatchedItems}
        helper="Line groups with no PO or invoice match"
      />
      <SummaryMetric
        label="Items requiring manual review"
        value={counts.reviewFindings}
        helper="Findings that require verification"
      />
      <SummaryMetric
        label="Potentially affected amount"
        value={showAmount ? formatINR(total) : 'Not available'}
        helper="From the saved run summary. Not a confirmed loss."
        accent="bg-amber-50/50"
      />
    </div>
  )
}

function FindingDetailPanel({
  finding,
  onOpenEvidence,
  reviewReason,
  setReviewReason,
  reviewError,
  reviewBusy,
  onSubmit,
}: {
  finding: Finding
  onOpenEvidence: (target: EvidenceTarget) => void
  reviewReason: string
  setReviewReason: (value: string) => void
  reviewError: string | null
  reviewBusy: string | null
  onSubmit: (mode: 'reviewed' | 'accepted_exception' | 'false_positive' | 'reopen') => void
}) {
  const entries = comparedEntries(finding)
  const noteEntries = entries.filter(([key]) => key === 'amount_reported_under' || key === 'amount_not_repeated')
  const tableEntries = entries.filter(([key]) => key !== 'amount_reported_under' && key !== 'amount_not_repeated')
  const amountNotRepeated = entries.find(([key]) => key === 'amount_not_repeated')?.[1] === true
  const reportedUnder = entries.find(([key]) => key === 'amount_reported_under')?.[1]
  const evidence = evidenceItems(finding)
  const busy = reviewBusy !== null

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Finding details</CardTitle>
          <p className="mt-1 text-sm text-slate-600">{findRuleLabel(finding.rule_id)}</p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <Badge tone={finding.severity === 'high' ? 'rose' : 'amber'}>
            {labelFor(SEVERITY_LABELS, finding.severity ?? 'medium')}
          </Badge>
          <ReviewStatusBadge status={finding.review_status} />
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-2 gap-3 text-sm">
          <div>
            <dt className="field-label">Finding category</dt>
            <dd className="mt-0.5 font-medium text-slate-800">
              {labelFor(FINDING_CATEGORY_LABELS, finding.category)}
            </dd>
          </div>
          <div>
            <dt className="field-label">Finding type</dt>
            <dd className="mt-0.5 text-slate-800">{labelFor(SEVERITY_LABELS, finding.severity ?? 'medium')}</dd>
          </div>
        </dl>

        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
          <p className="field-label">Explanation</p>
          <p className="mt-1.5 text-sm leading-6 text-slate-800">{finding.explanation}</p>
        </div>

        {tableEntries.length > 0 && (
          <div>
            <p className="field-label mb-1.5">Compared values and calculated difference</p>
            <div className="relative overflow-x-auto rounded-lg border border-slate-200">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Value</th>
                    <th>Recorded value</th>
                  </tr>
                </thead>
                <tbody>
                  {tableEntries.map(([key, value]) => {
                    const isDifference = key.includes('difference')
                    return (
                      <tr key={key} className={isDifference ? 'bg-amber-50/60' : undefined}>
                        <td className={isDifference ? 'font-medium text-slate-900' : undefined}>
                          {labelFor(COMPARED_VALUE_LABELS, key)}
                        </td>
                        <td className={isDifference ? 'font-semibold tabular-nums text-slate-900' : 'tabular-nums'}>
                          {formatComparedValue(value)}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        <div className="rounded-lg border border-amber-200 bg-amber-50/50 p-3.5">
          <p className="field-label">Potentially affected amount</p>
          {finding.potentially_affected_amount ? (
            <>
              <p className="mt-1 text-base font-semibold text-slate-900">
                {formatINR(finding.potentially_affected_amount)}
              </p>
              <p className="mt-0.5 text-xs leading-5 text-slate-600">
                An estimate for verification. This is not a confirmed loss.
              </p>
            </>
          ) : amountNotRepeated ? (
            <p className="mt-1 text-sm leading-5 text-slate-700">
              Not repeated on this finding. The amount for this line is reported once under{' '}
              <span className="font-medium text-slate-900">
                {reportedUnder ? findRuleLabel(String(reportedUnder)) : 'another finding'}
              </span>.
            </p>
          ) : (
            <p className="mt-1 text-sm leading-5 text-slate-700">Not calculated for this finding.</p>
          )}
          {noteEntries.length > 0 && amountNotRepeated && !finding.potentially_affected_amount && (
            <p className="mt-1 text-xs text-slate-600">
              Each line group is counted at most once in the run total.
            </p>
          )}
        </div>

        <div>
          <p className="field-label mb-1.5">Source document and page</p>
          {evidence.length === 0 ? (
            <p className="text-sm text-slate-600">No page evidence is recorded for this finding.</p>
          ) : (
            <ul className="space-y-2">
              {evidence.map((item, index) => {
                const available = item.source_available !== false
                const filename =
                  item.source_filename ??
                  (available ? `Document ${item.document_id ?? '—'}` : `Source document deleted (ID ${item.document_id ?? '—'})`)
                const label = pairLabel(item.role, item)
                return (
                  <li
                    key={`${item.role ?? 'src'}-${item.document_id ?? index}-${item.page ?? index}-${index}`}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 px-3 py-2"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-slate-800">{label}</p>
                      <p className="text-xs text-slate-600">
                        {filename}
                        {item.page ? ` · page ${item.page}` : ''}
                      </p>
                    </div>
                    {available && item.document_id && item.page ? (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          onOpenEvidence({
                            documentId: Number(item.document_id),
                            filename: item.source_filename ?? null,
                            page: Number(item.page),
                            bbox: item.bbox ?? null,
                            label,
                          })
                        }
                      >
                        <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                        View evidence
                      </Button>
                    ) : (
                      <Badge tone="orange">Evidence unavailable</Badge>
                    )}
                  </li>
                )
              })}
            </ul>
          )}
        </div>

        <div className="border-t border-slate-100 pt-4">
          <p className="field-label mb-2">Review</p>
          <dl className="grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs text-slate-600">Review status</dt>
              <dd className="mt-0.5">
                <ReviewStatusBadge status={finding.review_status} />
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-600">Previous review decision</dt>
              <dd className="mt-0.5 text-slate-800">
                {finding.review_decision
                  ? labelFor(DECISION_LABELS, finding.review_decision)
                  : 'No decision recorded'}
              </dd>
            </div>
            {finding.review_reason && (
              <div className="sm:col-span-2">
                <dt className="text-xs text-slate-600">Recorded reason</dt>
                <dd className="mt-0.5 text-slate-800">{finding.review_reason}</dd>
              </div>
            )}
            {finding.reviewed_by && (
              <div className="sm:col-span-2">
                <dt className="text-xs text-slate-600">Recorded by</dt>
                <dd className="mt-0.5 text-slate-800">
                  {finding.reviewed_by}
                  {finding.reviewed_at ? ` · ${formatDateTime(finding.reviewed_at)}` : ''}
                </dd>
              </div>
            )}
            <div className="sm:col-span-2">
              <dt className="text-xs text-slate-600">Previous decisions and history</dt>
              {finding.review_history.length === 0 ? (
                <dd className="mt-0.5 text-slate-600">No review decisions recorded yet.</dd>
              ) : (
                <dd className="mt-1">
                  <ol className="space-y-2">
                    {finding.review_history.map((event, index) => {
                      const after = (event.after_value && !Array.isArray(event.after_value) ? event.after_value : {}) as Record<string, unknown>
                      const before = (event.before_value && !Array.isArray(event.before_value) ? event.before_value : {}) as Record<string, unknown>
                      const decisionAfter = after.review_decision
                        ? labelFor(DECISION_LABELS, String(after.review_decision))
                        : 'No decision'
                      const decisionBefore = before.review_decision
                        ? labelFor(DECISION_LABELS, String(before.review_decision))
                        : 'No decision'
                      return (
                        <li key={index} className="rounded-md border border-slate-200 px-3 py-2 text-xs">
                          <p className="font-medium text-slate-800">
                            {event.action.replace(/_/g, ' ')} · {decisionBefore} → {decisionAfter}
                          </p>
                          <p className="mt-0.5 text-slate-600">
                            {formatDateTime(event.timestamp)} · {event.actor}
                            {event.reason ? ` · ${event.reason}` : ''}
                          </p>
                        </li>
                      )
                    })}
                  </ol>
                </dd>
              )}
            </div>
          </dl>

          <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <label htmlFor="review-reason" className="field-label">
              Review reason
            </label>
            <textarea
              id="review-reason"
              className="textarea-base mt-1.5"
              value={reviewReason}
              onChange={(event) => setReviewReason(event.target.value)}
              placeholder="Explain this decision. Required for an accepted exception or false positive."
              maxLength={1000}
              disabled={busy}
            />
            {reviewError && (
              <Alert variant="danger" className="mt-2">
                {reviewError}
              </Alert>
            )}
            <div className="mt-3 flex flex-wrap gap-2">
              <Button size="sm" variant="outline" disabled={busy} onClick={() => onSubmit('reviewed')}>
                {reviewBusy === 'reviewed' && <Spinner />}
                Mark as reviewed
              </Button>
              <Button size="sm" disabled={busy} onClick={() => onSubmit('accepted_exception')}>
                {reviewBusy === 'accepted_exception' && <Spinner />}
                Accept exception
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => onSubmit('false_positive')}>
                {reviewBusy === 'false_positive' && <Spinner />}
                Mark as false positive
              </Button>
              {finding.review_status === 'reviewed' && (
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => onSubmit('reopen')}>
                  {reviewBusy === 'reopen' && <Spinner />}
                  Reopen finding
                </Button>
              )}
            </div>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Accepting an exception records your decision only. It does not approve an invoice or trigger payment. Review
              decisions do not change the transaction status. The original finding values are never overwritten.
            </p>
          </div>
        </div>

        <details className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-xs">
          <summary className="cursor-pointer font-medium text-slate-700 hover:text-slate-900">
            Technical details
          </summary>
          <dl className="mt-2.5 grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div>
              <dt className="text-slate-600">Rule ID</dt>
              <dd className="mt-0.5 font-mono text-slate-800">{finding.rule_id}</dd>
            </div>
            <div>
              <dt className="text-slate-600">Finding ID</dt>
              <dd className="mt-0.5 font-mono text-slate-800">#{finding.id}</dd>
            </div>
            {reportedUnder !== undefined && reportedUnder !== null && (
              <div>
                <dt className="text-slate-600">Amount reported under</dt>
                <dd className="mt-0.5 font-mono text-slate-800">{String(reportedUnder)}</dd>
              </div>
            )}
            {evidence.some((item) => item.document_id !== undefined && item.document_id !== null) && (
              <div>
                <dt className="text-slate-600">Source document IDs</dt>
                <dd className="mt-0.5 font-mono text-slate-800">
                  {Array.from(
                    new Set(
                      evidence
                        .map((item) => item.document_id)
                        .filter((id): id is number => id !== undefined && id !== null),
                    ),
                  ).join(', ')}
                </dd>
              </div>
            )}
            {evidence.some((item) => item.field_name) && (
              <div className="sm:col-span-2">
                <dt className="text-slate-600">Source field keys</dt>
                <dd className="mt-0.5 font-mono text-slate-800">
                  {Array.from(
                    new Set(evidence.map((item) => item.field_name).filter((name): name is string => Boolean(name))),
                  ).join(', ')}
                </dd>
              </div>
            )}
          </dl>
        </details>
      </CardContent>
    </Card>
  )
}
