import { ref } from 'vue'

const STORAGE_KEY = 'dealWatcherTheme'
export const THEMES = { light: 'dealwatcher', dark: 'dealwatcher-dark' } as const
export type ThemeMode = keyof typeof THEMES

export const themeMode = ref<ThemeMode>('light')

function apply(mode: ThemeMode) {
  themeMode.value = mode
  document.documentElement.setAttribute('data-theme', THEMES[mode])
}

/** The saved choice, else the system preference. */
export function initTheme() {
  const saved = localStorage.getItem(STORAGE_KEY)
  if (saved === 'light' || saved === 'dark') apply(saved)
  else apply(window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
}

export function toggleTheme() {
  const mode: ThemeMode = themeMode.value === 'dark' ? 'light' : 'dark'
  localStorage.setItem(STORAGE_KEY, mode)
  apply(mode)
}
