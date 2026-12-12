"use client"

import { useEffect, useMemo, useReducer } from "react"
import { useQuery } from "@tanstack/react-query"
import { ApiError, apiFetch } from "@/lib/api"
import { useApiMutation } from "@/lib/mutations"
import { showSuccess } from "@/lib/toast"
import { ActionParameterForm } from "@/components/action-parameter-form"
import { CronInput } from "@/components/scheduled-actions/cron-input"
import { Banner, Facts, Field, Modal, Picker, Steps } from "@/components/ld"
import Link from "next/link"
import { formValuesFromRun, wasDryRun } from "@/components/action-run-dialog"
import type {
  ActionDefinition,
  ActionRun,
  Host,
  HostGroup,
  ScheduledAction,
  ScheduledActionCreate,
  ScheduledActionTargetKind,
  ScheduledActionUpdate,
} from "@/lib/types"

export type ScheduleStep = "picker" | "parameters" | "schedule" | "review"
const STEPS: { k: ScheduleStep; label: string }[] = [
  { k: "picker", label: "Action & target" },
  { k: "parameters", label: "Parameters" },
  { k: "schedule", label: "Schedule" },
  { k: "review", label: "Review" },
]

interface ScheduleActionDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  preselected?: {
    action_key?: string
    target?: { kind: ScheduledActionTargetKind; id: number | null }
  }
  scheduledAction?: ScheduledAction
  /**
   * "Schedule…" on a finished run's page (C-018): start from that run's
   * action, target, parameters and safety flags. Read once, when the
   * dialog mounts, so mount it only while it is open.
   */
  fromRun?: { run: ActionRun; action: ActionDefinition }
}

/** What a run's settings lose or change on the way into a schedule. */
export function runScheduleNotes(run: ActionRun, action: ActionDefinition) {
  const { values, dropped } = formValuesFromRun(action, run)
  const hostCount = Math.max(1, run.host_runs?.length ?? 0)
  return {
    values,
    dropped,
    batchSize: run.parallelism >= 1 ? run.parallelism : hostCount,
    wasPreview: wasDryRun(run),
    // A schedule always runs on its whole target; a rerun named some hosts.
    narrowedHosts: run.target_host_ids?.length ?? 0,
    reportOnly: action.parameters.some((p) => p.key === "report_only" && p.type === "bool") && values["report_only"] === true,
    allAtOnce: run.parallelism === -1,
  }
}

interface State {
  step: ScheduleStep
  actionKey: string | null
  targetKind: ScheduledActionTargetKind | null
  targetId: number | null
  parameters: Record<string, unknown>
  scheduleCron: string
  enabled: boolean
  snapshotEnabled: boolean
  verifyEnabled: boolean
  autoRollback: boolean
  batchSize: number
}

type Action =
  | { type: "SET_STEP"; step: ScheduleStep }
  | { type: "SET_ACTION_KEY"; key: string | null }
  | { type: "SET_TARGET"; kind: ScheduledActionTargetKind | null; id: number | null }
  | { type: "SET_PARAMS"; params: Record<string, unknown> }
  | { type: "SET_CRON"; cron: string }
  | { type: "SET_ENABLED"; enabled: boolean }
  | { type: "SET_OPTIONS"; snapshotEnabled?: boolean; verifyEnabled?: boolean; autoRollback?: boolean; batchSize?: number }
  | { type: "RESET"; initial: State }

function reducer(state: State, action: Action): State {
  switch (action.type) {
    case "SET_STEP":
      return { ...state, step: action.step }
    case "SET_ACTION_KEY":
      // The picker re-sends the key it shows; only a real change clears the form.
      return action.key === state.actionKey ? state : { ...state, actionKey: action.key, parameters: {} }
    case "SET_TARGET":
      return { ...state, targetKind: action.kind, targetId: action.id }
    case "SET_PARAMS":
      return { ...state, parameters: action.params }
    case "SET_CRON":
      return { ...state, scheduleCron: action.cron }
    case "SET_ENABLED":
      return { ...state, enabled: action.enabled }
    case "SET_OPTIONS":
      return {
        ...state,
        snapshotEnabled: action.snapshotEnabled ?? state.snapshotEnabled,
        verifyEnabled: action.verifyEnabled ?? state.verifyEnabled,
        autoRollback: action.autoRollback ?? state.autoRollback,
        batchSize: action.batchSize ?? state.batchSize,
      }
    case "RESET":
      return action.initial
  }
}

