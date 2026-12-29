import * as React from 'react'
import { cn } from '../../lib/cn'
import type { Tone } from '../../lib/labels'

const TONE_CLASSES: Record<Tone, string> = {
  slate: 'border-slate-200 bg-slate-100 text-slate-700',
  blue: 'border-sky-200 bg-sky-50 text-sky-800',
  indigo: 'border-indigo-200 bg-indigo-50 text-indigo-800',
  amber: 'border-amber-200 bg-amber-50 text-amber-800',
  orange: 'border-orange-200 bg-orange-50 text-orange-800',
  rose: 'border-rose-200 bg-rose-50 text-rose-800',
  emerald: 'border-emerald-200 bg-emerald-50 text-emerald-800',
}

export function Badge({
  tone = 'slate',
  className,
  ...props
}: React.HTMLAttributes<HTMLSpanElement> & { tone?: Tone }) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium leading-5',
        TONE_CLASSES[tone],
        className,
      )}
      {...props}
    />
  )
}
