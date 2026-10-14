import { useState } from 'react'
import { STAGES, updateJob, type Job, type Stage } from '../api'
import { errMsg, useJobs } from '../jobsStore'
import ResumeBlock from './ResumeBlock'

const NEXT_STAGE: Partial<Record<Stage, Stage>> = {
  interested: 'applied',
  applied: 'interviewing',
  interviewing: 'offer',
}

const stageLabel = (s: Stage) =>
  s === 'found' ? 'Back to Found' : s.charAt(0).toUpperCase() + s.slice(1)

type NoteState = 'idle' | 'saving' | 'saved' | 'error'

export default function JobCard({ job }: { job: Job }) {
  const { applyJob } = useJobs()
  const [stageBusy, setStageBusy] = useState(false)
  const [stageError, setStageError] = useState<string | null>(null)
  // null = not editing: the textarea mirrors the server value in job.notes.
  const [draft, setDraft] = useState<string | null>(null)
  const [noteState, setNoteState] = useState<NoteState>('idle')
  const [noteError, setNoteError] = useState<string | null>(null)

  const next = NEXT_STAGE[job.stage]
  const linkable = !!job.url && /^https?:\/\//i.test(job.url)

  const moveTo = async (stage: Stage) => {
    if (stage === job.stage) return
    setStageBusy(true)
    setStageError(null)
    try {
      applyJob(await updateJob(job.id, { stage }))
    } catch (e) {
      setStageError(errMsg(e))
    } finally {
      setStageBusy(false)
    }
  }

  const saveNotes = async () => {
    if (draft === null || draft === (job.notes ?? '')) {
      setDraft(null)
      return
    }
    setNoteState('saving')
    setNoteError(null)
    try {
      applyJob(await updateJob(job.id, { notes: draft }))
      setDraft(null)
      setNoteState('saved')
    } catch (e) {
      setNoteState('error') // keep the draft so nothing typed is lost
      setNoteError(errMsg(e))
    }
  }

  return (
    <article className="card">
      <div className="card-head">
        <div className="card-company">{job.company}</div>
        <div className="card-title">
          {linkable ? (
            <a href={job.url!} target="_blank" rel="noopener noreferrer">
              {job.title}
            </a>
          ) : (
            job.title
          )}
        </div>
      </div>

      <div className="card-meta">
        {job.verdict && <span className={`pill pill-${job.verdict.toLowerCase()}`}>{job.verdict}</span>}
        {job.source === 'manual' && (
          <span className="chip chip-manual" title="Added by URL, not from a report">
            manual
          </span>
        )}
        {job.pay && <span className="nowrap">{job.pay}</span>}
        {job.where && <span className="muted">{job.where}</span>}
        <span className="muted nowrap">found {job.date_found}</span>
      </div>

      <div className="card-stage">
        {next && (
          <button
            type="button"
            className="btn-primary"
            disabled={stageBusy}
            onClick={() => moveTo(next)}
          >
            → {stageLabel(next)}
          </button>
        )}
        <select
          aria-label="Move to…"
          value=""
          disabled={stageBusy}
          onChange={(e) => moveTo(e.target.value as Stage)}
        >
          <option value="" disabled>
            Move to…
          </option>
          {STAGES.map((s) => (
            <option key={s} value={s}>
              {stageLabel(s)}
            </option>
          ))}
        </select>
      </div>
      {stageError && (
        <p className="inline-error" role="alert">
          {stageError}
        </p>
      )}

      <ResumeBlock job={job} />

      <div className="card-notes">
        <textarea
          aria-label={`Notes for ${job.company}`}
          placeholder="Notes…"
          rows={2}
          value={draft ?? job.notes ?? ''}
          onChange={(e) => {
            setDraft(e.target.value)
            setNoteState('idle')
          }}
          onBlur={saveNotes}
        />
        <span className="note-status" aria-live="polite">
          {noteState === 'saving' && <span className="muted">saving…</span>}
          {noteState === 'saved' && <span className="muted">saved</span>}
          {noteState === 'error' && <span className="inline-error">not saved: {noteError}</span>}
        </span>
      </div>
    </article>
  )
}
