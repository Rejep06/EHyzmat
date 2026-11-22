import { useQueryClient } from '@tanstack/react-query'
import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode,
} from 'react'
import { adminRequest, ApiError, onSessionRequired, resetAdminRequests, setCsrfToken } from '../api/http'
import type { operations } from '../api/schema'
import { StepUpDialog } from './StepUpDialog'

const routes = {
  me: '/api/v1/admin/auth/me',
  login: '/api/v1/admin/auth/login',
  logout: '/api/v1/admin/auth/logout',
  reauthenticate: '/api/v1/admin/auth/reauthenticate',
} as const

export type AdminUser = operations['adminAuthMe']['responses'][200]['content']['application/json']
export type LoginInput = operations['adminAuthLogin']['requestBody']['content']['application/json']
export type MfaInput = operations['adminAuthReauthenticate']['requestBody']['content']['application/json']
type LoginResponse = operations['adminAuthLogin']['responses'][200]['content']['application/json']
type MfaResponse = operations['adminAuthReauthenticate']['responses'][200]['content']['application/json']

type Snapshot =
  | { status: 'loading'; user: null }
  | { status: 'anonymous'; user: null }
  | { status: 'unavailable'; user: null; error: unknown }
  | { status: 'authenticated'; user: AdminUser }

type AuthContext = Snapshot & {
  scopeKey: string
  sessionEnded: boolean
  checkSession: () => Promise<void>
  refreshScope: () => Promise<void>
  login: (input: LoginInput) => Promise<void>
  logout: () => Promise<void>
  withStepUp: <T>(operation: () => Promise<T>, signal?: AbortSignal) => Promise<T>
}

type AccessGate = {
  waiters: number
  promise: Promise<void>
  resolve: () => void
  reject: (error: ApiError) => void
}

const initialSnapshot: Snapshot = { status: 'loading', user: null }
const SessionContext = createContext<AuthContext | null>(null)

function actorKey(user: AdminUser | null) {
  if (!user) return 'anonymous'
  return [user.id, ...new Set([...user.roles].sort())].join(':')
}

