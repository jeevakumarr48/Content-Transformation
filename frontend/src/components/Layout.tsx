import { Menu, Moon, Sun, X } from 'lucide-react'
import { useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { useApp } from '../lib/appContext'
import { useTheme } from '../lib/prefs'
import { Banner } from './ui'

const NAV = [
  { to: '/', label: 'Dashboard', end: true },
  { to: '/workspace', label: 'Create' },
  { to: '/history', label: 'History' },
  { to: '/settings', label: 'Settings' },
]

function ConnectionDot() {
  const { health, healthError } = useApp()
  const state = healthError ? 'offline' : !health ? 'checking' : health.ai_ready ? 'ready' : 'no-ai'
  const order = health?.provider_order ?? []
  const meta = {
    offline: ['bg-bad', 'Backend unreachable'], checking: ['bg-line', 'Checking…'],
    ready: ['bg-ok', `AI ready · ${order[0] ?? ''}`], 'no-ai': ['bg-warn', 'AI not configured'],
  }[state]
  return (
    <div className="flex items-center gap-2 text-xs text-muted"
         title={healthError || (order.length > 1 ? `Fallback: ${order.slice(1).join(', ')}` : undefined)}>
      <span className={`h-2 w-2 rounded-full ${meta[0]}`} aria-hidden="true" />
      <span>{meta[1]}</span>
      {state === 'ready' && order.length > 1 && <span className="hidden sm:inline">+ {order.length - 1} fallback</span>}
    </div>
  )
}

export default function Layout() {
  const [open, setOpen] = useState(false)
  const [theme, setTheme] = useTheme()
  const { health, healthError } = useApp()
  const location = useLocation()
  const dark = theme === 'dark' || (theme === 'system' && !!window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  const wide = location.pathname.startsWith('/workspace') || location.pathname.startsWith('/results')

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-30 bg-bg/85 backdrop-blur">
        <div className={`mx-auto flex h-16 w-full items-center gap-4 px-4 sm:px-6 ${wide ? 'max-w-[1680px]' : 'max-w-7xl lg:px-8'}`}>
          <Link to="/" className="flex items-center gap-2.5 font-display text-[17px] font-medium tracking-tight">
            <span className="h-[22px] w-[22px] rounded-full bg-accent shadow-[inset_-6px_-6px_0_rgb(255_255_255_/_0.22)]" aria-hidden="true" />
            transformer
          </Link>
          <nav className="ml-4 hidden gap-0.5 rounded-full bg-surface-2 p-[3px] md:flex" aria-label="Main">
            {NAV.map(({ to, label, end }) => (
              <NavLink key={to} to={to} end={end}
                       className={({ isActive }) => `rounded-full px-3.5 py-1.5 text-sm transition ${isActive ? 'bg-surface font-medium text-ink shadow-[0_1px_2px_rgb(20_21_43_/_0.08)]' : 'text-muted hover:text-ink'}`}>
                {label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            <ConnectionDot />
            <button className="btn-ghost rounded-full p-2" onClick={() => setTheme(dark ? 'light' : 'dark')}
                    aria-label={`Switch to ${dark ? 'light' : 'dark'} theme`} title={`${dark ? 'Light' : 'Dark'} theme`}>
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
            <button className="btn-ghost rounded-full p-2 md:hidden" onClick={() => setOpen(!open)} aria-label="Open menu" aria-expanded={open}>
              {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
            </button>
          </div>
        </div>
        {open && (
          <nav className="flex flex-col gap-0.5 border-b border-line bg-surface p-3 md:hidden" aria-label="Mobile">
            {NAV.map(({ to, label, end }) => (
              <NavLink key={to} to={to} end={end} onClick={() => setOpen(false)}
                       className={({ isActive }) => `rounded-xl px-3 py-2.5 text-sm ${isActive ? 'bg-accent-soft font-medium text-accent' : 'text-muted hover:bg-surface-2 hover:text-ink'}`}>
                {label}
              </NavLink>
            ))}
          </nav>
        )}
      </header>

      <main className={`mx-auto w-full flex-1 px-4 pb-8 pt-3 sm:px-6 ${wide ? 'max-w-[1680px]' : 'max-w-7xl lg:px-8'}`} key={location.pathname}>
        {healthError && (
          <div className="mb-4"><Banner tone="error">The backend is unreachable: {healthError}</Banner></div>
        )}
        {health?.config.mock_provider_active && (
          <div className="mb-4"><Banner tone="warn">
            Development mock provider is active. Outputs echo the input and are <strong>not AI-generated</strong>.
            Set GEMINI_API_KEY, GROQ_API_KEY or OPENAI_API_KEY and AI_PROVIDER on the server for real transformations.
          </Banner></div>
        )}
        <div className="fade-in"><Outlet /></div>
      </main>
    </div>
  )
}
