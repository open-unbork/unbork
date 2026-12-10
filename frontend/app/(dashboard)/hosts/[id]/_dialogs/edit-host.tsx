"use client"

import { useState } from "react"
import { useApiMutation } from "@/lib/mutations"
import { apiFetch } from "@/lib/api"
import { can, useAuth, useCan } from "@/lib/auth"
import { Banner, Field, Modal } from "@/components/ld"
import { GroupMultiSelect } from "@/components/group-multi-select"
import { ROLLBACK_MODE_HINT, ROLLBACK_MODE_LABEL } from "@/components/rollback"
import type { Host, HostGroup, RollbackMode, SSHKey } from "@/lib/types"

export function EditHostDialog({
  hostId,
  host,
  sshKeys,
  groups,
  onClose,
}: {
  hostId: number
  host: Host
  sshKeys: SSHKey[] | undefined
  groups: HostGroup[] | undefined
  onClose: () => void
}) {
  const [hostname, setHostname] = useState(host.hostname)
  const [ip, setIp] = useState(host.ip_address)
  const [sshPort, setSshPort] = useState(host.ssh_port)
  const [sshUser, setSshUser] = useState(host.ssh_user)
  const [sshKeyId, setSshKeyId] = useState<number | null>(host.ssh_key_id)
  const [groupIds, setGroupIds] = useState<number[]>(host.group_ids ?? [])
  const [stateful, setStateful] = useState(!!host.stateful)
  const [rollbackMode, setRollbackMode] = useState<RollbackMode | "default">(host.rollback_mode ?? "default")
  // The rollback policy is this host's own config: config.edit here.
  const canEditPolicy = useCan("config.edit")
  const defaultMode: RollbackMode = stateful ? "confirm" : "auto"
  const [isProtected, setIsProtected] = useState(!!host.protected)
  // Setting protection needs config.edit here; lifting it needs an admin:
  // LIFT_PROTECTION_PERMISSION in backend/app/api/hosts.py, kept in step.
  const canLift = useCan("settings.manage")
  const protectionLocked = !canEditPolicy || (!!host.protected && !canLift)
  // Where unbork connects to (name, address, port, user, key) takes
  // config.edit everywhere, not just on this host; the API refuses it.
  const { user } = useAuth()
  const lockConnection = !can(user, "config.edit")

  const saveMutation = useApiMutation({
    mutationFn: (data: Record<string, unknown>) => apiFetch(`/api/hosts/${hostId}`, { method: "PUT", body: JSON.stringify(data) }),
    invalidateKeys: [["host", hostId], ["host-effective-rules", hostId]],
    onSuccess: onClose,
  })

  function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    saveMutation.mutate({
      hostname,
      ip_address: ip,
      ssh_port: sshPort,
      ssh_user: sshUser,
      ssh_key_id: sshKeyId,
      group_ids: groupIds,
      ...(canEditPolicy ? { stateful, rollback_mode: rollbackMode } : {}),
      ...(isProtected !== !!host.protected ? { protected: isProtected } : {}),
    })
  }

  return (
    <Modal
      title="Edit host"
      w={520}
      onClose={onClose}
      onSubmit={onSubmit}
      footer={
        <>
          <button type="button" className="btn ml-auto" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn btn-primary" disabled={saveMutation.isPending}>{saveMutation.isPending ? "Saving…" : "Save changes"}</button>
        </>
      }
    >
      {lockConnection && (
        <Banner>Changing the address, port, user or SSH key needs config editing on every host. You can change this host&apos;s groups.</Banner>
      )}
      <Field label="hostname" htmlFor="edit-hostname">
        <input id="edit-hostname" disabled={lockConnection} className="inp mono" value={hostname} onChange={(e) => setHostname(e.target.value)} required />
      </Field>
      <div className="grid gap-[11px] grid-cols-1 sm:grid-cols-[1fr_100px]">
        <Field label="ip address" htmlFor="edit-ip">
          <input id="edit-ip" disabled={lockConnection} className="inp mono" value={ip} onChange={(e) => setIp(e.target.value)} required />
        </Field>
        <Field label="ssh port" htmlFor="edit-ssh-port">
          <input id="edit-ssh-port" disabled={lockConnection} type="number" min={1} max={65535} className="inp mono num" value={sshPort} onChange={(e) => setSshPort(Number(e.target.value))} required />
        </Field>
      </div>
      <Field label="ssh user" htmlFor="edit-ssh-user">
        <input id="edit-ssh-user" disabled={lockConnection} className="inp mono" value={sshUser} onChange={(e) => setSshUser(e.target.value)} required />
      </Field>
      <Field label="ssh key" htmlFor="edit-ssh-key">
        <select id="edit-ssh-key" disabled={lockConnection} className="inp" value={sshKeyId ?? ""} onChange={(e) => setSshKeyId(e.target.value ? Number(e.target.value) : null)}>
          <option value="">No SSH key</option>
          {sshKeys?.map((key) => <option key={key.id} value={key.id}>{key.name}{key.is_default ? " (default)" : ""}</option>)}
        </select>
      </Field>

      {groups && groups.length > 0 && <GroupMultiSelect groups={groups} selected={groupIds} onChange={setGroupIds} />}

      <fieldset className="m-0 flex flex-col gap-2 border-0 p-0" data-testid="edit-rollback">
        <span className="tt">rollback</span>
        <label className="flex items-center gap-2 text-[12px]">
          <input id="edit-stateful" type="checkbox" disabled={!canEditPolicy} checked={stateful} onChange={(e) => setStateful(e.target.checked)} />
          Stateful (holds data that must not be reverted silently)
        </label>
        <Field label="rollback mode" htmlFor="edit-rollback-mode">
          <select id="edit-rollback-mode" disabled={!canEditPolicy} className="inp" value={rollbackMode} onChange={(e) => setRollbackMode(e.target.value as RollbackMode | "default")}>
            <option value="default">Default ({ROLLBACK_MODE_LABEL[defaultMode]})</option>
            <option value="auto">{ROLLBACK_MODE_LABEL.auto}</option>
            <option value="confirm">{ROLLBACK_MODE_LABEL.confirm}</option>
            <option value="never">{ROLLBACK_MODE_LABEL.never}</option>
          </select>
        </Field>
        <span className="text-[11px] text-text-3">
          {ROLLBACK_MODE_LABEL[rollbackMode === "default" ? defaultMode : rollbackMode]}:{" "}
          {ROLLBACK_MODE_HINT[rollbackMode === "default" ? defaultMode : rollbackMode]}.
        </span>
      </fieldset>

      <fieldset className="m-0 flex flex-col gap-1 border-0 p-0" data-testid="edit-protection">
        <span className="tt">protection</span>
        <label className="flex items-center gap-2 text-[12px]">
          <input id="edit-protected" type="checkbox" disabled={protectionLocked} checked={isProtected} onChange={(e) => setIsProtected(e.target.checked)} />
          Protected (unbork never writes configuration here)
        </label>
        <span className="text-[11px] text-text-3">
          {host.protected && !canLift
            ? "Only an admin can lift protection."
            : "Syncs, CA deploys and actions that do not opt in are refused; collection, drift checks and metrics keep running."}
        </span>
      </fieldset>

      {saveMutation.error && <Banner tone="danger">{saveMutation.error.message}</Banner>}
    </Modal>
  )
}
