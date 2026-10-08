import { useMemo, useState } from 'react'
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

const helper = createColumnHelper<Features, Job>()

function ActionsCell({ job }: { job: Job }) {
  const { applyJob } = useJobs()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const move = async (stage: Stage) => {
    setBusy(true)
    setError(null)
    try {
      applyJob(await updateJob(job.id, { stage }))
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
        className="btn-small"
        disabled={busy || job.stage === 'interested'}
        onClick={() => move('interested')}
      >
        ☆ Interested
      </button>
      <button
        type="button"
        className="btn-small"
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
    header: 'Date found',
    sortFn: textSort,
    sortDescFirst: true,
    filterFn: dateFilter,
    cell: (info) => <span className="nowrap">{info.getValue()}</span>,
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
  }),
  helper.accessor((j) => j.title, {
    id: 'title',
    header: 'Role',
    sortFn: textSort,
    cell: ({ row }) => {
      const { url, title } = row.original
      // URLs come from scraped reports: only http(s) becomes a link (blocks javascript:/data:).
      return url && /^https?:\/\//i.test(url) ? (
        <a href={url} target="_blank" rel="noopener noreferrer">
          {title}
        </a>
      ) : (
        title
      )
    },
  }),
  helper.accessor((j) => j.where ?? undefined, {
    id: 'where',
    header: 'Where',
    sortFn: textSort,
    sortUndefined: 'last',
  }),
  helper.accessor((j) => j.pay ?? undefined, {
    id: 'pay',
    header: 'Pay',
    sortFn: textSort,
    sortUndefined: 'last',
    cell: (info) => <span className="nowrap">{info.getValue()}</span>,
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
      return note ? (
        <div className="note" title={note}>
          {note}
        </div>
      ) : null
    },
  }),
  helper.accessor((j) => (j.sections ?? []).join(', ') || undefined, {
    id: 'sections',
    header: 'Sections',
    sortFn: textSort,
    sortUndefined: 'last',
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

// ---- Page ----

type RescanState =
  | { status: 'idle' }
  | { status: 'running' }
  | { status: 'done'; result: RescanResult }
  | { status: 'error'; message: string }

export default function JobsPage() {
  const { jobs: allJobs, loadError, refresh } = useJobs()
  const [showPipeline, setShowPipeline] = useState(false)
  const [rescanState, setRescanState] = useState<RescanState>({ status: 'idle' })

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

  const { globalFilter: query, columnFilters } = table.state
  const verdictValue = columnFilters.find((f) => f.id === 'verdict')?.value as
    | VerdictOption[]
    | undefined
  const verdictsOn: readonly VerdictOption[] = verdictValue ?? VERDICT_OPTIONS
  const dateValue = (columnFilters.find((f) => f.id === 'date_found')?.value as string) ?? ''

  const toggleVerdict = (v: VerdictOption) => {
    const next = verdictsOn.includes(v) ? verdictsOn.filter((x) => x !== v) : [...verdictsOn, v]
    table
      .getColumn('verdict')
      ?.setFilterValue(next.length === VERDICT_OPTIONS.length ? undefined : next)
  }

  const shown = table.getRowModel().rows.length

  return (
    <section className="page jobs-page">
      <div className="toolbar">
        <input
          type="search"
          placeholder="Filter company, role, where, note, labels…"
          aria-label="Text filter"
          value={query ?? ''}
          onChange={(e) => table.setGlobalFilter(e.target.value || undefined)}
        />
        <fieldset className="verdicts">
          <legend>Verdict</legend>
          {VERDICT_OPTIONS.map((v) => (
            <label key={v}>
              <input
                type="checkbox"
                checked={verdictsOn.includes(v)}
                onChange={() => toggleVerdict(v)}
              />
              {v}
            </label>
          ))}
        </fieldset>
        <label className="date-filter">
          Date found
          <select
            value={dateValue}
            onChange={(e) => table.getColumn('date_found')?.setFilterValue(e.target.value || undefined)}
          >
            <option value="">All</option>
            {dates.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </label>
        <label className="show-pipeline">
          <input
            type="checkbox"
            checked={showPipeline}
            onChange={(e) => setShowPipeline(e.target.checked)}
          />
          Show jobs already in the pipeline
        </label>
        <span className="count">{jobs ? `${shown} of ${jobs.length} jobs` : ''}</span>
        <button type="button" onClick={onRescan} disabled={rescanState.status === 'running'}>
          {rescanState.status === 'running' ? 'Rescanning…' : 'Rescan reports'}
        </button>
      </div>

      <RescanMessage state={rescanState} />

      {loadError && <p className="state error">Failed to load jobs: {loadError}</p>}
      {!jobs && !loadError && <p className="state">Loading jobs…</p>}
      {allJobs && allJobs.length === 0 && <p className="state">No jobs yet — click Rescan.</p>}
      {allJobs && allJobs.length > 0 && jobs && jobs.length === 0 && (
        <p className="state">
          No jobs in the Found stage — tick “Show jobs already in the pipeline” to see the rest.
        </p>
      )}

      {jobs && jobs.length > 0 && (
        <div className="table-wrap">
          <table className="jobs-table">
            <thead>
              {table.getHeaderGroups().map((group) => (
                <tr key={group.id}>
                  {group.headers.map((header) => {
                    const sorted = header.column.getIsSorted()
                    return (
                      <th
                        key={header.id}
                        className={header.column.getCanSort() ? 'sortable' : undefined}
                        onClick={header.column.getToggleSortingHandler()}
                        aria-sort={
                          sorted === 'asc' ? 'ascending' : sorted === 'desc' ? 'descending' : 'none'
                        }
                      >
                        {header.isPlaceholder ? null : <table.FlexRender header={header} />}
                        <span className="sort-ind">
                          {sorted === 'asc' ? ' ▲' : sorted === 'desc' ? ' ▼' : ''}
                        </span>
                      </th>
                    )
                  })}
                </tr>
              ))}
            </thead>
            <tbody>
              {table.getRowModel().rows.map((row) => (
                <tr key={row.id}>
                  {row.getAllCells().map((cell) => (
                    <td key={cell.id} className={`col-${cell.column.id}`}>
                      <table.FlexRender cell={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          {shown === 0 && <p className="state">No jobs match the current filters.</p>}
        </div>
      )}
    </section>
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
