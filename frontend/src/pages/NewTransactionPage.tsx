import * as React from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, Lightbulb, Link2, PlusCircle } from 'lucide-react'
import {
  createTransaction,
  getExtraction,
  getSuggestions,
  listDocuments,
  type TransactionCreateBody,
} from '../lib/api'
import type { DocumentOut, SuggestionsOut as Suggestions } from '../lib/types'
import {
  DOCUMENT_TYPE_LABELS,
  ROLE_DOCUMENT_TYPE,
  ROLE_LABELS,
  ROLE_SHORT_LABELS,
} from '../lib/labels'
import { Alert } from '../components/ui/alert'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card'
import { Spinner } from '../components/ui/progress'
import { ErrorState, LoadingState, PageHeader } from '../components/StateViews'
import { ExtractionStatusBadge, ProcessingStatusBadge } from '../components/StatusBadges'
import { useToast } from '../components/Toast'

type RoleKey = 'po' | 'grn' | 'invoice'

const ROLE_ORDER: RoleKey[] = ['po', 'grn', 'invoice']

interface DocSummary {
  supplier: string
  number: string
  date: string
}

function extractionSummary(fields: { field_name: string; raw_value: string | null; normalised_value: string | null; corrected_value: string | null }[]): DocSummary {
  const value = (name: string) => {
    const field = fields.find((item) => item.field_name === name)
    if (!field) return null
    const chosen = field.corrected_value ?? field.normalised_value ?? field.raw_value
    return chosen && String(chosen).trim() !== '' ? String(chosen) : null
  }
  return {
    supplier: value('supplier_name') ?? value('buyer_name') ?? '—',
    number: value('document_number') ?? '—',
    date: value('document_date') ?? '—',
  }
}

