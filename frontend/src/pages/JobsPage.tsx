import {
  createContext,
  Fragment,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
} from 'react'
import {
  columnFilteringFeature,
  createColumnHelper,
  createFilteredRowModel,
  createSortedRowModel,
  globalFilteringFeature,
  rowSortingFeature,
  tableFeatures,
  useTable,
  type FilterFn,
  type SortFn,
} from '@tanstack/react-table'
import { rescan, updateJob, type Job, type RescanResult, type Stage } from '../api'
import { errMsg, useJobs } from '../jobsStore'

// ---- TanStack Table v9 setup (features/columns live at module scope: stable inputs) ----

const features = tableFeatures({
  columnFilteringFeature,
  globalFilteringFeature,
  rowSortingFeature,
  filteredRowModel: createFilteredRowModel(),
  sortedRowModel: createSortedRowModel(),
})
type Features = typeof features

const VERDICT_RANK: Record<string, number> = { Strong: 0, Good: 1, Reach: 2 }
const VERDICT_OPTIONS = ['Strong', 'Good', 'Reach', 'none'] as const
type VerdictOption = (typeof VERDICT_OPTIONS)[number]

const verdictLabel = (v: VerdictOption) => (v === 'none' ? 'No verdict' : v)

const verdictBucket = (v: unknown): VerdictOption =>
  typeof v === 'string' && v in VERDICT_RANK ? (v as VerdictOption) : 'none'

// Strong > Good > Reach > empty (ascending = best first).
const verdictSort: SortFn<Features, Job> = (a, b, id) =>
  (VERDICT_RANK[verdictBucket(a.getValue(id))] ?? 3) -
  (VERDICT_RANK[verdictBucket(b.getValue(id))] ?? 3)

const textSort: SortFn<Features, Job> = (a, b, id) =>
  String(a.getValue(id)).localeCompare(String(b.getValue(id)), undefined, {
    sensitivity: 'base',
    numeric: true,
  })

const numberSort: SortFn<Features, Job> = (a, b, id) =>
  Number(a.getValue(id)) - Number(b.getValue(id))

const verdictFilter: FilterFn<Features, Job> = (row, id, allowed: VerdictOption[]) =>
  allowed.includes(verdictBucket(row.getValue(id)))
verdictFilter.autoRemove = (v: unknown) => !Array.isArray(v)

const dateFilter: FilterFn<Features, Job> = (row, id, date: string) =>
  row.getValue(id) === date
dateFilter.autoRemove = (v: unknown) => !v

const GLOBAL_FILTER_COLUMNS = new Set(['company', 'title', 'where', 'note', 'labels'])

const globalFilter: FilterFn<Features, Job> = (row, id, query: string) =>
  String(row.getValue(id) ?? '')
    .toLowerCase()
    .includes(String(query).trim().toLowerCase())

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

// "2026-10-06" -> "Oct 6" (the year is added only when it is not the current one).
function shortDate(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso)
  if (!m) return iso
  const month = MONTHS[Number(m[2]) - 1]
  if (!month) return iso
  const day = `${month} ${Number(m[3])}`
  return Number(m[1]) === new Date().getFullYear() ? day : `${day}, ${m[1]}`
}

const isHttpUrl = (url: string | null): url is string => !!url && /^https?:\/\//i.test(url)

const helper = createColumnHelper<Features, Job>()

// Lets a row action report a stage change so the page can offer Undo.
const MovedContext = createContext<(job: Job, from: Stage) => void>(() => {})

