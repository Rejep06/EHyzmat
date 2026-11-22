import { createContext, useContext, useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { adminRequest, ApiError } from '../api/http'
import type { components } from '../api/schema'
import { useAuth } from './session'

type Access = components['schemas']['EffectiveAccess']
type AccessState = {
  status: 'loading' | 'ready' | 'unavailable'
  access: Access | null
  refresh: () => void
}

const EffectiveAccessContext = createContext<AccessState>({
  status: 'unavailable', access: null, refresh: () => undefined,
})

export function useEffectiveAccess() {
  const state = useContext(EffectiveAccessContext)
  return {
    ...state,
    can: (action: string) => !!state.access?.rules.some(rule => rule.actions.includes(action)) &&
      !state.access.restrictions.some(restriction => !restriction.region_id && !restriction.category_id &&
        (restriction.kind === 'ACCOUNT' || (restriction.kind === 'ACTION' && restriction.action === action))),
  }
}

export function EffectiveAccessProvider({ children }: { children: ReactNode }) {
  const { scopeKey, refreshScope } = useAuth()
  const [view, setView] = useState<Omit<AccessState, 'refresh'>>({ status: 'loading', access: null })
  const [attempt, setAttempt] = useState(0)
  const observed = useRef<{ access: Access; etag: string | null } | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    let running = false

    async function read() {
      if (running) return
      running = true
      const previous = observed.current
      try {
        const { data, headers } = await adminRequest<Access>('/api/v1/admin/me/effective-access', {
          signal: controller.signal,
          headers: previous?.etag ? { 'If-None-Match': previous.etag } : undefined,
        })
        if (typeof data?.access_revision !== 'string' || !Array.isArray(data.rules) || !Array.isArray(data.restrictions)) {
          throw new ApiError({ code: 'INVALID_RESPONSE' })
        }
        const changed = previous !== null && previous.access.access_revision !== data.access_revision
        observed.current = { access: data, etag: headers.get('ETag') }
        setView({ status: 'ready', access: data })
        if (changed) void refreshScope()
      } catch (error) {
        if (controller.signal.aborted) return
        if (previous && error instanceof ApiError && error.status === 304) {
          setView({ status: 'ready', access: previous.access })
          return
        }
        observed.current = null
        setView({ status: 'unavailable', access: null })
        if (previous) void refreshScope()
      } finally {
        running = false
      }
    }

    const whenVisible = () => {
      if (document.visibilityState === 'visible') void read()
    }
    void read()
    window.addEventListener('focus', whenVisible)
    document.addEventListener('visibilitychange', whenVisible)
    const timer = window.setInterval(whenVisible, 60_000)
    return () => {
      controller.abort()
      window.clearInterval(timer)
      window.removeEventListener('focus', whenVisible)
      document.removeEventListener('visibilitychange', whenVisible)
    }
  }, [scopeKey, refreshScope, attempt])

  const refresh = useCallback(() => {
    setView(previous => ({ ...previous, status: previous.access ? 'ready' : 'loading' }))
    setAttempt(value => value + 1)
  }, [])

  return <EffectiveAccessContext.Provider value={{ ...view, refresh }}>
    {children}
  </EffectiveAccessContext.Provider>
}
