import { useState } from 'react'
import { reviseResume, startResume, type Job, type ResumeInfo } from '../api'
import { errMsg, useJobs } from '../jobsStore'
import { useEngineProblem } from '../settingsStore'
import ResumeHistory from './ResumeHistory'
import RevisionForm from './RevisionForm'

const isPdf = (name: string) => name.toLowerCase().endsWith('.pdf')

export default function ResumeBlock({ job }: { job: Job }) {
  const { applyJob } = useJobs()
  const engineProblem = useEngineProblem() // null when the resume engine can be used
  const blocked = engineProblem !== null
  const engineTitle = engineProblem ?? undefined
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const resume = job.resume

  const run = async () => {
    if (blocked) return
    const ok = window.confirm(
      `Start a tailored-resume run for ${job.company}, ${job.title}? ` +
        'It runs the jobsearch agent on this machine (about 30 to 60 min, uses API quota).',
    )
    if (!ok) return
    setBusy(true)
    setError(null)
    try {
      applyJob(await startResume(job.id))
      setFormOpen(false)
    } catch (e) {
      setError(errMsg(e)) // e.g. "409 …", "422 …", "503 …" with the server's detail
    } finally {
      setBusy(false)
    }
  }

  // Throws on failure so RevisionForm / retry can keep the text and show the error.
  const revise = async (feedback: string) => {
    applyJob(await reviseResume(job.id, feedback))
    setFormOpen(false)
    setError(null)
  }

  const retryRevision = async (feedback: string) => {
    if (blocked) return
    setBusy(true)
    setError(null)
    try {
      await revise(feedback)
    } catch (e) {
      setError(errMsg(e))
    } finally {
      setBusy(false)
    }
  }

  const errorLine = error && (
    <p className="inline-error" role="alert">
      {error}
    </p>
  )

  const engineNote = blocked && (
    <p className="muted engine-note">Resume engine unavailable: {engineProblem}</p>
  )

  const requestChanges = (
    <button
      type="button"
      className="btn-primary btn-small"
      aria-expanded={formOpen}
      disabled={busy || blocked}
      title={engineTitle}
      onClick={() => setFormOpen((o) => !o)}
    >
      Request changes
    </button>
  )

  const form = formOpen && !blocked && (
    <RevisionForm onSubmit={revise} onCancel={() => setFormOpen(false)} />
  )

  return (
    <div className="resume-block">
      {renderBody()}
      {resume && <ResumeHistory resume={resume} />}
    </div>
  )

  function renderBody() {
    if (!resume) {
      return (
        <>
          <button
            type="button"
            className="btn-small"
            disabled={busy || blocked}
            title={engineTitle}
            onClick={run}
          >
            {busy ? 'Starting…' : 'Tailor resume'}
          </button>
          {engineNote}
          {errorLine}
        </>
      )
    }

    const isRevision = resume.kind === 'revision'

    if (resume.status === 'queued' || resume.status === 'running') {
      const running = resume.status === 'running'
      let label = running ? 'Writing resume…' : 'Queued'
      if (isRevision) {
        label = running ? `Revising (v${resume.revision + 1} draft)…` : 'Revision queued'
      }
      return (
        <>
          <span className={`pill ${running ? 'pill-running pulse' : 'pill-queued'}`}>{label}</span>
          {resume.kanban_task_id && <span className="muted task-id"> {resume.kanban_task_id}</span>}
          {isRevision && resume.feedback && <FeedbackQuote text={resume.feedback} />}
          {errorLine}
        </>
      )
    }

    if (resume.status === 'failed') {
      return (
        <>
          <span className="pill pill-failed">{isRevision ? 'Revision failed' : 'Failed'}</span>
          {resume.error && <p className="inline-error">{resume.error}</p>}
          {isRevision && resume.feedback && <FeedbackQuote text={resume.feedback} />}
          <div className="resume-links">
            {isRevision ? (
              <>
                <button
                  type="button"
                  className="btn-primary btn-small"
                  disabled={busy || blocked || !resume.feedback}
                  title={engineTitle}
                  onClick={() => retryRevision(resume.feedback ?? '')}
                >
                  {busy ? 'Starting…' : 'Retry revision'}
                </button>
                {requestChanges}
                <button
                  type="button"
                  className="btn-small btn-secondary"
                  disabled={busy || blocked}
                  title={engineTitle}
                  onClick={run}
                >
                  Re-run
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn-small"
                disabled={busy || blocked}
                title={engineTitle}
                onClick={run}
              >
                {busy ? 'Starting…' : 'Retry'}
              </button>
            )}
          </div>
          {engineNote}
          {form}
          {errorLine}
        </>
      )
    }

    // done | existing
    return renderDone(resume)
  }

  // A plain function (not a nested component) so the open form keeps its state across re-renders.
  function renderDone(resume: ResumeInfo) {
    const primary = resume.files.find((f) => isPdf(f.name))
    const others = resume.files.filter((f) => f !== primary)
    const done = resume.status === 'done'
    const pillText = !done
      ? 'Resume on file'
      : resume.kind === 'revision'
        ? `Revision ${resume.revision} ready`
        : 'Resume ready'
    return (
      <>
        <span className={`pill ${done ? 'pill-done' : 'pill-existing'}`}>{pillText}</span>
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
        </div>
        <div className="resume-links">
          {requestChanges}
          <button
            type="button"
            className="btn-small btn-secondary"
            disabled={busy || blocked}
            title={engineTitle}
            onClick={run}
          >
            {busy ? 'Starting…' : 'Re-run'}
          </button>
        </div>
        {engineNote}
        {form}
        {resume.summary && (
          <details className="resume-summary">
            <summary>Summary</summary>
            <p>{resume.summary}</p>
          </details>
        )}
        {errorLine}
      </>
    )
  }
}

function FeedbackQuote({ text }: { text: string }) {
  return (
    <blockquote className="feedback-quote" title={text}>
      {text}
    </blockquote>
  )
}