function ActionsCell({ job }: { job: Job }) {
  const { applyJob } = useJobs()
  const onMoved = useContext(MovedContext)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const move = async (stage: Stage) => {
    const from = job.stage
    setBusy(true)
    setError(null)
    try {
      const updated = await updateJob(job.id, { stage })
      applyJob(updated)
      onMoved(updated, from)
    } catch (e) {
      setError(errMsg(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="row-actions">
      <button
        type="button"
        className="btn-small btn-soft"
        disabled={busy || job.stage === 'interested'}
        onClick={() => move('interested')}
      >
        Interested
      </button>
      <button
        type="button"
        className="btn-small btn-ghost"
        disabled={busy || job.stage === 'archived'}
        onClick={() => move('archived')}
      >
        Archive
      </button>
      {error && (
        <span className="inline-error" role="alert">
          {error}
        </span>
      )}
    </div>
  )
}

const actionsColumn = helper.display({
  id: 'actions',
  header: 'Actions',
  cell: ({ row }) => <ActionsCell job={row.original} />,
})

const stageColumn = helper.accessor((j) => j.stage, {
  id: 'stage',
  header: 'Stage',
  sortFn: textSort,
  cell: (info) => <span className="chip">{info.getValue()}</span>,
})

const dataColumns = helper.columns([
  helper.accessor((j) => j.date_found, {
    id: 'date_found',
    header: 'Found',
    sortFn: textSort,
    sortDescFirst: true,
    filterFn: dateFilter,
    cell: (info) => (
      <span className="nowrap" title={info.getValue()}>
        {shortDate(info.getValue())}
      </span>
    ),
  }),
  helper.accessor((j) => j.verdict ?? undefined, {
    id: 'verdict',
    header: 'Verdict',
    sortFn: verdictSort,
    sortUndefined: false,
    filterFn: verdictFilter,
    cell: (info) => {
      const v = info.getValue()
      return v ? <span className={`pill pill-${v.toLowerCase()}`}>{v}</span> : null
    },
  }),
  helper.accessor((j) => j.appeal ?? undefined, {
    id: 'appeal',
    header: 'Appeal',
    sortFn: numberSort,
    sortDescFirst: true,
    sortUndefined: 'last',
    cell: (info) => info.getValue() ?? '',
  }),
  helper.accessor((j) => j.company, {
    id: 'company',
    header: 'Company',
    sortFn: textSort,
    cell: (info) => (
      <span className="clamp" title={info.getValue()}>
        {info.getValue()}
      </span>
    ),
  }),
  helper.accessor((j) => j.title, {
    id: 'title',
    header: 'Role',
    sortFn: textSort,
    cell: ({ row }) => {
      const { url, title, company, where, source } = row.original
      return (
        <div className="role">
          <span className="role-title clamp" title={title}>
            {/* URLs come from scraped reports: only http(s) becomes a link (blocks javascript:/data:). */}
            {isHttpUrl(url) ? (
              <a href={url} target="_blank" rel="noopener noreferrer">
                {title}
              </a>
            ) : (
              title
            )}
            {source === 'manual' && (
              <>
                {' '}
                <span className="chip chip-manual" title="Added by URL, not from a report">
                  manual
                </span>
              </>
            )}
          </span>
          {/* Shown instead of the Company (and then Where) column when the table is narrow. */}
          <span className="role-company">
            {company}
            {where && <span className="role-where">{`, ${where}`}</span>}
          </span>
        </div>
      )
    },
  }),
  helper.accessor((j) => j.where ?? undefined, {
    id: 'where',
    header: 'Where',
    sortFn: textSort,
    sortUndefined: 'last',
    cell: (info) => (
      <span className="clamp" title={info.getValue()}>
        {info.getValue()}
      </span>
    ),
  }),
  helper.accessor((j) => j.pay ?? undefined, {
    id: 'pay',
    header: 'Pay',
    sortFn: textSort,
    sortUndefined: 'last',
    cell: (info) => {
      const pay = info.getValue()
      if (!pay) return null
      return (
        <span className={/^unlisted$/i.test(pay.trim()) ? 'clamp muted' : 'clamp'} title={pay}>
          {pay}
        </span>
      )
    },
  }),
  helper.accessor((j) => (j.labels ?? []).join(', ') || undefined, {
    id: 'labels',
    header: 'Labels',
    sortFn: textSort,
    sortUndefined: 'last',
    cell: ({ row }) => (
      <span className="chips">
        {row.original.labels.map((l) => (
          <span key={l} className="chip">
            {l}
          </span>
        ))}
      </span>
    ),
  }),
  helper.accessor((j) => j.note ?? undefined, {
    id: 'note',
    header: 'Note',
    sortFn: textSort,
    sortUndefined: 'last',
    cell: (info) => {
      const note = info.getValue()
      return note ? <div className="clamp">{note}</div> : null
    },
  }),
  helper.accessor((j) => (j.sections ?? []).join(', ') || undefined, {
    id: 'sections',
    header: 'Sections',
    sortFn: textSort,
    sortUndefined: 'last',
    cell: (info) => (
      <span className="clamp muted" title={info.getValue()}>
        {info.getValue()}
      </span>
    ),
  }),
  helper.accessor((j) => j.report_count, {
    id: 'report_count',
    header: 'Seen in',
    sortFn: numberSort,
    sortDescFirst: true,
    cell: (info) => {
      const n = info.getValue()
      return <span className="nowrap">{`${n} report${n === 1 ? '' : 's'}`}</span>
    },
  }),
])

const foundColumns = helper.columns([actionsColumn, ...dataColumns])
const allColumns = helper.columns([actionsColumn, stageColumn, ...dataColumns])

const NO_JOBS: Job[] = []

// Sort presets for the toolbar menu (the column headers are hidden in the narrow card layout).
const SORT_PRESETS = [
  { key: 'verdict', label: 'Best verdict', id: 'verdict', desc: false },
  { key: 'appeal', label: 'Highest appeal', id: 'appeal', desc: true },
  { key: 'newest', label: 'Newest first', id: 'date_found', desc: true },
  { key: 'company', label: 'Company A to Z', id: 'company', desc: false },
] as const

const UNDO_MS = 8000

// ---- Page ----

type RescanState =
  | { status: 'idle' }
  | { status: 'running' }
  | { status: 'done'; result: RescanResult }
  | { status: 'error'; message: string }

interface Moved {
  job: Job
  from: Stage
  error?: string
}

export default function JobsPage() {
  const { jobs: allJobs, loadError, refresh, applyJob } = useJobs()
  const [showPipeline, setShowPipeline] = useState(false)
  const [rescanState, setRescanState] = useState<RescanState>({ status: 'idle' })
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(() => new Set())
  const [moved, setMoved] = useState<Moved | null>(null)
  const searchRef = useRef<HTMLInputElement>(null)

  const jobs = useMemo(
    () => (allJobs ? (showPipeline ? allJobs : allJobs.filter((j) => j.stage === 'found')) : null),
    [allJobs, showPipeline],
  )

  const onRescan = async () => {
    setRescanState({ status: 'running' })
    try {
      const result = await rescan()
      setRescanState({ status: 'done', result })
      await refresh()
    } catch (e) {
      setRescanState({ status: 'error', message: errMsg(e) })
    }
  }

  const table = useTable({
    features,
    columns: showPipeline ? allColumns : foundColumns,
    data: jobs ?? NO_JOBS,
    globalFilterFn: globalFilter,
    getColumnCanGlobalFilter: (column: { id: string }) => GLOBAL_FILTER_COLUMNS.has(column.id),
  })

  const dates = useMemo(
    () => [...new Set((jobs ?? NO_JOBS).map((j) => j.date_found))].sort().reverse(),
    [jobs],
  )

  // "/" jumps to the filter box, like most list-heavy tools.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return
      const t = e.target as HTMLElement | null
      if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return
      e.preventDefault()
      searchRef.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const onMoved = useCallback((job: Job, from: Stage) => setMoved({ job, from }), [])

  useEffect(() => {
    if (!moved || moved.error) return
    const id = setTimeout(() => setMoved(null), UNDO_MS)
    return () => clearTimeout(id)
  }, [moved])

  const undoMove = async () => {
    if (!moved) return
    try {
      applyJob(await updateJob(moved.job.id, { stage: moved.from }))
      setMoved(null)
    } catch (e) {
      setMoved({ ...moved, error: errMsg(e) })
    }
  }

  const toggleExpanded = (id: number) =>
    setExpanded((prev) => {
      const next = new Set(prev)
      if (!next.delete(id)) next.add(id)
      return next
    })

  // Clicking anywhere on a row opens its details, unless the click was on a control or a text selection.
  const onRowClick = (e: MouseEvent<HTMLTableRowElement>, id: number) => {
    if ((e.target as HTMLElement).closest('a, button, input, select, textarea')) return
    if (window.getSelection()?.toString()) return
    toggleExpanded(id)
  }

  const { globalFilter: query, columnFilters, sorting } = table.state
  const verdictValue = columnFilters.find((f) => f.id === 'verdict')?.value as
    | VerdictOption[]
    | undefined
  const verdictsOn: readonly VerdictOption[] = verdictValue ?? VERDICT_OPTIONS
  const dateValue = (columnFilters.find((f) => f.id === 'date_found')?.value as string) ?? ''
  const filtersActive = !!query || columnFilters.length > 0

  const toggleVerdict = (v: VerdictOption) => {
    const next = verdictsOn.includes(v) ? verdictsOn.filter((x) => x !== v) : [...verdictsOn, v]
    table
      .getColumn('verdict')
      ?.setFilterValue(next.length === VERDICT_OPTIONS.length ? undefined : next)
  }

  const clearFilters = () => {
    table.setGlobalFilter(undefined)
    table.setColumnFilters([])
  }

  const activeSort = sorting[0]
  const sortKey = !activeSort
    ? ''
    : (SORT_PRESETS.find((p) => p.id === activeSort.id && p.desc === activeSort.desc)?.key ??
      'custom')

  const onSortPreset = (key: string) => {
    const preset = SORT_PRESETS.find((p) => p.key === key)
    table.setSorting(preset ? [{ id: preset.id, desc: preset.desc }] : [])
  }

  const rows = table.getRowModel().rows
  const shown = rows.length
  const columnCount = (showPipeline ? allColumns : foundColumns).length + 1

  return (
    <section className="page jobs-page">
      <div className="jobs-layout">
        <div className="toolbar">
          <div className="search">
            <input
              ref={searchRef}
              type="search"
              placeholder="Filter company, role, where, note, labels"
              aria-label="Filter jobs by text"
              aria-keyshortcuts="/"
              value={query ?? ''}
              onChange={(e) => table.setGlobalFilter(e.target.value || undefined)}
            />
            {!query && (
              <kbd className="search-hint" aria-hidden="true">
                /
              </kbd>
            )}
          </div>
          <fieldset className="verdicts">
            <legend className="sr-only">Verdict</legend>
            {VERDICT_OPTIONS.map((v) => (
              <label key={v} className={`toggle toggle-${v.toLowerCase()}`}>
                <input
                  type="checkbox"
                  checked={verdictsOn.includes(v)}
                  onChange={() => toggleVerdict(v)}
                />
                <span>{verdictLabel(v)}</span>
              </label>
            ))}
          </fieldset>
          <label className="field">
            <span className="field-label">Found</span>
            <select
              value={dateValue}
              onChange={(e) =>
                table.getColumn('date_found')?.setFilterValue(e.target.value || undefined)
              }
            >
              <option value="">Any date</option>
              {dates.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          </label>
          <label className="field sort-field">
            <span className="field-label">Sort</span>
            <select value={sortKey} onChange={(e) => onSortPreset(e.target.value)}>
              <option value="">Report order</option>
              {SORT_PRESETS.map((p) => (
                <option key={p.key} value={p.key}>
                  {p.label}
                </option>
              ))}
              {sortKey === 'custom' && (
                <option value="custom" disabled>
                  Custom
                </option>
              )}
            </select>
          </label>
          <label className="show-pipeline">
            <input
              type="checkbox"
              checked={showPipeline}
              onChange={(e) => setShowPipeline(e.target.checked)}
            />
            Include pipeline jobs
          </label>
          <div className="toolbar-end">
            {filtersActive && (
              <button type="button" className="btn-ghost" onClick={clearFilters}>
                Clear filters
              </button>
            )}
            <span className="count" aria-live="polite">
              {jobs
                ? shown === jobs.length
                  ? `${shown} job${shown === 1 ? '' : 's'}`
                  : `${shown} of ${jobs.length} jobs`
                : ''}
            </span>
            <button type="button" onClick={onRescan} disabled={rescanState.status === 'running'}>
              {rescanState.status === 'running' ? 'Rescanning…' : 'Rescan reports'}
            </button>
          </div>
        </div>

        <RescanMessage state={rescanState} />

        {loadError && <p className="state error">Failed to load jobs: {loadError}</p>}
        {!jobs && !loadError && <TableSkeleton />}
        {allJobs && allJobs.length === 0 && (
          <div className="empty">
            <p className="empty-title">No jobs yet</p>
            <p>Rescan reports to import the jobs from your report files.</p>
          </div>
        )}
        {allJobs && allJobs.length > 0 && jobs && jobs.length === 0 && (
          <div className="empty">
            <p className="empty-title">Nothing left to triage</p>
            <p>Every job has moved on from Found. Tick "Include pipeline jobs" to see them here.</p>
          </div>
        )}

        {jobs && jobs.length > 0 && (
          <MovedContext.Provider value={onMoved}>
            <div className="table-wrap">
              {/* Explicit roles: the table is laid out with CSS grid, which can drop native table semantics. */}
              <table
                role="table"
                className={showPipeline ? 'jobs-table with-stage' : 'jobs-table'}
                aria-label="Found jobs"
              >
                <thead role="rowgroup">
                  {table.getHeaderGroups().map((group) => (
                    <tr role="row" key={group.id}>
                      <th role="columnheader" className="col-expand">
                        <span className="sr-only">Details</span>
                      </th>
                      {group.headers.map((header) => {
                        const sorted = header.column.getIsSorted()
                        const canSort = header.column.getCanSort()
                        const label = header.isPlaceholder ? null : (
                          <table.FlexRender header={header} />
                        )
                        return (
                          <th
                            role="columnheader"
                            key={header.id}
                            className={`col-${header.column.id}`}
                            aria-sort={
                              !canSort
                                ? undefined
                                : sorted === 'asc'
                                  ? 'ascending'
                                  : sorted === 'desc'
                                    ? 'descending'
                                    : 'none'
                            }
                          >
                            {canSort ? (
                              <button
                                type="button"
                                className="sort-btn"
                                onClick={header.column.getToggleSortingHandler()}
                              >
                                {label}
                                <span
                                  className="sort-ind"
                                  data-dir={sorted || undefined}
                                  aria-hidden="true"
                                />
                              </button>
                            ) : (
                              label
                            )}
                          </th>
                        )
                      })}
                    </tr>
                  ))}
                </thead>
                <tbody role="rowgroup">
                  {rows.map((row) => {
                    const job = row.original
                    const open = expanded.has(job.id)
                    return (
                      <Fragment key={row.id}>
                        <tr
                          role="row"
                          className={open ? 'job-row is-open' : 'job-row'}
                          onClick={(e) => onRowClick(e, job.id)}
                        >
                          <td role="cell" className="col-expand">
                            <button
                              type="button"
                              className="expand-btn"
                              aria-expanded={open}
                              aria-controls={`job-detail-${job.id}`}
                              aria-label={`Details for ${job.company}, ${job.title}`}
                              onClick={() => toggleExpanded(job.id)}
                            />
                          </td>
                          {row.getAllCells().map((cell) => (
                            <td role="cell" key={cell.id} className={`col-${cell.column.id}`}>
                              <table.FlexRender cell={cell} />
                            </td>
                          ))}
                        </tr>
                        {open && (
                          <tr role="row" className="detail-row" id={`job-detail-${job.id}`}>
                            <td role="cell" colSpan={columnCount}>
                              <JobDetail job={job} />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    )
                  })}
                </tbody>
              </table>
              {shown === 0 && (
                <div className="empty">
                  <p className="empty-title">No jobs match these filters</p>
                  <button type="button" onClick={clearFilters}>
                    Clear filters
                  </button>
                </div>
              )}
            </div>
          </MovedContext.Provider>
        )}
      </div>

      {moved && (
        <div className="toast" role="status">
          <span>
            {moved.error
              ? `Could not undo: ${moved.error}`
              : `${moved.job.company} moved to ${moved.job.stage}.`}
          </span>
          <button type="button" className="btn-small" onClick={undoMove}>
            {moved.error ? 'Retry' : 'Undo'}
          </button>
          <button type="button" className="btn-small btn-ghost" onClick={() => setMoved(null)}>
            Dismiss
          </button>
        </div>
      )}
    </section>
  )
}

// Everything the row truncates or hides at narrow widths, in full.
function JobDetail({ job }: { job: Job }) {
  const seen = `${job.report_count} report${job.report_count === 1 ? '' : 's'}`
  return (
    <div className="job-detail">
      <div className="job-detail-main">
        <p className="job-detail-heading">
          {job.company}
          <span className="muted"> · {job.title}</span>
        </p>
        {job.note ? <p className="job-detail-note">{job.note}</p> : <p className="muted">No note.</p>}
        {isHttpUrl(job.url) && (
          <a href={job.url} target="_blank" rel="noopener noreferrer">
            Open posting
          </a>
        )}
      </div>
      <dl className="job-detail-meta">
        <dt>Where</dt>
        <dd>{job.where || <span className="muted">Not given</span>}</dd>
        <dt>Pay</dt>
        <dd>{job.pay || <span className="muted">Not given</span>}</dd>
        {job.labels.length > 0 && (
          <>
            <dt>Labels</dt>
            <dd className="chips">
              {job.labels.map((l) => (
                <span key={l} className="chip">
                  {l}
                </span>
              ))}
            </dd>
          </>
        )}
        {job.sections.length > 0 && (
          <>
            <dt>Sections</dt>
            <dd>{job.sections.join(', ')}</dd>
          </>
        )}
        <dt>Seen in</dt>
        <dd>
          {seen}, found {job.date_found}
          {job.last_seen && job.last_seen !== job.date_found ? `, last seen ${job.last_seen}` : ''}
        </dd>
      </dl>
    </div>
  )
}

function TableSkeleton() {
  return (
    <div className="table-wrap skeleton" role="status" aria-label="Loading jobs">
      {Array.from({ length: 10 }, (_, i) => (
        <div key={i} className="skeleton-row" />
      ))}
    </div>
  )
}

function RescanMessage({ state }: { state: RescanState }) {
  if (state.status === 'error') {
    return <p className="state error">Rescan failed: {state.message}</p>
  }
  if (state.status !== 'done') return null
  const { imported, jobs_total, warnings } = state.result
  const n = imported.length
  return (
    <div className="rescan-result">
      <p>{`Imported ${n} report${n === 1 ? '' : 's'}, ${jobs_total} jobs total`}</p>
      {warnings.length > 0 && (
        <details>
          <summary>{`${warnings.length} warning${warnings.length === 1 ? '' : 's'}`}</summary>
          <ul>
            {warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
