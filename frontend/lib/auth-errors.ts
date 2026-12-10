export type AuthErrorKind =
  | "credentials"
  | "network"
  | "server"
  | "unavailable"
  | "unknown"
  | "external"
  | "reset"

export interface AuthErrorInfo {
  kind: AuthErrorKind
  title: string
  body: string
  fieldLevel: boolean
}

export function classifyAuthError(status: number | null): AuthErrorInfo {
  if (status === 400 || status === 401 || status === 422) {
    return {
      kind: "credentials",
      title: "Incorrect email or password",
      body: "Check your credentials and try again.",
      fieldLevel: true,
    }
  }
  if (status === null || status === 502 || status === 504) {
    return {
      kind: "network",
      title: "Cannot reach the unbork backend",
      body: "Check your reverse proxy or server status. If you're using Tailscale or a VPN, confirm you're connected.",
      fieldLevel: false,
    }
  }
  if (status === 503) {
    return {
      kind: "unavailable",
      title: "unbork is starting up",
      body: "The server or database is currently unavailable. Wait a moment and try again.",
      fieldLevel: false,
    }
  }
  if (status >= 500) {
    return {
      kind: "server",
      title: "Server error",
      body: "A server error occurred. Check your unbork logs for details.",
      fieldLevel: false,
    }
  }
  return {
    kind: "unknown",
    title: "Sign in failed",
    body: "Something went wrong. Try again in a moment.",
    fieldLevel: false,
  }
}

/** Why a directory sign-in (SSO, LDAP) was refused, keyed by the code the
 *  backend's `ExternalLoginRefused` carries. An SSO callback redirects to
 *  `/login?sso_error=<code>`; the login page shows this. */
const EXTERNAL_LOGIN_ERRORS: Record<string, string> = {
  no_access: "Your directory account is not in any group that has access. Ask an administrator.",
  not_provisioned: "You do not have an account here yet. Ask an administrator for one.",
  email_in_use:
    "An account with your email address already exists. Ask an administrator to link it to your directory account.",
  disabled: "Your account is disabled.",
  no_email: "Your identity provider did not send an email address for your account.",
  bad_email: "Your identity provider sent an email address that cannot be used.",
  directory_unavailable: "The directory could not be reached. Try again, or ask an administrator.",
  unknown_provider: "This sign-in method is no longer available. Reload the page.",
}

export function classifyExternalLoginError(code: string): AuthErrorInfo {
  return {
    kind: "external",
    title: "Directory sign-in refused",
    body: EXTERNAL_LOGIN_ERRORS[code] ?? "Signing in through your identity provider failed. Try again, or ask an administrator.",
    fieldLevel: false,
  }
}

export const LINK_INVALID = "This link is no longer valid. Ask for a new one."
export const LINK_INVALID_TITLE = "Link expired or used"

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
