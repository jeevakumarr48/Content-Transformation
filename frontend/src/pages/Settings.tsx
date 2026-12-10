import { CheckCircle2, Monitor, Moon, PlugZap, Sun, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import toast from 'react-hot-toast'
import { Link } from 'react-router-dom'
import { Banner, ConfirmModal, PageHeader, Segmented, Spinner, Toggle } from '../components/ui'
import { api, resetClientId } from '../lib/api'
import { useApp } from '../lib/appContext'
import { getDefaults, saveDefaults, useTheme, type Theme } from '../lib/prefs'
import { fmt } from '../lib/text'
import type { TransformSettings, Usage } from '../lib/types'

type CheckResult = { provider: string; model: string; ok: boolean; error?: string; latency_ms: number }

export default function SettingsPage() {
  const { health, healthError, catalog, refreshHealth } = useApp()
  const [theme, setTheme] = useTheme()
  const [defaults, setDefaults] = useState<TransformSettings>(getDefaults)
  const [usage, setUsage] = useState<Usage | null>(null)
  const [checking, setChecking] = useState(false)
  const [checks, setChecks] = useState<CheckResult[] | null>(null)
  const [confirmReset, setConfirmReset] = useState(false)

  useEffect(() => { api.usage().then(setUsage).catch(() => setUsage(null)) }, [])

  const update = <K extends keyof TransformSettings>(key: K, value: TransformSettings[K]) => {
    const next = { ...defaults, [key]: value }
    setDefaults(next)
    saveDefaults(next)
    toast.success('Default saved', { id: 'defaults' })
  }

  const runCheck = async () => {
    setChecking(true)
    try {
      setChecks((await api.checkProviders()).results)
      await refreshHealth()
    } catch (e) { toast.error((e as Error).message) } finally { setChecking(false) }
  }

  const limits = health?.config.limits
  return (
    <div className="max-w-4xl">
      <PageHeader title="Settings" subtitle="Preferences are stored in this browser. AI credentials live only on the server." />

      <div className="space-y-6">
        <section className="card p-5">
          <h2 className="mb-4 font-medium">Appearance</h2>
          <div className="max-w-sm">
            <Segmented<Theme> label="Theme" value={theme} onChange={setTheme} options={[
              { key: 'light', label: 'Light' }, { key: 'dark', label: 'Dark' }, { key: 'system', label: 'System' }]} />
          </div>
          <div className="mt-2 flex gap-3 text-xs text-muted"><Sun className="h-3.5 w-3.5" /><Moon className="h-3.5 w-3.5" /><Monitor className="h-3.5 w-3.5" /> System follows your operating system setting.</div>
        </section>

        <section className="card p-5">
          <h2 className="mb-4 font-medium">Default transformation settings</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            {([['mode', 'Mode', catalog?.modes], ['tone', 'Tone', catalog?.tones], ['output_format', 'Format', catalog?.formats]] as const).map(([key, text, opts]) => (
              <div key={key}>
                <label className="label" htmlFor={`d-${key}`}>{text}</label>
                <select id={`d-${key}`} className="field" value={defaults[key]} onChange={(e) => update(key, e.target.value)}>
                  {(opts ?? []).map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
                </select>
              </div>
            ))}
            <div>
              <span className="label">Length</span>
              <Segmented label="Default length" value={defaults.length} onChange={(v) => update('length', v)}
                         options={[{ key: 'short', label: 'Short' }, { key: 'medium', label: 'Medium' }, { key: 'detailed', label: 'Detailed' }]} />
            </div>
          </div>
          <div className="mt-3 grid sm:grid-cols-3">
            <Toggle checked={defaults.preserve_meaning} onChange={(v) => update('preserve_meaning', v)} label="Preserve meaning" />
            <Toggle checked={defaults.preserve_facts} onChange={(v) => update('preserve_facts', v)} label="Preserve facts" />
            <Toggle checked={defaults.preserve_terminology} onChange={(v) => update('preserve_terminology', v)} label="Preserve terminology" />
          </div>
        </section>

        <section className="card p-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-medium">AI providers and connectivity</h2>
            <button className="btn-secondary" onClick={runCheck} disabled={checking || !health?.ai_ready}>
              {checking ? <Spinner /> : <PlugZap className="h-4 w-4" />} Test connection
            </button>
          </div>
          {healthError && <Banner tone="error">Backend unreachable: {healthError}</Banner>}
          {health && (
            <>
              <div className="mb-3 text-sm">
                Backend <strong>{health.status}</strong> · version {health.version} · database {health.database} · environment {health.config.environment}
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead><tr className="border-b border-line text-left text-xs text-muted">
                    <th className="py-2 font-normal">Provider</th><th className="py-2 font-normal">Model</th><th className="py-2 font-normal">API key</th><th className="py-2 font-normal">Role</th><th className="py-2 font-normal">Last test</th>
                  </tr></thead>
                  <tbody>
                    {health.config.providers.map((p) => {
                      const result = checks?.find((c) => c.provider === p.name)
                      return (
                        <tr key={p.name} className="border-b border-line last:border-0">
                          <td className="py-2 font-medium capitalize">{p.name}</td>
                          <td className="py-2 font-mono text-xs">{p.model}</td>
                          <td className="py-2">{p.configured ? <span className="text-ok">Configured</span> : <span className="text-muted">Not set</span>}</td>
                          <td className="py-2 text-muted">{p.primary ? 'Primary' : p.in_fallback_chain ? 'Fallback' : '—'}</td>
                          <td className="py-2">
                            {result ? (result.ok
                              ? <span className="inline-flex items-center gap-1 text-ok"><CheckCircle2 className="h-4 w-4" /> {result.latency_ms} ms</span>
                              : <span className="inline-flex items-center gap-1 text-bad" title={result.error}><XCircle className="h-4 w-4" /> Failed</span>)
                              : <span className="text-muted">—</span>}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
              {checks?.filter((c) => !c.ok).map((c) => <div key={c.provider} className="mt-2"><Banner tone="error">{c.error}</Banner></div>)}
              <p className="mt-3 text-xs text-muted">
                Keys are set with OPENAI_API_KEY and GEMINI_API_KEY on the server and are never sent to the browser.
                Fallback is {health.config.fallback_enabled ? 'on' : 'off'}. “Test connection” makes one tiny real request per provider.
              </p>
              {health.config.warnings.map((w) => <div key={w} className="mt-2"><Banner tone="warn">{w}</Banner></div>)}
            </>
          )}
        </section>

        {limits && (
          <section className="card p-5">
            <h2 className="mb-4 font-medium">Processing limits</h2>
            <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-3">
              {[
                ['Max words per run', fmt(limits.max_input_words)], ['Max upload size', `${limits.max_upload_mb} MB`],
                ['Max chunks per run', fmt(limits.max_chunks_per_job)], ['Target chunk size', `${fmt(limits.chunk_target_tokens)} tokens`],
                ['Model context window', `${fmt(limits.context_window_tokens)} tokens`], ['Max output per call', `${fmt(limits.max_output_tokens)} tokens`],
                ['Parallel AI calls', fmt(limits.max_concurrency)], ['Request timeout', `${limits.request_timeout_s}s`], ['Retries per call', fmt(limits.max_retries)],
              ].map(([k, v]) => <div key={k}><dt className="text-xs text-muted">{k}</dt><dd className="font-medium tabular-nums">{v}</dd></div>)}
            </dl>
          </section>
        )}

        <section className="card p-5">
          <h2 className="mb-4 font-medium">Usage</h2>
          {usage ? (
            <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-4">
              {[
                ['Transformations', fmt(usage.transformations)], ['Input words', fmt(usage.input_words)], ['Output words', fmt(usage.output_words)],
                ['Chunks processed', fmt(usage.chunks)], ['Input tokens', fmt(usage.input_tokens)], ['Output tokens', fmt(usage.output_tokens)],
                ['AI calls', fmt(usage.ai_calls)], ['Cache hits', fmt(usage.cached_calls)],
              ].map(([k, v]) => <div key={k}><dt className="text-xs text-muted">{k}</dt><dd className="font-medium tabular-nums">{v}</dd></div>)}
            </dl>
          ) : <Spinner />}
          {usage && usage.estimated_cost_usd != null && <p className="mt-3 text-xs text-muted">Estimated cost: ${usage.estimated_cost_usd} (from server-configured prices).</p>}
          <p className="mt-3 text-xs text-muted">Token counts are those reported by the AI provider.</p>
        </section>

        <section className="card p-5">
          <h2 className="mb-2 font-medium">Privacy</h2>
          <p className="text-sm text-muted">
            History is linked to an anonymous ID stored in this browser, not to an account. Anyone using this browser can see it,
            and clearing site data removes access to it.
          </p>
          <button className="btn-danger mt-3" onClick={() => setConfirmReset(true)}>Start fresh with a new browser ID</button>
          <p className="mt-4 text-xs text-muted">
            The earlier template-based TransformIQ studio is still available at <Link to="/legacy" className="underline">/legacy</Link>. Its outputs are rule-based, not AI-generated.
          </p>
        </section>
      </div>

      <ConfirmModal open={confirmReset} title="Use a new browser ID?" confirmLabel="Reset ID" onClose={() => setConfirmReset(false)}
        body="Your existing history stays on the server but will no longer be visible in this browser."
        onConfirm={() => { resetClientId(); setConfirmReset(false); toast.success('New browser ID created'); setUsage(null); api.usage().then(setUsage).catch(() => {}) }} />
    </div>
  )
}
