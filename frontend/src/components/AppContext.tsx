import * as React from 'react'
import type { HealthOut } from '../lib/types'

const HealthContext = React.createContext<HealthOut | null>(null)

export function HealthProvider({ health, children }: { health: HealthOut; children: React.ReactNode }) {
  return <HealthContext.Provider value={health}>{children}</HealthContext.Provider>
}

export function useHealth(): HealthOut {
  const value = React.useContext(HealthContext)
  if (!value) throw new Error('useHealth must be used inside HealthProvider')
  return value
}
