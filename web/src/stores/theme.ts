import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export type ThemeMode = 'light' | 'dark' | 'system'

type ThemeState = {
  theme: ThemeMode
  setTheme: (theme: ThemeMode) => void
}

export const useThemeStore = create<ThemeState>()(
  persist(
    set => ({
      theme: 'system',
      setTheme: theme => set({ theme })
    }),
    {
      name: 'miyabi-theme'
    }
  )
)

const THEME_QUERY = '(prefers-color-scheme: dark)'

function subscribeSystemTheme(onStoreChange: () => void) {
  const list = window.matchMedia(THEME_QUERY)
  list.addEventListener('change', onStoreChange)
  return () => list.removeEventListener('change', onStoreChange)
}

function systemPrefersDark() {
  return window.matchMedia(THEME_QUERY).matches
}

export function useTheme() {
  const theme = useThemeStore(state => state.theme)
  const setTheme = useThemeStore(state => state.setTheme)
  const systemDark = useSyncExternalStore(subscribeSystemTheme, systemPrefersDark)
  const resolvedTheme = theme === 'system' ? (systemDark ? 'dark' : 'light') : theme

  return { theme, setTheme, resolvedTheme }
}

export function ThemeSync() {
  const { theme, resolvedTheme } = useTheme()
  const previous = useRef(resolvedTheme)

  useEffect(() => {
    const root = document.documentElement
    root.setAttribute('data-theme-mode', theme)
    const changed = previous.current !== resolvedTheme
    previous.current = resolvedTheme
    // Disable transitions while the theme changes so colours do not animate.
    // Reading a computed style flushes the new theme with transitions still off;
    // a requestAnimationFrame removal would run before that style pass.
    if (changed) root.classList.add('disable-transitions')
    root.classList.toggle('dark', resolvedTheme === 'dark')
    root.style.colorScheme = resolvedTheme
    if (changed) {
      void window.getComputedStyle(root).opacity
      root.classList.remove('disable-transitions')
    }
  }, [theme, resolvedTheme])

  return null
}

/** Keep the original viewer preference and all feature pages in the same theme. */
export function ViewerThemeSync() {
  const { theme, resolvedTheme, setTheme } = useTheme()
  const [initialized, setInitialized] = useState(false)

  useEffect(() => {
    try {
      const saved = localStorage.getItem('avd:tbl:theme-mode') ?? localStorage.getItem('avd:tbl:theme')
      setTheme(saved === 'dark' || saved === 'system' ? saved : 'light')
    } catch {
      setTheme('light')
    }
    setInitialized(true)
  }, [setTheme])

  useEffect(() => {
    if (!initialized) return
    try {
      localStorage.setItem('avd:tbl:theme-mode', theme)
      localStorage.setItem('avd:tbl:theme', resolvedTheme)
    } catch { /* Browser storage is optional. */ }
  }, [initialized, theme, resolvedTheme])

  return null
}
