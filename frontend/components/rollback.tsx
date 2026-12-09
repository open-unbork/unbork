"use client"

import { useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"

import { Banner, Confirm, Tag } from "@/components/ld"
import { apiFetch, ApiError } from "@/lib/api"
import { useCan } from "@/lib/auth"
import { shortAgo } from "@/lib/fleet"
import { showError, showSuccess } from "@/lib/toast"
import { formatTimestamp } from "@/lib/utils"
import type { ActionHostRun, Host, RollbackMode } from "@/lib/types"

/** The words the UI uses for each rollback mode (C-004). */
export const ROLLBACK_MODE_LABEL: Record<RollbackMode, string> = {
  auto: "Automatic",
  confirm: "Ask first",
  never: "Never",
}

export const ROLLBACK_MODE_HINT: Record<RollbackMode, string> = {
  auto: "a failed destructive run rolls the VM back on its own",
  confirm: "a failed destructive run keeps the snapshot and waits for someone to confirm the rollback",
  never: "a failed destructive run keeps the snapshot and never rolls back",
}

/** "14m32s", "2h02m", "3d4h": how long a rollback window was. */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  if (d) return `${d}d${h}h`
  if (h) return `${h}h${String(m).padStart(2, "0")}m`
  if (m) return `${m}m${String(sec).padStart(2, "0")}s`
  return `${sec}s`
}

/** A small "stateful" chip, with the effective rollback mode as its title. */
export function StatefulTag({ host }: { host: Pick<Host, "stateful" | "effective_rollback_mode" | "rollback_mode"> }) {
  if (!host.stateful) return null
  const mode = host.effective_rollback_mode
  return (
    <Tag tone="hold" title={`Holds data: rollback mode ${ROLLBACK_MODE_LABEL[mode]}${host.rollback_mode ? "" : " (default)"} — ${ROLLBACK_MODE_HINT[mode]}`}>
      stateful
    </Tag>
  )
}

/** What a protected host means, in one line (C-016). */
export const PROTECTED_HINT =
  "Protected: unbork does not write configuration to this host. Collection, drift checks and metrics still run."

/** A small "protected" chip. */
export function ProtectedTag({ host }: { host: Pick<Host, "protected"> }) {
  if (!host.protected) return null
  return (
    <Tag tone="danger" title={PROTECTED_HINT}>
      protected
    </Tag>
  )
}

/**
 * What became of one host's snapshot after a failed destructive run: a
 * rollback waiting for a person (with the buttons, for someone who may run
 * actions there), a snapshot kept for a manual restore, a rollback under
 * way, or one that ran and what it discarded. Nothing for any other row.
 */
export function HostRollbackState({ runId, hr, multiHost }: { runId: number; hr: ActionHostRun; multiHost: boolean }) {
  const queryClient = useQueryClient()
  const canRun = useCan("actions.run")
  const [asking, setAsking] = useState(false)
  const name = hr.hostname ?? `host run ${hr.id}`
  const path = `/api/actions/runs/${runId}/host-runs/${hr.id}/rollback`
  const decide = useMutation({
    mutationFn: (confirm: boolean) => apiFetch(path, { method: confirm ? "POST" : "DELETE" }),
    onSuccess: (_data, confirm) => {
      showSuccess(confirm ? `Rolling ${name} back. It restarts, which takes a few minutes.` : `${name} keeps its current state; the snapshot stays.`)
    },
    onError: (err: unknown) => {
      // A refusal says exactly why (another operation holds the host, the
      // state moved on), so it is passed on verbatim, and stays until read.
      showError(err instanceof ApiError || err instanceof Error ? err.message : "Could not do that")
    },
    onSettled: () => {
      setAsking(false)
      queryClient.invalidateQueries({ queryKey: ["action-run", runId] })
    },
  })

  const taken = hr.snapshot_taken_at ?? null
  const age = taken ? `${shortAgo(taken)} ago` : null
  const prefix = multiHost ? `${name}: ` : ""
  switch (hr.rollback_state) {
    case "awaiting_confirmation":
      return (
        <Banner tone="warn">
          <div className="flex flex-col gap-2" data-testid={`rollback-awaiting-${hr.id}`}>
            <span>
              Not rolled back: {name} asks first. Snapshot <span className="mono">{hr.snapshot_name}</span>
              {age ? ` was taken ${age}` : " is kept"}. Restoring it discards everything written since, not only this run&apos;s changes.
              {hr.unquiesce_owed ? " The host stays closed to users until you decide." : ""}
            </span>
            {canRun ? (
              <span className="flex gap-2">
                <button type="button" className="btn btn-sm btn-danger" disabled={decide.isPending} onClick={() => setAsking(true)}>
                  Roll back now
                </button>
                <button type="button" className="btn btn-sm" disabled={decide.isPending} onClick={() => decide.mutate(false)}>
                  Keep current state
                </button>
              </span>
            ) : (
              <span className="text-text-3">Someone who may run actions on this host can confirm or decline it.</span>
            )}
          </div>
          <Confirm
            open={asking}
            onOpenChange={(open) => !open && setAsking(false)}
            title={`Roll ${name} back?`}
            description={
              `Proxmox restores ${hr.snapshot_name}${taken ? `, taken ${formatTimestamp(taken)} (${age})` : ""}. ` +
              "Everything written on the host since then is lost, not only this run's changes. The machine restarts, and unbork marks the host out of sync."
            }
            confirmLabel="Roll back"
            variant="destructive"
            loading={decide.isPending}
            onConfirm={() => decide.mutate(true)}
          />
        </Banner>
      )
    case "rolling_back":
      return (
        <Banner tone="sync">
          <span data-testid={`rollback-running-${hr.id}`}>{prefix}Rolling back to {hr.snapshot_name}…</span>
        </Banner>
      )
    case "kept":
      return (
        <Banner>
          {prefix}Not rolled back. Snapshot <span className="mono">{hr.snapshot_name}</span> is kept: restore it in the hypervisor by hand if you need to.
        </Banner>
      )
    case "declined":
      return <Banner>{prefix}Rollback declined: the host keeps the state the run left it in.</Banner>
    case "rolled_back":
      return (
        <Banner>
          <span data-testid={`rollback-done-${hr.id}`}>
            {prefix}Rolled back
            {hr.snapshot_taken_at ? ` to ${formatTimestamp(hr.snapshot_taken_at)}` : ""}.
            {hr.rollback_discarded_seconds != null ? ` ${formatDuration(hr.rollback_discarded_seconds)} of writes discarded.` : ""}
          </span>
        </Banner>
      )
    case "rollback_failed":
      return <Banner tone="danger">{prefix}The rollback failed; check the host. The snapshot is kept.</Banner>
    default:
      return null
  }
}
