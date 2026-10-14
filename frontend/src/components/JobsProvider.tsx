import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { getJobs, type Job } from '../api'
import { errMsg, JobsContext, type JobsStore } from '../jobsStore'

export default function JobsProvider({ children }: { children: ReactNode }) {
  const [jobs, setJobs] = useState<Job[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      setJobs(await getJobs())
      setLoadError(null)
    } catch (e) {
      setLoadError(errMsg(e))
    }
  }, [])

  const applyJob = useCallback((job: Job) => {
    setJobs((prev) => (prev ? prev.map((j) => (j.id === job.id ? job : j)) : prev))
  }, [])

  const addJob = useCallback((job: Job) => {
    // New manual jobs are dated today, so the front of the date-desc list is where they belong.
    setJobs((prev) => (prev ? [job, ...prev.filter((j) => j.id !== job.id)] : prev))
  }, [])

  useEffect(() => {
    let cancelled = false
    getJobs().then(
      (j) => {
        if (!cancelled) {
          setJobs(j)
          setLoadError(null)
        }
      },
      (e: unknown) => {
        if (!cancelled) setLoadError(errMsg(e))
      },
    )
    return () => {
      cancelled = true
    }
  }, [])

  const value = useMemo<JobsStore>(
    () => ({ jobs, loadError, refresh, applyJob, addJob }),
    [jobs, loadError, refresh, applyJob, addJob],
  )
  return <JobsContext.Provider value={value}>{children}</JobsContext.Provider>
}
