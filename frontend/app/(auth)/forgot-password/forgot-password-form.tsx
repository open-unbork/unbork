"use client"

import { useState, FormEvent } from "react"
import Link from "next/link"
import { AuthCard, AuthHeading } from "@/components/auth-background"
import { Banner, Field } from "@/components/ld"
import { API_BASE } from "@/lib/api"

/** The one answer, whatever the address. The server answers 202 for an
 *  unknown address too, so that the page never says whether an account
 *  exists; this text does the same. */
export const FORGOT_SENT =
  "If that address has an account with a password, a link is on its way. No email? Ask an administrator to reset it."

export function ForgotPasswordForm() {
  const [email, setEmail] = useState("")
  const [loading, setLoading] = useState(false)
  const [sent, setSent] = useState(false)
  const [throttled, setThrottled] = useState(false)

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (loading || !email.trim()) return
    setLoading(true)
    setThrottled(false)
    try {
      const res = await fetch(`${API_BASE}/api/auth/forgot-password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ email: email.trim() }),
      })
      if (res.status === 429) {
        setThrottled(true)
        return
      }
      // Anything else, a malformed address included, gets the same answer.
      setSent(true)
    } catch {
      setSent(true)
    } finally {
      setLoading(false)
    }
  }

  return (
    <AuthCard>
      <div className="flex flex-col gap-5 p-7">
        <AuthHeading title="Forgot password" sub="We will email you a link to choose a new one." />

        <div role="status" aria-live="polite">
          {sent && <Banner tone="ok" role={null}>{FORGOT_SENT}</Banner>}
          {throttled && (
            <Banner tone="warn" role={null}>
              Too many requests for that address. Wait a few minutes and try again.
            </Banner>
          )}
        </div>

        {!sent && (
          <form onSubmit={handleSubmit} className="flex flex-col gap-3" aria-busy={loading} noValidate>
            <Field label="email" htmlFor="forgot-email">
              <input
                id="forgot-email"
                name="email"
                type="email"
                inputMode="email"
                className="inp"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                autoComplete="email"
              />
            </Field>
            <button type="submit" className="btn btn-primary mt-1 w-full justify-center py-[7px]" aria-disabled={loading}>
              {loading ? "Sending…" : "Send reset link"}
            </button>
          </form>
        )}

        <Link href="/login" className="text-center text-[12px] text-text-2">
          Back to sign in
        </Link>
      </div>
    </AuthCard>
  )
}
