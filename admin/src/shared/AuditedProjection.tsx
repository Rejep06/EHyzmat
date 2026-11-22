import { useEffect, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { adminRequest, ApiError } from '../api/http'
import type { components } from '../api/schema'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice } from './operations'

type Purpose = components['schemas']['AccessPurposeRequest']
type PurposeOption = readonly [ascii: string, label: readonly [ru: string, tk: string]]
type Access = { reason: string; attempt: number }

export function AuditedProjection<T>({ path, allowed, loading, bodyPurpose, reasons, children }: {
  path: string | null
  allowed: boolean
  loading?: boolean
  bodyPurpose?: Purpose['purpose']
  reasons: readonly PurposeOption[]
  children: (value: T, headers: Headers) => ReactNode
}) {
  const { scopeKey, withStepUp } = useAuth()
  const { pick } = useLanguage()
  const [reason, setReason] = useState('')
  const [access, setAccess] = useState<Access>()
  const query = useQuery({
    queryKey: ['audited-projection', scopeKey, path, bodyPurpose, access?.attempt],
    enabled: Boolean(path && allowed && access),
    queryFn: ({ signal }) => {
      if (!access || !path) throw new Error('Audited access requires a reason.')
      const body: Purpose | undefined = bodyPurpose ? { purpose: bodyPurpose, reason: access.reason } : undefined
      return withStepUp(() => adminRequest<T>(path, body
        ? { method: 'POST', signal, body }
        : { signal, headers: { 'X-Access-Reason': access.reason } }), signal)
    },
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  useEffect(() => {
    const close = () => setAccess(undefined)
    const visibility = () => { if (document.visibilityState === 'hidden') close() }
    window.addEventListener('focus', close)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      window.removeEventListener('focus', close)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [])

  if (loading) return <p role="status">{pick('Проверяем права…', 'Ygtyýarlyklar barlanýar…')}</p>
  if (!allowed) return <ApiNotice error={new ApiError({ code: 'FORBIDDEN_SCOPE', status: 403 })} />
  if (!path) return null
  return (
    <div className="op-stack">
      <form className="op-form" onSubmit={(event) => {
        event.preventDefault()
        const value = reason.trim()
        if ((!bodyPurpose && !reasons.some(([candidate]) => candidate === value)) || !value || value.length > 500) return
        setAccess((current) => ({ reason: value, attempt: (current?.attempt ?? 0) + 1 }))
      }}>
        <label>
          {pick('Зачем открыть запись?', 'Ýazgyny näme üçin açmaly?')}
          {bodyPurpose ? (
            <textarea required rows={2} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)}
              placeholder={pick('Краткое служебное основание', 'Gysga iş sebäbi')} />
          ) : <select value={reason} onChange={(event) => setReason(event.target.value)} required>
            <option value="">{pick('Выберите основание', 'Sebäbi saýlaň')}</option>
            {reasons.map(([code, label]) => <option key={code} value={code}>{pick(...label)}</option>)}
          </select>}
        </label>
        <div className="op-actions">
          <button className="button button-primary" type="submit" disabled={query.isFetching}>{pick('Открыть', 'Açmak')}</button>
          {access && <button className="button button-secondary" type="button" onClick={() => setAccess(undefined)}>
            {pick('Закрыть данные', 'Maglumatlary ýapmak')}
          </button>}
        </div>
      </form>
      {access && query.isFetching && <p role="status">{pick('Проверяем доступ…', 'Elýeterlilik barlanýar…')}</p>}
      {access && query.isError && <ApiNotice error={query.error} />}
      {access && query.isSuccess && !query.isFetching && children(query.data.data, query.data.headers)}
    </div>
  )
}
