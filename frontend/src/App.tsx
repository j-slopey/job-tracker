import { BrowserRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import JobsProvider from './components/JobsProvider'
import { ACTIVE_STAGES, useJobs } from './jobsStore'
import JobsPage from './pages/JobsPage'
import PipelinePage from './pages/PipelinePage'
import ReportsPage from './pages/ReportsPage'
import ReportViewPage from './pages/ReportViewPage'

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

export default function App() {
  return (
    <BrowserRouter>
      <JobsProvider>
        <header className="topnav">
          <span className="brand">Job Tracker</span>
          <nav>
            <NavLink to="/jobs">Found</NavLink>
            <PipelineNavLink />
            <NavLink to="/reports">Reports</NavLink>
          </nav>
        </header>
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
      </JobsProvider>
    </BrowserRouter>
  )
}
