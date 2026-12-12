"use client"

import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { apiFetch } from "@/lib/api"
import { useCan } from "@/lib/auth"
import type { ActionDefinition, ActionRun } from "@/lib/types"
import { ScheduleActionDialog } from "@/components/scheduled-actions/schedule-action-dialog"

/**
 * "Schedule…" on a finished run's page (C-018): opens the schedule dialog
 * filled in from the run — action, target, parameters, safety flags and
 * batch size — so the operator only adds a cron expression. The new
 * schedule starts disabled.
 *
 * Hidden without `schedules.manage`; disabled, with the reason as its
 * title, when no pack supplies the action any more or the run's host or
 * group was deleted. A fleet run can be scheduled: its target needs no id.
 */
export function ScheduleRunButton({ run }: { run: ActionRun }) {
  const canSchedule = useCan("schedules.manage")
  // Taken when the button is pressed and kept while the dialog is open:
  // the dialog resets its form whenever this changes, and the run query
  // can refetch underneath it.
  const [fromRun, setFromRun] = useState<{ run: ActionRun; action: ActionDefinition } | null>(null)

  const { data: catalog } = useQuery<ActionDefinition[]>({
    queryKey: ["actions-catalog"],
    queryFn: () => apiFetch<ActionDefinition[]>("/api/actions/"),
    staleTime: 60_000,
    enabled: canSchedule,
  })
  const action = catalog?.find((a) => a.key === run.action_key) ?? null
  if (!canSchedule) return null

  const targetDeleted = run.target_kind !== "fleet" && run.host_id === null && run.group_id === null
  const blocker = targetDeleted
    ? `the ${run.target_kind} this run targeted was deleted`
    : !catalog
      ? "loading actions…"
      : !action
        ? `no pack supplies ${run.action_key} any more`
        : null

  return (
    <>
      <button
        type="button"
        className="btn btn-sm"
        disabled={blocker !== null}
        title={blocker ?? "create a schedule with this run's action, target and settings"}
        data-testid="schedule-run"
        onClick={() => action && setFromRun({ run, action })}
      >
        Schedule…
      </button>
      {fromRun && <ScheduleActionDialog open onOpenChange={(o) => !o && setFromRun(null)} fromRun={fromRun} />}
    </>
  )
}
