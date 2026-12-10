import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { api } from './api'
import type { Catalog, Health } from './types'

interface AppState {
  health: Health | null
  healthError: string | null
  catalog: Catalog | null
  refreshHealth: () => Promise<void>
  label: (kind: 'modes' | 'tones' | 'formats', key: string) => string
}

const Ctx = createContext<AppState | null>(null)

export function AppProvider({ children }: { children: ReactNode }) {
  const [health, setHealth] = useState<Health | null>(null)
  const [healthError, setHealthError] = useState<string | null>(null)
  const [catalog, setCatalog] = useState<Catalog | null>(null)

  const refreshHealth = useCallback(async () => {
    try {
      setHealth(await api.health())
      setHealthError(null)
    } catch (e) {
      setHealthError((e as Error).message)
    }
  }, [])

  useEffect(() => {
    refreshHealth()
    api.catalog().then(setCatalog).catch(() => setCatalog(null))
    const timer = window.setInterval(refreshHealth, 60_000)
    return () => window.clearInterval(timer)
  }, [refreshHealth])

  const label = useCallback((kind: 'modes' | 'tones' | 'formats', key: string) =>
    catalog?.[kind].find((o) => o.key === key)?.label ?? key, [catalog])

  return <Ctx.Provider value={{ health, healthError, catalog, refreshHealth, label }}>{children}</Ctx.Provider>
}

export function useApp(): AppState {
  const value = useContext(Ctx)
  if (!value) throw new Error('useApp must be used inside AppProvider')
  return value
}