function buildInitialState(
  preselected: ScheduleActionDialogProps["preselected"],
  scheduledAction: ScheduleActionDialogProps["scheduledAction"],
  fromRun?: ScheduleActionDialogProps["fromRun"],
): State {
  if (!scheduledAction && fromRun) {
    const { run, action } = fromRun
    const notes = runScheduleNotes(run, action)
    return {
      step: "picker",
      actionKey: run.action_key,
      targetKind: run.target_kind,
      targetId: run.host_id ?? run.group_id ?? null,
      parameters: notes.values,
      scheduleCron: "",
      enabled: false,
      snapshotEnabled: run.snapshot_enabled,
      verifyEnabled: run.verify_enabled,
      autoRollback: run.auto_rollback,
      batchSize: notes.batchSize,
    }
  }
  if (scheduledAction) {
    // Always start edit mode at the picker step too — both fields are
    // locked, so the operator sees what they're editing before touching
    // parameters. The explanation banner is rendered in PickerStep when
    // both locks are active.
    return {
      step: "picker",
      actionKey: scheduledAction.action_key,
      targetKind: scheduledAction.target_kind,
      targetId: scheduledAction.target_id,
      parameters: { ...scheduledAction.parameters },
      scheduleCron: scheduledAction.schedule_cron ?? "",
      enabled: scheduledAction.enabled,
      snapshotEnabled: scheduledAction.snapshot_enabled,
      verifyEnabled: scheduledAction.verify_enabled,
      autoRollback: scheduledAction.auto_rollback,
      batchSize: scheduledAction.batch_size,
    }
  }
  // Always start at picker — even when preselected. The picker shows the
  // locked fields and gives the operator one beat to confirm context
  // before they're asked for parameters.
  return {
    step: "picker",
    actionKey: preselected?.action_key ?? null,
    targetKind: preselected?.target?.kind ?? null,
    targetId: preselected?.target?.id ?? null,
    parameters: {},
    scheduleCron: "",
    enabled: false,
    snapshotEnabled: true,
    verifyEnabled: true,
    autoRollback: true,
    batchSize: 1,
  }
}

function nextStep(step: ScheduleStep): ScheduleStep {
  const order: ScheduleStep[] = ["picker", "parameters", "schedule", "review"]
  return order[Math.min(order.indexOf(step) + 1, order.length - 1)]
}
function prevStep(step: ScheduleStep): ScheduleStep {
  const order: ScheduleStep[] = ["picker", "parameters", "schedule", "review"]
  return order[Math.max(order.indexOf(step) - 1, 0)]
}

