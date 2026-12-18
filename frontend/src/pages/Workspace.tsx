import { FileText, Sparkles, Upload, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useDropzone } from 'react-dropzone'
import toast from 'react-hot-toast'
import { useLocation, useNavigate } from 'react-router-dom'
import { Banner, Segmented, Spinner, Toggle } from '../components/ui'
import { api } from '../lib/api'
import { useApp } from '../lib/appContext'
import { getDefaults } from '../lib/prefs'
import { countWords, estimateTokens, fmt, readingTime, STRATEGY_LABEL } from '../lib/text'
import type { Estimate, TransformSettings } from '../lib/types'

const DRAFT_KEY = 'ct.draft'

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
  const mode = catalog?.modes.find((m) => m.key === settings.mode)

  const modes = catalog?.modes ?? []
  const QUICK = 6
  const shownModes = showAllModes ? modes
    : modes.slice(0, QUICK).concat(modes.slice(QUICK).filter((m) => m.key === settings.mode))

  return (
    <div className="grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)] xl:grid-cols-[300px_minmax(0,1fr)_260px]">
      <h1 className="sr-only">Workspace</h1>

      <aside className="card flex flex-col gap-5 p-5 lg:sticky lg:top-[76px] lg:max-h-[calc(100vh-96px)] lg:overflow-y-auto" aria-label="Transformation settings">
        <h2 className="font-display text-base font-semibold">Transformation</h2>
        <div>
          <span className="label" id="mode-label">Mode</span>
          <div role="radiogroup" aria-labelledby="mode-label" className="grid grid-cols-2 gap-1.5">
            {shownModes.map((m) => {
              const active = m.key === settings.mode
              return (
                <button key={m.key} type="button" role="radio" aria-checked={active} title={m.description}
                        onClick={() => set('mode', m.key)}
                        className={`rounded-lg border px-2.5 py-2 text-left text-[13px] leading-snug transition ${active ? 'border-accent bg-accent-soft font-medium text-accent ring-1 ring-accent' : 'border-line bg-surface hover:bg-surface-2'}`}>
                  {m.label}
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
          {mode?.description && <p className="mt-2 text-xs text-muted">{mode.description}</p>}
        </div>
        <div className="grid grid-cols-2 gap-3">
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
          <input className="field mt-2" placeholder="Custom length, e.g. “about 300 words”" maxLength={300}
                 value={settings.custom_length} onChange={(e) => set('custom_length', e.target.value)} aria-label="Custom length instruction" />
        </div>
        <div>
          <span className="label">Preserve</span>
          <Toggle checked={settings.preserve_meaning} onChange={(v) => set('preserve_meaning', v)} label="Original meaning" />
          <Toggle checked={settings.preserve_facts} onChange={(v) => set('preserve_facts', v)} label="Facts and figures" hint="Names, dates, numbers stay exact" />
          <Toggle checked={settings.preserve_terminology} onChange={(v) => set('preserve_terminology', v)} label="Technical terminology" />
        </div>
        <div>
          <label className="label" htmlFor="instructions">Instructions {settings.mode === 'custom' && <span className="text-bad">*</span>}</label>
          <textarea id="instructions" className="field min-h-20 resize-y" maxLength={4000}
                    placeholder={settings.mode === 'custom' ? 'Describe exactly how to transform the text…' : 'Optional, e.g. “Use British spelling”'}
                    value={settings.custom_instructions} onChange={(e) => set('custom_instructions', e.target.value)} />
        </div>
        <div className="sticky -bottom-5 z-10 -mx-5 -mb-5 mt-auto border-t border-line bg-surface px-5 pt-3 pb-5">
          <button className="btn-primary w-full py-3 text-[15px]" onClick={submit} disabled={!!blockedReason || submitting}>
            {submitting ? <Spinner /> : <Sparkles className="h-4 w-4" />} {submitting ? 'Starting…' : 'Generate'}
          </button>
          {blockedReason && text.trim() && <p className="mt-2 text-center text-xs text-muted">{blockedReason}</p>}
        </div>
      </aside>

      <section className="flex min-w-0 flex-col gap-3" aria-label="Input">
        <div className="flex flex-wrap items-center gap-2">
          <button className="btn-secondary py-1.5" onClick={open} disabled={!!uploading}>
            {uploading ? <Spinner /> : <Upload className="h-4 w-4" />} {uploading ? `Extracting ${uploading}…` : 'Upload TXT, PDF or DOCX'}
          </button>
          {sourceName && <span className="chip"><FileText className="h-3 w-3" /> {sourceName}</span>}
          <span className="hidden text-xs text-muted sm:inline">or drag a file onto the editor</span>
          {text && <button className="btn-ghost ml-auto py-1.5" onClick={clearInput}><X className="h-4 w-4" /> Clear</button>}
        </div>
        <div {...getRootProps()} className={`card relative flex flex-1 flex-col overflow-hidden ${isDragActive ? 'ring-2 ring-accent' : ''}`}>
          <input {...getInputProps()} aria-label="Upload document" />
          <div className="flex items-center justify-between border-b border-line px-5 py-2.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
            Source
            <span className="normal-case tracking-normal">{fmt(words)} words</span>
          </div>
          <textarea value={text} onChange={(e) => setText(e.target.value)} aria-label="Content to transform"
                    placeholder="Paste or type your content here. Extracted document text also appears here so you can review and edit it before transforming."
                    className="doc block min-h-[420px] w-full flex-1 resize-y bg-transparent px-5 py-4 text-[15px] outline-none lg:min-h-[calc(100vh-230px)]" />
          {isDragActive && (
            <div className="absolute inset-0 flex items-center justify-center bg-accent-soft/90 text-sm font-medium text-accent">
              Drop to extract text
            </div>
          )}
          <div className="flex flex-wrap gap-x-4 gap-y-1 border-t border-line px-5 py-2 text-xs text-muted xl:hidden" aria-live="polite">
            <span><strong className="text-ink">{fmt(words)}</strong> words</span>
            <span>{fmt(text.length)} characters</span>
            <span>~{fmt(tokens)} tokens</span>
            <span>{readingTime(words)} read</span>
          </div>
        </div>
        {(uploadWarnings.length > 0 || (estimate?.warnings.length ?? 0) > 0) && (
          <div className="space-y-2">
            {uploadWarnings.map((w) => <Banner key={w} tone="warn">{w}</Banner>)}
            {estimate?.warnings.map((w) => <Banner key={w} tone={estimate.over_capacity ? 'error' : 'info'}>{w}</Banner>)}
          </div>
        )}
      </section>

      <aside className="hidden flex-col gap-4 xl:flex" aria-label="Inspector">
        <section className="card p-4">
          <h2 className="label">Input</h2>
          <div className="grid grid-cols-2 gap-2" aria-live="polite">
            {([['Words', fmt(words)], ['Characters', fmt(text.length)], ['Tokens (est.)', `~${fmt(tokens)}`], ['Read time', readingTime(words)]] as const).map(([k, v]) => (
              <div key={k} className="rounded-lg bg-surface-2 p-2.5">
                <div className="text-[11px] text-muted">{k}</div>
                <div className="font-display text-lg font-semibold tabular-nums">{v}</div>
              </div>
            ))}
          </div>
        </section>
        <section className="card p-4 text-sm">
          <h2 className="label flex items-center gap-2">Processing plan {estimating && <Spinner className="h-3 w-3" />}</h2>
          {estimate ? (
            <dl className="space-y-2">
              <div className="flex justify-between gap-2"><dt className="text-muted">Size</dt><dd className="text-right">{estimate.size_class.label}</dd></div>
              <div className="flex justify-between gap-2"><dt className="text-muted">Strategy</dt><dd className="text-right">{STRATEGY_LABEL[estimate.strategy]}</dd></div>
              <div className="flex justify-between gap-2"><dt className="text-muted">Chunks</dt><dd className="tabular-nums">{estimate.chunk_count}</dd></div>
              <div className="flex justify-between gap-2"><dt className="text-muted">AI calls</dt><dd className="tabular-nums">~{estimate.estimated_ai_calls}</dd></div>
              {estimate.estimated_cost_usd != null && (
                <div className="flex justify-between gap-2"><dt className="text-muted">Est. cost</dt><dd className="tabular-nums">${estimate.estimated_cost_usd}</dd></div>
              )}
            </dl>
          ) : <p className="text-xs text-muted">Add text to see how it will be processed.</p>}
          {estimate && estimate.chunk_count > 1 && (
            <p className="mt-3 border-t border-line pt-3 text-xs text-muted">
              Large document: chunks of up to ~{fmt(estimate.chunk_target_tokens)} tokens, {estimate.concurrency} at a time. Progress is saved per chunk.
            </p>
          )}
        </section>
        {health && (
          <section className="card p-4 text-xs text-muted">
            <h2 className="label">Limits</h2>
            TXT, PDF and DOCX up to {health.config.limits.max_upload_mb} MB, and up to {fmt(health.config.limits.max_input_words)} words per run.
          </section>
        )}
      </aside>
    </div>
  )
}
