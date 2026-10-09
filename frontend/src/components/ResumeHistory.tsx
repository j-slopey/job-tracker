import type { ResumeHistoryEntry, ResumeInfo, ResumeVersion } from '../api'

const isPdf = (name: string) => name.toLowerCase().endsWith('.pdf')

function formatDate(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString()
}

const kindLabel = (k: ResumeHistoryEntry['kind']) =>
  k === 'initial' ? 'First draft' : k === 'revision' ? 'Revision' : 'On file'

function VersionRow({ v }: { v: ResumeVersion }) {
  const pdf = v.files.find((f) => isPdf(f.name))
  const rest = v.files.filter((f) => f !== pdf)
  return (
    <li className="history-row">
      <div className="history-line">
        <strong>{v.name}</strong>
        <span className="muted">{formatDate(v.created_at)}</span>
        {pdf ? (
          <a className="file-link" href={pdf.url} target="_blank" rel="noopener noreferrer">
            {pdf.name}
          </a>
        ) : (
          <span className="muted">no PDF</span>
        )}
      </div>
      {rest.length > 0 && (
        <details className="history-sub">
          <summary>other files ({rest.length})</summary>
          <ul className="history-files">
            {rest.map((f) => (
              <li key={f.name}>
                <a className="file-link" href={f.url} target="_blank" rel="noopener noreferrer">
                  {f.name}
                </a>
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  )
}

function RequestRow({ h }: { h: ResumeHistoryEntry }) {
  const detail = [h.summary, h.error].filter((s): s is string => !!s)
  return (
    <li className="history-row">
      <div className="history-line">
        <strong>{kindLabel(h.kind)}</strong>
        <span className={`pill pill-${h.status === 'existing' ? 'existing' : h.status}`}>{h.status}</span>
        <span className="muted">{formatDate(h.created_at)}</span>
      </div>
      {h.feedback && <p className="history-feedback">{h.feedback}</p>}
      {detail.length > 0 && (
        <details className="history-sub">
          <summary>{h.error ? 'error' : 'summary'}</summary>
          {h.summary && <p className="history-text">{h.summary}</p>}
          {h.error && <p className="history-text inline-error">{h.error}</p>}
        </details>
      )}
    </li>
  )
}

export default function ResumeHistory({ resume }: { resume: ResumeInfo }) {
  const versions = resume.versions ?? []
  const history = resume.history ?? []
  if (versions.length === 0 && history.length <= 1) return null

  return (
    <details className="resume-history">
      <summary>
        Drafts &amp; history ({versions.length} earlier draft{versions.length === 1 ? '' : 's'})
      </summary>
      {versions.length > 0 && (
        <>
          <h4>Earlier drafts</h4>
          <ul className="history-list">
            {versions.map((v) => (
              <VersionRow key={v.name} v={v} />
            ))}
          </ul>
        </>
      )}
      {history.length > 0 && (
        <>
          <h4>Requests</h4>
          <ul className="history-list">
            {history.map((h) => (
              <RequestRow key={h.request_id} h={h} />
            ))}
          </ul>
        </>
      )}
    </details>
  )
}
