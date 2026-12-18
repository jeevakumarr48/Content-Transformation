import { History, LayoutDashboard, Menu, Moon, PenSquare, Settings, Sun, X } from 'lucide-react'
import { useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { useApp } from '../lib/appContext'
import { useTheme } from '../lib/prefs'
import { Banner } from './ui'

const NAV = [
  { to: '/dashboard', label: 'Dashboard', short: 'Home', icon: LayoutDashboard, end: true },
  { to: '/workspace', label: 'Workspace', short: 'Create', icon: PenSquare },
  { to: '/history', label: 'History', short: 'History', icon: History },
  { to: '/settings', label: 'Settings', short: 'Settings', icon: Settings },
]

function pageName(path: string) {
  if (path.startsWith('/results')) return 'Result'
  return NAV.find((n) => (n.end ? path === n.to : path.startsWith(n.to)))?.label ?? ''
}

function Logo({ className = '' }: { className?: string }) {
  return (
    <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-accent font-display text-sm font-semibold text-accent-ink ${className}`}
          aria-hidden="true">CT</span>
  )
}

export function ConnectionDot() {
  const { health, healthError } = useApp()
  const state = healthError ? 'offline' : !health ? 'checking' : health.ai_ready ? 'ready' : 'no-ai'
  const order = health?.provider_order ?? []
  const meta = {
    offline: ['bg-bad', 'Backend unreachable'], checking: ['bg-line', 'Checking…'],
    ready: ['bg-ok', `AI ready · ${order[0] ?? ''}`], 'no-ai': ['bg-warn', 'AI not configured'],
  }[state]
  return (
    <div className="flex items-center gap-2 rounded-full border border-line bg-surface px-3 py-1 text-xs text-muted"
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
  const wide = location.pathname.startsWith('/workspace')

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-[72px] shrink-0 flex-col items-center gap-1.5 bg-rail py-4 lg:flex" aria-label="Sidebar">
        <Logo className="mb-5" />
        <nav className="flex flex-col items-center gap-1.5" aria-label="Main">
          {NAV.map(({ to, label, short, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} title={label} aria-label={label}
                     className={({ isActive }) => `flex w-14 flex-col items-center gap-1 rounded-[10px] py-2 text-[11px] font-medium transition ${isActive ? 'bg-rail-active text-white' : 'text-rail-ink hover:bg-rail-active/60 hover:text-white'}`}>
              <Icon className="h-[18px] w-[18px]" aria-hidden="true" />
              <span>{short}</span>
            </NavLink>
          ))}
        </nav>
        <button className="mt-auto flex h-11 w-11 items-center justify-center rounded-[10px] text-rail-ink transition hover:bg-rail-active hover:text-white"
                onClick={() => setTheme(dark ? 'light' : 'dark')} aria-label={`Switch to ${dark ? 'light' : 'dark'} theme`}
                title={`${dark ? 'Light' : 'Dark'} theme`}>
          {dark ? <Sun className="h-[18px] w-[18px]" /> : <Moon className="h-[18px] w-[18px]" />}
        </button>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className={`sticky top-0 z-30 flex h-14 items-center ${wide ? 'lg:hidden' : ''} gap-3 border-b border-line bg-surface/90 px-4 backdrop-blur sm:px-6`}>
          <Logo className="h-8 w-8 lg:hidden" />
          <div className="flex min-w-0 items-center gap-2 text-sm">
            <span className="hidden font-display font-semibold tracking-tight sm:inline">Content Transformer</span>
            <span className="hidden text-line sm:inline" aria-hidden="true">/</span>
            <span className="truncate text-muted">{pageName(location.pathname)}</span>
          </div>
          <div className="ml-auto flex items-center gap-1">
            <ConnectionDot />
            <button className="btn-ghost p-2 lg:hidden" onClick={() => setTheme(dark ? 'light' : 'dark')} aria-label="Toggle theme">
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
            <button className="btn-ghost p-2 lg:hidden" onClick={() => setOpen(!open)} aria-label="Open menu" aria-expanded={open}>
              {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
            </button>
          </div>
        </header>
        {open && (
          <nav className="flex flex-col gap-0.5 border-b border-line bg-surface p-3 lg:hidden" aria-label="Mobile">
            {NAV.map(({ to, label, icon: Icon, end }) => (
              <NavLink key={to} to={to} end={end} onClick={() => setOpen(false)}
                       className={({ isActive }) => `flex items-center gap-2.5 rounded-lg px-3 py-2.5 text-sm ${isActive ? 'bg-accent-soft font-medium text-accent' : 'text-muted hover:bg-surface-2 hover:text-ink'}`}>
                <Icon className="h-4 w-4" aria-hidden="true" /> {label}
              </NavLink>
            ))}
          </nav>
        )}

        <main className={wide ? 'flex w-full min-w-0 flex-1 flex-col lg:h-screen' : 'mx-auto w-full max-w-7xl flex-1 px-4 py-5 sm:px-6 lg:px-8 lg:py-8'} key={location.pathname}>
          {healthError && (
            <div className={wide ? 'px-4 pt-4' : 'mb-4'}><Banner tone="error">The backend is unreachable: {healthError}</Banner></div>
          )}
          {health?.config.mock_provider_active && (
            <div className={wide ? 'px-4 pt-4' : 'mb-4'}><Banner tone="warn">
              Development mock provider is active. Outputs echo the input and are <strong>not AI-generated</strong>.
              Set GEMINI_API_KEY, GROQ_API_KEY or OPENAI_API_KEY and AI_PROVIDER on the server for real transformations.
            </Banner></div>
          )}
          <div className={wide ? 'fade-in flex min-h-0 flex-1 flex-col' : 'fade-in'}><Outlet /></div>
        </main>
      </div>
    </div>
  )
}
