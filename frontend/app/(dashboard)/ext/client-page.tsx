"use client"

import { useSearchParams } from "next/navigation"
import { canAnywhere, useAuth } from "@/lib/auth"
import { findPage } from "@/lib/extension-lists"
import { Empty, PageHead } from "@/components/ld"

/**
 * Renders the extension page named by `?page=` (`pages` in
 * `lib/extensions.ts`). Community has none, so here it always says "Page
 * not found", as it does for a key nobody registered or a user without the
 * page's permission.
 */
export default function ExtensionPage() {
  const search = useSearchParams()
  const { user } = useAuth()
  const page = findPage(search.get("page"))
  if (!page || (page.permission && !canAnywhere(user, page.permission))) {
    return <Empty title="Page not found" />
  }
  const { Component } = page
  return (
    <>
      <PageHead title={page.title} />
      <div className="scroll flex-1 p-3.5">
        <Component />
      </div>
    </>
  )
}
