import { useQuery, useQueryClient } from '@tanstack/react-query'
import { LockKeyhole } from 'lucide-react'
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { z, type ZodType } from 'zod'
import { adminRequest, ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice, CursorNav, FetchStatus, Panel, queryPath, useCommand, useScopedRead } from '../shared/operations'
import { planNames, policyStates, provesFreePolicy, type AppConfig, type PlanCode, type Policy, type Receipt, type ResultPage } from './billing-model'
import './billing.css'

type Translate = ReturnType<typeof useLanguage>['pick']
export const reason = z.string().trim().min(1).max(500)
export const days = z.coerce.number().int().min(1).max(366)

export function planName(code: PlanCode, pick: Translate) {
  const label = Object.hasOwn(planNames, code) ? planNames[code] : null
  return label ? pick(label[0], label[1]) : code
}

export function policyStatus(value: Policy['state'], pick: Translate) {
  const label = Object.hasOwn(policyStates, value) ? policyStates[value] : null
  return label ? pick(label[0], label[1]) : value
}

export function flag(value: boolean | null | undefined, pick: Translate) {
  return value === true ? pick('Включено', 'Işjeň') : value === false
    ? pick('Выключено', 'Öçürilen') : pick('Нет данных', 'Maglumat ýok')
}

export function useBillingConfig() {
  return useQuery({
    queryKey: ['billing-public', 'app-config'],
    queryFn: ({ signal }) => adminRequest<AppConfig>('/api/v1/app-config?client_type=admin', { signal }),
    refetchOnMount: 'always',
    refetchOnWindowFocus: true,
    retry: false,
  })
}

export function useSyntheticBilling() {
  const config = useBillingConfig()
  const flags = config.isSuccess && !config.isFetching ? config.data.data.feature_flags : null
  return import.meta.env.DEV && __HYZMAT_LOCAL_TEST_UPSTREAM__ &&
    import.meta.env.VITE_HYZMAT_SYNTHETIC_BILLING === '1' &&
    ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname) && provesFreePolicy(flags) &&
    flags?.job_paid_postings_enforced === false && flags.job_paid_promotions_enabled === false &&
    flags.insurance_new_enrollment_enabled === false
}

export function useBillingRead<T>(path: string | null) {
  return useScopedRead<T>(['billing'], path, true)
}

export function useBillingInvalidate() {
  const { scopeKey } = useAuth()
  const client = useQueryClient()
  return () => {
    void client.invalidateQueries({ queryKey: ['admin-scope', scopeKey, 'billing'] })
    void client.invalidateQueries({ queryKey: ['billing-public'] })
    void client.invalidateQueries({ queryKey: ['public-config', 'admin'] })
  }
}

export function ProtectedBilling({ title, children }: { title: string; children: ReactNode }) {
  const { pick } = useLanguage()
  const [open, setOpen] = useState(false)
  useEffect(() => {
    const suspend = () => {
      if (document.visibilityState === 'hidden') setOpen(false)
    }
    document.addEventListener('visibilitychange', suspend)
    return () => document.removeEventListener('visibilitychange', suspend)
  }, [])
  if (open) return children
  return (
    <Panel title={title}>
      <div className="op-stack">
        <p className="op-muted">{pick('Сервер проверит полномочия владельца и запросит свежий MFA при необходимости.',
          'Serwer eýäniň ygtyýaryny barlar we zerur bolsa täze MFA tassyklamasyny sorar.')}</p>
        <div className="op-actions"><button className="button button-secondary" onClick={() => setOpen(true)}>
          <LockKeyhole aria-hidden="true" size={16} />{pick('Открыть защищённые данные', 'Goralýan maglumatlary açmak')}
        </button></div>
      </div>
    </Panel>
  )
}

export function ReadStatus({ query }: { query: { isPending: boolean; isFetching: boolean; error: unknown; refetch: () => Promise<unknown> } }) {
  return <FetchStatus pending={query.isPending || query.isFetching} error={query.error} retry={() => void query.refetch()} />
}

