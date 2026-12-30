import * as React from 'react'
import {
  Navigate,
  Route,
  RouterProvider,
  createBrowserRouter,
  createRoutesFromElements,
} from 'react-router-dom'
import { getHealth } from './lib/api'
import type { HealthOut } from './lib/types'
import { HealthProvider } from './components/AppContext'
import { Layout } from './components/Layout'
import { ToastProvider } from './components/Toast'
import { ErrorState, LoadingState } from './components/StateViews'
import { OverviewPage } from './pages/OverviewPage'
import { DocumentsPage } from './pages/DocumentsPage'
import { ExtractionReviewPage } from './pages/ExtractionReviewPage'
import { TransactionsPage } from './pages/TransactionsPage'
import { NewTransactionPage } from './pages/NewTransactionPage'
import { TransactionDetailPage } from './pages/TransactionDetailPage'

function buildRouter() {
  return createBrowserRouter(
    createRoutesFromElements(
      <Route element={<Layout />}>
        <Route index element={<OverviewPage />} />
        <Route path="documents" element={<DocumentsPage />} />
        <Route path="documents/:documentId" element={<ExtractionReviewPage />} />
        <Route path="transactions" element={<TransactionsPage />} />
        <Route path="transactions/new" element={<NewTransactionPage />} />
        <Route path="transactions/:transactionId" element={<TransactionDetailPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>,
    ),
  )
}

function RoutedApp() {
  const router = React.useMemo(() => buildRouter(), [])
  return <RouterProvider router={router} />
}

export default function App() {
  const [health, setHealth] = React.useState<HealthOut | null>(null)
  const [error, setError] = React.useState<string | null>(null)
  const [attempt, setAttempt] = React.useState(0)

  React.useEffect(() => {
    let active = true
    setError(null)
    getHealth()
      .then((result) => {
        if (!active) return
        setHealth(result)
        document.title = result.app_name
      })
      .catch((err: unknown) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'The local server did not answer.')
      })
    return () => {
      active = false
    }
  }, [attempt])

  if (!health) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-100 p-6">
        <div className="w-full max-w-md">
          {error ? (
            <ErrorState message={error} onRetry={() => setAttempt((value) => value + 1)} />
          ) : (
            <LoadingState label="Starting LedgerLens…" />
          )}
        </div>
      </div>
    )
  }

  return (
    <HealthProvider health={health}>
      <ToastProvider>
        <RoutedApp />
      </ToastProvider>
    </HealthProvider>
  )
}
