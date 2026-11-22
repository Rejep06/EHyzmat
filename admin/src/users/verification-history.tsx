import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiError } from '../api/http'
import { readVerificationHistory } from './verification-api'
import { ErrorNotice, formatDate, VerificationStatus } from './verification-presentation'

const names: Record<string, [string, string]> = {
  create: ['Создана', 'Döredildi'],
  submit: ['Подана', 'Iberildi'],
  start: ['Проверка начата', 'Barlag başlandy'],
  reassign: ['Ответственный назначен заново', 'Jogapkär täzeden bellendi'],
  decide: ['Принято решение', 'Karar kabul edildi'],
}

export function VerificationHistory({ caseId, version }: { caseId: string; version: number | undefined }) {
  const { pick, locale } = useLanguage()
  const { scopeKey } = useAuth()
  const [open, setOpen] = useState(false)
  const [cursor, setCursor] = useState<string | null>(null)
  const query = useQuery({
    queryKey: ['verification-history', scopeKey, caseId, open, cursor, version],
    queryFn: ({ signal }) => readVerificationHistory(caseId, cursor, signal),
    enabled: open, gcTime: 0, retry: false, refetchOnWindowFocus: 'always',
  })
  const invalidCursor = cursor && query.error instanceof ApiError &&
    (query.error.status === 400 || query.error.code === 'ACCESS_CHANGED')
  const data = open && !query.isFetching && !query.isError ? query.data : undefined
  return (
    <section className="verification-panel verification-card">
      <h2>{pick('История проверки', 'Barlag taryhy')}</h2>
      <button type="button" className="verification-button verification-secondary" onClick={() => {
        setOpen(!open)
        setCursor(null)
      }}>{open ? pick('Свернуть историю', 'Taryhy ýap') : pick('Показать историю', 'Taryhy görkez')}</button>
      {open && query.isFetching && <p role="status">{pick('Загружаем историю…', 'Taryh ýüklenýär…')}</p>}
      {open && query.isError && <ErrorNotice error={query.error} />}
      {data?.results.length === 0 && <p>{pick('Событий нет.', 'Waka ýok.')}</p>}
      {!!data?.results.length && <ol className="verification-documents">{data.results.map((entry) => {
        const name = names[entry.command]
        return <li key={entry.version}>
          <div>
            <strong>{name ? pick(...name) : entry.command}</strong>
            <span>{formatDate(entry.occurred_at, locale)} · {pick('Версия', 'Wersiýa')} {entry.version}</span>
            {entry.staff_actor_id && <small className="verification-identifier">{entry.staff_actor_id}</small>}
          </div>
          <VerificationStatus state={entry.state} />
        </li>
      })}</ol>}
      {open && (cursor || data?.next_cursor) && (
        <div className="verification-pagination">
          {cursor && <button className="verification-button verification-secondary" type="button" onClick={() => setCursor(null)}>
            {pick('Первая страница', 'Birinji sahypa')}
          </button>}
          {data?.next_cursor && <button className="verification-button verification-secondary" type="button" onClick={() => setCursor(data.next_cursor)}>
            {pick('Следующая страница', 'Indiki sahypa')}
          </button>}
          {invalidCursor && <span>{pick('Начните с первой страницы истории.', 'Taryhyň birinji sahypasyndan başlaň.')}</span>}
        </div>
      )}
    </section>
  )
}

export function VerificationReassign({ disabled, onConfirm }: { disabled: boolean; onConfirm: (reason: string) => void }) {
  const { pick } = useLanguage()
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { if (open) dialog.current?.showModal() }, [open])
  function prepare(event: FormEvent) {
    event.preventDefault()
    if (text.trim() && !disabled) setOpen(true)
  }
  return (
    <section className="verification-panel verification-card">
      <h2>{pick('Принять проверку', 'Barlagy kabul et')}</h2>
      <form className="op-form" onSubmit={prepare}>
        <label>{pick('Основание переназначения', 'Täzeden bellemegiň esasy')}
          <textarea required rows={2} maxLength={400} value={text} onChange={(event) => setText(event.target.value)} /></label>
        <div><button className="verification-button verification-secondary" type="submit" disabled={disabled || !text.trim()}>
          {pick('Проверить переназначение', 'Täzeden bellemegi barla')}
        </button></div>
      </form>
      {open && <dialog ref={dialog} className="verification-dialog" aria-labelledby="kyc-reassign-title" onCancel={() => setOpen(false)}>
        <h2 id="kyc-reassign-title">{pick('Принять проверку на себя?', 'Barlagy öz üstüňe almalymy?')}</h2>
        <p className="verification-decision-reason">{text.trim()}</p>
        <div className="verification-form-actions">
          <button type="button" className="verification-button verification-secondary" autoFocus onClick={() => setOpen(false)}>
            {pick('Отмена', 'Ýatyr')}
          </button>
          <button type="button" className="verification-button verification-primary" disabled={disabled} onClick={() => {
            setOpen(false)
            if (!disabled) onConfirm(text.trim())
          }}>{pick('Подтвердить переназначение', 'Täzeden bellemegi tassykla')}</button>
        </div>
      </dialog>}
    </section>
  )
}
