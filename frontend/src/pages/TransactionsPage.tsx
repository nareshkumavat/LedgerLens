import * as React from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, ClipboardList, FilePlus2, Upload } from 'lucide-react'
import { listTransactions } from '../lib/api'
import type { TransactionOut } from '../lib/types'
import { formatDateTime } from '../lib/labels'
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card'
import { EmptyState, ErrorState, LoadingState, PageHeader } from '../components/StateViews'
import { ProcessingStatusBadge, ReconciliationStatusBadge } from '../components/StatusBadges'

const ROLES = ['po', 'grn', 'invoice'] as const

function DocumentsCell({ transaction }: { transaction: TransactionOut }) {
  return (
    <div className="space-y-1">
      {ROLES.map((role) => {
        const doc = transaction.documents.find((item) => item.transaction_role === role)
        if (!doc) {
          return (
            <div key={role} className="flex items-center gap-1.5 text-xs">
              <span className="w-14 shrink-0 font-semibold uppercase text-slate-500">{role}</span>
              <span className="font-medium text-orange-700">Missing</span>
            </div>
          )
        }
        return (
          <div key={role} className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="w-14 shrink-0 font-semibold uppercase text-slate-500">{role}</span>
            <Link to={`/documents/${doc.id}`} className="max-w-[180px] truncate text-indigo-700 hover:underline">
              {doc.original_filename}
            </Link>
            <ProcessingStatusBadge status={doc.processing_status} />
          </div>
        )
      })}
    </div>
  )
}

export function TransactionsPage() {
  const [items, setItems] = React.useState<TransactionOut[]>([])
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState<string | null>(null)

  const load = React.useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await listTransactions()
      setItems(data.items)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Transactions could not be loaded.')
    } finally {
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    void load()
  }, [load])

  return (
    <div>
      <PageHeader
        title="Transactions"
        description="A transaction links one purchase order, one goods receipt note and one supplier invoice. Missing documents keep the transaction Incomplete."
        actions={
          <>
            <Link
              to="/documents"
              className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 text-sm font-medium text-slate-800 hover:bg-slate-50"
            >
              <Upload className="h-4 w-4" />
              Upload documents
            </Link>
            <Link
              to="/transactions/new"
              className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md bg-indigo-600 px-3.5 text-sm font-medium text-white hover:bg-indigo-700"
            >
              <FilePlus2 className="h-4 w-4" />
              New transaction
            </Link>
          </>
        }
      />

      {loading && <LoadingState label="Loading transactions…" />}
      {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}

      {!loading && !error && items.length === 0 && (
        <EmptyState
          title="No transactions yet"
          description="Upload the three documents first, then link them here to run a three-way reconciliation."
          icon={<ClipboardList className="h-6 w-6" />}
          action={
            <>
              <Link
                to="/documents"
                className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 text-sm font-medium text-slate-800 hover:bg-slate-50"
              >
                <Upload className="h-4 w-4" />
                Upload documents
              </Link>
              <Link
                to="/transactions/new"
                className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md bg-indigo-600 px-3.5 text-sm font-medium text-white hover:bg-indigo-700"
              >
                <FilePlus2 className="h-4 w-4" />
                New transaction
              </Link>
            </>
          }
        />
      )}

      {!loading && !error && items.length > 0 && (
        <Card>
          <CardHeader>
            <div>
              <CardTitle>Stored transactions</CardTitle>
              <p className="mt-1 text-sm text-slate-500">
                {items.length} transaction{items.length === 1 ? '' : 's'}. Reconciliation status is shown separately from document processing status.
              </p>
            </div>
          </CardHeader>
          <CardContent className="px-0 pb-0 pt-0">
            <div className="relative overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Reference</th>
                    <th>Supplier</th>
                    <th>Reconciliation status</th>
                    <th>Documents</th>
                    <th>Latest run</th>
                    <th>Updated</th>
                    <th className="relative">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((transaction) => (
                    <tr key={transaction.id}>
                      <td>
                        <Link to={`/transactions/${transaction.id}`} className="link">
                          {transaction.reference || `Transaction #${transaction.id}`}
                        </Link>
                        <p className="mt-0.5 text-xs text-slate-500">ID {transaction.id}</p>
                      </td>
                      <td>{transaction.supplier_name || <span className="text-slate-600">Not set</span>}</td>
                      <td>
                        <ReconciliationStatusBadge status={transaction.status} />
                        {transaction.missing_document_types.length > 0 && (
                          <p className="mt-1 text-xs text-orange-700">
                            Missing: {transaction.missing_document_types.map((role) => role.toUpperCase()).join(', ')}
                          </p>
                        )}
                      </td>
                      <td>
                        <DocumentsCell transaction={transaction} />
                      </td>
                      <td className="whitespace-nowrap text-xs text-slate-500">
                        {transaction.latest_run ? (
                          <>
                            <span className="block font-medium text-slate-700">Run #{transaction.latest_run.id}</span>
                            <span>{transaction.latest_run.result_status || transaction.latest_run.status}</span>
                            <span className="block">
                              {formatDateTime(transaction.latest_run.finished_at || transaction.latest_run.created_at)}
                            </span>
                          </>
                        ) : (
                          'Not run yet'
                        )}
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
  )
}
