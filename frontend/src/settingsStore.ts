import { createContext, useContext } from 'react'
import type { Settings } from './api'

// Until GET /api/settings answers (or if it fails) the engine counts as available,
// so a settings problem never blocks the UI; the server still answers 409 if it is not.
export const DEFAULT_SETTINGS: Settings = {
  engine: { id: 'unknown', label: '', available: true, reason: null },
  extract_llm: { available: true, model: null },
}

export const SettingsContext = createContext<Settings>(DEFAULT_SETTINGS)

export function useSettings(): Settings {
  return useContext(SettingsContext)
}

/** Why the resume engine can't be used, or null when it can. */
export function useEngineProblem(): string | null {
  const { engine } = useSettings()
  if (engine.available) return null
  return engine.reason || 'The resume engine is not available.'
}
