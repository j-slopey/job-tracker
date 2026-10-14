import { useEffect } from 'react'
import JobCard from '../components/JobCard'
import type { Job, Stage } from '../api'
import { isResumeBusy, useJobs } from '../jobsStore'

const POLL_MS = 20_000

const BOARD: { stage: Stage; title: string }[] = [
  { stage: 'interested', title: 'Interested' },
  { stage: 'applied', title: 'Applied' },
  { stage: 'interviewing', title: 'Interviewing' },
  { stage: 'offer', title: 'Offer' },
]

const COLLAPSED: { stage: Stage; title: string }[] = [
  { stage: 'rejected', title: 'Rejected' },
  { stage: 'archived', title: 'Archived' },
]

export default function PipelinePage() {
  const { jobs, loadError, refresh } = useJobs()

  // Pick up anything that changed while another page was showing.
  useEffect(() => {
    void refresh()
  }, [refresh])

  const anyActive = !!jobs && jobs.some(isResumeBusy)
  useEffect(() => {
    if (!anyActive) return
    const id = setInterval(() => void refresh(), POLL_MS)
    return () => clearInterval(id)
  }, [anyActive, refresh])

  const inStage = (stage: Stage): Job[] => (jobs ?? []).filter((j) => j.stage === stage)
  const boardCount = BOARD.reduce((n, c) => n + inStage(c.stage).length, 0)
  const extraCount = COLLAPSED.reduce((n, c) => n + inStage(c.stage).length, 0)

  return (
    <section className="page pipeline-page">
      {loadError && <p className="state error">Failed to load jobs: {loadError}</p>}
      {!jobs && !loadError && <p className="state">Loading jobs…</p>}

      {jobs && boardCount === 0 && (
        <div className="empty">
          <p className="empty-title">Nothing in the pipeline yet</p>
          <p>Mark jobs as Interested on the Found page and they will show up here.</p>
        </div>
      )}

      {jobs && (boardCount > 0 || extraCount > 0) && (
        <>
          <div className="board">
            {BOARD.map(({ stage, title }) => {
              const list = inStage(stage)
              return (
                <section key={stage} className="column" aria-label={title}>
                  <h2>
                    {title} <span className="badge">{list.length}</span>
                  </h2>
                  {list.map((j) => (
                    <JobCard key={j.id} job={j} />
                  ))}
                  {list.length === 0 && <p className="column-empty">No jobs</p>}
                </section>
              )
            })}
          </div>

          {COLLAPSED.map(({ stage, title }) => {
            const list = inStage(stage)
            return (
              <details key={stage} className="stage-details">
                <summary>
                  {title} <span className="badge">{list.length}</span>
                </summary>
                <div className="card-grid">
                  {list.map((j) => (
                    <JobCard key={j.id} job={j} />
                  ))}
                  {list.length === 0 && <p className="muted">None.</p>}
                </div>
              </details>
            )
          })}
        </>
      )}
    </section>
  )
}
