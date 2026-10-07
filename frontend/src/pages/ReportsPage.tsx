import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getReports, type ReportSummary } from '../api'

export default function ReportsPage() {
  const [reports, setReports] = useState<ReportSummary[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    getReports().then(
      (r) => !cancelled && setReports(r),
      (e: unknown) => !cancelled && setError(e instanceof Error ? e.message : String(e)),
    )
    return () => {
      cancelled = true
    }
  }, [])

  if (error) return <p className="state error">Failed to load reports: {error}</p>
  if (!reports) return <p className="state">Loading reports…</p>
  if (reports.length === 0) return <p className="state">No reports found.</p>

  return (
    <section className="page">
      <h1>Reports</h1>
      <table className="simple-table">
        <thead>
          <tr>
            <th>Date</th>
            <th>Kind</th>
            <th className="num">Jobs</th>
            <th>File</th>
          </tr>
        </thead>
        <tbody>
          {reports.map((r) => (
            <tr key={r.filename}>
              <td>
                <Link to={`/reports/${encodeURIComponent(r.filename)}`}>{r.report_date}</Link>
              </td>
              <td>
                <span className={`badge kind-${r.kind}`}>{r.kind}</span>
              </td>
              <td className="num">{r.job_count}</td>
              <td className="muted">{r.filename}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