export function BillingList<T>({
  title, path, actions, children,
}: {
  title: string; path: string
  actions?: ReactNode
  children: (items: T[]) => ReactNode
}) {
  const { pick } = useLanguage()
  const [search] = useSearchParams()
  const state = useBillingRead<ResultPage<T>>(queryPath(path, { cursor: search.get('cursor'), limit: 25 }))
  const data = state.isSuccess && !state.isFetching ? state.data.data : null
  return (
    <Panel title={title}>
      <div className="op-stack">
        <ReadStatus query={state} />
        {data && <>
          {data.results.length === 0 ? <p role="status">{pick('Записей нет.', 'Ýazgy ýok.')}</p> : children(data.results)}
          <CursorNav next={data.next_cursor} />
          {actions}
        </>}
      </div>
    </Panel>
  )
}

export function useValidatedBillingForm<T>(schema: ZodType<T>, submit: (data: T) => void | Promise<void>) {
  const { pick } = useLanguage()
  const [error, setError] = useState('')
  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const body = schema.safeParse(Object.fromEntries(new FormData(event.currentTarget)))
    if (!body.success) {
      setError(pick('Проверьте обязательные поля и допустимые значения.', 'Hökmany meýdanlary we rugsat edilen bahalary barlaň.'))
      const field = body.error.issues[0]?.path[0]
      const target = typeof field === 'string' && event.currentTarget.elements.namedItem(field)
      if (target instanceof HTMLElement) target.focus()
      return
    }
    setError('')
    void submit(body.data)
  }
  return { onSubmit, error }
}

export function ReasonField({ required = true }: { required?: boolean }) {
  const { pick } = useLanguage()
  return <label>{pick('Основание действия', 'Hereketiň esasy')}<textarea name="reason" rows={2} required={required} maxLength={500} /></label>
}

export function DateField({ name, label, required = false }: { name: string; label: string; required?: boolean }) {
  return <label>{label} · Asia/Ashgabat<input type="datetime-local" name={name} required={required} /></label>
}

export function CommandResult({
  action, onSuccess, onConflict,
}: {
  action: ReturnType<typeof useCommand<Receipt>>
  onSuccess: (value: Receipt) => void
  onConflict?: () => void
}) {
  const { pick } = useLanguage()
  const { feedback } = action
  const unknown = feedback.error instanceof ApiError && feedback.error.unknownResult
  return <div className="op-stack" aria-live="polite">
    {feedback.error != null && <ApiNotice error={feedback.error} />}
    {feedback.state === 'success' && <p className="op-notice op-success" role="status">
      {pick('Действие подтверждено сервером.', 'Hereketi serwer tassyklady.')}
    </p>}
    {action.pending && feedback.state !== 'busy' && (
      <div className="op-actions">
        <button type="button" className="button button-secondary" onClick={() => void action.retry(onSuccess, onConflict)}>
          {pick('Повторить с тем же ключом', 'Şol açar bilen gaýtalamak')}
        </button>
        <span className="op-muted">{unknown
          ? pick('Результат неизвестен. Сверьте состояние объекта.', 'Netije näbelli. Obýektiň ýagdaýyny barlaň.')
          : pick('Сохранился запрос без окончательной квитанции.', 'Gutarnykly kwitansiýasyz sorag saklandy.')}</span>
      </div>
    )}
  </div>
}

export function TestOnly({ active, children }: { active: boolean; children: ReactNode }) {
  const { pick } = useLanguage()
  return active ? <div className="op-stack">
    <p className="op-notice op-blocked" role="status">{pick('Изолированный режим. Используйте только синтетические данные и заранее заданные условия теста.',
      'Aýratyn synag tertibi. Diňe emeli maglumatlary we öňünden kesgitlenen synag şertlerini ulanyň.')}</p>{children}
  </div> : <p className="op-notice op-blocked" role="status">
    {pick('Изменение тарифов и ручных прав доступно только на подтверждённом локальном синтетическом стенде.',
      'Nyrhlary we el bilen berilýän hukuklary üýtgetmek diňe tassyklanan ýerli emeli synag meýdançasynda elýeterli.')}</p>
}
