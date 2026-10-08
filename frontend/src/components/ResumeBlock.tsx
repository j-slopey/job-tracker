import { useState } from 'react'
import { startResume, type Job } from '../api'
import { errMsg, useJobs } from '../jobsStore'

const isPdf = (name: string) => name.toLowerCase().endsWith('.pdf')

export default function ResumeBlock({ job }: { job: Job }) {
  const { applyJob } = useJobs()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const resume = job.resume

  const run = async () => {
    const ok = window.confirm(
      `Start a tailored-resume run for ${job.company} — ${job.title}? ` +
        'It runs the jobsearch agent on this machine (~30–60 min, uses API quota).',
    )
    if (!ok) return
    setBusy(true)
    setError(null)
    try {
      applyJob(await startResume(job.id))
    } catch (e) {
      setError(errMsg(e)) // e.g. "409 …", "422 …", "503 …" with the server's detail
    } finally {
      setBusy(false)
    }
  }

  const errorLine = error && (
    <p className="inline-error" role="alert">
      {error}
    </p>
  )

  if (!resume) {
    return (
      <div className="resume-block">
        <button type="button" className="btn-small" disabled={busy} onClick={run}>
          {busy ? 'Starting…' : 'Tailor resume'}
        </button>
        {errorLine}
      </div>
    )
  }

  if (resume.status === 'queued' || resume.status === 'running') {
    const running = resume.status === 'running'
    return (
      <div className="resume-block">
        <span className={`pill ${running ? 'pill-running pulse' : 'pill-queued'}`}>
          {running ? 'Writing resume…' : 'Queued'}
        </span>
        {resume.kanban_task_id && <span className="muted task-id"> {resume.kanban_task_id}</span>}
        {errorLine}
      </div>
    )
  }

  if (resume.status === 'failed') {
    return (
      <div className="resume-block">
        <span className="pill pill-failed">Failed</span>
        {resume.error && <p className="inline-error">{resume.error}</p>}
        <div className="resume-links">
          <button type="button" className="btn-small" disabled={busy} onClick={run}>
            {busy ? 'Starting…' : 'Retry'}
          </button>
        </div>
        {errorLine}
      </div>
    )
  }

  // done | existing
  const primary = resume.files.find((f) => isPdf(f.name))
  const others = resume.files.filter((f) => f !== primary)
  return (
    <div className="resume-block">
      <span className={`pill ${resume.status === 'done' ? 'pill-done' : 'pill-existing'}`}>
        {resume.status === 'done' ? 'Resume ready' : 'Resume on file'}
      </span>
      <div className="resume-links">
        {primary && (
          <a
            className="btn-link btn-primary"
            href={primary.url}
            target="_blank"
            rel="noopener noreferrer"
          >
            {primary.name}
          </a>
        )}
        {others.map((f) => (
          <a
            key={f.name}
            className="file-link"
            href={f.url}
            target="_blank"
            rel="noopener noreferrer"
          >
            {f.name}
          </a>
        ))}
        <button type="button" className="btn-small" disabled={busy} onClick={run}>
          {busy ? 'Starting…' : 'Re-run'}
        </button>
      </div>
      {resume.summary && (
        <details className="resume-summary">
          <summary>Summary</summary>
          <p>{resume.summary}</p>
        </details>
      )}
      {errorLine}
    </div>
  )
}
