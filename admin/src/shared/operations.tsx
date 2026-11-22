import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { AlertCircle, ChevronRight, RotateCw } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { adminRequest, ApiError, apiErrorMessage } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage, type Locale } from '../i18n'
import './operations.css'

export const uuid = z.uuid()

export function idSegment(id: string) {
  return encodeURIComponent(uuid.parse(id))
}

export function localDate(value: string | null | undefined, locale: Locale) {
  if (!value || !Number.isFinite(Date.parse(value))) return '—'
  return new Intl.DateTimeFormat(locale === 'ru' ? 'ru-RU' : 'tk-TM', {
    timeZone: 'Asia/Ashgabat', dateStyle: 'medium', timeStyle: 'short',
  }).format(new Date(value))
}

export function ashgabatToUtc(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return null
  const timestamp = Date.parse(`${value}:00+05:00`)
  return Number.isFinite(timestamp) ? new Date(timestamp).toISOString() : null
}

export function queryPath(path: string, values: Record<string, string | number | null | undefined>) {
  const params = new URLSearchParams()
  for (const [name, value] of Object.entries(values)) {
    if (value != null && value !== '') params.set(name, String(value))
  }
  return params.size ? `${path}?${params}` : path
}

export function useScopedRead<T>(key: QueryKey, path: string | null, needMfa = false, accessReason?: string) {
  const { scopeKey, withStepUp } = useAuth()
  return useQuery({
    queryKey: ['admin-scope', scopeKey, ...key, path],
    queryFn: ({ signal }) => {
      if (!path) throw new Error('No API path configured.')
      const read = () => adminRequest<T>(path, {
        signal, headers: accessReason ? { 'X-Access-Reason': accessReason } : undefined,
      })
      return needMfa ? withStepUp(read, signal) : read()
    },
    enabled: path !== null,
    gcTime: 0,
    retry: false,
    refetchOnMount: 'always',
    refetchOnWindowFocus: !needMfa,
    refetchOnReconnect: !needMfa,
  })
}

export interface Command {
  path: string
  method?: 'POST' | 'PATCH' | 'PUT' | 'DELETE'
  body?: object
  etag?: string
  idempotent?: boolean
}

type Attempt = Command & { key?: string }
type CommandFeedback = { state: 'idle' | 'busy' | 'success' | 'failed'; error?: unknown }

export function useCommand<T>(key: string) {
  const { scopeKey, withStepUp } = useAuth()
  const client = useQueryClient()
  const [feedback, setFeedback] = useState<CommandFeedback>({ state: 'idle' })
  const controller = useRef<AbortController | null>(null)
  const queryKey = ['command-pending', scopeKey, key] as const
  const pending = useQuery<Attempt | null>({
    queryKey, enabled: false, gcTime: Infinity, queryFn: async () => null,
  }).data
  useEffect(() => {
    return () => controller.current?.abort()
  }, [scopeKey, key])

  async function send(command: Attempt, onSuccess: (data: T) => void, onConflict?: () => void) {
    if (controller.current) return
    const active = new AbortController()
    controller.current = active
    setFeedback({ state: 'busy' })
    if (command.key) client.setQueryData(queryKey, command)
    try {
      const headers = new Headers()
      if (command.etag) headers.set('If-Match', command.etag)
      if (command.key) headers.set('Idempotency-Key', command.key)
      const result = await withStepUp(() => adminRequest<T>(command.path, {
        method: command.method ?? 'POST', body: command.body, headers, signal: active.signal,
      }), active.signal)
      active.signal.throwIfAborted()
      client.setQueryData(queryKey, null)
      setFeedback({ state: 'success' })
      onSuccess(result.data)
    } catch (error) {
      if (active.signal.aborted) return
      setFeedback({ state: 'failed', error })
      const conflict = error instanceof ApiError && [409, 412, 428].includes(error.status)
      const defer = error instanceof ApiError && (error.unknownResult || error.status === 429)
      const replayCsrf = error instanceof ApiError && error.code === 'CSRF_FAILED'
      if ((!defer && !replayCsrf) || !command.key) client.setQueryData(queryKey, null)
      if (conflict || (defer && !command.key)) onConflict?.()
    } finally {
      if (controller.current === active) controller.current = null
    }
  }

  return {
    feedback,
    pending: Boolean(pending),
    execute: (request: Command, onSuccess: (result: T) => void, onConflict?: () => void) => {
      if (pending || controller.current) return
      return send({ ...request, key: request.idempotent ? crypto.randomUUID() : undefined }, onSuccess, onConflict)
    },
    retry: (onSuccess: (result: T) => void, onConflict?: () => void) => {
      if (!pending || controller.current) return
      return send(pending, onSuccess, onConflict)
    },
  }
}

