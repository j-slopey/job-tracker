// Typed client for the job-tracker backend (see docs/api.md).
// All URLs are relative; in dev Vite proxies /api to 127.0.0.1:8765.

export type Verdict = 'Strong' | 'Good' | 'Reach'

export const STAGES = [
  'found',
  'interested',
  'applied',
  'interviewing',
  'offer',
  'rejected',
  'archived',
] as const
export type Stage = (typeof STAGES)[number]

export type ResumeStatus = 'queued' | 'running' | 'done' | 'failed' | 'existing'

export interface ResumeFile {
  name: string
  url: string // relative, e.g. /api/resume-files/<folder>/<name>
}

export type ResumeKind = 'initial' | 'revision' | 'existing'

/** An earlier draft snapshot (taken right before a revision). */
export interface ResumeVersion {
  name: string // "v1", "v2", …
  created_at: string
  files: ResumeFile[]
}

/** One request (first draft or revision) made for this job's resume. */
export interface ResumeHistoryEntry {
  request_id: number
  kind: ResumeKind
  feedback: string | null
  status: ResumeStatus
  summary: string | null
  error: string | null
  created_at: string
}

export interface ResumeInfo {
  request_id: number | null
  status: ResumeStatus
  kanban_task_id: string | null
  kanban_status: string | null
  folder: string | null
  files: ResumeFile[]
  summary: string | null
  error: string | null
  updated_at: string | null
  // Revisions (v1.2)
  kind: ResumeKind // of the latest request
  revision: number // revision requests made so far (0 = first draft)
  feedback: string | null // of the latest request
  versions: ResumeVersion[] // earlier drafts, newest first
  history: ResumeHistoryEntry[] // every request, newest first
}

export interface Job {
  id: number
  job_key: string
  url: string | null
  company: string
  title: string
  where: string | null
  pay: string | null
  labels: string[]
  verdict: Verdict | null
  appeal: number | null
  note: string | null
  date_found: string
  last_seen: string
  sections: string[]
  report_count: number
  stage: Stage
  notes: string | null
  stage_updated_at: string | null
  resume: ResumeInfo | null
  // Phase 1
  source: 'report' | 'manual'
  has_posting_text: boolean
}

export interface EngineInfo {
  id: string
  label: string
  available: boolean
  reason: string | null // a sentence for the UI when not available
}

export interface Settings {
  engine: EngineInfo
  extract_llm: { available: boolean; model: string | null }
}

/** What the server could read from a posting. Everything except `url` may be null/empty. */
export interface PreviewDraft {
  url: string
  company: string | null
  title: string | null
  where: string | null
  pay: string | null
  closed: boolean
  posting_text: string | null
}

export interface PreviewResult {
  draft: PreviewDraft
  sources: string[]
  warnings: string[]
  existing_job_id: number | null
}

export interface NewJob {
  url: string
  company: string
  title: string
  where?: string
  pay?: string
  notes?: string
  stage?: Stage
  posting_text?: string
}

export type ReportKind = 'weekly' | 'midweek'

export interface ReportSummary {
  filename: string
  report_date: string
  kind: ReportKind
  size_bytes: number
  job_count: number
}

export interface Report {
  filename: string
  report_date: string
  kind: ReportKind
  html: string
  markdown: string
}

export interface RescanResult {
  imported: string[]
  skipped: string[]
  jobs_total: number
  warnings: string[]
}

/** A non-2xx response. `message` is "<status> <detail>" (as before); `detail` is the server's text alone. */
export class ApiError extends Error {
  status: number
  detail: string
  /** Top-level `existing_job_id` of a 409 from POST /api/jobs. */
  existingJobId: number | null

  constructor(status: number, detail: string, existingJobId: number | null = null) {
    super(`${status}${detail ? ` ${detail}` : ''}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.existingJobId = existingJobId
  }
}

// FastAPI validation errors arrive as a list of {loc, msg}; make them readable.
function formatDetail(d: unknown): string {
  if (typeof d === 'string') return d
  if (Array.isArray(d)) {
    const parts = d.map((item: unknown) => {
      if (item && typeof item === 'object' && 'msg' in item) {
        const { loc, msg } = item as { loc?: unknown; msg: unknown }
        const field = Array.isArray(loc) ? loc.filter((p) => p !== 'body').join('.') : ''
        return field ? `${field}: ${String(msg)}` : String(msg)
      }
      return JSON.stringify(item)
    })
    return parts.join('; ')
  }
  return JSON.stringify(d)
}

async function errorFromResponse(res: Response): Promise<ApiError> {
  let detail = res.statusText
  let existingJobId: number | null = null
  try {
    const body: unknown = await res.json()
    if (body && typeof body === 'object') {
      if ('detail' in body) detail = formatDetail((body as { detail: unknown }).detail)
      const id = (body as { existing_job_id?: unknown }).existing_job_id
      if (typeof id === 'number') existingJobId = id
    }
  } catch {
    // body was not JSON; keep statusText
  }
  return new ApiError(res.status, detail, existingJobId)
}

export const AUTH_MESSAGE =
  'Not signed in: this device must open the sign-in link first. ' +
  'The server prints it when you run `python -m jobtracker --link`; open that link in this browser, then reload.'

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  if (res.status === 401) throw new Error(AUTH_MESSAGE)
  if (!res.ok) throw await errorFromResponse(res)
  return (await res.json()) as T
}

// The backend rejects mutating calls without Content-Type: application/json (403).
function sendJson<T>(
  url: string,
  method: 'POST' | 'PATCH',
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  return request<T>(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
}

export function getSettings(): Promise<Settings> {
  return request<Settings>('/api/settings')
}

/** Fetches + extracts a posting; creates nothing. Slow (1 to 60 s): pass a signal to cancel. */
export function previewJob(url: string, signal?: AbortSignal): Promise<PreviewResult> {
  return sendJson<PreviewResult>('/api/jobs/preview', 'POST', { url }, signal)
}

/** 201 -> the new Job. 409 -> ApiError with status 409 and `existingJobId`. */
export function createJob(body: NewJob): Promise<Job> {
  return sendJson<Job>('/api/jobs', 'POST', body)
}

export function updateJob(id: number, patch: { stage?: Stage; notes?: string }): Promise<Job> {
  return sendJson<Job>(`/api/jobs/${id}`, 'PATCH', patch)
}

export function startResume(id: number): Promise<Job> {
  return sendJson<Job>(`/api/jobs/${id}/resume`, 'POST', {})
}

export function reviseResume(id: number, feedback: string): Promise<Job> {
  return sendJson<Job>(`/api/jobs/${id}/resume/revise`, 'POST', { feedback })
}

export async function getJobs(): Promise<Job[]> {
  const data = await request<{ jobs: Job[] }>('/api/jobs')
  return data.jobs
}

export function getReports(): Promise<ReportSummary[]> {
  return request<ReportSummary[]>('/api/reports')
}

export function getReport(filename: string): Promise<Report> {
  return request<Report>(`/api/reports/${encodeURIComponent(filename)}`)
}

export function rescan(): Promise<RescanResult> {
  // The backend rejects non-JSON content types / missing bodies with 403.
  return request<RescanResult>('/api/rescan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  })
}
