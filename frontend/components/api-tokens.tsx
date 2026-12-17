"use client"

import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { apiFetch } from "@/lib/api"
import { useApiMutation } from "@/lib/mutations"
import { shortAgo } from "@/lib/fleet"
import { useAuth } from "@/lib/auth"
import type { ApiToken, ApiTokenCreated } from "@/lib/types"
import { Banner, Confirm, Copy, Empty, Field, Modal, Panel, Tag } from "@/components/ld"

const EXPIRY: { label: string; days: number | null }[] = [
  { label: "30 days", days: 30 },
  { label: "90 days", days: 90 },
  { label: "1 year", days: 365 },
  { label: "never", days: null },
]

function tokenState(t: ApiToken): { label: string; tone: "idle" | "danger" | "ok" } {
  if (t.revoked_at) return { label: "revoked", tone: "idle" }
  if (t.expires_at && new Date(t.expires_at) <= new Date()) return { label: "expired", tone: "danger" }
  return { label: "active", tone: "ok" }
}

function expiryText(t: ApiToken): string {
  if (!t.expires_at) return "no expiry"
  const d = new Date(t.expires_at)
  return d > new Date() ? `expires ${d.toLocaleDateString()}` : `expired ${d.toLocaleDateString()}`
}

function TokenRows({ tokens, onRevoke }: { tokens: ApiToken[]; onRevoke: (t: ApiToken) => void }) {
  return (
    <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
      {tokens.map((t) => {
        const st = tokenState(t)
        return (
          <li key={t.id} className="flex flex-wrap items-center gap-2 px-[11px] py-2 text-[11.5px]">
            <span className="font-medium text-text">{t.name}</span>
            <span className="mono text-text-3">{t.token_prefix}…</span>
            <Tag tone={st.tone}>{st.label}</Tag>
            <span className="text-text-3">{t.permissions ? t.permissions.join(", ") : "all of the owner's permissions"}</span>
            <span className="text-text-3">· {expiryText(t)}</span>
            <span className="text-text-3">· {t.last_used_at ? `used ${shortAgo(t.last_used_at)} ago` : "never used"}</span>
            {!t.revoked_at && (
              <button type="button" className="btn btn-sm btn-ghost ml-auto" onClick={() => onRevoke(t)}>
                Revoke
              </button>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** Settings → Access: the signed-in user's own tokens. */
export function ApiTokensPanel() {
  const { user } = useAuth()
  const { data: tokens } = useQuery<ApiToken[]>({ queryKey: ["api-tokens"], queryFn: () => apiFetch<ApiToken[]>("/api/users/me/tokens"), retry: false })
  const [createOpen, setCreateOpen] = useState(false)
  const [name, setName] = useState("")
  const [days, setDays] = useState<number | null>(90)
  const [limit, setLimit] = useState(false)
  const [chosen, setChosen] = useState<string[]>([])
  const [created, setCreated] = useState<ApiTokenCreated | null>(null)
  const [revoking, setRevoking] = useState<ApiToken | null>(null)

  const held = user?.permissions ?? []
  const createMutation = useApiMutation({
    mutationFn: (body: { name: string; expires_in_days: number | null; permissions: string[] | null }) =>
      apiFetch<ApiTokenCreated>("/api/users/me/tokens", { method: "POST", body: JSON.stringify(body) }),
    invalidateKeys: [["api-tokens"]],
    onSuccess: (t) => {
      setCreateOpen(false)
      setCreated(t)
    },
  })
  const revokeMutation = useApiMutation({
    mutationFn: (id: number) => apiFetch(`/api/users/me/tokens/${id}`, { method: "DELETE" }),
    invalidateKeys: [["api-tokens"]],
    successMessage: "Token revoked",
    onSuccess: () => setRevoking(null),
  })

  function openCreate() {
    setName("")
    setDays(90)
    setLimit(false)
    setChosen([])
    createMutation.reset()
    setCreateOpen(true)
  }

  return (
    <Panel title="api tokens" meta="for scripts and CI: Authorization: Bearer">
      <div className="flex flex-col gap-2 p-[11px]">
        <span className="text-[11.5px] text-text-3">A token acts as you, never with more rights, and can be limited to fewer. It cannot manage tokens or change your password.</span>
        <div>
          <button type="button" className="btn btn-sm" onClick={openCreate}>
            New token…
          </button>
        </div>
      </div>
      {tokens && tokens.length > 0 ? <TokenRows tokens={tokens} onRevoke={setRevoking} /> : <Empty title="No tokens" note="Create one to call the API from a script." />}

      {createOpen && (
        <Modal
          title="New API token"
          w={480}
          onClose={() => setCreateOpen(false)}
          onSubmit={(e) => {
            e.preventDefault()
            createMutation.mutate({ name: name.trim(), expires_in_days: days, permissions: limit ? chosen : null })
          }}
          footer={
            <>
              <button type="button" className="btn ml-auto" onClick={() => setCreateOpen(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={!name.trim() || (limit && chosen.length === 0) || createMutation.isPending}>
                {createMutation.isPending ? "Creating…" : "Create token"}
              </button>
            </>
          }
        >
          <Field label="name" htmlFor="token-name" hint="what uses it">
            <input id="token-name" className="inp" value={name} onChange={(e) => setName(e.target.value)} maxLength={100} required />
          </Field>
          <Field label="expires" htmlFor="token-expiry">
            <select id="token-expiry" className="inp" value={days === null ? "never" : String(days)} onChange={(e) => setDays(e.target.value === "never" ? null : Number(e.target.value))}>
              {EXPIRY.map((x) => (
                <option key={x.label} value={x.days === null ? "never" : String(x.days)}>
                  {x.label}
                </option>
              ))}
            </select>
          </Field>
          <label className="flex items-center gap-2 text-xs text-text">
            <input type="checkbox" checked={limit} onChange={(e) => setLimit(e.target.checked)} />
            limit to some of my permissions
          </label>
          {limit && (
            <div className="grid gap-1" style={{ gridTemplateColumns: "1fr 1fr" }}>
              {held.map((p) => (
                <label key={p} className="mono flex items-center gap-2 text-[11.5px] text-text">
                  <input type="checkbox" checked={chosen.includes(p)} onChange={(e) => setChosen((c) => (e.target.checked ? [...c, p] : c.filter((x) => x !== p)))} />
                  {p}
                </label>
              ))}
            </div>
          )}
          {createMutation.error && <Banner tone="danger">{createMutation.error.message}</Banner>}
        </Modal>
      )}

      {created && (
        <Modal
          title="Copy your token"
          meta={created.name}
          w={520}
          onClose={() => setCreated(null)}
          footer={
            <button type="button" className="btn btn-primary ml-auto" onClick={() => setCreated(null)}>
              Done
            </button>
          }
        >
          <Banner tone="warn">This is the only time the token is shown. unbork keeps only a hash of it.</Banner>
          <div className="flex items-center gap-2">
            <code className="mono trunc flex-1 rounded border border-line bg-surface-2 px-2 py-1.5 text-[11.5px]" data-testid="new-api-token">
              {created.token}
            </code>
            <Copy text={created.token} />
          </div>
          <span className="mono text-[11px] text-text-3">curl -H &quot;Authorization: Bearer {created.token_prefix}…&quot; {typeof window !== "undefined" ? window.location.origin : ""}/api/hosts</span>
        </Modal>
      )}

      <Confirm
        open={revoking !== null}
        onOpenChange={(o) => !o && setRevoking(null)}
        title="Revoke token"
        description={revoking ? `${revoking.name} (${revoking.token_prefix}…) stops working at once. This cannot be undone.` : ""}
        confirmLabel="Revoke"
        variant="destructive"
        loading={revokeMutation.isPending}
        onConfirm={() => {
          if (revoking) revokeMutation.mutate(revoking.id)
        }}
      />
    </Panel>
  )
}

/** Users → Edit: an admin sees an account's tokens and can revoke them. */
export function UserTokensPanel({ userId }: { userId: number }) {
  const { data: tokens } = useQuery<ApiToken[]>({ queryKey: ["admin-user-tokens", userId], queryFn: () => apiFetch<ApiToken[]>(`/api/admin/users/${userId}/tokens`), retry: false })
  const [revoking, setRevoking] = useState<ApiToken | null>(null)
  const revokeMutation = useApiMutation({
    mutationFn: (id: number) => apiFetch(`/api/admin/tokens/${id}`, { method: "DELETE" }),
    invalidateKeys: [["admin-user-tokens", userId]],
    successMessage: "Token revoked",
    onSuccess: () => setRevoking(null),
  })
  const live = (tokens ?? []).filter((t) => !t.revoked_at)
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-xs font-medium text-text">API tokens</span>
      {live.length ? <TokenRows tokens={live} onRevoke={setRevoking} /> : <span className="tt">No active tokens.</span>}
      <Confirm
        open={revoking !== null}
        onOpenChange={(o) => !o && setRevoking(null)}
        title="Revoke token"
        description={revoking ? `${revoking.name} (${revoking.token_prefix}…) stops working at once. This cannot be undone.` : ""}
        confirmLabel="Revoke"
        variant="destructive"
        loading={revokeMutation.isPending}
        onConfirm={() => {
          if (revoking) revokeMutation.mutate(revoking.id)
        }}
      />
    </div>
  )
}
