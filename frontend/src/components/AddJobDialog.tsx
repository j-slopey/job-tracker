import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  ApiError,
  createJob,
  previewJob,
  STAGES,
  type Job,
  type NewJob,
  type PreviewResult,
  type Stage,
} from '../api'
import { errMsg, useJobs } from '../jobsStore'

/** The client gives up on a preview after this long (the server may take up to ~60 s). */
const PREVIEW_TIMEOUT_MS = 90_000

const MAX_NAME = 200
const MAX_SHORT = 300
const MAX_NOTES = 4000

const stageName = (s: Stage) => s.charAt(0).toUpperCase() + s.slice(1)

const isHttpUrl = (u: string) => /^https?:\/\//i.test(u)
const isAbort = (e: unknown) => e instanceof DOMException && e.name === 'AbortError'

// 422s show the server's own sentence; other failures keep the "<status> <detail>" form.
const shownError = (e: unknown) => (e instanceof ApiError && e.status === 422 ? e.detail : errMsg(e))

interface Props {
  onClose: () => void
  /** Called once with the created job (already in the jobs store). */
  onAdded: (job: Job) => void
}

export default function AddJobDialog({ onClose, onAdded }: Props) {
  const { jobs, addJob } = useJobs()
  const ids = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const urlRef = useRef<HTMLInputElement>(null)
  const companyRef = useRef<HTMLInputElement>(null)
  const abortRef = useRef<AbortController | null>(null)

  const [step, setStep] = useState<'url' | 'review'>('url')
  const [url, setUrl] = useState('')
  const [fetching, setFetching] = useState(false)
  const [urlError, setUrlError] = useState<string | null>(null)

  // Review step
  const [postingUrl, setPostingUrl] = useState('')
  const [company, setCompany] = useState('')
  const [title, setTitle] = useState('')
  const [where, setWhere] = useState('')
  const [pay, setPay] = useState('')
  const [stage, setStage] = useState<Stage>('interested')
  const [notes, setNotes] = useState('')
  const [postingText, setPostingText] = useState<string | null>(null)
  const [sources, setSources] = useState<string[]>([])
  const [warnings, setWarnings] = useState<string[]>([])
  const [existingId, setExistingId] = useState<number | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)

  // Open as a modal; focus lands on the URL input. The guard keeps StrictMode's double mount harmless.
  useEffect(() => {
    const d = dialogRef.current
    if (d && !d.open) d.showModal()
    urlRef.current?.focus()
    return () => abortRef.current?.abort()
  }, [])

  useEffect(() => {
    if (step === 'review') companyRef.current?.focus()
  }, [step])

  const trimmedUrl = url.trim()
  const urlOk = isHttpUrl(trimmedUrl)

  const enterReview = (result: PreviewResult | null, extraWarning?: string) => {
    const d = result?.draft
    setPostingUrl(d?.url || trimmedUrl)
    setCompany(d?.company ?? '')
    setTitle(d?.title ?? '')
    setWhere(d?.where ?? '')
    setPay(d?.pay ?? '')
    setPostingText(d?.posting_text || null)
    setSources(result?.sources ?? [])
    setWarnings([...(extraWarning ? [extraWarning] : []), ...(result?.warnings ?? [])])
    setExistingId(result?.existing_job_id ?? null)
    setStage('interested')
    setNotes('')
    setSubmitError(null)
    setStep('review')
  }

  const fetchPreview = async (e: SyntheticEvent) => {
    e.preventDefault()
    if (fetching) return
    if (!urlOk) {
      setUrlError('Enter the full posting URL, starting with http:// or https://')
      return
    }
    const ctrl = new AbortController()
    abortRef.current = ctrl
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      ctrl.abort()
    }, PREVIEW_TIMEOUT_MS)
    setFetching(true)
    setUrlError(null)
    try {
      const result = await previewJob(trimmedUrl, ctrl.signal)
      if (abortRef.current === ctrl) enterReview(result)
    } catch (err) {
      if (abortRef.current !== ctrl) return // cancelled by the user (or the dialog closed)
      if (timedOut) {
        enterReview(null, 'Reading the posting timed out after 90 seconds. Fill in the fields yourself.')
      } else if (!isAbort(err)) {
        setUrlError(shownError(err))
      }
    } finally {
      clearTimeout(timer)
      if (abortRef.current === ctrl) {
        abortRef.current = null
        setFetching(false)
      }
    }
  }

  const cancelFetch = () => {
    abortRef.current?.abort()
    abortRef.current = null
    setFetching(false)
  }

  const close = () => {
    if (!submitting) onClose()
  }

  const backToUrl = () => {
    setStep('url')
    setSubmitError(null)
    // The input is mounted again on the next render.
    setTimeout(() => urlRef.current?.focus(), 0)
  }

  const canAdd = company.trim() !== '' && title.trim() !== '' && !submitting && !existingId

  const submit = async (e: SyntheticEvent) => {
    e.preventDefault()
    if (!canAdd) return
    const body: NewJob = {
      url: postingUrl,
      company: company.trim(),
      title: title.trim(),
      stage,
    }
    if (where.trim()) body.where = where.trim()
    if (pay.trim()) body.pay = pay.trim()
    if (notes.trim()) body.notes = notes.trim()
    if (postingText) body.posting_text = postingText // sent back unchanged
    setSubmitting(true)
    setSubmitError(null)
    try {
      const job = await createJob(body)
      addJob(job)
      onAdded(job)
      onClose()
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.existingJobId != null) {
        setExistingId(err.existingJobId)
      } else {
        setSubmitError(shownError(err))
      }
      setSubmitting(false)
    }
  }

  const existingJob = existingId != null ? jobs?.find((j) => j.id === existingId) : undefined
  // Found-stage jobs live on the Found page; everything else is reachable from the pipeline.
  const existingTo = existingJob?.stage === 'found' ? '/jobs' : '/pipeline'

  const locked = submitting || existingId != null

  return (
    <dialog
      ref={dialogRef}
      className="add-dialog"
      aria-labelledby={`${ids}-heading`}
      onClose={onClose}
      onCancel={(e) => {
        if (submitting) e.preventDefault() // Esc must not drop a request that is in flight
      }}
    >
      <div className="add-dialog-head">
        <h2 id={`${ids}-heading`}>Add job</h2>
        <button
          type="button"
          className="btn-ghost btn-small"
          aria-label="Close"
          disabled={submitting}
          onClick={close}
        >
          ✕
        </button>
      </div>

      {step === 'url' ? (
        <form className="add-form" onSubmit={fetchPreview} aria-busy={fetching} noValidate>
          <div className="form-row">
            <label htmlFor={`${ids}-url`}>Posting URL</label>
            <input
              id={`${ids}-url`}
              ref={urlRef}
              type="text"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              placeholder="https://job-boards.greenhouse.io/…"
              value={url}
              disabled={fetching}
              aria-invalid={urlError ? true : undefined}
              aria-describedby={urlError ? `${ids}-url-error` : undefined}
              onChange={(e) => {
                setUrl(e.target.value)
                setUrlError(null)
              }}
            />
          </div>
          {urlError && (
            <p id={`${ids}-url-error`} className="inline-error" role="alert">
              {urlError}
            </p>
          )}
          {fetching ? (
            <div className="add-fetching" role="status">
              <span className="spinner" aria-hidden="true" />
              <span>Reading the posting… this can take up to a minute</span>
              <button type="button" className="btn-small" onClick={cancelFetch}>
                Cancel
              </button>
            </div>
          ) : (
            <div className="add-actions">
              <button type="submit" className="btn-primary" disabled={trimmedUrl === ''}>
                Fetch
              </button>
              {urlError && urlOk && (
                <button type="button" className="btn-ghost" onClick={() => enterReview(null)}>
                  Fill in manually
                </button>
              )}
            </div>
          )}
          <p className="muted add-hint">
            Paste a link to the posting. The details are read for you; nothing is saved until you
            press Add.
          </p>
        </form>
      ) : (
        <form className="add-form" onSubmit={submit}>
          <div className="add-url">
            <span className="muted">URL</span>
            <a href={postingUrl} target="_blank" rel="noopener noreferrer" className="add-url-link">
              {postingUrl}
            </a>
            <button type="button" className="btn-ghost btn-small" disabled={submitting} onClick={backToUrl}>
              Edit
            </button>
          </div>

          {existingId != null && (
            <div className="callout callout-info" role="status">
              <strong>Already tracked.</strong> This posting is already in your list.{' '}
              <Link to={existingTo} onClick={onClose}>
                {existingTo === '/jobs' ? 'Open Found' : 'Open pipeline'}
              </Link>
            </div>
          )}
          {/* A closed posting arrives as one of the server's warnings ("This posting looks closed."). */}
          {warnings.length > 0 && (
            <div className="callout callout-warn" role="alert">
              {warnings.length === 1 ? (
                warnings[0]
              ) : (
                <ul>
                  {warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <fieldset className="add-fields" disabled={locked}>
            <div className="form-row">
              <label htmlFor={`${ids}-company`}>Company *</label>
              <input
                id={`${ids}-company`}
                ref={companyRef}
                type="text"
                required
                maxLength={MAX_NAME}
                value={company}
                onChange={(e) => setCompany(e.target.value)}
              />
            </div>
            <div className="form-row">
              <label htmlFor={`${ids}-title`}>Title *</label>
              <input
                id={`${ids}-title`}
                type="text"
                required
                maxLength={MAX_NAME}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </div>
            <div className="form-row">
              <label htmlFor={`${ids}-where`}>Location</label>
              <input
                id={`${ids}-where`}
                type="text"
                maxLength={MAX_SHORT}
                value={where}
                onChange={(e) => setWhere(e.target.value)}
              />
            </div>
            <div className="form-pair">
              <div className="form-row">
                <label htmlFor={`${ids}-pay`}>Pay</label>
                <input
                  id={`${ids}-pay`}
                  type="text"
                  maxLength={MAX_SHORT}
                  value={pay}
                  onChange={(e) => setPay(e.target.value)}
                />
              </div>
              <div className="form-row">
                <label htmlFor={`${ids}-stage`}>Stage</label>
                <select
                  id={`${ids}-stage`}
                  value={stage}
                  onChange={(e) => setStage(e.target.value as Stage)}
                >
                  {STAGES.map((s) => (
                    <option key={s} value={s}>
                      {stageName(s)}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="form-row">
              <label htmlFor={`${ids}-notes`}>Notes</label>
              <textarea
                id={`${ids}-notes`}
                rows={3}
                maxLength={MAX_NOTES}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </div>
          </fieldset>

          <p className="muted add-hint">
            {sources.length > 0
              ? `Filled from: ${sources.join(', ')}`
              : 'Nothing could be read from the page automatically.'}
          </p>

          {submitError && (
            <p className="inline-error" role="alert">
              {submitError}
            </p>
          )}

          <div className="add-actions">
            {existingId == null && (
              <button type="submit" className="btn-primary" disabled={!canAdd}>
                {submitting ? 'Adding…' : 'Add'}
              </button>
            )}
            <button type="button" className="btn-ghost" disabled={submitting} onClick={close}>
              {existingId == null ? 'Cancel' : 'Close'}
            </button>
          </div>
        </form>
      )}
    </dialog>
  )
}