export function ScheduleActionDialog({ open, onOpenChange, preselected, scheduledAction, fromRun }: ScheduleActionDialogProps) {
  const isEdit = !!scheduledAction
  const initial = useMemo(() => buildInitialState(preselected, scheduledAction, fromRun), [preselected, scheduledAction, fromRun])
  const runNotes = useMemo(() => (fromRun && !scheduledAction ? runScheduleNotes(fromRun.run, fromRun.action) : null), [fromRun, scheduledAction])
  const [state, dispatch] = useReducer(reducer, initial)

  useEffect(() => {
    if (open) dispatch({ type: "RESET", initial })
  }, [open, initial])

  const { data: actions } = useQuery<ActionDefinition[]>({ queryKey: ["actions-catalog"], queryFn: () => apiFetch<ActionDefinition[]>("/api/actions/"), enabled: open, staleTime: 60_000 })
  const { data: groups } = useQuery<HostGroup[]>({ queryKey: ["groups"], queryFn: () => apiFetch<HostGroup[]>("/api/groups"), enabled: open })
  const { data: hosts } = useQuery<Host[]>({ queryKey: ["hosts"], queryFn: () => apiFetch<Host[]>("/api/hosts"), enabled: open })

  const action = useMemo(() => actions?.find((a) => a.key === state.actionKey) ?? null, [actions, state.actionKey])

  const createMutation = useApiMutation<ScheduledAction, ScheduledActionCreate>({
    mutationFn: (body) => apiFetch<ScheduledAction>("/api/scheduled-actions", { method: "POST", json: body }),
    invalidateKeys: [["scheduled-actions"], ["scheduled-actions-by-target"]],
    onSuccess: () => { showSuccess("Schedule created"); onOpenChange(false) },
  })
  const updateMutation = useApiMutation<ScheduledAction, { id: number; body: ScheduledActionUpdate }>({
    mutationFn: ({ id, body }) => apiFetch<ScheduledAction>(`/api/scheduled-actions/${id}`, { method: "PUT", json: { target_kind: state.targetKind, target_id: state.targetId, action_key: state.actionKey, ...body } }),
    invalidateKeys: [["scheduled-actions"], ["scheduled-actions-by-target"]],
    onSuccess: () => { showSuccess("Schedule updated"); onOpenChange(false) },
  })

  function canAdvance(): boolean {
    switch (state.step) {
      case "picker":
        if (!state.actionKey || !state.targetKind) return false
        if (state.targetKind === "fleet") return true
        return state.targetId !== null
      case "parameters":
        return action !== null
      case "schedule":
        return state.scheduleCron.trim().length > 0
      case "review":
        return true
    }
  }

  function handleSubmit() {
    if (!state.actionKey || !state.targetKind) return
    if (isEdit && scheduledAction) {
      updateMutation.mutate({
        id: scheduledAction.id,
        body: { parameters: state.parameters, schedule_cron: state.scheduleCron, enabled: state.enabled, snapshot_enabled: state.snapshotEnabled, verify_enabled: state.verifyEnabled, auto_rollback: state.autoRollback, batch_size: state.batchSize },
      })
    } else {
      createMutation.mutate({
        action_key: state.actionKey, target_kind: state.targetKind, target_id: state.targetKind === "fleet" ? null : state.targetId,
        parameters: state.parameters, schedule_cron: state.scheduleCron, enabled: state.enabled,
        snapshot_enabled: state.snapshotEnabled, verify_enabled: state.verifyEnabled, auto_rollback: state.autoRollback, batch_size: state.batchSize,
      })
    }
  }

  const submitting = createMutation.isPending || updateMutation.isPending
  const submitError = createMutation.error || updateMutation.error

  const targetLabel = (() => {
    if (state.targetKind === "host") return hosts?.find((h) => h.id === state.targetId)?.hostname ?? (state.targetId ? `host #${state.targetId}` : "—")
    if (state.targetKind === "group") return groups?.find((g) => g.id === state.targetId)?.name ?? (state.targetId ? `group #${state.targetId}` : "—")
    return "fleet (all hosts)"
  })()

  return (
    <Modal
      title={isEdit ? "Edit scheduled action" : "Schedule an action"}
      w={640}
      onClose={() => onOpenChange(false)}
      footer={
        <>
          {state.step !== "picker" && (
            <button type="button" className="btn" onClick={() => dispatch({ type: "SET_STEP", step: prevStep(state.step) })}>Back</button>
          )}
          <button type="button" className="btn ml-auto" onClick={() => onOpenChange(false)}>Cancel</button>
          {state.step === "review" ? (
            <button type="button" className="btn btn-primary" disabled={submitting} data-testid="schedule-submit" onClick={handleSubmit}>
              {submitting ? "Saving…" : isEdit ? "Save changes" : "Create schedule"}
            </button>
          ) : (
            <button type="button" className="btn btn-primary" disabled={!canAdvance()} onClick={() => dispatch({ type: "SET_STEP", step: nextStep(state.step) })}>Continue</button>
          )}
        </>
      }
    >
      <Steps steps={STEPS} current={state.step} />

      {fromRun && runNotes && (
        <>
          <div className="text-[11.5px] leading-[1.5] text-text-2" data-testid="schedule-from-run">
            From run <span className="mono text-text">#{fromRun.run.id}</span>. Add a schedule; it stays disabled until you enable it.
          </div>
          {runNotes.wasPreview && (
            <div data-testid="schedule-warn-preview"><Banner tone="warn">That run was a preview. The schedule will make real changes.</Banner></div>
          )}
          {runNotes.reportOnly && (
            <div data-testid="schedule-warn-report-only"><Banner tone="warn">
              <span className="mono">report_only</span> is on, so every scheduled run would only report. Turn it off in Parameters if that is not what you want.
            </Banner></div>
          )}
          {runNotes.dropped.length > 0 && (
            <Banner tone="warn">
              The action no longer takes <span className="mono">{runNotes.dropped.join(", ")}</span>, so {runNotes.dropped.length > 1 ? "those were" : "that was"} left out.
            </Banner>
          )}
          {runNotes.narrowedHosts > 0 && (
            <div data-testid="schedule-warn-subset"><Banner tone="warn">
              That run covered only {runNotes.narrowedHosts} {runNotes.narrowedHosts === 1 ? "host" : "hosts"} of the {fromRun.run.target_kind}. A schedule runs on all of it.
            </Banner></div>
          )}
          {runNotes.allAtOnce && (
            <Banner tone="warn">The run did all hosts at once; a schedule needs a batch size, set to {runNotes.batchSize}.</Banner>
          )}
        </>
      )}

      {state.step === "picker" && (
        <PickerStep
          actions={actions ?? []}
          groups={groups ?? []}
          hosts={hosts ?? []}
          actionKey={state.actionKey}
          targetKind={state.targetKind}
          targetId={state.targetId}
          onActionChange={(k) => dispatch({ type: "SET_ACTION_KEY", key: k })}
          onTargetChange={(kind, id) => dispatch({ type: "SET_TARGET", kind, id })}
          actionLocked={isEdit || !!preselected?.action_key || !!fromRun}
          targetLocked={isEdit || !!preselected?.target || !!fromRun}
          isEdit={isEdit}
        />
      )}

      {state.step === "parameters" && action && (
        <>
          <ActionSummary action={action} targetLabel={targetLabel} />
          <ActionParameterForm action={action} values={state.parameters} onChange={(params) => dispatch({ type: "SET_PARAMS", params })} />
          {action.parameters.length === 0 && <p className="text-[11.5px] text-text-3">This action takes no parameters.</p>}
        </>
      )}

      {state.step === "schedule" && action && (
        <>
          <ActionSummary action={action} targetLabel={targetLabel} />
          <CronInput value={state.scheduleCron} onChange={(cron) => dispatch({ type: "SET_CRON", cron })} />
          <label className="flex items-center gap-2 text-xs text-text">
            <input type="checkbox" checked={state.enabled} onChange={(e) => dispatch({ type: "SET_ENABLED", enabled: e.target.checked })} />
            Enable immediately (start firing on the next due tick)
          </label>
        </>
      )}

      {state.step === "review" && action && (
        <>
          <ActionSummary action={action} targetLabel={targetLabel} />
          <Facts
            items={[
              { k: "schedule", v: state.scheduleCron, mono: true },
              { k: "enabled", v: state.enabled ? "yes" : "no" },
              ...Object.entries(state.parameters).map(([k, v]) => ({ k, v: v === null || v === undefined ? "—" : String(v), mono: true })),
            ]}
          />

          {action.destructive && (
            <div className="flex flex-col gap-2 rounded-r border border-line bg-surface-2 p-[11px]">
              <span className="tt">destructive action options</span>
              <Toggle label="Pre-run snapshot" checked={state.snapshotEnabled} onChange={(v) => dispatch({ type: "SET_OPTIONS", snapshotEnabled: v })} />
              <Toggle label="Post-run verify" checked={state.verifyEnabled} onChange={(v) => dispatch({ type: "SET_OPTIONS", verifyEnabled: v })} />
              <Toggle label="Auto-rollback on failure" checked={state.autoRollback} onChange={(v) => dispatch({ type: "SET_OPTIONS", autoRollback: v })} />
              {state.targetKind !== "host" && (
                <Field label="batch size" htmlFor="schedule-batch-size" className="max-w-[120px]">
                  <input id="schedule-batch-size" type="number" min={1} className="inp mono num" value={state.batchSize} onChange={(e) => dispatch({ type: "SET_OPTIONS", batchSize: Math.max(1, Number(e.target.value)) })} />
                </Field>
              )}
            </div>
          )}

          {submitError && (
            <div data-testid="schedule-error"><Banner tone="danger">
              {submitError.message}
              {/* Creating answers 409 only when this target and action already have a schedule. */}
              {createMutation.error instanceof ApiError && createMutation.error.status === 409 && (
                <> <Link href="/schedules" className="underline">Open Scheduled actions</Link></>
              )}
            </Banner></div>
          )}
        </>
      )}
    </Modal>
  )
}