export function ApiNotice({ error }: { error: unknown }) {
  const { pick } = useLanguage()
  const message = error instanceof ApiError
    ? error.status === 412 || error.status === 428
      ? pick('Версия изменилась. Обновите данные и повторно проверьте решение.', 'Wersiýa üýtgedi. Maglumatlary täzeläň we karary gaýtadan barlaň.')
      : error.status === 409
        ? pick('Сервер отклонил действие из-за конфликта состояния.', 'Ýagdaý gapma-garşylygy sebäpli serwer hereketi ret etdi.')
        : apiErrorMessage(error, pick)
    : apiErrorMessage(error, pick)
  return (
    <div className="op-notice op-error" role="alert">
      <AlertCircle size={18} aria-hidden="true" />
      <div>
        <div>{message}</div>
        {error instanceof ApiError && (
          <small>{error.code}{error.requestId ? ` · ${error.requestId}` : ''}</small>
        )}
      </div>
    </div>
  )
}

export function OpPage({ title, description, actions, children }: {
  title: ReactNode; description?: ReactNode; actions?: ReactNode; children: ReactNode
}) {
  return (
    <section className="op-page">
      <header className="op-heading">
        <div><h1>{title}</h1>{description && <p>{description}</p>}</div>
        {actions && <div className="op-actions">{actions}</div>}
      </header>
      {children}
    </section>
  )
}

export function Panel({ title, children }: { title?: ReactNode; children: ReactNode }) {
  return <section className="op-panel">{title && <h2>{title}</h2>}{children}</section>
}

export function FetchStatus({ pending, error, retry }: { pending: boolean; error: unknown; retry: () => void }) {
  const { pick } = useLanguage()
  if (error) return <div className="op-stack"><ApiNotice error={error} /><RefreshButton onClick={retry} /></div>
  return pending ? <p role="status">{pick('Загрузка…', 'Ýüklenýär…')}</p> : null
}

export function RefreshButton({ onClick, disabled = false }: { onClick: () => void; disabled?: boolean }) {
  const { pick } = useLanguage()
  return <button className="button button-secondary" type="button" onClick={onClick} disabled={disabled}>
    <RotateCw size={16} aria-hidden="true" />{pick('Обновить', 'Täzelemek')}
  </button>
}

export function CursorNav({ next }: { next: string | null | undefined }) {
  const { pick } = useLanguage()
  const [params, setParams] = useSearchParams()
  const first = params.has('cursor')
  if (!first && !next) return null
  function change(value?: string) {
    const cursor = new URLSearchParams(params)
    if (value) cursor.set('cursor', value)
    else cursor.delete('cursor')
    setParams(cursor)
  }
  return (
    <nav className="op-actions" aria-label={pick('Страницы списка', 'Sanawyň sahypalary')}>
      {first && <button type="button" className="button" onClick={() => change()}>{pick('Первая страница', 'Birinji sahypa')}</button>}
      {next && <button type="button" className="button" onClick={() => change(next)}>
        {pick('Следующая страница', 'Indiki sahypa')}<ChevronRight size={16} aria-hidden="true" />
      </button>}
    </nav>
  )
}

export function Crumb({ to, children }: { to: string; children: ReactNode }) {
  return <Link className="op-crumb" to={to}>{children}</Link>
}
