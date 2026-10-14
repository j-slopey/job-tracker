import { useEffect, useState, type ReactNode } from 'react'
import { getSettings, type Settings } from '../api'
import { DEFAULT_SETTINGS, SettingsContext } from '../settingsStore'

// Fetched once at app start. Any failure keeps the defaults (engine available).
export default function SettingsProvider({ children }: { children: ReactNode }) {
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS)

  useEffect(() => {
    let cancelled = false
    getSettings().then(
      (s) => {
        if (!cancelled && s && typeof s.engine?.available === 'boolean') setSettings(s)
      },
      () => {},
    )
    return () => {
      cancelled = true
    }
  }, [])

  return <SettingsContext.Provider value={settings}>{children}</SettingsContext.Provider>
}