export function NewTransactionPage() {
  const navigate = useNavigate()
  const { notify } = useToast()
  const [docs, setDocs] = React.useState<DocumentOut[]>([])
  const [loading, setLoading] = React.useState(true)
  const [loadError, setLoadError] = React.useState<string | null>(null)

  const [poId, setPoId] = React.useState<string>('')
  const [grnId, setGrnId] = React.useState<string>('')
  const [invoiceId, setInvoiceId] = React.useState<string>('')
  const [reference, setReference] = React.useState('')
  const [supplierName, setSupplierName] = React.useState('')

  const [suggestions, setSuggestions] = React.useState<Suggestions | null>(null)
  const [loadingSuggestions, setLoadingSuggestions] = React.useState(false)
  const [suggestionError, setSuggestionError] = React.useState<string | null>(null)

  const [summaries, setSummaries] = React.useState<Record<number, DocSummary>>({})
  const [summaryLoading, setSummaryLoading] = React.useState<Record<number, boolean>>({})

  const [creating, setCreating] = React.useState(false)
  const [createError, setCreateError] = React.useState<string | null>(null)

  const loadDocs = React.useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const data = await listDocuments()
      setDocs(data.items)
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'Documents could not be loaded.')
    } finally {
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    void loadDocs()
  }, [loadDocs])

  const docsForRole = React.useCallback(
    (role: RoleKey) => docs.filter((doc) => doc.document_type === ROLE_DOCUMENT_TYPE[role]),
    [docs],
  )

  const selectedByRole: Record<RoleKey, string> = { po: poId, grn: grnId, invoice: invoiceId }
  const setSelected = (role: RoleKey, value: string) => {
    if (role === 'po') setPoId(value)
    else if (role === 'grn') setGrnId(value)
    else setInvoiceId(value)
  }

  const handlePoChange = async (value: string) => {
    setPoId(value)
    setSuggestions(null)
    setSuggestionError(null)
    setGrnId('')
    setInvoiceId('')
    if (!value) return
    setLoadingSuggestions(true)
    try {
      const result = await getSuggestions(Number(value))
      setSuggestions(result)
      if (result.grn.length > 0) setGrnId(String(result.grn[0].document_id))
      if (result.invoice.length > 0) setInvoiceId(String(result.invoice[0].document_id))
    } catch (err) {
      setSuggestionError(err instanceof Error ? err.message : 'Suggestions could not be loaded.')
    } finally {
      setLoadingSuggestions(false)
    }
  }

  const selectedIds = React.useMemo(
    () =>
      Array.from(
        new Set(
          [poId, grnId, invoiceId]
            .filter((value) => value !== '')
            .map((value) => Number(value)),
        ),
      ),
    [poId, grnId, invoiceId],
  )

  React.useEffect(() => {
    const missing = selectedIds.filter((id) => !summaries[id] && !summaryLoading[id])
    if (!missing.length) return
    setSummaryLoading((current) => {
      const next = { ...current }
      for (const id of missing) next[id] = true
      return next
    })
    for (const id of missing) {
      getExtraction(id)
        .then((extraction) => {
          setSummaries((current) => ({ ...current, [id]: extractionSummary(extraction.fields) }))
        })
        .catch(() => {
          setSummaries((current) => ({ ...current, [id]: { supplier: '—', number: '—', date: '—' } }))
        })
        .finally(() => {
          setSummaryLoading((current) => ({ ...current, [id]: false }))
        })
    }
  }, [selectedIds, summaries, summaryLoading])

  const selectedDocs = selectedIds
    .map((id) => docs.find((doc) => doc.id === id))
    .filter((doc): doc is DocumentOut => Boolean(doc))

  const missingRoles = ROLE_ORDER.filter((role) => selectedByRole[role] === '')
  const notExtracted = ROLE_ORDER.filter((role) => {
    const value = selectedByRole[role]
    if (!value) return false
    const doc = docs.find((item) => item.id === Number(value))
    return doc ? doc.extraction_status !== 'extracted' : false
  })

  const create = async () => {
    if (selectedIds.length === 0) return
    setCreating(true)
    setCreateError(null)
    try {
      const body: TransactionCreateBody = {
        po_document_id: poId ? Number(poId) : null,
        grn_document_id: grnId ? Number(grnId) : null,
        invoice_document_id: invoiceId ? Number(invoiceId) : null,
        reference: reference.trim() || null,
        supplier_name: supplierName.trim() || null,
      }
      const created = await createTransaction(body)
      notify('success', 'Transaction created', created.reference ? `Reference ${created.reference}.` : `Transaction #${created.id}.`)
      navigate(`/transactions/${created.id}`)
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : 'The transaction could not be created.')
      void loadDocs()
    } finally {
      setCreating(false)
    }
  }

  return (
    <div>
      <PageHeader
        title="New transaction"
        description="Select one purchase order, one goods receipt note and one supplier invoice. Suggestions use the PO reference stored in each document."
        backTo="/transactions"
        backLabel="Back to transactions"
      />

      {loading && <LoadingState label="Loading documents…" />}
      {!loading && loadError && <ErrorState message={loadError} onRetry={() => void loadDocs()} />}

      {!loading && !loadError && (
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
          <div className="space-y-5 xl:col-span-2">
            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Select documents</CardTitle>
                  <p className="mt-1 text-sm text-slate-500">
                    Documents already linked to another transaction cannot be selected. A document type can be corrected on
                    the Documents page first.
                  </p>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div>
                  <label htmlFor="po-select" className="field-label">
                    Purchase Order (PO)
                  </label>
                  <select
                    id="po-select"
                    className="select-base mt-1.5"
                    value={poId}
                    onChange={(event) => void handlePoChange(event.target.value)}
                  >
                    <option value="">Not selected</option>
                    {docsForRole('po').map((doc) => (
                      <option key={doc.id} value={doc.id} disabled={doc.transaction_id !== null}>
                        {doc.original_filename} · ID {doc.id}
                        {doc.transaction_id !== null ? ` · Already linked to Transaction #${doc.transaction_id}` : ''}
                      </option>
                    ))}
                  </select>
                  {docsForRole('po').length === 0 && (
                    <p className="mt-1 text-xs text-slate-500">
                      No purchase order documents are stored yet.{' '}
                      <Link to="/documents" className="link">
                        Upload a document
                      </Link>
                      .
                    </p>
                  )}
                </div>

                {loadingSuggestions && (
                  <div className="flex items-center gap-2 text-sm text-slate-600">
                    <Spinner />
                    Looking for related GRN and invoice documents…
                  </div>
                )}
                {suggestionError && (
                  <Alert variant="danger" title="Suggestions unavailable">
                    {suggestionError}
                  </Alert>
                )}
                {suggestions && (
                  <Alert
                    variant={suggestions.grn.length || suggestions.invoice.length ? 'info' : 'warning'}
                    title={
                      suggestions.grn.length || suggestions.invoice.length
                        ? `Suggestions based on PO reference ${suggestions.po_number ?? ''}`
                        : 'No matching unlinked documents found'
                    }
                  >
                    {suggestions.grn.length || suggestions.invoice.length ? (
                      <div className="space-y-1.5">
                        {(['grn', 'invoice'] as const).map((role: 'grn' | 'invoice') => {
                          const list = suggestions[role]
                          if (!list.length) {
                            return (
                              <p key={role} className="text-xs">
                                {ROLE_LABELS[role]}: no suggested document. Choose one manually below.
                              </p>
                            )
                          }
                          return (
                            <div key={role} className="text-xs">
                              <span className="font-medium">{ROLE_LABELS[role]}:</span>{' '}
                              {list.map((item, index) => (
                                <span key={item.document_id}>
                                  {index > 0 && ', '}
                                  <button
                                    type="button"
                                    className="link"
                                    onClick={() => setSelected(role, String(item.document_id))}
                                  >
                                    {item.original_filename} (ID {item.document_id})
                                  </button>
                                  <span className="text-slate-500"> — {item.basis}</span>
                                </span>
                              ))}
                            </div>
                          )
                        })}
                        <p className="text-xs text-slate-500">
                          Suggested documents were selected automatically. You can change any selection below.
                        </p>
                      </div>
                    ) : (
                      <p className="text-xs">
                        No unlinked GRN or invoice document has this PO reference. Select documents manually below if they are
                        available, or leave a slot empty to create an Incomplete transaction.
                      </p>
                    )}
                  </Alert>
                )}

                {(['grn', 'invoice'] as const).map((role) => (
                  <div key={role}>
                    <label htmlFor={`${role}-select`} className="field-label">
                      {ROLE_LABELS[role]}
                    </label>
                    <select
                      id={`${role}-select`}
                      className="select-base mt-1.5"
                      value={selectedByRole[role]}
                      onChange={(event) => setSelected(role, event.target.value)}
                    >
                      <option value="">Not selected (missing)</option>
                      {docsForRole(role).map((doc) => (
                        <option key={doc.id} value={doc.id} disabled={doc.transaction_id !== null}>
                          {doc.original_filename} · ID {doc.id}
                          {doc.transaction_id !== null ? ` · Already linked to Transaction #${doc.transaction_id}` : ''}
                        </option>
                      ))}
                    </select>
                    {suggestions &&
                      suggestions[role].some((item) => String(item.document_id) === selectedByRole[role]) && (
                        <p className="mt-1 inline-flex items-center gap-1 text-xs text-emerald-700">
                          <Lightbulb className="h-3.5 w-3.5" />
                          Suggested from PO reference
                        </p>
                      )}
                  </div>
                ))}

                <div className="grid grid-cols-1 gap-4 border-t border-slate-100 pt-4 sm:grid-cols-2">
                  <div>
                    <label htmlFor="transaction-reference" className="field-label">
                      Transaction reference (optional)
                    </label>
                    <input
                      id="transaction-reference"
                      className="input-base mt-1.5"
                      value={reference}
                      onChange={(event) => setReference(event.target.value)}
                      placeholder="For example: TXN-0001"
                      maxLength={64}
                    />
                  </div>
                  <div>
                    <label htmlFor="transaction-supplier" className="field-label">
                      Supplier name (optional)
                    </label>
                    <input
                      id="transaction-supplier"
                      className="input-base mt-1.5"
                      value={supplierName}
                      onChange={(event) => setSupplierName(event.target.value)}
                      placeholder="Filled from the invoice when left empty"
                      maxLength={255}
                    />
                  </div>
                </div>
              </CardContent>
            </Card>

            {selectedDocs.length > 0 && (
              <Card>
                <CardHeader>
                  <div>
                    <CardTitle>Selected documents</CardTitle>
                    <p className="mt-1 text-sm text-slate-500">
                      Supplier, document number and date come from the latest extraction values.
                    </p>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  {selectedDocs.map((doc) => {
                    const role = ROLE_ORDER.find((item) => Number(selectedByRole[item]) === doc.id)
                    const summary = summaries[doc.id]
                    return (
                      <div key={doc.id} className="rounded-lg border border-slate-200 p-3.5">
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div>
                            <p className="text-sm font-semibold text-slate-900">
                              {role ? ROLE_LABELS[role] : DOCUMENT_TYPE_LABELS[doc.document_type]}
                            </p>
                            <p className="text-xs text-slate-500">
                              {doc.original_filename} · ID {doc.id}
                            </p>
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            <ProcessingStatusBadge status={doc.processing_status} />
                            <ExtractionStatusBadge status={doc.extraction_status} />
                          </div>
                        </div>
                        <dl className="mt-3 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
                          <div>
                            <dt className="field-label">Document type</dt>
                            <dd className="mt-0.5 text-slate-800">{DOCUMENT_TYPE_LABELS[doc.document_type] ?? doc.document_type}</dd>
                          </div>
                          <div>
                            <dt className="field-label">Document number</dt>
                            <dd className="mt-0.5 text-slate-800">
                              {summaryLoading[doc.id] ? 'Loading…' : summary?.number ?? '—'}
                            </dd>
                          </div>
                          <div>
                            <dt className="field-label">Supplier</dt>
                            <dd className="mt-0.5 text-slate-800">
                              {summaryLoading[doc.id] ? 'Loading…' : summary?.supplier ?? '—'}
                            </dd>
                          </div>
                          <div>
                            <dt className="field-label">Date</dt>
                            <dd className="mt-0.5 text-slate-800">
                              {summaryLoading[doc.id] ? 'Loading…' : summary?.date ?? '—'}
                            </dd>
                          </div>
                        </dl>
                        {doc.extraction_status !== 'extracted' && (
                          <p className="mt-2 text-xs text-amber-800">
                            This document is not extracted yet. Process it on the Documents page for complete values.
                          </p>
                        )}
                      </div>
                    )
                  })}
                </CardContent>
              </Card>
            )}
          </div>

          <div>
            <Card className="xl:sticky xl:top-4">
              <CardHeader>
                <div>
                  <CardTitle>Transaction summary</CardTitle>
                  <p className="mt-1 text-sm text-slate-500">
                    Check the document set before creating the transaction.
                  </p>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="space-y-2">
                  {ROLE_ORDER.map((role) => {
                    const value = selectedByRole[role]
                    const doc = value ? docs.find((item) => item.id === Number(value)) : null
                    return (
                      <div key={role} className="flex items-start justify-between gap-2 rounded-md border border-slate-200 px-3 py-2">
                        <div className="min-w-0">
                          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                            {ROLE_SHORT_LABELS[role]}
                          </p>
                          <p className="truncate text-sm text-slate-800">
                            {doc ? doc.original_filename : 'Missing'}
                          </p>
                          {doc && (
                            <p className="mt-0.5 text-xs text-slate-500">
                              {doc.extraction_status === 'extracted' ? 'Extracted' : `Extraction: ${doc.extraction_status.replace(/_/g, ' ')}`}
                            </p>
                          )}
                        </div>
                        {doc ? (
                          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-hidden="true" />
                        ) : (
                          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-orange-500" aria-hidden="true" />
                        )}
                      </div>
                    )
                  })}
                </div>

                {missingRoles.length > 0 ? (
                  <Alert variant="warning" title="Incomplete">
                    Missing: {missingRoles.map((role) => ROLE_SHORT_LABELS[role]).join(', ')}. This transaction will be
                    labelled Incomplete because a required document is not linked.
                  </Alert>
                ) : (
                  <Alert variant="success" title="All three documents selected">
                    The transaction starts as Incomplete until reconciliation runs and sets the final status.
                  </Alert>
                )}

                {notExtracted.length > 0 && (
                  <Alert variant="warning" title="Some documents are not extracted">
                    {notExtracted.map((role) => ROLE_SHORT_LABELS[role]).join(', ')} not extracted yet. Reconciliation will
                    report what is missing.
                  </Alert>
                )}

                {createError && (
                  <Alert variant="danger" title="Transaction not created">
                    {createError}
                  </Alert>
                )}

                <Button
                  className="w-full"
                  onClick={() => void create()}
                  disabled={creating || selectedIds.length === 0}
                >
                  {creating ? <Spinner /> : <PlusCircle className="h-4 w-4" />}
                  {creating ? 'Creating…' : 'Create transaction'}
                </Button>
                {selectedIds.length === 0 && (
                  <p className="text-center text-xs text-slate-500">Select at least one document to continue.</p>
                )}
                <p className="flex items-center justify-center gap-1 text-xs text-slate-500">
                  <Link2 className="h-3.5 w-3.5" />
                  Links follow the document types shown above.
                </p>
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </div>
  )
}
