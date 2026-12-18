"use client"

import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { RUN_PAGE_SIZES, RUN_PAGE_SIZE_DEFAULT, RUN_STREAM_MAX_OFFSET, useRunStream, type ActivityKind, type ActivityStatus } from "@/lib/activity"
import { shortAgo } from "@/lib/fleet"
import { JOB_STATUS, def } from "@/lib/status"
import { Dot, Filter, PageHead, Pager, Table, Tag } from "@/components/ld"

const KIND_LABEL: Record<ActivityKind, string> = { apply: "apply", action: "action", schedule: "scheduled", collect: "collect state", drift: "drift check" }
/** The stream's five words, in the order the filter lists them. */
const STATUSES: ActivityStatus[] = ["ok", "failed", "running", "queued", "cancelled"]

/**
 * Runs — one stream. Applies, action runs and scheduled runs were three
 * lists rendering the same object; this is the one place that answers
 * "what has been happening to my fleet".
 */
export default function RunsPage() {
  const router = useRouter()
  const pathname = usePathname()
  const search = useSearchParams()
  // Page, size and filters live in the URL (C-077), so a link or a reload
  // lands on the same rows.
  const kindParam = search.get("kind")
  const statusParam = search.get("status")
  const kind = kindParam && kindParam in KIND_LABEL ? (kindParam as ActivityKind) : "all"
  const status = statusParam && (STATUSES as string[]).includes(statusParam) ? (statusParam as ActivityStatus) : "all"
  const sizeParam = Number(search.get("size"))
  const size = (RUN_PAGE_SIZES as readonly number[]).includes(sizeParam) ? sizeParam : RUN_PAGE_SIZE_DEFAULT
  const lastServed = Math.floor(RUN_STREAM_MAX_OFFSET / size)
  const page = Math.min(lastServed, Math.max(0, Math.floor(Number(search.get("page")) || 1) - 1))
  const setQuery = (patch: Record<string, string | null>) => {
    const q = new URLSearchParams(search.toString())
    for (const [k, v] of Object.entries(patch)) {
      if (v === null) q.delete(k)
      else q.set(k, v)
    }
    const qs = q.toString()
    router.replace(qs ? `${pathname}?${qs}` : pathname)
  }
  const { items: rows, data, isLoading, error } = useRunStream({
    page,
    size,
    kind: kind === "all" ? undefined : kind,
    status: status === "all" ? undefined : status,
  })
  const total = data?.total ?? 0

  return (
    <>
      <PageHead
        crumbs={[{ label: "operations" }]}
        title={
          <>
            Runs <span className="mono num text-[12.5px] font-normal text-text-faint">{total}</span>
          </>
        }
        sub="One stream: applies, action runs, scheduled runs and state collections, newest first. Open a run for its per-host transcript."
        actions={
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => router.push("/audit")}>
            audit trail →
          </button>
        }
      >
        <div className="flex flex-wrap items-center gap-[7px]">
          <Filter label="kind" value={kind} onChange={(k) => setQuery({ kind: k === "all" ? null : k, page: null })} options={(Object.keys(KIND_LABEL) as ActivityKind[]).map((k) => ({ k, label: KIND_LABEL[k], n: data?.kinds[k] ?? 0 }))} />
          <Filter label="status" value={status} onChange={(k) => setQuery({ status: k === "all" ? null : k, page: null })} options={STATUSES.map((k) => ({ k, label: def(JOB_STATUS, k).label, n: data?.statuses[k] ?? 0 }))} />
          <span className="ml-auto">
            <Pager
              // The stream serves offsets up to RUN_STREAM_MAX_OFFSET; the
              // pager offers no page past it.
              total={Math.min(total, (lastServed + 1) * size)}
              page={page}
              size={size}
              sizes={RUN_PAGE_SIZES}
              noun="runs"
              onPage={(p) => setQuery({ page: p > 0 ? String(p + 1) : null })}
              onSize={(n) => setQuery({ size: n === RUN_PAGE_SIZE_DEFAULT ? null : String(n), page: null })}
            />
          </span>
        </div>
      </PageHead>
      {error ? (
        <div className="p-6 text-center text-xs text-danger">Failed to load runs</div>
      ) : (
        <Table
          cols={[
            { k: "t", label: "when", w: "72px", sortable: false, cell: (a) => <span className="mono num text-[11px]" title={new Date(a.at).toLocaleString()}>{shortAgo(a.at)} ago</span> },
            { k: "kind", label: "kind", w: "104px", sortable: false, cell: (a) => <Tag tone={a.status === "failed" ? "danger" : undefined}>{KIND_LABEL[a.kind]}</Tag> },
            {
              k: "status",
              label: "status",
              w: "96px",
              sortable: false,
              cell: (a) => (
                <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium" style={{ color: `var(--${def(JOB_STATUS, a.status).tone})` }}>
                  <Dot tone={def(JOB_STATUS, a.status).tone} pulse={a.status === "running"} />
                  {def(JOB_STATUS, a.status).label}
                </span>
              ),
            },
            { k: "title", label: "what", w: "minmax(200px,1.5fr)", sortable: false, cell: (a) => (
                <span className="text-text">
                  {a.title}
                  {a.run?.rerun_of_id ? <> <Tag mono>rerun of #{a.run.rerun_of_id}</Tag></> : null}
                </span>
              ) },
            { k: "detail", label: "detail", w: "minmax(220px,1.8fr)", sortable: false, cell: (a) => <span className="mono text-[11px]" style={{ color: a.status === "failed" ? "var(--danger-ink)" : undefined }}>{a.detail || "—"}</span> },
            { k: "who", label: "actor", w: "80px", sortable: false, cell: (a) => <span className="mono text-[11px]">{a.who}</span> },
            { k: "s", label: "", w: "76px", right: true, sortable: false, cell: (a) => <span className="tt text-ld-accent">{a.href ? "open →" : a.hostId != null ? "host →" : ""}</span> },
          ]}
          rows={rows}
          keyOf={(a) => a.id}
          onRowClick={(a) => {
            if (a.href) router.push(a.href)
            else if (a.hostId != null) router.push(`/hosts/${a.hostId}`)
          }}
          rowTone={(a) => (a.status === "failed" ? "danger" : undefined)}
          loading={isLoading}
          empty="No runs yet. Applies and action runs land here as they happen."
        />
      )}
    </>
  )
}
