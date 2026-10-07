import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { getReport, type Report } from '../api'

export default function ReportViewPage() {
  const { filename = '' } = useParams()
  const [loaded, setLoaded] = useState<{ filename: string; report?: Report; error?: string } | null>(
    null,
  )

  useEffect(() => {
    let cancelled = false
    getReport(filename).then(
      (report) => !cancelled && setLoaded({ filename, report }),
      (e: unknown) =>
        !cancelled && setLoaded({ filename, error: e instanceof Error ? e.message : String(e) }),
    )
    return () => {
      cancelled = true
    }
  }, [filename])

  const current = loaded && loaded.filename === filename ? loaded : null

  return (
    <section className="page">
      <div className="report-header">
        <Link to="/reports">← All reports</Link>
        {current?.report && (
          <>
            <h1>{current.report.report_date}</h1>
            <span className={`badge kind-${current.report.kind}`}>{current.report.kind}</span>
            <span className="muted">{current.report.filename}</span>
          </>
        )}
      </div>
      {!current && <p className="state">Loading report…</p>}
      {current?.error && <p className="state error">Failed to load report: {current.error}</p>}
      {current?.report && (
        // Safe to inject: the backend renders markdown with raw HTML disabled
        // (markdown-it `html=False`) and strips non-http(s) link schemes.
        <article
          className="report-body"
          dangerouslySetInnerHTML={{ __html: current.report.html }}
        />
      )}
    </section>
  )
}
