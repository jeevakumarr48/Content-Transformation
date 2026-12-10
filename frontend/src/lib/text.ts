/** Client-side mirrors of the backend's estimates, for instant feedback while typing. */
export function countWords(text: string): number {
  const m = text.match(/\S+/g)
  return m ? m.length : 0
}

export function estimateTokens(text: string): number {
  if (!text) return 0
  const cjk = (text.match(/[぀-ヿ㐀-䶿一-鿿가-힯]/g) || []).length
  return Math.ceil(Math.max(text.length / 3.6, countWords(text) * 1.35) + cjk * 0.8)
}

export function readingTime(words: number): string {
  if (!words) return '0 min'
  const minutes = words / 230
  return minutes < 1 ? '<1 min' : `${Math.round(minutes)} min`
}

export const fmt = (n: number | null | undefined) => (n ?? 0).toLocaleString()

export function timeAgo(iso: string): string {
  const then = new Date(iso).getTime()
  const s = Math.round((Date.now() - then) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
    return
  }
  const area = document.createElement('textarea')
  area.value = text
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  const ok = document.execCommand('copy')
  area.remove()
  if (!ok) throw new Error('Copy is not available in this browser.')
}

export const STRATEGY_LABEL: Record<string, string> = {
  direct: 'Single pass',
  per_chunk: 'Intelligent chunking',
  map_reduce: 'Condense sections, then combine',
}

export const STAGE_LABEL: Record<string, string> = {
  queued: 'Queued', resuming: 'Resuming', retrying: 'Retrying failed chunks', segmenting: 'Segmenting document',
  analyzing: 'Analysing document context', processing: 'Transforming chunks', combining: 'Writing combined result',
  reconstructing: 'Reassembling document', validating: 'Validating output', completed: 'Completed', failed: 'Failed',
  cancelled: 'Cancelled',
}
