import * as React from 'react'
import { CheckCircle2, Info, X, XCircle } from 'lucide-react'
import { cn } from '../lib/cn'

type ToastKind = 'success' | 'error' | 'info'

interface ToastItem {
  id: number
  kind: ToastKind
  title: string
  message?: string
}

interface ToastContextValue {
  notify: (kind: ToastKind, title: string, message?: string) => void
}

const ToastContext = React.createContext<ToastContextValue | null>(null)

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = React.useState<ToastItem[]>([])
  const counter = React.useRef(0)
  const timers = React.useRef<Map<number, ReturnType<typeof setTimeout>>>(new Map())

  const dismiss = React.useCallback((id: number) => {
    const timer = timers.current.get(id)
    if (timer !== undefined) {
      clearTimeout(timer)
      timers.current.delete(id)
    }
    setToasts((current) => current.filter((toast) => toast.id !== id))
  }, [])

  React.useEffect(() => {
    const activeTimers = timers.current
    return () => {
      for (const timer of activeTimers.values()) {
        clearTimeout(timer)
      }
      activeTimers.clear()
    }
  }, [])

  const notify = React.useCallback(
    (kind: ToastKind, title: string, message?: string) => {
      counter.current += 1
      const id = counter.current
      setToasts((current) => {
        const next = [...current, { id, kind, title, message }]
        if (next.length > 3) {
          const evicted = next.slice(0, next.length - 3)
          for (const item of evicted) {
            const oldTimer = timers.current.get(item.id)
            if (oldTimer !== undefined) {
              clearTimeout(oldTimer)
              timers.current.delete(item.id)
            }
          }
          return next.slice(next.length - 3)
        }
        return next
      })
      const timer = setTimeout(() => dismiss(id), 6000)
      timers.current.set(id, timer)
    },
    [dismiss],
  )

  const value = React.useMemo(() => ({ notify }), [notify])

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed bottom-4 left-4 right-4 z-[70] flex flex-col gap-2 sm:left-auto sm:w-full sm:max-w-sm">
        {toasts.map((toast) => {
          const Icon = toast.kind === 'success' ? CheckCircle2 : toast.kind === 'error' ? XCircle : Info
          return (
            <div
              key={toast.id}
              role={toast.kind === 'error' ? 'alert' : 'status'}
              className={cn(
                'pointer-events-auto flex gap-2.5 rounded-lg border bg-white px-3.5 py-3 shadow-lg',
                toast.kind === 'success' && 'border-emerald-200',
                toast.kind === 'error' && 'border-rose-200',
                toast.kind === 'info' && 'border-slate-200',
              )}
            >
              <Icon
                className={cn(
                  'mt-0.5 h-4 w-4 shrink-0',
                  toast.kind === 'success' && 'text-emerald-600',
                  toast.kind === 'error' && 'text-rose-600',
                  toast.kind === 'info' && 'text-slate-500',
                )}
              />
              <div className="min-w-0 flex-1 text-sm">
                <p className="font-medium text-slate-900">{toast.title}</p>
                {toast.message && <p className="mt-0.5 text-slate-600">{toast.message}</p>}
              </div>
              <button
                type="button"
                aria-label="Dismiss notification"
                className="self-start rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                onClick={() => dismiss(toast.id)}
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          )
        })}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast(): ToastContextValue {
  const context = React.useContext(ToastContext)
  if (!context) throw new Error('useToast must be used inside ToastProvider')
  return context
}
