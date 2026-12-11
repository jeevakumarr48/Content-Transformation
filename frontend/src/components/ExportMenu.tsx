import { ChevronDown, Download } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import toast from 'react-hot-toast'
import { api } from '../lib/api'
import { Spinner } from './ui'

export default function ExportMenu({ jobId, content, filename, disabled, label = 'Download', compact }: {
  jobId?: string; content?: string; filename?: string; disabled?: boolean; label?: string; compact?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])

  const run = async (format: 'txt' | 'pdf' | 'docx') => {
    setOpen(false)
    setBusy(format)
    try {
      const name = await api.exportFile(content !== undefined ? { format, content, filename } : { format, job_id: jobId, filename })
      toast.success(`Downloaded ${name}`)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="relative" ref={ref}>
      <button className={compact ? 'btn-ghost p-2' : 'btn-secondary'} onClick={() => setOpen(!open)} disabled={disabled || !!busy}
              aria-haspopup="menu" aria-expanded={open} aria-label={compact ? label : undefined} title={label}>
        {busy ? <Spinner /> : <Download className="h-4 w-4" />}
        {!compact && <>{label} <ChevronDown className="h-3.5 w-3.5" /></>}
      </button>
      {open && (
        <div role="menu" className="card absolute right-0 z-20 mt-1 w-44 overflow-hidden py-1 shadow-lg">
          {([['txt', 'Plain text (.txt)'], ['pdf', 'PDF (.pdf)'], ['docx', 'Word (.docx)']] as const).map(([f, l]) => (
            <button key={f} role="menuitem" className="block w-full px-3 py-2 text-left text-sm hover:bg-surface-2" onClick={() => run(f)}>{l}</button>
          ))}
        </div>
      )}
    </div>
  )
}
