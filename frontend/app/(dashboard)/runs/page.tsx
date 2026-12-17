import { Suspense } from "react"

import RunsPage from "./client-page"

/** The page and filters live in the URL, which needs a Suspense boundary in a static export. */
export default function Page() {
  return (
    <Suspense fallback={null}>
      <RunsPage />
    </Suspense>
  )
}
