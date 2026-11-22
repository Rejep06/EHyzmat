import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { z } from 'zod'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ErrorNotice, formatDate } from '../users/verification-presentation'
import { changeHold, fileContent, listEvidence, type Evidence, type Purpose } from './api'
import { accessBySection, AuditedCaseAccess, PrivateAccess } from './PrivateAccess'
import { label } from './labels'

const maxHoldMs = 365 * 24 * 60 * 60 * 1000
export const sanctionCaseStates = new Set(['IN_REVIEW', 'RESOLUTION_PROPOSED', 'RESOLVED'])
const sourceLabels: Record<string, [string, string]> = {
  IMAGE_UPLOAD: ['Загруженное изображение', 'Ýüklenen surat'],
  ORDER_MESSAGE: ['Зафиксированное сообщение по заказу', 'Sargyt boýunça bellenen habar'],
  JOB_MESSAGE: ['Зафиксированное сообщение по вакансии', 'Iş orny boýunça bellenen habar'],
}

function EvidenceFile({ complaint, evidenceId, expectedMime, reason, onClose }: {
  complaint: string; evidenceId: string; expectedMime?: string; reason: Purpose | string; onClose: () => void
}) {
  const { withStepUp } = useAuth()
  const { pick } = useLanguage()
  const [preview, setPreview] = useState<{ value: string; image: boolean } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const pending = useRef<AbortController | null>(null)
  const activeURL = useRef<string | null>(null)
  const close = useRef(onClose)
  useEffect(() => {
    close.current = onClose
  }, [onClose])
  useEffect(() => {
    const hide = () => close.current()
    window.addEventListener('blur', hide)
    window.addEventListener('pagehide', hide)
    const visibility = () => { if (document.visibilityState === 'hidden') hide() }
    document.addEventListener('visibilitychange', visibility)
    return () => {
      window.removeEventListener('blur', hide)
      window.removeEventListener('pagehide', hide)
      document.removeEventListener('visibilitychange', visibility)
      pending.current?.abort()
      if (activeURL.current) URL.revokeObjectURL(activeURL.current)
    }
  }, [])
  useEffect(() => {
    if (!preview) return
    const timer = window.setTimeout(() => close.current(), 60_000)
    return () => window.clearTimeout(timer)
  }, [preview])

  async function fetchFile(after: 'preview' | 'download') {
    if (pending.current) return
    const controller = new AbortController()
    pending.current = controller
    const { signal } = controller
    setBusy(true)
    setError(null)
    try {
      const { blob, mime } = await withStepUp(() => {
        signal.throwIfAborted()
        return fileContent(complaint, evidenceId, reason, signal, expectedMime)
      }, signal)
      signal.throwIfAborted()
      if (after === 'download') {
        const url = URL.createObjectURL(blob)
        const element = document.createElement('a')
        element.href = url
        const extension = mime === 'image/jpeg' ? 'jpg' : mime === 'image/png' ? 'png' : 'txt'
        element.download = `evidence-${evidenceId}.${extension}`
        element.click()
        window.setTimeout(() => URL.revokeObjectURL(url), 1_000)
      } else if (mime === 'text/plain') {
        const value = await blob.text()
        signal.throwIfAborted()
        setPreview({ value, image: false })
      } else {
        if (activeURL.current) URL.revokeObjectURL(activeURL.current)
        const url = URL.createObjectURL(blob)
        activeURL.current = url
        setPreview({ value: url, image: true })
      }
    } catch (failure) {
      if (!signal.aborted) {
        if (activeURL.current) URL.revokeObjectURL(activeURL.current)
        activeURL.current = null
        setPreview(null)
        setError(failure)
      }
    } finally {
      pending.current = null
      if (!signal.aborted) setBusy(false)
    }
  }

  return (
    <section className="case-inset" aria-label={pick('Защищённое доказательство', 'Goralýan subutnama')}>
      <div className="case-buttons">
        <button className="button button-secondary" type="button" disabled={busy} onClick={() => void fetchFile('preview')}>
          {pick('Загрузить для просмотра', 'Görmek üçin ýüklemek')}
        </button>
        <button className="button button-secondary" type="button" disabled={busy} onClick={() => void fetchFile('download')}>
          {pick('Скачать доказательство', 'Subutnamany göçürip almak')}
        </button>
        <button className="button button-secondary" type="button" onClick={onClose}>
          {pick('Закрыть файл', 'Faýly ýapmak')}
        </button>
      </div>
      {error != null && <ErrorNotice error={error} />}
      {preview && (
        preview.image ? <img className="case-evidence-image" draggable={false} src={preview.value}
          alt={pick('Доказательство по обращению', 'Ýüzlenme boýunça subutnama')} />
          : <pre className="case-message">{preview.value}</pre>
      )}
    </section>
  )
}