function readUser(data: AdminUser): AdminUser {
  const { id, locale, roles } = data
  if (typeof id !== 'string' || typeof locale !== 'string'
    || !Array.isArray(roles) || roles.some((role) => typeof role !== 'string')) {
    throw new ApiError({ code: 'INVALID_RESPONSE' })
  }
  return { id, locale, roles }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [snapshot, setSnapshot] = useState<Snapshot>(initialSnapshot)
  const current = useRef<Snapshot>(initialSnapshot)
  const [revision, setRevision] = useState(0)
  const scopeRevision = useRef(0)
  const [sessionEnded, setSessionEnded] = useState(false)
  const [stepUpOpen, setStepUpOpen] = useState(false)
  const stepUpGate = useRef<AccessGate | null>(null)
  const stepUpRequest = useRef<AbortController | null>(null)
  const sessionRequest = useRef<AbortController | null>(null)
  const channel = useRef<BroadcastChannel | null>(null)
  const authBusy = useRef(false)

  const finishStepUp = useCallback((error?: ApiError) => {
    const gate = stepUpGate.current
    stepUpGate.current = null
    setStepUpOpen(false)
    if (error) {
      stepUpRequest.current?.abort()
      gate?.reject(error)
    } else {
      gate?.resolve()
    }
  }, [])

  const applySnapshot = useCallback((next: Snapshot, forceBoundary = false) => {
    const changed = actorKey(current.current.user) !== actorKey(next.user)
    if (changed || forceBoundary) {
      resetAdminRequests()
      scopeRevision.current += 1
      setRevision(scopeRevision.current)
      finishStepUp(new ApiError({ code: 'AUTH_REQUIRED', status: 401 }))
      void queryClient.cancelQueries()
      queryClient.clear()
    }
    current.current = next
    setSnapshot(next)
  }, [finishStepUp, queryClient])

  const closeSession = useCallback((reportExpiry: boolean) => {
    if (reportExpiry && current.current.user) setSessionEnded(true)
    sessionRequest.current?.abort()
    setCsrfToken()
    applySnapshot({ status: 'anonymous', user: null })
  }, [applySnapshot])

  const checkSession = useCallback(async () => {
    if (sessionRequest.current || authBusy.current) return
    const controller = new AbortController()
    sessionRequest.current = controller
    try {
      const { data } = await adminRequest<AdminUser>(routes.me, {
        signal: controller.signal,
        observeSession: false,
      })
      if (!controller.signal.aborted) {
        const user = readUser(data)
        if (actorKey(current.current.user) !== actorKey(user)) setCsrfToken()
        applySnapshot({ status: 'authenticated', user })
        setSessionEnded(false)
      }
    } catch (error) {
      if (controller.signal.aborted) return
      if (error instanceof ApiError && error.status === 401) closeSession(true)
      else applySnapshot({ status: 'unavailable', user: null, error })
    } finally {
      if (sessionRequest.current === controller) sessionRequest.current = null
    }
  }, [applySnapshot, closeSession])

  useEffect(() => {
    void checkSession()
    const stopWatching = onSessionRequired(() => closeSession(true))
    const checkVisible = () => {
      if (document.visibilityState === 'visible') void checkSession()
    }
    const verifyAccountChange = () => {
      if (authBusy.current) return
      const hadUser = current.current.user !== null
      sessionRequest.current?.abort()
      sessionRequest.current = null
      setCsrfToken()
      if (hadUser) setSessionEnded(true)
      applySnapshot({ status: 'loading', user: null }, true)
      void checkSession()
    }
    const checkRestoredPage = (event: PageTransitionEvent) => {
      if (event.persisted) verifyAccountChange()
    }
    const syncChannel = typeof BroadcastChannel === 'undefined'
      ? null
      : new BroadcastChannel('hyzmat-admin-session')
    if (syncChannel) syncChannel.addEventListener('message', verifyAccountChange)
    channel.current = syncChannel
    window.addEventListener('pageshow', checkRestoredPage)
    window.addEventListener('focus', checkVisible)
    document.addEventListener('visibilitychange', checkVisible)
    return () => {
      stopWatching()
      window.removeEventListener('pageshow', checkRestoredPage)
      window.removeEventListener('focus', checkVisible)
      document.removeEventListener('visibilitychange', checkVisible)
      syncChannel?.close()
      channel.current = null
      sessionRequest.current?.abort()
      sessionRequest.current = null
      stepUpRequest.current?.abort()
    }
  }, [applySnapshot, checkSession, closeSession])

  const refreshScope = useCallback(async () => {
    sessionRequest.current?.abort()
    sessionRequest.current = null
    applySnapshot(current.current, true)
    await checkSession()
  }, [applySnapshot, checkSession])

  const login = useCallback(async (input: LoginInput) => {
    authBusy.current = true
    sessionRequest.current?.abort()
    setCsrfToken()
    try {
      const { data } = await adminRequest<LoginResponse>(routes.login, {
        method: 'POST', body: input, observeSession: false,
      })
      applySnapshot({ status: 'authenticated', user: readUser(data) }, true)
      setCsrfToken(data.csrf_token)
      setSessionEnded(false)
      channel.current?.postMessage('changed')
    } catch (error) {
      if (!(error instanceof ApiError && error.unknownResult)) throw error
      const observed = await adminRequest<AdminUser>(routes.me, { observeSession: false }).catch(() => null)
      if (!observed) throw error
      applySnapshot({ status: 'authenticated', user: readUser(observed.data) }, true)
      setSessionEnded(false)
      channel.current?.postMessage('changed')
    } finally {
      authBusy.current = false
    }
  }, [applySnapshot])

  const logout = useCallback(async () => {
    authBusy.current = true
    sessionRequest.current?.abort()
    try {
      await adminRequest(routes.logout, { method: 'POST', responseType: 'none', observeSession: false })
    } catch (error) {
      if (!(error instanceof ApiError)) throw error
      if (error.status !== 401) {
        if (!error.unknownResult) throw error
        const revoked = await adminRequest<AdminUser>(routes.me, { observeSession: false })
          .then(() => false, (failure: unknown) => failure instanceof ApiError && failure.status === 401)
        if (!revoked) throw error
      }
    } finally {
      authBusy.current = false
    }
    closeSession(false)
    channel.current?.postMessage('changed')
  }, [closeSession])

  const withStepUp = useCallback(async <T,>(operation: () => Promise<T>, signal?: AbortSignal): Promise<T> => {
    signal?.throwIfAborted()
    const revisionAtRequest = scopeRevision.current
    try {
      return await operation()
    } catch (error) {
      if (!(error instanceof ApiError && error.code === 'ADMIN_REAUTH_REQUIRED')) throw error
    }
    signal?.throwIfAborted()
    if (!current.current.user || scopeRevision.current !== revisionAtRequest) {
      throw new ApiError({ code: 'AUTH_REQUIRED', status: 401 })
    }
    if (!stepUpGate.current) {
      let resolve!: AccessGate['resolve']
      let reject!: AccessGate['reject']
      const promise = new Promise<void>((done, fail) => {
        resolve = done
        reject = fail
      })
      stepUpGate.current = { promise, resolve, reject, waiters: 0 }
      setStepUpOpen(true)
    }
    const gate = stepUpGate.current
    gate.waiters += 1
    let onAbort: (() => void) | undefined
    try {
      if (signal) {
        const cancelled = new Promise<never>((_, reject) => {
          onAbort = () => reject(signal.reason)
          signal.addEventListener('abort', onAbort, { once: true })
        })
        await Promise.race([gate.promise, cancelled])
      } else {
        await gate.promise
      }
    } finally {
      if (onAbort) signal?.removeEventListener('abort', onAbort)
      gate.waiters -= 1
      if (gate.waiters === 0 && stepUpGate.current === gate) {
        finishStepUp(new ApiError({ code: 'MFA_CANCELLED' }))
      }
    }
    signal?.throwIfAborted()
    if (scopeRevision.current !== revisionAtRequest) {
      throw new ApiError({ code: 'AUTH_REQUIRED', status: 401 })
    }
    return operation()
  }, [finishStepUp])

  const verifyMfa = useCallback(async (input: MfaInput) => {
    const revisionAtRequest = scopeRevision.current
    const controller = new AbortController()
    stepUpRequest.current = controller
    try {
      const { data } = await adminRequest<MfaResponse>(routes.reauthenticate, {
        body: input, method: 'POST', signal: controller.signal,
      })
      if (scopeRevision.current === revisionAtRequest) {
        setCsrfToken(data.csrf_token)
        finishStepUp()
      }
    } finally {
      if (stepUpRequest.current === controller) stepUpRequest.current = null
    }
  }, [finishStepUp])

  const cancelStepUp = useCallback(() => {
    finishStepUp(new ApiError({ code: 'MFA_CANCELLED' }))
  }, [finishStepUp])

  const value = useMemo<AuthContext>(() => ({
    ...snapshot,
    scopeKey: [actorKey(snapshot.user), revision].join(':'),
    sessionEnded,
    checkSession,
    refreshScope,
    login,
    logout,
    withStepUp,
  }), [snapshot, revision, sessionEnded, checkSession, refreshScope, login, logout, withStepUp])

  return (
    <SessionContext.Provider value={value}>
      {children}
      {stepUpOpen && <StepUpDialog onConfirm={verifyMfa} onCancel={cancelStepUp} />}
    </SessionContext.Provider>
  )
}

export function useAuth() {
  const context = useContext(SessionContext)
  if (!context) throw new Error('AuthProvider is required.')
  return context
}