function PickerStep({
  actions,
  groups,
  hosts,
  actionKey,
  targetKind,
  targetId,
  onActionChange,
  onTargetChange,
  actionLocked,
  targetLocked,
  isEdit,
}: {
  actions: ActionDefinition[]
  groups: HostGroup[]
  hosts: Host[]
  actionKey: string | null
  targetKind: ScheduledActionTargetKind | null
  targetId: number | null
  onActionChange: (k: string | null) => void
  onTargetChange: (kind: ScheduledActionTargetKind | null, id: number | null) => void
  actionLocked: boolean
  targetLocked: boolean
  isEdit: boolean
}) {
  const action = actions.find((a) => a.key === actionKey) ?? null
  // Built-in pseudo-actions (sync / drift_check / collect_state) have
  // their own UI entry points — they're not surfaced for new schedules.
  // Legacy rows that already target a builtin still need to render in
  // edit mode so the locked picker can show the current value.
  const packs = actions.filter((a) => !a.key.startsWith("_builtin.") || a.key === actionKey)

  return (
    <>
      {isEdit && (
        <Banner tone="idle">Action and target are fixed. To change them, delete this schedule and create a new one.</Banner>
      )}

      <Field as="div" label="action" hint={action?.description}>
        <select value={actionKey ?? ""} disabled={actionLocked} onChange={(e) => onActionChange(e.target.value || null)} className="inp" data-testid="action-picker">
          <option value="">Select an action…</option>
          {packs.map((a) => <option key={a.key} value={a.key}>{a.name} — {a.pack_name}</option>)}
        </select>
      </Field>

      <Field as="div" label="target">
        <div className="flex gap-3.5">
          {(["host", "group", "fleet"] as const).map((kind) => {
            const disabled =
              targetLocked ||
              (kind === "fleet" && (action ? !action.supports_fleet : false)) ||
              (kind === "group" && (action ? !action.supports_group : false)) ||
              (kind === "host" && (action ? !action.supports_host : false))
            return (
              <label key={kind} className="flex items-center gap-1.5 text-xs text-text-2" style={{ opacity: disabled ? 0.4 : 1, cursor: disabled ? "not-allowed" : "pointer" }} title={disabled ? "Action does not support this target kind" : undefined}>
                <input type="radio" name="target-kind" checked={targetKind === kind} disabled={disabled} onChange={() => onTargetChange(kind, null)} data-testid={`target-${kind}`} style={{ accentColor: "var(--accent)" }} />
                <span className="capitalize">{kind}</span>
              </label>
            )
          })}
        </div>

        {targetKind === "host" && (
          <Picker
            className="mt-1.5"
            options={hosts.map((h) => ({ value: h.id, label: h.hostname, meta: h.ip_address }))}
            value={targetId}
            disabled={targetLocked}
            onChange={(id) => onTargetChange("host", id)}
            placeholder="Search hosts by name or IP…"
            empty="No host matches."
            testId="target-host-picker"
          />
        )}

        {targetKind === "group" && (
          <Picker
            className="mt-1.5"
            options={groups.map((g) => ({ value: g.id, label: g.name }))}
            value={targetId}
            disabled={targetLocked}
            onChange={(id) => onTargetChange("group", id)}
            placeholder="Search groups…"
            empty="No group matches."
            testId="target-group-picker"
          />
        )}

        {targetKind === "fleet" && <p className="mt-1.5 text-[11px] text-warn">This will run against every host in the inventory.</p>}
      </Field>
    </>
  )
}

function ActionSummary({ action, targetLabel }: { action: ActionDefinition; targetLabel: string }) {
  return (
    <div className="rounded-r border border-line bg-surface-2 px-2.5 py-2 text-[11.5px]">
      <span className="text-text">{action.name}</span>
      <span className="text-text-faint"> → </span>
      <span className="text-text-2">{targetLabel}</span>
    </div>
  )
}

function Toggle({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex items-center gap-2 text-xs text-text-2">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  )
}