function HoldForm({ complaint, row, onSave, onClose }: {
  complaint: string
  row: Evidence
  onSave: () => void
  onClose: () => void
}) {
  const { withStepUp } = useAuth()
  const { pick, locale } = useLanguage()
  const [until, setUntil] = useState('')
  const [release, setRelease] = useState(false)
  const [reason, setReason] = useState('')
  const [failed, setFailed] = useState<unknown>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<{ until: string | null; reason: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [mustRefresh, setMustRefresh] = useState(false)
  const active = useRef<AbortController | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => () => active.current?.abort(), [])
  useEffect(() => {
    if (confirm) dialog.current?.showModal()
  }, [confirm])
  const hasHold = row.hold_until !== null && Date.parse(row.hold_until) > Date.now()

  function prepare(event: FormEvent) {
    event.preventDefault()
    setProblem(null)
    if (busy || mustRefresh || !accessBySection.hold.some((purpose) => purpose === reason)) return
    if (release && hasHold) {
      setConfirm({ until: null, reason })
      return
    }
    const timestamp = Date.parse(`${until}:00+05:00`)
    const now = Date.now()
    if (!Number.isFinite(timestamp) || timestamp <= now || timestamp > now + maxHoldMs) {
      setProblem(pick('Укажите будущую дату в пределах 365 дней.', '365 günüň içindäki geljek senäni görkeziň.'))
      return
    }
    setConfirm({ until: new Date(timestamp).toISOString(), reason })
  }

  async function save(command: NonNullable<typeof confirm>) {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    const { signal } = controller
    setConfirm(null)
    setFailed(null)
    setBusy(true)
    try {
      await withStepUp(() => {
        signal.throwIfAborted()
        return changeHold(complaint, row, command.reason, command.until, signal)
      }, signal)
      signal.throwIfAborted()
      onSave()
    } catch (error) {
      if (signal.aborted) return
      setFailed(error)
      if (error instanceof ApiError && ([404, 409, 412, 428, 429].includes(error.status) || error.unknownResult)) {
        setMustRefresh(true)
      }
    } finally {
      active.current = null
      if (!signal.aborted) setBusy(false)
    }
  }

  return (
    <div className="case-inset">
      <form className="case-form" onSubmit={prepare}>
        <label htmlFor="hold-purpose">{pick('Служебная цель удержания', 'Saklamagyň gulluk maksady')}</label>
        <select id="hold-purpose" value={reason} onChange={(event) => setReason(event.target.value)} required>
          <option value="">{pick('Выберите цель', 'Maksady saýlaň')}</option>
          <option value="Assess legal hold for assigned complaint evidence">
            {pick('Правовое удержание в рамках назначенного дела', 'Bellenen iş boýunça hukuk taýdan saklamak')}
          </option>
          <option value="Review pending complaint appeal">
            {pick('Сохранение материалов до рассмотрения апелляции', 'Şikaýata seredilýänçä maglumatlary saklamak')}
          </option>
        </select>
        {hasHold && (
          <label className="case-checkbox">
            <input type="checkbox" checked={release} onChange={(event) => setRelease(event.target.checked)} />
            {pick('Снять действующее удержание', 'Hereket edýän saklamagy aýyrmak')}
          </label>
        )}
        {!release && (
          <>
            <label htmlFor="hold-until">{pick('Удерживать до · Ашхабад', 'Şu wagta çenli saklamak · Aşgabat')}</label>
            <input id="hold-until" type="datetime-local" required value={until}
              onChange={(event) => setUntil(event.target.value)} />
          </>
        )}
        <div className="case-buttons">
          <button className="button button-primary" disabled={busy || mustRefresh} type="submit">
            {pick('Проверить удержание', 'Saklamagy barlamak')}
          </button>
          <button className="button button-secondary" type="button" onClick={onClose}>
            {pick('Отмена', 'Ýatyr')}
          </button>
        </div>
      </form>
      {problem && <ErrorNotice description={problem} />}
      {failed != null && <ErrorNotice error={failed} />}
      {mustRefresh && (
        <button className="button button-secondary" type="button" onClick={onSave}>
          {pick('Перечитать текущее удержание', 'Häzirki saklamagy täzeden okamak')}
        </button>
      )}
      {confirm && (
        <dialog ref={dialog} className="case-dialog" aria-labelledby="hold-confirm-title" onCancel={() => setConfirm(null)}>
          <h2 id="hold-confirm-title">{confirm.until
            ? pick('Применить правовое удержание?', 'Hukuk taýdan saklamagy ulanmalymy?')
            : pick('Снять правовое удержание?', 'Hukuk taýdan saklamagy aýyrmalymy?')}</h2>
          {confirm.until && <p>{formatDate(confirm.until, locale)} · {pick('Ашхабад', 'Aşgabat')}</p>}
          <div className="case-buttons">
            <button className="button button-secondary" autoFocus onClick={() => setConfirm(null)}>{pick('Отмена', 'Ýatyr')}</button>
            <button className="button button-primary" onClick={() => void save(confirm)}>
              {pick('Подтвердить удержание', 'Saklamagy tassyklamak')}
            </button>
          </div>
        </dialog>
      )}
    </div>
  )
}

