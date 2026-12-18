import { useEffect, useState } from 'react'
import type { TransformSettings } from './types'

export type Theme = 'light' | 'dark' | 'system'
const THEME_KEY = 'ct.theme'
const DEFAULTS_KEY = 'ct.defaults'

export const BASE_DEFAULTS: TransformSettings = {
  mode: 'paraphrase', tone: 'neutral', output_format: 'auto', length: 'medium', custom_length: '',
  custom_instructions: '', preserve_meaning: true, preserve_facts: true, preserve_terminology: true,
}

export function getTheme(): Theme {
  const t = localStorage.getItem(THEME_KEY)
  return t === 'light' || t === 'dark' || t === 'system' ? t : 'light'
}

export function applyTheme(theme: Theme) {
  const dark = theme === 'dark' || (theme === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  document.documentElement.classList.toggle('dark', !!dark)
  document.documentElement.style.colorScheme = dark ? 'dark' : 'light'
}

export function useTheme(): [Theme, (t: Theme) => void] {
  const [theme, setThemeState] = useState<Theme>(getTheme)
  useEffect(() => {
    applyTheme(theme)
    if (theme !== 'system' || !window.matchMedia) return
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const listener = () => applyTheme('system')
    mq.addEventListener?.('change', listener)
    return () => mq.removeEventListener?.('change', listener)
  }, [theme])
  const setTheme = (t: Theme) => {
    localStorage.setItem(THEME_KEY, t)
    setThemeState(t)
    window.dispatchEvent(new CustomEvent('ct-theme', { detail: t }))
  }
  useEffect(() => {
    const sync = (e: Event) => setThemeState((e as CustomEvent<Theme>).detail)
    window.addEventListener('ct-theme', sync)
    return () => window.removeEventListener('ct-theme', sync)
  }, [])
  return [theme, setTheme]
}

export function getDefaults(): TransformSettings {
  try {
    return { ...BASE_DEFAULTS, ...JSON.parse(localStorage.getItem(DEFAULTS_KEY) || '{}') }
  } catch {
    return BASE_DEFAULTS
  }
}

export function saveDefaults(values: Partial<TransformSettings>) {
  const { mode, tone, output_format, length, preserve_meaning, preserve_facts, preserve_terminology } = { ...getDefaults(), ...values }
  localStorage.setItem(DEFAULTS_KEY, JSON.stringify({ mode, tone, output_format, length, preserve_meaning, preserve_facts, preserve_terminology }))
}
