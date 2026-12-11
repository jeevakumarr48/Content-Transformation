import { ArrowLeft, Copy, GitCompare, Layers, Pencil, RefreshCw, Save, Undo2 } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import toast from 'react-hot-toast'
import { Link, useNavigate, useParams } from 'react-router-dom'
import DiffView from '../components/DiffView'
import ExportMenu from '../components/ExportMenu'
import ProgressPanel from '../components/ProgressPanel'
import QualityPanel from '../components/QualityPanel'
import { Banner, Spinner, StatusBadge } from '../components/ui'
import { api, ApiError } from '../lib/api'
import { useApp } from '../lib/appContext'
import { copyText, countWords, fmt, formatDate, readingTime, STRATEGY_LABEL } from '../lib/text'
import type { Job } from '../lib/types'

type Tab = 'side' | 'diff' | 'edit'

export default function Results() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const { label } = useApp()
  const [job, setJob] = useState<Job | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('side')
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [family, setFamily] = useState<Job[]>([])
  const [reloadKey, setReloadKey] = useState(0)
  const load = useCallback(() => setReloadKey((k) => k + 1), [])

  // Poll while the job is queued/processing; stop once it settles.
  useEffect(() => {
    let cancelled = false
    let timer: number | undefined
    const tick = async () => {
      try {
        const data = await api.job(id)
        if (cancelled) return
        setJob(data)
        setError(null)
        if (data.status === 'queued' || data.status === 'processing') timer = window.setTimeout(tick, 1500)
        else if (data.status === 'completed') setDraft(data.edited_text ?? data.generated_text ?? '')
      } catch (e) {
        if (cancelled) return
        setError((e as Error).message)
        if (!(e instanceof ApiError && e.status === 404)) timer = window.setTimeout(tick, 4000)
      }
    }
    tick()
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [id, reloadKey])

  // On serverless hosts (Vercel) nothing runs between requests, so this page drives the
  // job: one /work call at a time, each processing for a few minutes and saving progress.
  // On a long-running server the first call reports "background" and the loop stops.
  useEffect(() => {
    let stopped = false
    let failures = 0
    const drive = async () => {
      while (!stopped) {
        try {
          const res = await api.work(id)
          failures = 0
          if (res.runner !== 'request' || res.work === 'done' || res.work === 'idle') return
          if (res.work === 'busy') await new Promise((r) => setTimeout(r, 5000))
        } catch (e) {
          if (e instanceof ApiError && e.status === 404) return
          failures += 1  // e.g. the function hit its time limit; progress is saved, so try again
          if (failures > 20) return
          await new Promise((r) => setTimeout(r, Math.min(30000, 2000 * failures)))
        }
      }
    }
    drive()
    return () => { stopped = true }
  }, [id, reloadKey])

  useEffect(() => { setJob(null); setTab('side') }, [id])

  const root = job?.parent_id || job?.id
  const loadFamily = useCallback(() => {
    if (!root) return
    api.history({ root, limit: 20 }).then((r) => setFamily(r.items.slice().reverse())).catch(() => setFamily([]))
  }, [root])
  useEffect(() => { loadFamily() }, [loadFamily, job?.status])

  const output = job?.edited_text ?? job?.generated_text ?? ''
  const original = job?.original_text ?? ''
  const dirty = tab === 'edit' && draft !== output

  const stats = useMemo(() => {
    const ow = countWords(original), gw = countWords(output)
    return [
      ['Words', fmt(ow), fmt(gw), ow ? `${gw >= ow ? '+' : ''}${Math.round(((gw - ow) / ow) * 100)}%` : ''],
      ['Characters', fmt(original.length), fmt(output.length), ''],
      ['Reading time', readingTime(ow), readingTime(gw), ''],
    ]
  }, [original, output])

  if (error && !job) {
    return (
      <div className="space-y-4">
        <Link to="/history" className="btn-ghost -ml-2"><ArrowLeft className="h-4 w-4" /> History</Link>
        <Banner tone="error">{error}</Banner>
      </div>
    )
  }
  if (!job) return <div className="flex justify-center py-24"><Spinner className="h-6 w-6" /></div>

  const act = async (name: string, fn: () => Promise<void>) => {
    setBusy(name)
    try { await fn() } catch (e) { toast.error((e as Error).message) } finally { setBusy(null) }
  }
  const regenerate = (variation: boolean) => act(variation ? 'variation' : 'regenerate', async () => {
    const next = await api.regenerate(job.id, variation)
    toast.success(variation ? 'Generating a new variation…' : 'Regenerating…')
    navigate(`/results/${next.id}`)
  })
  const saveEdit = (value: string | null) => act('save', async () => {
    const updated = await api.saveEdit(job.id, value)
    setJob((j) => j && { ...j, ...updated })
    setDraft(updated.edited_text ?? updated.generated_text ?? '')
    toast.success(value === null ? 'Reverted to the AI output' : 'Edits saved')
  })
  const copy = () => act('copy', async () => { await copyText(tab === 'edit' ? draft : output); toast.success('Copied to clipboard') })

  const running = job.status === 'queued' || job.status === 'processing'
  const complete = job.status === 'completed'
  const title = job.source_name || `${job.mode_label} result`

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Link to="/history" className="btn-ghost -ml-2"><ArrowLeft className="h-4 w-4" /> History</Link>
      </div>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="truncate text-2xl font-semibold tracking-tight">{title}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <StatusBadge status={job.status} />
            <span className="chip">{job.mode_label}</span>
            <span className="chip">{label('tones', job.tone)}</span>
            <span className="chip">{label('formats', job.output_format)}</span>
            <span className="chip capitalize">{job.length}</span>
            {job.options.variation ? <span className="chip">Variation {job.options.variation + 1}</span> : null}
            {job.edited && <span className="chip">Edited</span>}
          </div>
        </div>
        {complete && (
          <div className="flex flex-wrap gap-2">
            <button className="btn-secondary" onClick={copy} disabled={busy === 'copy'}><Copy className="h-4 w-4" /> Copy</button>
            <ExportMenu jobId={job.id} filename={title.replace(/\.[a-z]+$/i, '') + ` - ${job.mode_label}`} disabled={dirty} />
            <button className="btn-secondary" onClick={() => regenerate(false)} disabled={!!busy}>
              {busy === 'regenerate' ? <Spinner /> : <RefreshCw className="h-4 w-4" />} Regenerate
            </button>
            <button className="btn-secondary" onClick={() => regenerate(true)} disabled={!!busy}>
              {busy === 'variation' ? <Spinner /> : <Layers className="h-4 w-4" />} New variation
            </button>
          </div>
        )}
      </div>

      {(running || job.status === 'failed' || job.status === 'cancelled') && (
        <ProgressPanel job={job} busy={!!busy}
          onCancel={() => act('cancel', async () => { await api.cancel(job.id); load() })}
          onRetry={() => act('retry', async () => { await api.retry(job.id); toast.success('Retrying…'); load() })} />
      )}

      {family.length > 1 && (
        <div className="mb-4 mt-4 flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted">Versions:</span>
          {family.map((f, i) => (
            <Link key={f.id} to={`/results/${f.id}`}
                  className={`rounded-full border px-2.5 py-0.5 text-xs ${f.id === job.id ? 'border-accent bg-accent-soft text-accent' : 'border-line hover:bg-surface-2'}`}>
              {i === 0 ? 'Original' : f.options.variation ? `Variation ${f.options.variation + 1}` : `Regenerated ${i}`}
              {f.status !== 'completed' && ` · ${f.status}`}
            </Link>
          ))}
        </div>
      )}

      {complete && (
        <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_300px]">
          <div className="min-w-0">
            <div className="mb-3 flex gap-1 border-b border-line" role="tablist">
              {([['side', 'Side by side', Layers], ['diff', 'Changes', GitCompare], ['edit', 'Edit', Pencil]] as const).map(([key, text, Icon]) => (
                <button key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
                        className={`-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm ${tab === key ? 'border-accent font-medium text-ink' : 'border-transparent text-muted hover:text-ink'}`}>
                  <Icon className="h-4 w-4" /> {text}
                </button>
              ))}
            </div>

            {tab === 'side' && (
              <div className="grid gap-4 lg:grid-cols-2">
                <article className="card min-w-0" aria-label="Original">
                  <div className="flex items-center justify-between border-b border-line px-4 py-2 text-xs font-medium uppercase tracking-wide text-muted">
                    Original <span className="normal-case tracking-normal">{fmt(countWords(original))} words</span>
                  </div>
                  <div className="doc max-h-[640px] overflow-auto px-4 py-3 text-[15px] text-muted">{original}</div>
                </article>
                <article className="card min-w-0" aria-label="Generated">
                  <div className="flex items-center justify-between border-b border-line px-4 py-2 text-xs font-medium uppercase tracking-wide text-muted">
                    Generated{job.edited ? ' (edited)' : ''} <span className="normal-case tracking-normal">{fmt(countWords(output))} words</span>
                  </div>
                  <div className="doc max-h-[640px] overflow-auto px-4 py-3 text-[15px]">{output}</div>
                </article>
              </div>
            )}
            {tab === 'diff' && <div className="card p-4"><DiffView before={original} after={output} /></div>}
            {tab === 'edit' && (
              <div className="card">
                <textarea className="doc block min-h-[520px] w-full resize-y bg-transparent px-4 py-3 text-[15px] outline-none"
                          value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Edit generated content" />
                <div className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-2">
                  <span className="text-xs text-muted">{fmt(countWords(draft))} words{dirty && ' · unsaved changes'}</span>
                  <div className="ml-auto flex gap-2">
                    {job.edited && <button className="btn-ghost" onClick={() => saveEdit(null)} disabled={!!busy}><Undo2 className="h-4 w-4" /> Revert to AI output</button>}
                    <button className="btn-primary" onClick={() => saveEdit(draft)} disabled={!dirty || !draft.trim() || !!busy}>
                      {busy === 'save' ? <Spinner /> : <Save className="h-4 w-4" />} Save edits
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>

          <aside className="space-y-4">
            <section className="card p-4">
              <h2 className="mb-3 text-sm font-medium">Comparison</h2>
              <table className="w-full text-sm">
                <thead><tr className="text-xs text-muted"><th className="pb-1 text-left font-normal" /><th className="pb-1 text-right font-normal">Original</th><th className="pb-1 text-right font-normal">Output</th></tr></thead>
                <tbody>
                  {stats.map(([k, a, b, d]) => (
                    <tr key={k}><td className="py-1 text-muted">{k}</td><td className="py-1 text-right tabular-nums">{a}</td>
                      <td className="py-1 text-right tabular-nums">{b} {d && <span className="text-xs text-muted">({d})</span>}</td></tr>
                  ))}
                </tbody>
              </table>
            </section>
            {job.quality && (
              <section className="card p-4">
                <h2 className="mb-3 text-sm font-medium">Quality checks</h2>
                <QualityPanel quality={job.quality} />
              </section>
            )}
            <section className="card p-4 text-sm">
              <h2 className="mb-3 font-medium">Details</h2>
              <dl className="space-y-1.5">
                {[
                  ['Provider', job.provider ? `${job.provider}${job.fallback_used ? ' (fallback)' : ''}` : '—'],
                  ['Model', job.model ?? '—'],
                  ['Strategy', `${STRATEGY_LABEL[job.strategy ?? 'direct']} · ${job.total_chunks} chunk${job.total_chunks === 1 ? '' : 's'}`],
                  ['Tokens', `${fmt(job.usage.input_tokens)} in · ${fmt(job.usage.output_tokens)} out`],
                  ['AI calls', `${fmt(job.usage.ai_calls)}${job.usage.cached_calls ? ` + ${fmt(job.usage.cached_calls)} cached` : ''}`],
                  ['Duration', job.duration_s != null ? `${job.duration_s}s` : '—'],
                  ['Created', formatDate(job.created_at)],
                ].map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-3"><dt className="text-muted">{k}</dt><dd className="truncate text-right" title={v}>{v}</dd></div>
                ))}
              </dl>
              {job.options.custom_instructions && (
                <div className="mt-3 border-t border-line pt-3">
                  <div className="text-xs text-muted">Custom instructions</div>
                  <p className="mt-1 whitespace-pre-wrap text-xs">{job.options.custom_instructions}</p>
                </div>
              )}
              <Link to="/workspace" state={{ text: original, mode: job.mode }} className="btn-secondary mt-4 w-full">Continue editing in workspace</Link>
            </section>
          </aside>
        </div>
      )}
    </div>
  )
}
