import { vi } from 'vitest'
import type { Catalog, Health, Job, Usage } from '../lib/types'

export const catalog: Catalog = {
  modes: [{ key: 'paraphrase', label: 'Paraphrasing', description: 'Reword', strategy: 'per_chunk' },
          { key: 'summarize', label: 'Summarization', description: 'Condense', strategy: 'map_reduce' },
          { key: 'custom', label: 'Custom transformation', description: 'Your rules', strategy: 'per_chunk' }],
  tones: [{ key: 'neutral', label: 'Neutral' }, { key: 'formal', label: 'Formal' }],
  formats: [{ key: 'auto', label: 'Auto (best for mode)' }, { key: 'bullets', label: 'Bullet points' }],
  lengths: [{ key: 'short', label: 'Short' }, { key: 'medium', label: 'Medium' }, { key: 'detailed', label: 'Detailed' }],
}

export const health: Health = {
  status: 'ok', version: '2.0.0', database: 'ok', ai_ready: true, provider_order: ['openai', 'gemini'], active_jobs: 0,
  config: {
    environment: 'production', primary_provider: 'openai', fallback_enabled: true, mock_provider_active: false, pricing_configured: false,
    providers: [{ name: 'openai', configured: true, model: 'gpt-x', primary: true, in_fallback_chain: true },
                { name: 'gemini', configured: true, model: 'gemini-x', primary: false, in_fallback_chain: true }],
    limits: { max_input_words: 250000, max_upload_mb: 25, max_chunks_per_job: 600, context_window_tokens: 128000,
              max_output_tokens: 16000, chunk_target_tokens: 2000, max_concurrency: 3, request_timeout_s: 90, max_retries: 3 },
    warnings: [],
  },
}

export const usage: Usage = {
  transformations: 4, input_words: 12345, output_words: 6789, input_tokens: 20000, output_tokens: 9000, ai_calls: 12,
  cached_calls: 2, chunks: 9, by_status: { completed: 3, failed: 1 }, by_mode: {}, by_provider: {}, estimated_cost_usd: null,
}

export function job(overrides: Partial<Job> = {}): Job {
  return {
    id: 'job-1', status: 'completed', stage: 'completed', mode: 'paraphrase', mode_label: 'Paraphrasing', tone: 'neutral',
    output_format: 'auto', length: 'medium',
    options: { mode: 'paraphrase', tone: 'neutral', output_format: 'auto', length: 'medium', custom_length: '', custom_instructions: '',
               preserve_meaning: true, preserve_facts: true, preserve_terminology: true, variation: 0 },
    source_name: 'notes.txt', parent_id: null, strategy: 'direct', provider: 'openai', model: 'gpt-x', fallback_used: false,
    input_words: 4, input_chars: 22, estimated_tokens: 8, output_words: 5, total_chunks: 1, completed_chunks: 1, failed_chunks: 0,
    processed_words: 4, remaining_words: 0, usage: { input_tokens: 50, output_tokens: 20, ai_calls: 1, cached_calls: 0 },
    warnings: [], error: null, created_at: '2026-12-10T07:00:00Z', updated_at: '2026-12-10T07:00:05Z',
    completed_at: '2026-12-10T07:00:05Z', duration_s: 5, edited: false,
    original_text: 'The cat sat down.', generated_text: 'A cat took a seat.', edited_text: null,
    quality: { method: 'heuristic', disclaimer: 'Rule-based checks.', summary: { pass: 1, warn: 0, fail: 0, info: 0 },
               checks: [{ id: 'completeness', label: 'Completeness', status: 'pass', detail: 'All 1 chunk processed.' }] },
    chunks: [], original_preview: 'The cat sat down.', output_preview: 'A cat took a seat.',
    ...overrides,
  }
}

type Handler = (url: string, init?: RequestInit) => unknown

/** Install a fetch mock routing by "METHOD /path" prefix. */
export function mockApi(routes: Record<string, Handler | unknown>) {
  const calls: { method: string; path: string; body?: unknown }[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method || 'GET').toUpperCase()
    const path = url.replace(/^.*?\/api/, '')
    calls.push({ method, path, body: init?.body && typeof init.body === 'string' ? JSON.parse(init.body) : undefined })
    const key = Object.keys(routes).sort((a, b) => b.length - a.length).find((k) => `${method} ${path}`.startsWith(k))
    if (!key) return new Response(JSON.stringify({ detail: `unmocked ${method} ${path}` }), { status: 404 })
    const value = routes[key]
    const data = typeof value === 'function' ? (value as Handler)(url, init) : value
    if (data instanceof Response) return data
    return new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', fetchMock)
  return { fetchMock, calls }
}

export const baseRoutes = {
  'GET /health': health,
  'GET /catalog': catalog,
  'GET /usage': usage,
}
