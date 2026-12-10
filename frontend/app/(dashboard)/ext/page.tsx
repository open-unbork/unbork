import { Suspense } from "react"

import ExtensionPage from "./client-page"

/**
 * An extension's page, `/ext?page=<key>`. A query parameter, not a
 * `[key]` segment: the backend serves dynamic segments of digits only, on
 * purpose. The Suspense boundary is required by `useSearchParams` in a
 * static export.
 */
export default function Page() {
  return (
    <Suspense fallback={null}>
      <ExtensionPage />
    </Suspense>
  )
}
