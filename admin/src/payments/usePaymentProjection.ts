import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { adminRequest, ApiError } from '../api/http'
import { useAuth } from '../auth/session'

export function usePaymentProjection<T>(path: string | null) {
  const { scopeKey, withStepUp } = useAuth()
  const [hidden, setHidden] = useState(document.visibilityState === 'hidden')
  const allowStepUp = useRef(false)
  const query = useQuery({
    queryKey: ['payment-projection', scopeKey, path],
    enabled: Boolean(path) && !hidden,
    queryFn: ({ signal }) => {
      if (!path) throw new Error('Payment projection path is missing')
      const request = () => adminRequest<T>(path, { signal })
      return allowStepUp.current ? withStepUp(request, signal) : request()
    },
    gcTime: 0,
    retry: false,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    refetchOnReconnect: true,
  })
  const { refetch, dataUpdatedAt, isFetching } = query

  useEffect(() => {
    if (!path) return
    const recheck = () => {
      if (document.visibilityState === 'visible' && !allowStepUp.current) void refetch()
    }
    const onVisibility = () => {
      const concealed = document.visibilityState === 'hidden'
      setHidden(concealed)
      if (!concealed) recheck()
    }
    const onUse = (event: PointerEvent | KeyboardEvent) => {
      if (!event.isTrusted || isFetching || !dataUpdatedAt || Date.now() - dataUpdatedAt < 45_000) return
      if (event.target instanceof Element && event.target.closest('a, button, input, select, [role="dialog"]')) return
      recheck()
    }
    window.addEventListener('focus', recheck)
    window.addEventListener('pointerdown', onUse)
    window.addEventListener('keydown', onUse)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      window.removeEventListener('focus', recheck)
      window.removeEventListener('pointerdown', onUse)
      window.removeEventListener('keydown', onUse)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [dataUpdatedAt, isFetching, path, refetch])

  async function retry() {
    if (!path || isFetching || allowStepUp.current) return
    allowStepUp.current = query.error instanceof ApiError && query.error.code === 'ADMIN_REAUTH_REQUIRED'
    try {
      await refetch()
    } finally {
      allowStepUp.current = false
    }
  }

  return {
    data: !hidden && query.isFetchedAfterMount && !isFetching && !query.isError ? query.data?.data : undefined,
    busy: Boolean(path) && (isFetching || query.isPending),
    error: query.error,
    retry,
  }
}
