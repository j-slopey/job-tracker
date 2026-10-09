import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { errMsg } from '../jobsStore'

export const MAX_FEEDBACK = 4000

interface Props {
  /** Resolve on success (the parent then closes the form); throw to keep the text and show the error. */
  onSubmit: (feedback: string) => Promise<void>
  onCancel: () => void
}

const PLACEHOLDER =
  'Lead with the Gazebo plugin work; cut the iCode entry; mirror their "state estimation" wording.'

export default function RevisionForm({ onSubmit, onCancel }: Props) {
  const id = useId()
  const ref = useRef<HTMLTextAreaElement>(null)
  const [text, setText] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    ref.current?.focus()
  }, [])

  const empty = text.trim().length === 0

  const submit = async (e: SyntheticEvent) => {
    e.preventDefault()
    if (empty || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      await onSubmit(text.trim())
    } catch (err) {
      setError(errMsg(err)) // keep the typed text; e.g. "409 …", "422 …", "503 …"
      setSubmitting(false)
    }
    // On success the parent unmounts this form, so there is nothing left to reset.
  }

  return (
    <form className="revision-form" onSubmit={submit}>
      <label htmlFor={id}>What should change?</label>
      <textarea
        id={id}
        ref={ref}
        rows={5}
        maxLength={MAX_FEEDBACK}
        placeholder={PLACEHOLDER}
        value={text}
        disabled={submitting}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="revision-count muted" aria-live="polite">
        {text.length} / {MAX_FEEDBACK}
      </div>
      <p className="revision-hint muted">
        Runs the jobsearch agent on this resume (uses API quota). Your current draft is saved as a
        version first.
      </p>
      <div className="resume-links">
        <button type="submit" className="btn-primary btn-small" disabled={empty || submitting}>
          {submitting ? 'Sending…' : 'Send revision request'}
        </button>
        <button type="button" className="btn-small" disabled={submitting} onClick={onCancel}>
          Cancel
        </button>
      </div>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
    </form>
  )
}
