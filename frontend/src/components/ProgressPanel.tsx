import { RotateCcw, Square } from 'lucide-react'
import { fmt, STAGE_LABEL, STRATEGY_LABEL } from '../lib/text'
import type { Job } from '../lib/types'
import { useApp } from '../lib/appContext'
import { Banner, Spinner, StatusBadge } from './ui'

export default function ProgressPanel({ job, onCancel, onRetry, busy }: {
  job: Job; onCancel: () => void; onRetry: () => void; busy: boolean
}) {
  const mapChunks = (job.chunks ?? []).filter((c) => c.stage === 'map')
  const total = job.total_chunks || mapChunks.length || 1
  const done = job.completed_chunks
  const pct = Math.round((done / total) * 100)
  const running = job.status === 'queued' || job.status === 'processing'
  const { health } = useApp()
  const browserDriven = health?.config.job_runner === 'request'
  const color = { completed: 'bg-ok', failed: 'bg-bad', processing: 'bg-accent animate-pulse', pending: 'bg-line' } as const

  return (
    <div className="card p-5">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <StatusBadge status={job.status} />
        <span className="text-sm font-medium">{STAGE_LABEL[job.stage] ?? job.stage}</span>
        <div className="ml-auto flex gap-2">
          {running && <button className="btn-secondary" onClick={onCancel} disabled={busy}><Square className="h-4 w-4" /> Cancel</button>}
          {(job.status === 'failed' || job.status === 'cancelled') && (
            <button className="btn-primary" onClick={onRetry} disabled={busy}>
              {busy ? <Spinner /> : <RotateCcw className="h-4 w-4" />} {job.failed_chunks ? 'Retry failed chunks' : 'Resume'}
            </button>
          )}
        </div>
      </div>

      {running && browserDriven && (
        <p className="mb-3 text-xs text-muted">
          Keep this page open while it runs. If you close it, progress is saved and continues when you open this result again.
        </p>
      )}

      <div className="mb-1 flex justify-between text-xs text-muted">
        <span>{fmt(done)} of {fmt(total)} chunks</span><span>{pct}%</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-surface-2" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full rounded-full bg-accent transition-all duration-500" style={{ width: `${pct}%` }} />
      </div>

      <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-3">
        {[
          ['Document', job.source_name || 'Pasted text'],
          ['Total words', fmt(job.input_words)],
          ['Strategy', STRATEGY_LABEL[job.strategy ?? 'direct']],
          ['Processed words', fmt(job.processed_words)],
          ['Remaining words', fmt(job.remaining_words)],
          ['Failed chunks', fmt(job.failed_chunks)],
        ].map(([k, v]) => (
          <div key={k}><dt className="text-xs text-muted">{k}</dt><dd className={`font-medium tabular-nums ${k === 'Failed chunks' && job.failed_chunks ? 'text-bad' : ''}`}>{v}</dd></div>
        ))}
      </dl>

      {mapChunks.length > 1 && (
        <div className="mt-4">
          <div className="mb-1.5 text-xs text-muted">Chunk status</div>
          <div className="flex flex-wrap gap-1" aria-label="Chunk status map">
            {mapChunks.map((c) => (
              <span key={c.uid} title={`Chunk ${c.index + 1}${c.heading ? ` · ${c.heading}` : ''} · ${c.status}${c.error ? ` · ${c.error}` : ''}`}
                    className={`h-3 w-3 rounded-sm ${color[c.status]}`} />
            ))}
          </div>
        </div>
      )}

      {job.error && <div className="mt-4"><Banner tone="error">{job.error}</Banner></div>}
      {job.warnings.length > 0 && <div className="mt-3 space-y-2">{job.warnings.map((w) => <Banner key={w} tone="info">{w}</Banner>)}</div>}
    </div>
  )
}
