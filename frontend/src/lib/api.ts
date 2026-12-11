import type { Catalog, Estimate, Health, Job, TransformSettings, UploadResult, Usage } from './types'

const BASE = ((import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '').replace(/\/$/, '') + '/api'
const CLIENT_KEY = 'ct.clientId'

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

function randomId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID()
  return Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join('')
}

/** Anonymous id that scopes this browser's history on the server. Not an auth token. */
export function clientId(): string {
  let id = localStorage.getItem(CLIENT_KEY)
  if (!id || !/^[A-Za-z0-9-]{16,64}$/.test(id)) {
    id = randomId()
    localStorage.setItem(CLIENT_KEY, id)
  }
  return id
}

export function resetClientId(): void {
  localStorage.setItem(CLIENT_KEY, randomId())
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { 'X-Client-Id': clientId(), ...(init.headers as Record<string, string>) }
  if (init.body && !(init.body instanceof FormData)) headers['Content-Type'] = 'application/json'
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, { ...init, headers })
  } catch {
    throw new ApiError('Cannot reach the server. Check your connection or that the backend is running.', 0)
  }
  if (!response.ok) {
    let message = `Request failed (HTTP ${response.status})`
    try {
      const data = await response.json()
      if (typeof data.detail === 'string') message = data.detail
    } catch { /* non-JSON error body */ }
    if (response.status === 429) {
      const retry = response.headers.get('Retry-After')
      if (retry && !message.includes('seconds')) message += ` Try again in ${retry}s.`
    }
    throw new ApiError(message, response.status)
  }
  return response.json() as Promise<T>
}

export type TransformBody = Omit<TransformSettings, 'variation'> & { text: string; source_name?: string | null }

export const api = {
  health: () => request<Health>('/health'),
  catalog: () => request<Catalog>('/catalog'),
  checkProviders: () => request<{ results: { provider: string; model: string; ok: boolean; error?: string; latency_ms: number }[] }>('/providers/check', { method: 'POST' }),
  estimate: (body: Partial<TransformBody> & { text: string }, signal?: AbortSignal) =>
    request<Estimate>('/estimate', { method: 'POST', body: JSON.stringify(body), signal }),
  upload: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<UploadResult>('/upload', { method: 'POST', body: form })
  },
  transform: (body: TransformBody) => request<Job>('/transform', { method: 'POST', body: JSON.stringify(body) }),
  job: (id: string) => request<Job>(`/jobs/${id}`),
  /** Serverless hosts: process the job for a while inside this request. Returns at once on a long-running server. */
  work: (id: string) => request<Job & { runner: 'background' | 'request'; work: string }>(`/jobs/${id}/work`, { method: 'POST' }),
  retry: (id: string) => request<{ id: string }>(`/jobs/${id}/retry`, { method: 'POST' }),
  cancel: (id: string) => request<{ id: string }>(`/jobs/${id}/cancel`, { method: 'POST' }),
  history: (params: { limit?: number; offset?: number; mode?: string; q?: string; root?: string } = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== '') qs.set(k, String(v)) })
    return request<{ items: Job[]; total: number }>(`/history?${qs}`)
  },
  historyItem: (id: string) => request<Job>(`/history/${id}`),
  saveEdit: (id: string, edited_text: string | null) =>
    request<Job>(`/history/${id}`, { method: 'PATCH', body: JSON.stringify({ edited_text }) }),
  regenerate: (id: string, variation: boolean) =>
    request<Job>(`/history/${id}/regenerate`, { method: 'POST', body: JSON.stringify({ variation }) }),
  deleteItem: (id: string) => request<{ deleted: string }>(`/history/${id}`, { method: 'DELETE' }),
  clearHistory: () => request<{ deleted: number }>('/history', { method: 'DELETE' }),
  usage: () => request<Usage>('/usage'),
  async exportFile(body: { format: 'txt' | 'pdf' | 'docx'; job_id?: string; content?: string; filename?: string; which?: 'output' | 'original' }) {
    let response: Response
    try {
      response = await fetch(`${BASE}/export`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Client-Id': clientId() },
        body: JSON.stringify(body),
      })
    } catch {
      throw new ApiError('Cannot reach the server to export.', 0)
    }
    if (!response.ok) {
      const data = await response.json().catch(() => ({}))
      throw new ApiError(data.detail || 'Export failed.', response.status)
    }
    const blob = await response.blob()
    const disposition = response.headers.get('Content-Disposition') || ''
    const name = /filename="([^"]+)"/.exec(disposition)?.[1] || `transformation.${body.format}`
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = name
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    return name
  },
}
