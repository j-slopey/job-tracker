// Typed client for the job-tracker backend (see docs/api.md).
// All URLs are relative; in dev Vite proxies /api to 127.0.0.1:8765.

export type Verdict = 'Strong' | 'Good' | 'Reach'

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

async function errorFromResponse(res: Response): Promise<Error> {
  let detail = res.statusText
  try {
    const body: unknown = await res.json()
    if (body && typeof body === 'object' && 'detail' in body) {
      const d = (body as { detail: unknown }).detail
      detail = typeof d === 'string' ? d : JSON.stringify(d)
    }
  } catch {
    // body was not JSON; keep statusText
  }
  return new Error(`${res.status}${detail ? ` ${detail}` : ''}`)
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  if (!res.ok) throw await errorFromResponse(res)
  return (await res.json()) as T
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
