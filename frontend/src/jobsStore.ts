import { createContext, useContext } from 'react'
import type { Job } from './api'

// Shared job list so the nav badge, Found page and Pipeline page stay in sync.
export interface JobsStore {
  jobs: Job[] | null
  loadError: string | null
  /** Refetch /api/jobs. */
  refresh: () => Promise<void>
  /** Replace one job in local state with the server's copy (e.g. from a PATCH response). */
  applyJob: (job: Job) => void
  /** Put a newly created job into local state (replaces it if already present). */
  addJob: (job: Job) => void
}

export const JobsContext = createContext<JobsStore | null>(null)

export function useJobs(): JobsStore {
  const ctx = useContext(JobsContext)
  if (!ctx) throw new Error('useJobs must be used inside <JobsProvider>')
  return ctx
}

export const ACTIVE_STAGES = ['interested', 'applied', 'interviewing', 'offer'] as const

export const isResumeBusy = (j: Job): boolean =>
  j.resume?.status === 'queued' || j.resume?.status === 'running'

export const errMsg = (e: unknown): string => (e instanceof Error ? e.message : String(e))
