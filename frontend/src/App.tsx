import { BrowserRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import JobsPage from './pages/JobsPage'
import ReportsPage from './pages/ReportsPage'
import ReportViewPage from './pages/ReportViewPage'

export default function App() {
  return (
    <BrowserRouter>
      <header className="topnav">
        <span className="brand">Job Tracker</span>
        <nav>
          <NavLink to="/jobs">Jobs</NavLink>
          <NavLink to="/reports">Reports</NavLink>
        </nav>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Navigate to="/jobs" replace />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/reports" element={<ReportsPage />} />
          <Route path="/reports/:filename" element={<ReportViewPage />} />
          <Route path="*" element={<p className="state">Page not found.</p>} />
        </Routes>
      </main>
    </BrowserRouter>
  )
}
