import { Copy, ExternalLink, History as HistoryIcon, Search, Trash2 } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import toast from 'react-hot-toast'
import { Link } from 'react-router-dom'
import ExportMenu from '../components/ExportMenu'
import { Banner, ConfirmModal, EmptyState, PageHeader, Spinner, StatusBadge } from '../components/ui'
import { api } from '../lib/api'
import { useApp } from '../lib/appContext'
import { copyText, fmt, formatDate } from '../lib/text'
import type { Job } from '../lib/types'

const PAGE = 20

export default function HistoryPage() {
  const { catalog, label } = useApp()
  const [items, setItems] = useState<Job[] | null>(null)
  const [total, setTotal] = useState(0)
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  const [confirm, setConfirm] = useState<{ kind: 'one'; job: Job } | { kind: 'all' } | null>(null)
  const [deleting, setDeleting] = useState(false)

  useEffect(() => {
    const t = window.setTimeout(() => setQuery(q.trim()), 300)
    return () => window.clearTimeout(t)
  }, [q])

  const load = useCallback(async (offset = 0) => {
    try {
      const data = await api.history({ limit: PAGE, offset, q: query, mode })
      setItems((prev) => (offset ? [...(prev ?? []), ...data.items] : data.items))
      setTotal(data.total)
      setError(null)
    } catch (e) {
      setError((e as Error).message)
      if (!offset) setItems([])
    }
  }, [query, mode])

  useEffect(() => { setItems(null); load(0) }, [load])

  const copyOutput = async (job: Job) => {
    try {
      const full = await api.historyItem(job.id)
      const text = full.edited_text ?? full.generated_text
      if (!text) throw new Error('This transformation has no output to copy.')
      await copyText(text)
      toast.success('Output copied to clipboard')
    } catch (e) { toast.error((e as Error).message) }
  }

  const doDelete = async () => {
    if (!confirm) return
    setDeleting(true)
    try {
      if (confirm.kind === 'one') {
        await api.deleteItem(confirm.job.id)
        setItems((prev) => prev?.filter((j) => j.id !== confirm.job.id) ?? null)
        setTotal((t) => t - 1)
        toast.success('Deleted')
      } else {
        const res = await api.clearHistory()
        toast.success(`Deleted ${res.deleted} transformation${res.deleted === 1 ? '' : 's'}`)
        await load(0)
      }
      setConfirm(null)
    } catch (e) { toast.error((e as Error).message) } finally { setDeleting(false) }
  }

  return (
    <div>
      <PageHeader title="History" subtitle={`${fmt(total)} saved transformation${total === 1 ? '' : 's'} in this browser`}
                  actions={total > 0 && <button className="btn-danger" onClick={() => setConfirm({ kind: 'all' })}><Trash2 className="h-4 w-4" /> Delete all</button>} />

      <div className="mb-4 flex flex-wrap gap-2">
        <div className="relative min-w-60 flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
          <input className="field pl-9" placeholder="Search content or file name…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search history" />
        </div>
        <select className="field w-auto" value={mode} onChange={(e) => setMode(e.target.value)} aria-label="Filter by mode">
          <option value="">All modes</option>
          {(catalog?.modes ?? []).map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
        </select>
      </div>

      {error && <div className="mb-4"><Banner tone="error">{error}</Banner></div>}

      {items === null ? (
        <div className="card flex justify-center p-12"><Spinner /></div>
      ) : items.length === 0 ? (
        <EmptyState icon={<HistoryIcon className="h-5 w-5" />} title={query || mode ? 'No matches' : 'No history yet'}
                    body={query || mode ? 'Try a different search or filter.' : 'Transformations you run are saved here automatically.'}
                    action={!query && !mode && <Link to="/workspace" className="btn-primary">Open workspace</Link>} />
      ) : (
        <ul className="space-y-2">
          {items.map((job) => (
            <li key={job.id} className="card p-4">
              <div className="flex flex-wrap items-start gap-3">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link to={`/results/${job.id}`} className="truncate font-medium hover:underline">
                      {job.source_name || 'Pasted text'}
                    </Link>
                    <StatusBadge status={job.status} />
                    {job.parent_id && <span className="chip">{job.options.variation ? 'Variation' : 'Regenerated'}</span>}
                  </div>
                  <div className="mt-1 text-xs text-muted">
                    {formatDate(job.created_at)} · {job.mode_label} · {label('tones', job.tone)} · {label('formats', job.output_format)} · {job.length} · {fmt(job.input_words)} → {job.output_words != null ? fmt(job.output_words) : '—'} words
                  </div>
                  <div className="mt-2 grid gap-2 text-sm md:grid-cols-2">
                    <p className="line-clamp-2 text-muted">{job.original_preview}</p>
                    <p className="line-clamp-2">{job.output_preview || (job.error ? <span className="text-bad">{job.error}</span> : '—')}</p>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-0.5">
                  <Link to={`/results/${job.id}`} className="btn-ghost p-2" aria-label="Open" title="Open"><ExternalLink className="h-4 w-4" /></Link>
                  <button className="btn-ghost p-2" onClick={() => copyOutput(job)} disabled={job.status !== 'completed'} aria-label="Copy output" title="Copy output"><Copy className="h-4 w-4" /></button>
                  <ExportMenu jobId={job.id} compact label="Download output" disabled={job.status !== 'completed'}
                              filename={`${(job.source_name || 'transformation').replace(/\.[a-z]+$/i, '')} - ${job.mode_label}`} />
                  <button className="btn-ghost p-2 hover:text-bad" onClick={() => setConfirm({ kind: 'one', job })} aria-label="Delete" title="Delete"><Trash2 className="h-4 w-4" /></button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}

      {items && items.length < total && (
        <div className="mt-4 flex justify-center">
          <button className="btn-secondary" disabled={loadingMore} onClick={async () => { setLoadingMore(true); await load(items.length); setLoadingMore(false) }}>
            {loadingMore && <Spinner />} Load more
          </button>
        </div>
      )}

      <ConfirmModal open={!!confirm} busy={deleting} onClose={() => setConfirm(null)} onConfirm={doDelete}
        title={confirm?.kind === 'all' ? 'Delete all history?' : 'Delete this transformation?'}
        confirmLabel="Delete"
        body={confirm?.kind === 'all'
          ? 'This permanently deletes every finished transformation saved for this browser. Running jobs are kept.'
          : 'This permanently deletes the original text, the output and its settings.'} />
    </div>
  )
}
