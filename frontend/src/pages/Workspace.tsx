import { FileText, Sparkles, Upload, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useDropzone } from 'react-dropzone'
import toast from 'react-hot-toast'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { ConnectionDot } from '../components/Layout'
import { Banner, Segmented, Spinner } from '../components/ui'
import { api } from '../lib/api'
import { useApp } from '../lib/appContext'
import { getDefaults } from '../lib/prefs'
import { countWords, estimateTokens, fmt, readingTime, STRATEGY_LABEL, timeAgo } from '../lib/text'
import type { Estimate, Job, TransformSettings } from '../lib/types'

const DRAFT_KEY = 'ct.draft'

const SHORT_MODE: Record<string, string> = {
  paraphrase: 'Paraphrase', summarize: 'Summarize', expand: 'Expand', simplify: 'Simplify', grammar: 'Grammar fix',
  professional: 'Professional', academic: 'Academic', blog: 'Blog post', email: 'Email', social: 'Social post',
  article: 'Article', technical: 'Tech docs', bullets: 'Bullet points', notes: 'Study notes', custom: 'Custom',
}

interface Draft { text: string; sourceName: string | null; settings: TransformSettings; uploadWarnings: string[] }

function loadDraft(): Draft {
  try {
    const d = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null')
    if (d && typeof d.text === 'string') return { uploadWarnings: [], ...d, settings: { ...getDefaults(), ...d.settings } }
  } catch { /* ignore corrupt draft */ }
  return { text: '', sourceName: null, settings: getDefaults(), uploadWarnings: [] }
}

const ACCEPT = {
  'text/plain': ['.txt'],
  'application/pdf': ['.pdf'],
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
}

