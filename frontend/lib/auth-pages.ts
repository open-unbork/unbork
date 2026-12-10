/**
 * Pages a browser without a session may open: signing in, the first
 * account, and resetting a forgotten password (C-023). The auth guard, the
 * app shell and the 401 handler all read this one list, so a new page is
 * public in all three or in none.
 */
export const AUTH_PAGES = ["/login", "/register", "/forgot-password", "/reset-password"]

export function isAuthPage(pathname: string): boolean {
  return AUTH_PAGES.some((p) => pathname.startsWith(p))
}