function EvidenceList({ id, reason, sanctionEligible, onClose }: {
  id: string
  reason: Purpose
  sanctionEligible: boolean
  onClose: () => void
}) {
  const { scopeKey, withStepUp } = useAuth()
  const { locale, pick } = useLanguage()
  const queryClient = useQueryClient()
  const [cursor, setCursor] = useState<string | null>(null)
  const [selected, setSelected] = useState<{ id: string; mode: 'content' | 'hold' } | null>(null)
  const queryKey = ['complaint-evidence', scopeKey, id, cursor] as const
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => withStepUp(() => {
      signal.throwIfAborted()
      return listEvidence(id, reason, cursor, signal)
    }, signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  })
  const files = !query.isError && !query.isFetching ? query.data?.results : undefined
  function refresh() {
    setSelected(null)
    void queryClient.invalidateQueries({ queryKey })
  }

  return (
    <>
      <div className="case-buttons">
        <button className="button button-secondary" onClick={refresh} type="button">{pick('Обновить доказательства', 'Subutnamalary täzelemek')}</button>
        <button className="button button-secondary" onClick={onClose} type="button">{pick('Закрыть доказательства', 'Subutnamalary ýapmak')}</button>
      </div>
      {query.isError && <ErrorNotice error={query.error} />}
      {query.isFetching && <p role="status">{pick('Проверяем доступ к доказательствам…', 'Subutnamalara giriş barlanylýar…')}</p>}
      {files?.length === 0 && <p>{pick('Доступных доказательств нет.', 'Elýeterli subutnama ýok.')}</p>}
      {files && (
        <ul className="case-stack case-records">
          {files.map((row) => (
            <li className="case-inset" key={row.id}>
              <div className="case-row-heading"><strong>{label(pick, sourceLabels, row.source)}</strong>
                <span className="case-muted">{row.content_type} · {Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(row.size_bytes / 1024)} {pick('КиБ', 'KiB')}</span></div>
              <dl className="case-facts">
                <div><dt>{pick('Добавлено', 'Goşuldy')}</dt><dd>{formatDate(row.created_at, locale)}</dd></div>
                <div><dt>{pick('Удерживать до', 'Şu wagta çenli saklamak')}</dt><dd>{formatDate(row.hold_until, locale)}</dd></div>
              </dl>
              {row.status === 'FINALIZED' && (
                <div className="case-buttons">
                  <button className="button button-secondary" type="button" onClick={() => setSelected({ id: row.id, mode: 'content' })}>
                    {pick('Открыть доказательство', 'Subutnamany açmak')}
                  </button>
                  <button className="button button-secondary" type="button" onClick={() => setSelected({ id: row.id, mode: 'hold' })}>
                    {pick('Правовое удержание', 'Hukuk taýdan saklamak')}
                  </button>
                  {sanctionEligible && (
                    <Link to={`/restrictions/new?case_id=${id}&evidence_id=${row.id}`}>
                      {pick('Подготовить ограничение с доказательством', 'Subutnama bilen çäklendirme taýýarlamak')}
                    </Link>
                  )}
                </div>
              )}
              {selected?.id === row.id && selected.mode === 'content' && (
                <EvidenceFile complaint={id} evidenceId={row.id} expectedMime={row.content_type} reason={reason} onClose={() => setSelected(null)} />
              )}
              {selected?.id === row.id && selected.mode === 'hold' && (
                <HoldForm complaint={id} row={row} onSave={refresh} onClose={() => setSelected(null)} />
              )}
            </li>
          ))}
        </ul>
      )}
      {files && (cursor || query.data?.next_cursor) && (
        <div className="case-buttons">
          {cursor && <button className="button button-secondary" type="button" onClick={() => { setSelected(null); setCursor(null) }}>
            {pick('Первая страница', 'Birinji sahypa')}
          </button>}
          {query.data?.next_cursor && <button className="button button-secondary" type="button" onClick={() => { setSelected(null); setCursor(query.data!.next_cursor) }}>
            {pick('Следующая страница', 'Indiki sahypa')}
          </button>}
        </div>
      )}
    </>
  )
}

