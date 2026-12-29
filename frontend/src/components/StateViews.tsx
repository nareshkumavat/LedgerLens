import * as React from 'react'
import { Link } from 'react-router-dom'
import { AlertCircle, ArrowLeft, Inbox } from 'lucide-react'
import { Alert } from './ui/alert'
import { Button } from './ui/button'
import { Spinner } from './ui/progress'

export function PageHeader({
  title,
  description,
  actions,
  backTo,
  backLabel,
}: {
  title: React.ReactNode
  description?: React.ReactNode
  actions?: React.ReactNode
  backTo?: string
  backLabel?: string
}) {
  return (
    <div className="mb-5">
      {backTo && (
        <Link to={backTo} className="mb-2 inline-flex items-center gap-1 text-sm font-medium text-slate-600 hover:text-slate-900">
          <ArrowLeft className="h-4 w-4" />
          {backLabel ?? 'Back'}
        </Link>
      )}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold tracking-tight text-slate-900 sm:text-2xl">{title}</h1>
          {description && <div className="mt-1 max-w-3xl text-sm leading-6 text-slate-600">{description}</div>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </div>
  )
}

export function LoadingState({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 rounded-xl border border-slate-200 bg-white px-5 py-10 text-sm text-slate-600">
      <Spinner />
      <span>{label}</span>
    </div>
  )
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <Alert
      variant="danger"
      title="Something went wrong"
      actions={
        onRetry ? (
          <Button size="sm" variant="outline" onClick={onRetry}>
            Try again
          </Button>
        ) : undefined
      }
    >
      <span className="inline-flex items-start gap-1.5">
        <AlertCircle className="mt-0.5 hidden h-4 w-4" />
        {message}
      </span>
    </Alert>
  )
}

export function EmptyState({
  title,
  description,
  action,
  icon,
}: {
  title: string
  description: string
  action?: React.ReactNode
  icon?: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center">
      <div className="mb-3 rounded-full bg-slate-100 p-3 text-slate-500">
        {icon ?? <Inbox className="h-6 w-6" />}
      </div>
      <h2 className="text-base font-semibold text-slate-900">{title}</h2>
      <p className="mt-1 max-w-md text-sm leading-6 text-slate-600">{description}</p>
      {action && <div className="mt-5 flex flex-wrap justify-center gap-2">{action}</div>}
    </div>
  )
}
