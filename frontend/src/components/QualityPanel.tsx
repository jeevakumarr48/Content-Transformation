import { AlertTriangle, CheckCircle2, Info, XCircle } from 'lucide-react'
import type { Quality } from '../lib/types'

const ICON = {
  pass: <CheckCircle2 className="h-4 w-4 text-ok" aria-label="Pass" />,
  warn: <AlertTriangle className="h-4 w-4 text-warn" aria-label="Warning" />,
  fail: <XCircle className="h-4 w-4 text-bad" aria-label="Fail" />,
  info: <Info className="h-4 w-4 text-muted" aria-label="Info" />,
}

export default function QualityPanel({ quality }: { quality: Quality }) {
  return (
    <div>
      <ul className="space-y-3">
        {quality.checks.map((c) => (
          <li key={c.id} className="flex gap-2.5">
            <span className="mt-0.5 shrink-0">{ICON[c.status]}</span>
            <div className="min-w-0">
              <div className="text-sm font-medium">{c.label}</div>
              <div className="text-xs text-muted">{c.detail}</div>
            </div>
          </li>
        ))}
      </ul>
      <p className="mt-4 border-t border-line pt-3 text-xs text-muted">{quality.disclaimer}</p>
    </div>
  )
}