export function ComplaintEvidence({ id, sanctionEligible }: { id: string; sanctionEligible: boolean }) {
  const { pick } = useLanguage()
  const [reason, setReason] = useState<Purpose | null>(null)
  return (
    <section className="case-card">
      <h2>{pick('Доказательства', 'Subutnamalar')}</h2>
      {reason
        ? <EvidenceList id={id} reason={reason} sanctionEligible={sanctionEligible} onClose={() => setReason(null)} />
        : <AuditedCaseAccess id="evidence-access"
          opening={pick('Проверить доступ к доказательствам', 'Subutnamalara girişi barlamak')} onSubmit={setReason} />}
    </section>
  )
}


export function AppealEvidence({ complaint, evidenceId }: { complaint: string; evidenceId: string }) {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  if (![complaint, evidenceId].every((value) => z.uuid().safeParse(value).success)) return null
  return <AppealEvidencePanel key={scopeKey + ':' + complaint + ':' + evidenceId} complaint={complaint} evidenceId={evidenceId} pick={pick} />
}

function AppealEvidencePanel({ complaint, evidenceId, pick }: {
  complaint: string
  evidenceId: string
  pick: ReturnType<typeof useLanguage>['pick']
}) {
  const [reason, setReason] = useState('')
  return (
    <section className="case-card">
      <h2>{pick('Доказательство по апелляции', 'Şikaýat boýunça subutnama')}</h2>
      {reason
        ? <EvidenceFile complaint={complaint} evidenceId={evidenceId} reason={reason} onClose={() => setReason('')} />
        : <PrivateAccess id="appeal-proof" options={['Review pending complaint appeal']}
          opening={pick('Открыть доказательство по апелляции', 'Şikaýat boýunça subutnamany açmak')} onSubmit={setReason} />}
    </section>
  )
}
