import { ArrowRight, FileText, History as HistoryIcon, Sparkles, Upload } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Banner, EmptyState, PageHeader, Spinner, Stat, StatusBadge } from '../components/ui'
import { api } from '../lib/api'
import { useApp } from '../lib/appContext'
import { getDefaults } from '../lib/prefs'
import { countWords, fmt, timeAgo } from '../lib/text'
import type { Job, Usage } from '../lib/types'

export default function Dashboard() {
  const { catalog, health } = useApp()
  const navigate = useNavigate()
  const [usage, setUsage] = useState<Usage | null>(null)
  const [recent, setRecent] = useState<Job[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [quickText, setQuickText] = useState('')
  const [quickMode, setQuickMode] = useState(getDefaults().mode)

  useEffect(() => {
    Promise.all([api.usage(), api.history({ limit: 5 })])
      .then(([u, h]) => { setUsage(u); setRecent(h.items) })
      .catch((e) => setError(e.message))
  }, [])

  const startQuick = () => navigate('/workspace', { state: { text: quickText, mode: quickMode } })

  return (
    <div>
      <PageHeader title="Dashboard" subtitle="Rewrite, condense and restructure text and documents with AI." />

      {error && <div className="mb-4"><Banner tone="error">{error}</Banner></div>}

      <section className="card mb-6 p-5" aria-labelledby="quick-start">
        <div className="mb-3 flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-accent" />
          <h2 id="quick-start" className="font-medium">Quick start</h2>
        </div>
        <textarea className="field min-h-28 resize-y" placeholder="Paste some text to transform…" value={quickText}
                  onChange={(e) => setQuickText(e.target.value)} aria-label="Text to transform" />
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <select className="field w-auto" value={quickMode} onChange={(e) => setQuickMode(e.target.value)} aria-label="Transformation mode">
            {(catalog?.modes ?? []).map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
          </select>
          <span className="text-xs text-muted">{fmt(countWords(quickText))} words</span>
          <div className="ml-auto flex gap-2">
            <Link to="/workspace" className="btn-secondary"><Upload className="h-4 w-4" /> Upload a document</Link>
            <button className="btn-primary" disabled={!quickText.trim()} onClick={startQuick}>
              Continue <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      </section>

      <section aria-label="Usage" className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Transformations" value={usage ? fmt(usage.transformations) : '—'}
              hint={usage ? `${fmt(usage.by_status.completed ?? 0)} completed · ${fmt(usage.by_status.failed ?? 0)} failed` : undefined} />
        <Stat label="Words processed" value={usage ? fmt(usage.input_words) : '—'} hint="Input words across all runs" />
        <Stat label="Words generated" value={usage ? fmt(usage.output_words) : '—'} hint="Output words of finished runs" />
        <Stat label="AI tokens used" value={usage ? fmt(usage.input_tokens + usage.output_tokens) : '—'}
              hint={usage ? `${fmt(usage.ai_calls)} calls · ${fmt(usage.cached_calls)} served from cache` : 'As reported by the provider'} />
      </section>

      <div className="grid gap-6 lg:grid-cols-5">
        <section className="lg:col-span-3" aria-labelledby="recent">
          <div className="mb-3 flex items-center justify-between">
            <h2 id="recent" className="font-medium">Recent transformations</h2>
            <Link to="/history" className="text-sm text-accent hover:underline">View all</Link>
          </div>
          {recent === null && !error ? (
            <div className="card flex justify-center p-10"><Spinner /></div>
          ) : !recent?.length ? (
            <EmptyState icon={<HistoryIcon className="h-5 w-5" />} title="No transformations yet"
                        body="Your transformations will appear here once you run one." />
          ) : (
            <ul className="card divide-y divide-line">
              {recent.map((job) => (
                <li key={job.id}>
                  <Link to={`/results/${job.id}`} className="flex items-center gap-3 px-4 py-3 hover:bg-surface-2">
                    <FileText className="h-4 w-4 shrink-0 text-muted" />
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium">{job.source_name || job.original_preview?.slice(0, 80) || 'Untitled'}</div>
                      <div className="text-xs text-muted">{job.mode_label} · {fmt(job.input_words)} words · {timeAgo(job.created_at)}</div>
                    </div>
                    <StatusBadge status={job.status} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="lg:col-span-2" aria-labelledby="tools">
          <h2 id="tools" className="mb-3 font-medium">Transformation tools</h2>
          <div className="card grid grid-cols-1 gap-px overflow-hidden bg-line sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2">
            {(catalog?.modes ?? []).map((m) => (
              <button key={m.key} className="bg-surface p-3 text-left transition hover:bg-surface-2"
                      onClick={() => navigate('/workspace', { state: { mode: m.key } })}>
                <div className="text-sm font-medium">{m.label}</div>
                <div className="mt-0.5 text-xs text-muted">{m.description}</div>
              </button>
            ))}
          </div>
          {health && (
            <p className="mt-3 text-xs text-muted">
              Supports TXT, PDF and DOCX up to {health.config.limits.max_upload_mb} MB and up to {fmt(health.config.limits.max_input_words)} words per run.
            </p>
          )}
        </section>
      </div>
    </div>
  )
}
