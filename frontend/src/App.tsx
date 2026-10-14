import { useCallback, useEffect, useState } from 'react'
import { BrowserRouter, Link, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import type { Job } from './api'
import AddJobDialog from './components/AddJobDialog'
import JobsProvider from './components/JobsProvider'
import SettingsProvider from './components/SettingsProvider'
import { ACTIVE_STAGES, useJobs } from './jobsStore'
import JobsPage from './pages/JobsPage'
import PipelinePage from './pages/PipelinePage'
import ReportsPage from './pages/ReportsPage'
import ReportViewPage from './pages/ReportViewPage'

const ADDED_TOAST_MS = 10_000

function PipelineNavLink() {
  const { jobs } = useJobs()
  const n = jobs ? jobs.filter((j) => (ACTIVE_STAGES as readonly string[]).includes(j.stage)).length : 0
  return (
    <NavLink to="/pipeline">
      Pipeline
      {jobs && (
        <span className="nav-badge" aria-label={`${n} active`}>
          {n}
        </span>
      )}
    </NavLink>
  )
}

function AddedToast({ job, onDismiss }: { job: Job; onDismiss: () => void }) {
  useEffect(() => {
    const id = setTimeout(onDismiss, ADDED_TOAST_MS)
    return () => clearTimeout(id)
  }, [job, onDismiss])

  const stage = job.stage.charAt(0).toUpperCase() + job.stage.slice(1)
  // "found" jobs are listed on the Found page; every other stage is reachable from the pipeline.
  const to = job.stage === 'found' ? '/jobs' : '/pipeline'
  return (
    <div className="toast toast-top" role="status">
      <span>
        Added {job.company}, {job.title} as <strong>{stage}</strong>.
      </span>
      <Link to={to} className="btn-small" onClick={onDismiss}>
        {to === '/jobs' ? 'View Found' : 'View pipeline'}
      </Link>
      <button type="button" className="btn-small btn-ghost" onClick={onDismiss}>
        Dismiss
      </button>
    </div>
  )
}

function Shell() {
  const [adding, setAdding] = useState(false)
  const [added, setAdded] = useState<Job | null>(null)
  const dismissAdded = useCallback(() => setAdded(null), [])

  return (
    <>
      <header className="topnav">
        <span className="brand">Job Tracker</span>
        <nav>
          <NavLink to="/jobs">Found</NavLink>
          <PipelineNavLink />
          <NavLink to="/reports">Reports</NavLink>
        </nav>
        <button
          type="button"
          className="btn-primary btn-add"
          aria-haspopup="dialog"
          onClick={() => setAdding(true)}
        >
          + Add job
        </button>
      </header>
      {added && <AddedToast job={added} onDismiss={dismissAdded} />}
      {adding && <AddJobDialog onClose={() => setAdding(false)} onAdded={setAdded} />}
      <main>
        <Routes>
          <Route path="/" element={<Navigate to="/jobs" replace />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/pipeline" element={<PipelinePage />} />
          <Route path="/reports" element={<ReportsPage />} />
          <Route path="/reports/:filename" element={<ReportViewPage />} />
          <Route path="*" element={<p className="state">Page not found.</p>} />
        </Routes>
      </main>
    </>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <SettingsProvider>
        <JobsProvider>
          <Shell />
        </JobsProvider>
      </SettingsProvider>
    </BrowserRouter>
  )
}
