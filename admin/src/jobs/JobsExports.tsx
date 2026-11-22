import { ReferenceInput } from '../shared/ReferenceInput'
import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { useSearchParams } from 'react-router-dom'
import type { z } from 'zod'
import { adminRequest, ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ErrorNotice, formatDate } from '../users/verification-presentation'
import {
  exportForm, exportPath, exportStatusLabel, uuidSchema,
  type ExportInput, type ExportReceipt, type ExportSnapshot,
} from './privateJobs'

type ExportForm = z.input<typeof exportForm>
type RequestExport = { payload: ExportInput; key: string }
type DetailAccess = { id: string; attempt: number }

export function JobsExports() {
  const { scopeKey } = useAuth()
  return <Exports key={scopeKey} />
}

function Exports() {
  const { scopeKey, withStepUp } = useAuth()
  const { locale, pick } = useLanguage()
  const [params, setParams] = useSearchParams()
  const result = uuidSchema.safeParse(params.get('export'))
  const id = result.success ? result.data : null
  const [selected, setSelected] = useState<DetailAccess | null>(null)
  const attempt = useRef(0)
  const active = selected?.id === id ? selected : null
  const [expiredKey, setExpiredKey] = useState<string | null>(null)
  const [command, setCommand] = useState<RequestExport | null>(null)
  const [unconfirmed, setUnconfirmed] = useState(false)
  const [commandError, setCommandError] = useState<unknown>(null)
  const [downloadError, setDownloadError] = useState<unknown>(null)
  const [busy, setBusy] = useState<'request' | 'download' | null>(null)
  const action = useRef<AbortController | null>(null)
  const query = useQuery({
    queryKey: ['jobs-export-status', scopeKey, active?.id, active?.attempt],
    enabled: active !== null,
    queryFn: async ({ signal }) => {
      if (!active) throw new Error('Open an export by its identifier')
      const response = await withStepUp(() => adminRequest<ExportSnapshot>(
        `${exportPath}/${active.id}`, { signal },
      ), signal)
      return response.data
    },
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  const snapshot = active && query.isSuccess && !query.isFetching ? query.data : undefined
  const expirationKey = snapshot ? `${snapshot.id}:${snapshot.expires_at}` : null
  const expiresAt = snapshot?.expires_at
  const expired = expirationKey !== null && expiredKey === expirationKey

  useEffect(() => () => action.current?.abort(), [])
  useEffect(() => {
    function close() {
      setSelected(null)
      setDownloadError(null)
    }
    function closeOnHide() {
      if (document.visibilityState === 'hidden') close()
    }
    document.addEventListener('visibilitychange', closeOnHide)
    window.addEventListener('focus', close)
    return () => {
      document.removeEventListener('visibilitychange', closeOnHide)
      window.removeEventListener('focus', close)
    }
  }, [])
  useEffect(() => {
    if (!expirationKey || !expiresAt) return
    const time = Date.parse(expiresAt)
    const remaining = Number.isFinite(time) ? Math.max(0, time - Date.now()) : 0
    const timer = window.setTimeout(() => setExpiredKey(expirationKey), remaining)
    return () => window.clearTimeout(timer)
  }, [expirationKey, expiresAt])

  function open(exportId: string) {
    attempt.current += 1
    setDownloadError(null)
    if (document.visibilityState !== 'hidden') setSelected({ id: exportId, attempt: attempt.current })
    if (id !== exportId) setParams({ export: exportId })
  }

  async function submit(current: RequestExport) {
    if (action.current) return
    const controller = new AbortController()
    action.current = controller
    setBusy('request')
    setCommandError(null)
    try {
      const receipt = await withStepUp(() => adminRequest<ExportReceipt>(exportPath, {
        method: 'POST', body: current.payload, headers: { 'Idempotency-Key': current.key },
        signal: controller.signal,
      }), controller.signal)
      if (controller.signal.aborted) return
      const parsed = uuidSchema.safeParse(receipt.data?.object_id)
      if (!parsed.success) throw new ApiError({ code: 'INVALID_RESPONSE', unknownResult: true })
      setCommand(null)
      setUnconfirmed(false)
      open(parsed.data)
    } catch (error) {
      if (!controller.signal.aborted) {
        setCommandError(error)
        setUnconfirmed((previous) => previous || (error instanceof ApiError && error.unknownResult))
      }
    } finally {
      action.current = null
      if (!controller.signal.aborted) setBusy(null)
    }
  }

  async function download(exportId: string) {
    if (action.current) return
    const controller = new AbortController()
    action.current = controller
    setBusy('download')
    setDownloadError(null)
    try {
      const response = await withStepUp(() => adminRequest(
        `${exportPath}/${exportId}/download`, { responseType: 'blob', signal: controller.signal },
      ), controller.signal)
      if (controller.signal.aborted || document.visibilityState === 'hidden') return
      if (response.data.type.split(';')[0] !== 'text/csv') {
        throw new ApiError({ code: 'INVALID_RESPONSE', requestId: response.requestId })
      }
      const url = URL.createObjectURL(response.data)
      const link = document.createElement('a')
      link.href = url
      link.download = 'job-applications.csv'
      document.body.append(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 0)
    } catch (error) {
      if (!controller.signal.aborted) {
        setDownloadError(error)
        if (error instanceof ApiError && (error.status === 403 || error.status === 404)) setSelected(null)
      }
    } finally {
      action.current = null
      if (!controller.signal.aborted) setBusy(null)
    }
  }

  return (
    <div className="jobs-export">
      <section className="jobs-panel">
        <h2>{pick('Экспорт откликов', 'Arzalary eksport etmek')}</h2>
        <p className="jobs-muted">{pick(
          'CSV включает идентификаторы, статусы и даты, до 500 строк за период не более 31 дня. Сервер повторно проверяет область и MFA при выдаче.',
          'CSV 31 günden köp bolmadyk döwür üçin belgileri, ýagdaýlary we seneleri öz içine alýar, iň köp 500 setir. Serwer faýl berlende çägi we MFA-ny gaýtadan barlaýar.',
        )}</p>
        <NewExportForm disabled={command !== null || busy !== null} onPrepare={(payload) => {
          setCommandError(null)
          setCommand({ payload, key: crypto.randomUUID() })
        }} />
        {command && (
          <section className="jobs-panel jobs-confirm" aria-labelledby="job-export-confirm">
            <h3 id="job-export-confirm">{pick('Подтвердите экспорт', 'Eksporty tassyklaň')}</h3>
            <p>{pick('Территория', 'Sebit')} · {command.payload.region_id}</p>
            <p>{pick('Период · Ашхабад', 'Döwür · Aşgabat')} · {formatDate(command.payload.created_from, locale)} – {formatDate(command.payload.created_before, locale)}</p>
            <p>{pick('Основание', 'Sebäp')} · {command.payload.reason}</p>
            {unconfirmed && <p role="status">{pick(
              'Сервер мог поставить запрос в очередь. Повтор с тем же ключом вернёт исходный результат.',
              'Serwer talaby nobata goýup biler. Şol bir açar bilen gaýtalamak öňki netijäni gaýtaryp berer.',
            )}</p>}
            <div className="jobs-inline">
              {!unconfirmed && <button type="button" disabled={busy !== null} onClick={() => {
                setCommand(null)
                setCommandError(null)
              }}>{pick('Вернуться к форме', 'Forma dolanmak')}</button>}
              <button type="button" disabled={busy !== null} onClick={() => void submit(command)}>
                {unconfirmed ? pick('Повторить тот же запрос', 'Şol bir talaby gaýtalamak')
                  : pick('Подтвердить запрос экспорта', 'Eksport talabyny tassyklamak')}
              </button>
            </div>
          </section>
        )}
        {busy === 'request' && <p role="status">{pick('Отправляем запрос…', 'Talap iberilýär…')}</p>}
        {commandError != null && <ErrorNotice error={commandError} />}
      </section>
      <section className="jobs-panel">
        <h2>{pick('Статус и скачивание', 'Ýagdaý we ýükläp almak')}</h2>
        <ExportLookup key={id ?? ''} initial={id ?? ''} disabled={busy !== null} onOpen={open} />
        {active && query.isFetching && <p role="status">{pick('Проверяем статус…', 'Ýagdaýy barlaýarys…')}</p>}
        {active && query.isError && <ErrorNotice error={query.error}
          description={query.error instanceof ApiError && query.error.status === 404
            ? pick('Экспорт недоступен или срок хранения истёк.', 'Eksport elýeterli däl ýa-da saklanyş möhleti tamamlandy.')
            : undefined} />}
        {snapshot && !expired && (
          <div className="jobs-export-result">
            <p role="status"><span className="jobs-status">{exportStatusLabel(snapshot.status, pick)}</span></p>
            <p>{pick('Срок хранения · Ашхабад', 'Saklanyş möhleti · Aşgabat')} · {formatDate(snapshot.expires_at, locale)}</p>
            {snapshot.status === 'PENDING' && <p>{pick('Повторите проверку статуса после подготовки файла.', 'Faýl taýýarlanandan soň ýagdaýy täzeden barlaň.')}</p>}
            {snapshot.status === 'READY' && (
              <>
                <p>{pick('Строк в файле', 'Faýldaky setirler')} · {snapshot.row_count}</p>
                <button type="button" disabled={busy !== null} onClick={() => void download(snapshot.id)}>
                  {pick('Скачать CSV', 'CSV-ni ýükläp almak')}
                </button>
              </>
            )}
          </div>
        )}
        {expired && <p role="status">{pick('Срок хранения экспорта истёк.', 'Eksportyň saklanyş möhleti tamamlandy.')}</p>}
        {busy === 'download' && <p role="status">{pick('Запрашиваем файл…', 'Faýl soralýar…')}</p>}
        {downloadError != null && <ErrorNotice error={downloadError} />}
      </section>
    </div>
  )
}

function NewExportForm({ disabled, onPrepare }: { disabled: boolean; onPrepare: (payload: ExportInput) => void }) {
  const { pick } = useLanguage()
  const { register, handleSubmit, formState: { errors } } = useForm<ExportForm, unknown, ExportInput>({
    resolver: zodResolver(exportForm),
  })
  return (
    <form className="jobs-form" onSubmit={handleSubmit(onPrepare)}>
      <fieldset disabled={disabled}>
        <legend>{pick('Новый запрос', 'Täze talap')}</legend>
        <label>
          {pick('ID территории', 'Sebitiň ID-si')}
          <ReferenceInput kind="regions" {...register('region_id')} aria-invalid={Boolean(errors.region_id)} required />
          {errors.region_id && <span role="alert">{pick('Укажите UUID территории.', 'Sebitiň UUID-sini görkeziň.')}</span>}
        </label>
        <div className="jobs-inline">
          <label>
            {pick('С · Ашхабад, включительно', 'Başlangyjy · Aşgabat, goşmak bilen')}
            <input type="datetime-local" {...register('created_from')} aria-invalid={Boolean(errors.created_from)} required />
            {errors.created_from && <span role="alert">{pick('Укажите дату и время начала.', 'Başlangyç senesini we wagtyny görkeziň.')}</span>}
          </label>
          <label>
            {pick('До · Ашхабад, не включительно', 'Soňy · Aşgabat, goşmazdan')}
            <input type="datetime-local" {...register('created_before')} aria-invalid={Boolean(errors.created_before)} required />
            {errors.created_before && <span role="alert">{pick('Укажите конец периода после начала, в пределах 31 дня.', 'Döwrüň soňuny başlangyçdan soň, 31 günüň içinde görkeziň.')}</span>}
          </label>
        </div>
        <label>
          {pick('Основание экспорта', 'Eksportyň sebäbi')}
          <textarea {...register('reason')} rows={2} maxLength={500} aria-invalid={Boolean(errors.reason)} required />
          {errors.reason && <span role="alert">{pick('Укажите служебное основание.', 'Iş sebäbini görkeziň.')}</span>}
        </label>
        <button type="submit">{pick('Проверить запрос', 'Talaby barlamak')}</button>
      </fieldset>
    </form>
  )
}

function ExportLookup({ initial, disabled, onOpen }: { initial: string; disabled: boolean; onOpen: (id: string) => void }) {
  const { pick } = useLanguage()
  const [value, setValue] = useState(initial)
  const [invalid, setInvalid] = useState(false)
  return (
    <form className="jobs-form" onSubmit={(event) => {
      event.preventDefault()
      const parsed = uuidSchema.safeParse(value.trim())
      setInvalid(!parsed.success)
      if (parsed.success) onOpen(parsed.data)
    }}>
      <label>
        {pick('ID экспорта', 'Eksportyň ID-si')}
        <input value={value} aria-invalid={invalid} required onChange={(event) => {
          setValue(event.target.value)
          setInvalid(false)
        }} />
        {invalid && <span role="alert">{pick('Укажите UUID экспорта.', 'Eksportyň UUID-sini görkeziň.')}</span>}
      </label>
      <button type="submit" disabled={disabled}>{pick('Проверить статус', 'Ýagdaýy barlamak')}</button>
    </form>
  )
}
