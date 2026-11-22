import { useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { z, type ZodType } from 'zod'
import { ApiError } from '../api/http'
import { useLanguage } from '../i18n'
import { ErrorNotice } from '../users/verification-presentation'
import type { CommandState } from './catalog-api'

export const slug = z.string().trim().min(1).max(64).regex(/^[-a-zA-Z0-9_]+$/)
export const name = z.string().trim().min(1).max(120)
export const uuid = z.uuid()
export const workflows = ['HOME_SERVICE', 'TAXI', 'DELIVERY', 'APPOINTMENT'] as const

export function localizedWorkflow(workflow: string, pick: ReturnType<typeof useLanguage>['pick']) {
  switch (workflow) {
    case 'HOME_SERVICE': return pick('Бытовые услуги', 'Durmuş hyzmatlary')
    case 'TAXI': return pick('Такси', 'Taksi')
    case 'DELIVERY': return pick('Доставка', 'Eltip bermek')
    case 'APPOINTMENT': return pick('Услуги по записи', 'Öňünden ýazylýan hyzmatlar')
    default: return workflow
  }
}

export function CatalogPanel({ title, children }: { title: string; children: ReactNode }) {
  return <section className="verification-panel verification-card catalog-panel"><h2>{title}</h2>{children}</section>
}

export function CatalogField({ label, children }: { label: string; children: ReactNode }) {
  return <label><span>{label}</span>{children}</label>
}

export function CatalogPageStatus({ query, hasRows }: {
  query: { isError: boolean; isFetching: boolean; error: unknown; refetch: () => Promise<unknown> }
  hasRows?: boolean
}) {
  const { pick } = useLanguage()
  if (query.isError) {
    const error = query.error
    return (
      <div className="catalog-stack">
        <ErrorNotice error={error} description={error instanceof ApiError && error.status === 404
          ? pick('Запись недоступна или не найдена.', 'Ýazgy elýeterli däl ýa-da tapylmady.') : undefined} />
        <button className="button button-secondary" onClick={() => void query.refetch()}>{pick('Повторить запрос', 'Talaby gaýtalamak')}</button>
      </div>
    )
  }
  if (query.isFetching || hasRows === undefined) return <p role="status">{pick('Загрузка…', 'Ýüklenýär…')}</p>
  if (!hasRows) return <p role="status">{pick('В доступной области записей нет.', 'Elýeterli çäkde ýazgy ýok.')}</p>
  return null
}

export function CatalogPager({ cursor, next, change }: { cursor: string | null; next: string | null; change: (cursor?: string) => void }) {
  const { pick } = useLanguage()
  if (!cursor && !next) return null
  return (
    <div className="catalog-actions">
      {cursor && <button className="button button-secondary" onClick={() => change()}>{pick('Первая страница', 'Birinji sahypa')}</button>}
      {next && <button className="button button-secondary" onClick={() => change(next)}>{pick('Следующая страница', 'Indiki sahypa')}</button>}
    </div>
  )
}

export function CommandNotice({ command }: { command: CommandState }) {
  const { pick } = useLanguage()
  const error = command.error
  let description: string | undefined
  if (error instanceof ApiError) {
    if (error.status === 412) description = pick('Версия изменилась. Сверьте новые данные перед повторной отправкой.', 'Wersiýa üýtgedi. Gaýtadan ibermezden öň täze maglumatlary barlaň.')
    if (error.code === 'INVALID_TRANSITION') description = pick('Текущее состояние не позволяет выполнить действие. Проверьте обновлённые данные.', 'Häzirki ýagdaý herekete rugsat bermeýär. Täzelenen maglumatlary barlaň.')
    if (error.code === 'WORKFLOW_UNAVAILABLE') description = pick('Сценарий пока недоступен. Сверьте условия запуска и утверждённые политики.', 'Ssenariý häzir elýeterli däl. Işe goýberiş şertlerini we tassyklanan düzgünleri barlaň.')
    if (error.code === 'IDEMPOTENCY_CONFLICT') description = pick('Сервер уже связал этот ключ с другой командой. Сверьте текущее состояние.', 'Serwer bu açary başga hereket bilen baglady. Häzirki ýagdaýy barlaň.')
    if (error.code === 'CONFLICT') description = pick('Сервер сообщил о конфликте. Сверьте введённый код и текущие записи.', 'Serwer gapma-garşylyk barada habar berdi. Girizilen kody we häzirki ýazgylary barlaň.')
  }
  return (
    <>
      {error != null && <ErrorNotice error={error} description={description} />}
      {command.receipt !== null && (
        <p className="verification-notice verification-success" role="status">
          {pick('Действие подтверждено сервером.', 'Hereketi serwer tassyklady.')}
          {command.receipt && <small>{pick('ID запроса', 'Soragyň ID-si')}{' · '}{command.receipt}</small>}
        </p>
      )}
      {command.unknown && (
        <div className="catalog-stack">
          <p role="status">{command.canReplay
            ? pick('Результат неизвестен. Повтор отправит ту же команду с исходным ключом.', 'Netije näbelli. Şol bir hereket öňki açar bilen gaýtalanar.')
            : pick('Результат неизвестен. Сервер не выдаёт квитанцию для этой операции. Сначала проверьте актуальную запись, чтобы избежать дублирования.',
              'Netije näbelli. Serwer bu amal üçin kwitansiýa bermeýär. Gaýtalanmaz ýaly, ilki häzirki ýazgyny barlaň.')}</p>
          {command.canReplay ? (
            <button className="button button-secondary" disabled={command.busy} onClick={() => void command.execute()}>
              {pick('Повторить ту же команду', 'Şol hereketi gaýtalamak')}
            </button>
          ) : (
            <button className="button button-secondary" onClick={command.acknowledge}>
              {pick('Я сверил результат', 'Netijäni barladym')}
            </button>
          )}
        </div>
      )}
    </>
  )
}

export function useCatalogForm<T>(schema: ZodType<T>, submit: (input: T) => void, map?: (data: FormData) => unknown) {
  const [invalidFields, setInvalid] = useState<string[]>([])
  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const result = schema.safeParse(map ? map(form) : Object.fromEntries(form))
    if (result.success) {
      setInvalid([])
      submit(result.data)
    } else {
      setInvalid(result.error.issues.map((issue) => issue.path.join('.')).filter(Boolean))
      const field = result.error.issues[0]?.path[0]
      const input = typeof field === 'string' ? event.currentTarget.elements.namedItem(field) : null
      if (input instanceof HTMLElement) input.focus()
    }
  }
  return { onSubmit, invalidFields }
}

export function InvalidFields({ count }: { count: number }) {
  const { pick } = useLanguage()
  return count > 0 ? <p className="verification-field-error" role="alert">{pick('Проверьте поля формы.', 'Formanyň meýdanlaryny barlaň.')}</p> : null
}

export function BackTo({ to, label }: { to: string; label: string }) {
  return <Link className="verification-back" to={to}>← {label}</Link>
}
