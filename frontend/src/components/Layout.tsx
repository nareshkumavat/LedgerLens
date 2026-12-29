import { NavLink, Outlet } from 'react-router-dom'
import { Files, LayoutDashboard, ScanSearch, ShieldCheck, ClipboardList } from 'lucide-react'
import { cn } from '../lib/cn'
import { useHealth } from './AppContext'

const NAV_ITEMS = [
  { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/transactions', label: 'Transactions', icon: ClipboardList, end: false },
  { to: '/documents', label: 'Documents', icon: Files, end: false },
]

export function Layout() {
  const health = useHealth()
  return (
    <div className="min-h-screen bg-slate-100">
      <div className="flex min-h-screen">
        <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-200 bg-white lg:flex">
          <div className="flex items-center gap-2.5 border-b border-slate-100 px-5 py-4">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white">
              <ScanSearch className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold leading-5 text-slate-900">{health.app_name}</p>
              <p className="text-[11px] uppercase tracking-wide text-slate-500">Three-way reconciliation</p>
            </div>
          </div>
          <nav className="flex-1 space-y-1 px-3 py-4" aria-label="Main navigation">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  className={({ isActive }) =>
                    cn(
                      'flex items-center gap-2.5 rounded-md px-3 py-2 text-sm font-medium transition-colors',
                      isActive
                        ? 'bg-indigo-50 text-indigo-800'
                        : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900',
                    )
                  }
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  {item.label}
                </NavLink>
              )
            })}
          </nav>
          <div className="border-t border-slate-100 p-4">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
              <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                <ShieldCheck className="h-4 w-4 text-emerald-600" aria-hidden="true" />
                Local-first
              </div>
              <p className="text-xs leading-5 text-slate-600">{health.privacy_claim}</p>
            </div>
            <p className="mt-3 px-1 text-[11px] text-slate-400">Version {health.version}</p>
          </div>
        </aside>

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="border-b border-slate-200 bg-white lg:hidden">
            <div className="flex items-center justify-between gap-3 px-4 py-3">
              <div className="flex min-w-0 items-center gap-2">
                <div className="flex h-8 w-8 items-center justify-center rounded-md bg-indigo-600 text-white">
                  <ScanSearch className="h-4 w-4" aria-hidden="true" />
                </div>
                <span className="truncate text-sm font-semibold text-slate-900">{health.app_name}</span>
              </div>
              <span className="hidden items-center gap-1 text-xs text-slate-500 sm:inline-flex">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                {health.privacy_claim}
              </span>
            </div>
            <nav className="flex gap-1 overflow-x-auto px-3 pb-2" aria-label="Main navigation">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.end}
                    className={({ isActive }) =>
                      cn(
                        'inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-3 py-1.5 text-sm font-medium',
                        isActive ? 'bg-indigo-50 text-indigo-800' : 'text-slate-600 hover:bg-slate-50',
                      )
                    }
                  >
                    <Icon className="h-4 w-4" aria-hidden="true" />
                    {item.label}
                  </NavLink>
                )
              })}
            </nav>
          </header>

          <main className="min-w-0 flex-1">
            <div className="page-container">
              <Outlet />
            </div>
          </main>

          <footer className="border-t border-slate-200 bg-white">
            <div className="mx-auto max-w-[1400px] px-4 py-4 sm:px-6 lg:px-8">
              <p className="text-xs leading-5 text-slate-500">{health.disclaimer}</p>
              <p className="mt-1 text-xs text-slate-400">
                {health.privacy_claim} All data stays in the local application folder.
              </p>
            </div>
          </footer>
        </div>
      </div>
    </div>
  )
}