export default function Workspace() {
  const { catalog, health } = useApp()
  const location = useLocation()
  const navigate = useNavigate()
  const initial = useMemo(() => {
    const d = loadDraft()
    const st = (location.state || {}) as { text?: string; mode?: string }
    if (st.text) { d.text = st.text; d.sourceName = null; d.uploadWarnings = [] }
    if (st.mode) d.settings = { ...d.settings, mode: st.mode }
    return d
  }, [location.state])
  const [text, setText] = useState(initial.text)
  const [sourceName, setSourceName] = useState<string | null>(initial.sourceName)
  const [settings, setSettings] = useState<TransformSettings>(initial.settings)
  const [uploadWarnings, setUploadWarnings] = useState<string[]>(initial.uploadWarnings)
  const [uploading, setUploading] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [estimate, setEstimate] = useState<Estimate | null>(null)
  const [estimating, setEstimating] = useState(false)
  const submitLock = useRef(false)
  const [showAllModes, setShowAllModes] = useState(false)
  const [recent, setRecent] = useState<Job[] | null>(null)
  useEffect(() => {
    api.history({ limit: 4 }).then((r) => setRecent(r.items)).catch(() => setRecent([]))
  }, [])

  const set = <K extends keyof TransformSettings>(key: K, value: TransformSettings[K]) => setSettings((s) => ({ ...s, [key]: value }))

  useEffect(() => {
    sessionStorage.setItem(DRAFT_KEY, JSON.stringify({ text, sourceName, settings, uploadWarnings }))
  }, [text, sourceName, settings, uploadWarnings])

  // Server-side plan (chunks, strategy, capacity) — debounced.
  useEffect(() => {
    if (!text.trim()) { setEstimate(null); return }
    const ctrl = new AbortController()
    const timer = window.setTimeout(async () => {
      setEstimating(true)
      try {
        setEstimate(await api.estimate({ text, mode: settings.mode, tone: settings.tone, output_format: settings.output_format,
          length: settings.length, custom_instructions: settings.custom_instructions }, ctrl.signal))
      } catch { /* estimate is advisory; ignore failures and aborted requests */ }
      finally { if (!ctrl.signal.aborted) setEstimating(false) }
    }, 600)
    return () => { ctrl.abort(); window.clearTimeout(timer) }
  }, [text, settings.mode, settings.tone, settings.output_format, settings.length, settings.custom_instructions])

  const onDrop = async (files: File[], rejected: { file: File; errors: readonly { message: string }[] }[]) => {
    if (rejected.length) {
      toast.error(`${rejected[0].file.name}: only .txt, .pdf and .docx files are supported.`)
      return
    }
    const file = files[0]
    if (!file) return
    const limitMb = health?.config.limits.max_upload_mb ?? 25
    if (file.size > limitMb * 1024 * 1024) {
      toast.error(`${file.name} is larger than the ${limitMb} MB limit.`)
      return
    }
    setUploading(file.name)
    try {
      const result = await api.upload(file)
      setText(result.text)
      setSourceName(result.filename)
      setUploadWarnings(result.warnings)
      toast.success(`Extracted ${fmt(result.stats.words)} words from ${result.filename}${result.pages ? ` (${result.pages} pages)` : ''}. Review and edit below.`)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setUploading(null)
    }
  }

  const { getRootProps, getInputProps, isDragActive, open } = useDropzone({
    onDrop, accept: ACCEPT, multiple: false, noClick: true, noKeyboard: true,
  })

  const words = countWords(text)
  const tokens = estimateTokens(text)
  const aiReady = health?.ai_ready ?? false
  const customMissing = settings.mode === 'custom' && !settings.custom_instructions.trim()
  const blockedReason = !text.trim() ? 'Add some text or upload a document.'
    : customMissing ? 'Custom transformation needs instructions.'
    : estimate?.over_capacity ? 'Input exceeds the server capacity.'
    : health && !aiReady ? 'No AI provider is configured on the server.' : null

  const submit = async () => {
    if (submitLock.current || blockedReason) return
    submitLock.current = true
    setSubmitting(true)
    try {
      const job = await api.transform({ ...settings, text, source_name: sourceName })
      if (job.duplicate) toast('This exact transformation is already running. Opening it.', { icon: 'ℹ️' })
      navigate(`/results/${job.id}`)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      submitLock.current = false
      setSubmitting(false)
    }
  }

  const clearInput = () => { setText(''); setSourceName(null); setUploadWarnings([]) }

  const modes = catalog?.modes ?? []
  const QUICK = 6
  const shownModes = showAllModes ? modes
    : modes.slice(0, QUICK).concat(modes.slice(QUICK).filter((m) => m.key === settings.mode))
  const checks: [keyof TransformSettings, string][] = [
    ['preserve_meaning', 'Preserve meaning'], ['preserve_facts', 'Keep facts and figures'], ['preserve_terminology', 'Keep technical terms'],
  ]

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <h1 className="sr-only">Workspace</h1>

      <aside className="flex shrink-0 flex-col gap-5 border-b border-line bg-surface p-5 lg:w-[300px] lg:overflow-y-auto lg:border-b-0 lg:border-r" aria-label="Transformation settings">
        <h2 className="font-display text-base font-semibold">Transformation</h2>
        <div>
          <span className="label" id="mode-label">Mode</span>
          <div role="radiogroup" aria-labelledby="mode-label" className="grid grid-cols-2 gap-1.5">
            {shownModes.map((m) => {
              const active = m.key === settings.mode
              return (
                <button key={m.key} type="button" role="radio" aria-checked={active} title={m.description}
                        onClick={() => set('mode', m.key)}
                        className={`truncate rounded-lg border px-2.5 py-2 text-left text-[13px] transition ${active ? 'border-accent bg-accent-soft font-medium text-accent ring-1 ring-accent' : 'border-line bg-surface hover:bg-surface-2'}`}>
                  {SHORT_MODE[m.key] ?? m.label}
                </button>
              )
            })}
          </div>
          {modes.length > QUICK && (
            <button type="button" className="mt-2 text-xs font-medium text-accent hover:underline" onClick={() => setShowAllModes(!showAllModes)}
                    aria-expanded={showAllModes}>
              {showAllModes ? 'Show fewer modes' : `All ${modes.length} modes`}
            </button>
          )}
        </div>
        <div className="grid grid-cols-2 gap-2.5">
          <div>
            <label className="label" htmlFor="tone">Tone</label>
            <select id="tone" className="field" value={settings.tone} onChange={(e) => set('tone', e.target.value)}>
              {(catalog?.tones ?? []).map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="format">Format</label>
            <select id="format" className="field" value={settings.output_format} onChange={(e) => set('output_format', e.target.value)}>
              {(catalog?.formats ?? []).map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
            </select>
          </div>
        </div>
        <div>
          <span className="label">Length</span>
          <Segmented label="Output length" value={settings.length} onChange={(v) => set('length', v)}
                     options={[{ key: 'short', label: 'Short' }, { key: 'medium', label: 'Medium' }, { key: 'detailed', label: 'Detailed' }]} />
        </div>
        <div className="flex flex-col gap-2.5">
          {checks.map(([key, text]) => (
            <label key={key} className="flex cursor-pointer items-center gap-2.5 text-[13px]">
              <input type="checkbox" className="h-4 w-4 cursor-pointer accent-[var(--accent)]" checked={settings[key] as boolean}
                     onChange={(e) => set(key, e.target.checked as never)} />
              {text}
            </label>
          ))}
        </div>
        <div>
          <label className="label" htmlFor="instructions">Instructions {settings.mode === 'custom' && <span className="text-bad">*</span>}</label>
          <textarea id="instructions" className="field h-[70px] resize-y" maxLength={4000}
                    placeholder={settings.mode === 'custom' ? 'Describe exactly how to transform the text…' : 'Optional, e.g. use British spelling'}
                    value={settings.custom_instructions} onChange={(e) => set('custom_instructions', e.target.value)} />
          <input className="field mt-2" placeholder="Custom length, e.g. about 300 words" maxLength={300}
                 value={settings.custom_length} onChange={(e) => set('custom_length', e.target.value)} aria-label="Custom length instruction" />
        </div>
        <div className="mt-auto">
          <button className="btn-primary w-full rounded-[10px] py-3 text-sm" onClick={submit} disabled={!!blockedReason || submitting}>
            {submitting ? <Spinner /> : <Sparkles className="h-4 w-4" />} {submitting ? 'Starting…' : 'Transform'}
          </button>
          {blockedReason && text.trim() && <p className="mt-2 text-center text-xs text-muted">{blockedReason}</p>}
        </div>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col gap-3 p-4" aria-label="Input">
        <div className="flex flex-wrap items-center gap-2">
          <button className="btn-secondary py-1.5" onClick={open} disabled={!!uploading}>
            {uploading ? <Spinner /> : <Upload className="h-4 w-4" />} {uploading ? `Extracting ${uploading}…` : 'Upload TXT, PDF or DOCX'}
          </button>
          {sourceName && <span className="chip"><FileText className="h-3 w-3" /> {sourceName}</span>}
          <span className="hidden text-xs text-muted sm:inline">or drag a file onto the source</span>
          {text && <button className="btn-ghost ml-auto py-1.5" onClick={clearInput}><X className="h-4 w-4" /> Clear</button>}
        </div>
        {(uploadWarnings.length > 0 || (estimate?.warnings.length ?? 0) > 0) && (
          <div className="space-y-2">
            {uploadWarnings.map((w) => <Banner key={w} tone="warn">{w}</Banner>)}
            {estimate?.warnings.map((w) => <Banner key={w} tone={estimate.over_capacity ? 'error' : 'info'}>{w}</Banner>)}
          </div>
        )}
        <div className="grid min-h-0 flex-1 gap-3 md:grid-cols-2">
          <div {...getRootProps()} className={`card relative flex min-h-[420px] flex-col overflow-hidden ${isDragActive ? 'ring-2 ring-accent' : ''}`}>
            <input {...getInputProps()} aria-label="Upload document" />
            <div className="flex items-center justify-between px-5 pt-4 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
              Source · {fmt(words)} words
              {estimating && <Spinner className="h-3 w-3" />}
            </div>
            <textarea value={text} onChange={(e) => setText(e.target.value)} aria-label="Content to transform"
                      placeholder="Paste or type your content here, or upload a document. You can edit extracted text before transforming."
                      className="doc block w-full flex-1 resize-none bg-transparent px-5 py-3 text-sm leading-7 text-ink outline-none" />
            {isDragActive && (
              <div className="absolute inset-0 flex items-center justify-center bg-accent-soft/90 text-sm font-medium text-accent">
                Drop to extract text
              </div>
            )}
          </div>
          <div className="card flex min-h-[200px] flex-col">
            <div className="px-5 pt-4 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">Output</div>
            <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center text-sm text-muted">
              <Sparkles className="h-5 w-5" aria-hidden="true" />
              <p>The transformed text appears here, side by side with the source, after you press Transform.</p>
            </div>
          </div>
        </div>
      </section>

      <aside className="flex shrink-0 flex-col gap-6 border-t border-line bg-surface p-5 lg:w-[260px] lg:overflow-y-auto lg:border-l lg:border-t-0" aria-label="Inspector">
        <section>
          <h2 className="label">Stats</h2>
          <div className="grid grid-cols-2 gap-2" aria-live="polite">
            {([['Words', fmt(words)], ['Read time', readingTime(words)], ['Characters', fmt(text.length)], ['Tokens', `~${fmt(tokens)}`]] as const).map(([k, v]) => (
              <div key={k} className="rounded-lg bg-surface-2 p-2.5">
                <div className="text-[11px] text-muted">{k}</div>
                <div className="font-display text-lg font-semibold tabular-nums">{v}</div>
              </div>
            ))}
          </div>
          {estimate && (
            <p className="mt-2 text-xs text-muted">
              {estimate.size_class.label} · {estimate.chunk_count} chunk{estimate.chunk_count === 1 ? '' : 's'} · {STRATEGY_LABEL[estimate.strategy]}
              {estimate.estimated_cost_usd != null && ` · ≈ $${estimate.estimated_cost_usd}`}
            </p>
          )}
        </section>
        <section className="text-[13px]">
          <h2 className="label">Quality checks</h2>
          <ul className="flex flex-col gap-2">
            {['Meaning', 'Figures kept', 'Length', 'Structure'].map((c) => (
              <li key={c} className="flex justify-between"><span>{c}</span><span className="text-muted">After run</span></li>
            ))}
          </ul>
        </section>
        <section className="text-[13px]">
          <h2 className="label">Versions</h2>
          {recent === null ? <Spinner /> : recent.length === 0 ? (
            <p className="text-xs text-muted">Your transformations will be listed here.</p>
          ) : (
            <ul className="flex flex-col gap-1">
              {recent.map((j, i) => (
                <li key={j.id}>
                  <Link to={`/results/${j.id}`} className={`block truncate rounded-lg px-2.5 py-2 ${i === 0 ? 'bg-accent-soft text-accent' : 'hover:bg-surface-2'}`}>
                    {j.mode_label} · {j.length} · {timeAgo(j.created_at)}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
        <div className="mt-auto"><ConnectionDot /></div>
      </aside>
    </div>
  )
}
