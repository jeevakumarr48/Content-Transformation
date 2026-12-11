import { History, LayoutDashboard, Menu, Moon, PenSquare, Settings, Sparkles, Sun, X } from 'lucide-react'
import { useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { useApp } from '../lib/appContext'
import { useTheme } from '../lib/prefs'
import { Banner } from './ui'

const NAV = [
  { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
  { to: '/workspace', label: 'Workspace', icon: PenSquare },
  { to: '/history', label: 'History', icon: History },
  { to: '/settings', label: 'Settings', icon: Settings },
]

function ConnectionDot() {
  const { health, healthError } = useApp()
  const state = healthError ? 'offline' : !health ? 'checking' : health.ai_ready ? 'ready' : 'no-ai'
  const meta = {
    offline: ['bg-bad', 'Backend unreachable'], checking: ['bg-line', 'Checking…'],
    ready: ['bg-ok', `AI ready · ${health?.provider_order[0] ?? ''}`], 'no-ai': ['bg-warn', 'AI not configured'],
  }[state]
  return (
    <div className="flex items-center gap-2 text-xs text-muted" title={healthError || undefined}>
      <span className={`h-2 w-2 rounded-full ${meta[0]}`} aria-hidden="true" />
      <span>{meta[1]}</span>
    </div>
  )
}

export default function Layout() {
  const [open, setOpen] = useState(false)
  const [theme, setTheme] = useTheme()
  const { health, healthError } = useApp()
  const location = useLocation()
  const dark = theme === 'dark' || (theme === 'system' && !!window.matchMedia?.('(prefers-color-scheme: dark)').matches)

  const nav = (
    <nav className="flex flex-col gap-0.5" aria-label="Main">
      {NAV.map(({ to, label, icon: Icon, end }) => (
        <NavLink key={to} to={to} end={end} onClick={() => setOpen(false)}
                 className={({ isActive }) => `flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm transition ${isActive ? 'bg-surface-2 font-medium text-ink' : 'text-muted hover:bg-surface-2 hover:text-ink'}`}>
          <Icon className="h-4 w-4" aria-hidden="true" /> {label}
        </NavLink>
      ))}
    </nav>
  )

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-line bg-surface px-3 py-4 lg:flex">
        <div className="mb-6 flex items-center gap-2 px-2">
          <div className="rounded-lg bg-accent p-1.5 text-accent-ink"><Sparkles className="h-4 w-4" /></div>
          <span className="font-semibold tracking-tight">Content Transformer</span>
        </div>
        {nav}
        <div className="mt-auto space-y-3 px-2">
          <ConnectionDot />
          <button className="btn-ghost w-full justify-start px-1" onClick={() => setTheme(dark ? 'light' : 'dark')}
                  aria-label={`Switch to ${dark ? 'light' : 'dark'} theme`}>
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />} {dark ? 'Light' : 'Dark'} theme
            {theme === 'system' && <span className="chip ml-auto">auto</span>}
          </button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex items-center justify-between border-b border-line bg-surface/90 px-4 py-3 backdrop-blur lg:hidden">
          <div className="flex items-center gap-2">
            <div className="rounded-lg bg-accent p-1.5 text-accent-ink"><Sparkles className="h-4 w-4" /></div>
            <span className="font-semibold">Content Transformer</span>
          </div>
          <div className="flex items-center gap-1">
            <button className="btn-ghost p-2" onClick={() => setTheme(dark ? 'light' : 'dark')} aria-label="Toggle theme">
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
            <button className="btn-ghost p-2" onClick={() => setOpen(!open)} aria-label="Open menu" aria-expanded={open}>
              {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
            </button>
          </div>
        </header>
        {open && <div className="border-b border-line bg-surface p-3 lg:hidden">{nav}<div className="mt-3 px-3"><ConnectionDot /></div></div>}

        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8" key={location.pathname}>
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
    </div>
  )
}
