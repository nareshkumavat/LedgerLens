import * as React from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ClipboardList,
  Clock,
  FilePlus2,
  Upload,
} from 'lucide-react'
import { getOverview } from '../lib/api'
import type { OverviewOut, TransactionOut } from '../lib/types'
import { formatDateTime } from '../lib/labels'
import { Button } from '../components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card'
import { EmptyState, ErrorState, LoadingState, PageHeader } from '../components/StateViews'
import { ProcessingStatusBadge, ReconciliationStatusBadge } from '../components/StatusBadges'

const ROLE_ORDER = ['po', 'grn', 'invoice'] as const

function documentForRole(transaction: TransactionOut, role: string) {
  return transaction.documents.find((doc) => doc.transaction_role === role) ?? null
}

function RecentDocuments({ transaction }: { transaction: TransactionOut }) {
  return (
    <div className="flex flex-col gap-1">
      {ROLE_ORDER.map((role) => {
        const doc = documentForRole(transaction, role)
        if (!doc) {
          return (
            <div key={role} className="flex items-center gap-1.5 text-xs">
              <span className="w-14 shrink-0 font-medium text-slate-500">{role.toUpperCase()}</span>
              <span className="text-orange-700">Missing</span>
            </div>
          )
        }
        return (
          <div key={role} className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="w-14 shrink-0 font-medium text-slate-500">{role.toUpperCase()}</span>
            <span className="max-w-[150px] truncate text-slate-700" title={doc.original_filename}>
              {doc.original_filename}
            </span>
            <ProcessingStatusBadge status={doc.processing_status} />
          </div>
        )
      })}
    </div>
  )
}

function StatCard({
  label,
  value,
  helper,
  icon,
  accent,
}: {
  label: string
  value: number
  helper: string
  icon: React.ReactNode
  accent: string
}) {
  return (
    <Card>
      <CardContent className="flex items-start justify-between gap-3 py-4">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
          <p className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{value}</p>
          <p className="mt-1 text-xs text-slate-500">{helper}</p>
        </div>
        <div className={`rounded-lg p-2 ${accent}`}>{icon}</div>
      </CardContent>
    </Card>
  )
}

export function OverviewPage() {
  const [overview, setOverview] = React.useState<OverviewOut | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState<string | null>(null)

  const load = React.useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setOverview(await getOverview())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The overview could not be loaded.')
    } finally {
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    void load()
  }, [load])

  const uploadButton = (
    <Link
      to="/documents"
      className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md bg-indigo-600 px-3.5 text-sm font-medium text-white hover:bg-indigo-700"
    >
      <Upload className="h-4 w-4" />
      Upload documents
    </Link>
  )

  return (
    <div>
      <PageHeader
        title="Overview"
        description="Reconciliation status across stored transactions. Processing status is a separate document state and is shown with each document."
        actions={
          <>
            {uploadButton}
            <Link
              to="/transactions/new"
              className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 text-sm font-medium text-slate-800 hover:bg-slate-50"
            >
              <FilePlus2 className="h-4 w-4" />
              New transaction
            </Link>
          </>
        }
      />

      {loading && <LoadingState label="Loading overview…" />}
      {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}

      {!loading && !error && overview && (
        <div className="space-y-5">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Total transactions"
              value={overview.total_transactions}
              helper={`${overview.total_documents} stored document${overview.total_documents === 1 ? '' : 's'}${overview.incomplete ? ` · ${overview.incomplete} incomplete` : ''}`}
              icon={<ClipboardList className="h-5 w-5 text-slate-700" />}
              accent="bg-slate-100"
            />
            <StatCard
              label="Awaiting review"
              value={overview.awaiting_review}
              helper="Reconciliation status: Needs review"
              icon={<Clock className="h-5 w-5 text-amber-700" />}
              accent="bg-amber-50"
            />
            <StatCard
              label="Discrepancies"
              value={overview.discrepancies}
              helper="Reconciliation status: Discrepancy"
              icon={<AlertTriangle className="h-5 w-5 text-rose-700" />}
              accent="bg-rose-50"
            />
            <StatCard
              label="Matched"
              value={overview.matched}
              helper="Reconciliation status: Matched"
              icon={<CheckCircle2 className="h-5 w-5 text-emerald-700" />}
              accent="bg-emerald-50"
            />
          </div>

          {overview.total_transactions === 0 && (
            <EmptyState
              title="No transactions yet"
              description={
                overview.total_documents === 0
                  ? 'Start by uploading a purchase order, a goods receipt note and a supplier invoice. Then link them into one transaction and run reconciliation.'
                  : 'Documents are stored, but no transaction is linked yet. Create a transaction from your uploaded documents and run reconciliation.'
              }
              icon={<FilePlus2 className="h-6 w-6" />}
              action={
                overview.total_documents === 0 ? (
                  uploadButton
                ) : (
                  <Link
                    to="/transactions/new"
                    className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md bg-indigo-600 px-3.5 text-sm font-medium text-white hover:bg-indigo-700"
                  >
                    <FilePlus2 className="h-4 w-4" />
                    Create transaction
                  </Link>
                )
              }
            />
          )}

          {overview.recent_transactions.length > 0 && (
            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Recent transactions</CardTitle>
                  <p className="mt-1 text-sm text-slate-500">
                    Latest stored transactions with their reconciliation status and document processing status.
                  </p>
                </div>
                <Link to="/transactions" className="link inline-flex items-center gap-1 text-sm">
                  View all
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </CardHeader>
              <CardContent className="px-0 pb-0 pt-0">
                <div className="overflow-x-auto">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Reference</th>
                        <th>Supplier</th>
                        <th>Reconciliation status</th>
                        <th>Documents and processing status</th>
                        <th>Updated</th>
                        <th>
                          <span className="sr-only">Actions</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {overview.recent_transactions.map((transaction) => (
                        <tr key={transaction.id}>
                          <td>
                            <Link to={`/transactions/${transaction.id}`} className="link">
                              {transaction.reference || `Transaction #${transaction.id}`}
                            </Link>
                            <p className="mt-0.5 text-xs text-slate-500">ID {transaction.id}</p>
                          </td>
                          <td>{transaction.supplier_name || <span className="text-slate-400">Not set</span>}</td>
                          <td>
                            <ReconciliationStatusBadge status={transaction.status} />
                            {transaction.latest_run && (
                              <p className="mt-1 text-xs text-slate-500">
                                Run #{transaction.latest_run.id} · {formatDateTime(transaction.latest_run.finished_at || transaction.latest_run.created_at)}
                              </p>
                            )}
                          </td>
                          <td>
                            <RecentDocuments transaction={transaction} />
                          </td>
                          <td className="whitespace-nowrap text-xs text-slate-500">
                            {formatDateTime(transaction.updated_at)}
                          </td>
                          <td>
                            <Link
                              to={`/transactions/${transaction.id}`}
                              className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Open
                              <ArrowRight className="h-3.5 w-3.5" />
                            </Link>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </CardContent>
            </Card>
          )}
        </div>
      )}
    </div>
  )
}
