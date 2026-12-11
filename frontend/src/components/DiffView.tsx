import { diffLines, diffSentences, diffWords } from 'diff'
import { useMemo } from 'react'
import { countWords } from '../lib/text'

/** Highlighted differences. Granularity drops for very large texts to stay responsive. */
export default function DiffView({ before, after }: { before: string; after: string }) {
  const { parts, granularity } = useMemo(() => {
    const size = countWords(before) + countWords(after)
    if (size <= 12_000) return { parts: diffWords(before, after), granularity: 'word' }
    if (size <= 60_000) return { parts: diffSentences(before, after), granularity: 'sentence' }
    return { parts: diffLines(before, after), granularity: 'paragraph' }
  }, [before, after])
  const added = parts.filter((p) => p.added).reduce((n, p) => n + countWords(p.value), 0)
  const removed = parts.filter((p) => p.removed).reduce((n, p) => n + countWords(p.value), 0)
  return (
    <div>
      <div className="mb-2 flex flex-wrap gap-3 text-xs text-muted">
        <span><span className="rounded px-1" style={{ background: 'var(--ins)' }}>added</span> {added.toLocaleString()} words</span>
        <span><span className="rounded px-1 line-through" style={{ background: 'var(--del)' }}>removed</span> {removed.toLocaleString()} words</span>
        <span>Compared by {granularity}</span>
      </div>
      <div className="diff doc max-h-[640px] overflow-auto text-[15px]">
        {parts.map((p, i) => p.added ? <ins key={i}>{p.value}</ins> : p.removed ? <del key={i}>{p.value}</del> : <span key={i}>{p.value}</span>)}
      </div>
    </div>
  )
}
