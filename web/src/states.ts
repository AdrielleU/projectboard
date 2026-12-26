import type { Light } from './api'

/** The same colours the lamp uses (app/lamp.py). The label carries the meaning, not the colour. */
export const STATES: Record<Light, { label: string; color: string }> = {
  alert: { label: 'Alert', color: '#ff0000' },
  attention: { label: 'Needs you', color: '#ffc800' },
  approval: { label: 'Approval waiting', color: '#a000ff' },
  working: { label: 'Working', color: '#ff4a00' },
  done: { label: 'Done', color: '#00e5ff' },
  deadline: { label: 'Due today', color: '#ff0090' },
  idle: { label: 'Idle', color: '#b0f0ff' },
}
