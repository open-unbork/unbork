"use client"

import { useState, useRef, useEffect, FormEvent } from "react"
import Link from "next/link"
import { AuthCard, AuthHeading } from "@/components/auth-background"
import { AuthError } from "@/components/auth-error"
import { Field } from "@/components/ld"
import type { AuthErrorInfo } from "@/lib/auth-errors"
import { API_BASE } from "@/lib/api"

export const LINK_INVALID = "This link is no longer valid. Ask for a new one."
const LINK_INVALID_TITLE = "Link expired or used"

/** What the reset endpoint's 400 means. fastapi-users answers a bad or
 *  used token with the bare code, and a refused password with
 *  `{code, reason}` where `reason` is the password policy's own sentence. */
export function classifyResetError(status: number | null, detail: unknown): AuthErrorInfo {
  if (status === 400 && detail === "RESET_PASSWORD_BAD_TOKEN") {
    return { kind: "reset", title: LINK_INVALID_TITLE, body: LINK_INVALID, fieldLevel: false }
  }
  const reason = (detail as { reason?: unknown } | null)?.reason
  if (status === 400 && typeof reason === "string") {
    return { kind: "reset", title: "Password not accepted", body: reason, fieldLevel: true }
  }
  if (status === 429) {
    return { kind: "reset", title: "Too many attempts", body: "Wait a minute and try again.", fieldLevel: false }
  }
  if (status !== null) {
    return {
      kind: "server",
      title: "Could not reset the password",
      body: `The server answered ${status}. Try again in a moment.`,
      fieldLevel: false,
    }
  }
  return {
    kind: "network",
    title: "Could not reset the password",
    body: "The server did not answer. Try again in a moment.",
    fieldLevel: false,
  }
}

export function ResetPasswordForm() {
  // The token is in the fragment (#token=...), which the browser never sends
  // to a server, so it stays out of every access log on the way.
  const [token] = useState<string | null>(() =>
    typeof window === "undefined" ? null : new URLSearchParams(window.location.hash.slice(1)).get("token"),
  )
  const [password, setPassword] = useState("")
  const [confirm, setConfirm] = useState("")
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState<AuthErrorInfo | null>(null)
  const [loading, setLoading] = useState(false)
  const errorRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (error) errorRef.current?.focus()
  }, [error])

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (loading || !token) return
    if (password !== confirm) {
      setError({ kind: "reset", title: "Passwords differ", body: "Type the same password in both fields.", fieldLevel: true })
      return
    }
    setError(null)
    setLoading(true)
    try {
      const res = await fetch(`${API_BASE}/api/auth/reset-password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ token, password }),
      })
      if (res.ok) {
        window.location.replace("/login?reset=done")
        return
      }
      const detail = await res.json().then((b) => b?.detail, () => null)
      setError(classifyResetError(res.status, detail))
    } catch {
      setError(classifyResetError(null, null))
    } finally {
      setLoading(false)
    }
  }

  if (!token) {
    return (
      <AuthCard>
        <div className="flex flex-col gap-5 p-7">
          <AuthHeading title="Choose a new password" sub={LINK_INVALID} />
          <Link href="/forgot-password" className="btn w-full justify-center py-[7px] hover:no-underline">
            Ask for a new link
          </Link>
        </div>
      </AuthCard>
    )
  }

  const fieldInvalid = error?.fieldLevel ? true : undefined

  return (
    <AuthCard>
      <div className="flex flex-col gap-5 p-7">
        <AuthHeading title="Choose a new password" sub="Setting it signs this account out everywhere." />

        <form onSubmit={handleSubmit} className="flex flex-col gap-3" aria-busy={loading} noValidate>
          <AuthError ref={errorRef} error={error} id="reset-error" />

          <Field label="new password" htmlFor="new-password">
            <span className="relative block">
              <input
                id="new-password"
                name="password"
                type={showPassword ? "text" : "password"}
                className="inp pr-14"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                autoComplete="new-password"
                aria-invalid={fieldInvalid}
                aria-describedby={error ? "reset-error" : undefined}
              />
              <button
                type="button"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? "Hide password" : "Show password"}
                aria-pressed={showPassword}
                className="btn btn-sm btn-ghost absolute right-1 top-1/2 -translate-y-1/2"
              >
                {showPassword ? "hide" : "show"}
              </button>
            </span>
          </Field>

          <Field label="new password again" htmlFor="confirm-password">
            <input
              id="confirm-password"
              name="confirm"
              type={showPassword ? "text" : "password"}
              className="inp"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              required
              autoComplete="new-password"
              aria-invalid={fieldInvalid}
              aria-describedby={error ? "reset-error" : undefined}
            />
          </Field>

          <button type="submit" className="btn btn-primary mt-1 w-full justify-center py-[7px]" aria-disabled={loading}>
            {loading ? "Saving…" : "Set new password"}
          </button>
        </form>

        {error?.title === LINK_INVALID_TITLE && (
          <Link href="/forgot-password" className="text-center text-[12px] text-text-2">
            Ask for a new link
          </Link>
        )}
      </div>
    </AuthCard>
  )
}
