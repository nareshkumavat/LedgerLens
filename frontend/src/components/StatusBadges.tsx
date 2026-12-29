import { RefreshCw } from 'lucide-react'
import { Badge } from './ui/badge'
import {
  EXTRACTION_STATUS_LABELS,
  EXTRACTION_WARNING_LABELS,
  PROCESSING_STATUS_LABELS,
  RECONCILIATION_STATUS_LABELS,
  REVIEW_STATUS_LABELS,
  VALIDATION_FLAG_LABELS,
  extractionStatusTone,
  labelFor,
  processingStatusTone,
  reconciliationStatusTone,
} from '../lib/labels'

const BUSY_STATES = new Set(['validating', 'extracting', 'reconciling'])

export function ProcessingStatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={processingStatusTone(status)}>
      {BUSY_STATES.has(status) && <RefreshCw className="h-3 w-3 animate-spin" aria-hidden="true" />}
      {labelFor(PROCESSING_STATUS_LABELS, status)}
    </Badge>
  )
}

export function ExtractionStatusBadge({ status }: { status: string }) {
  return <Badge tone={extractionStatusTone(status)}>{labelFor(EXTRACTION_STATUS_LABELS, status)}</Badge>
}

export function ReconciliationStatusBadge({ status, className }: { status: string; className?: string }) {
  return (
    <Badge tone={reconciliationStatusTone(status)} className={className}>
      {labelFor(RECONCILIATION_STATUS_LABELS, status)}
    </Badge>
  )
}

export function ReviewStatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={status === 'reviewed' ? 'emerald' : 'amber'}>
      {labelFor(REVIEW_STATUS_LABELS, status)}
    </Badge>
  )
}

export function FlagBadges({ flags }: { flags: string[] | null | undefined }) {
  if (!flags || flags.length === 0) return null
  return (
    <span className="flex flex-wrap gap-1">
      {flags.map((flag) => (
        <Badge
          key={flag}
          tone={flag === 'correction_conflict' ? 'rose' : flag === 'correction_source_missing' ? 'orange' : 'amber'}
        >
          {labelFor(VALIDATION_FLAG_LABELS, flag)}
        </Badge>
      ))}
    </span>
  )
}

export function ExtractionWarnings({ warnings }: { warnings: string[] | null | undefined }) {
  if (!warnings || warnings.length === 0) return null
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600">
      {warnings.map((warning) => (
        <li key={warning}>{EXTRACTION_WARNING_LABELS[warning] ?? warning.replace(/_/g, ' ')}</li>
      ))}
    </ul>
  )
}
