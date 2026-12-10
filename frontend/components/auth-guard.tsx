'use client'

import { useEffect } from 'react'
import { usePathname } from 'next/navigation'
import { useAuth } from '@/lib/auth'
import { isAuthPage } from '@/lib/auth-pages'

export function AuthGuard({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()
  const { user, loading } = useAuth()
  const isPublic = isAuthPage(pathname)

  useEffect(() => {
    if (loading) return

    if (!user && !isPublic) {
      window.location.replace('/login')
    }

    if (user && isPublic) {
      window.location.replace('/overview')
    }
  }, [user, loading, pathname, isPublic])

  if (loading && !isPublic) return null

  return <>{children}</>
}
