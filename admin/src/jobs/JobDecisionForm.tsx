import { useEffect, useRef, useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { z } from 'zod'
import { adminRequest, ApiError, apiErrorMessage } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { uuid, type JobDecision, type Receipt } from './jobs-queries'
import { jobLabel } from './labels'

const input = z.object({
  decision: z.string().min(1),
  reason: z.string().trim().min(1).max(500),
})
type Fields = z.input<typeof input>
type Command = {
  key: string
  etag: string
  body: { decision: JobDecision; reason: string }
}

export function JobDecisionForm({
  endpoint,
  options,
  version,
  etag,
  publication = false,
  reload,
  onAccepted,
}: {
  endpoint: string
  options: readonly JobDecision[]
  version: number
  etag: string | null
  publication?: boolean
  reload: () => Promise<void>
  onAccepted?: (receipt: Receipt) => void
}) {
  const { pick } = useLanguage()
  const { withStepUp } = useAuth()
  const [confirm, setConfirm] = useState<Command>()
  const [uncertain, setUncertain] = useState<Command>()
  const [receipt, setReceipt] = useState<Receipt>()
  const [failure, setFailure] = useState<unknown>()
  const pending = useRef<AbortController | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const [busy, setBusy] = useState(false)
  const fields = useForm<Fields>({ resolver: zodResolver(input), defaultValues: { decision: '', reason: '' } })

  useEffect(() => () => pending.current?.abort(), [])
  useEffect(() => {
    if (confirm) dialog.current?.showModal()
  }, [confirm])

  function prepare(values: Fields) {
    const decision = options.find((option) => option === values.decision)
    if (!decision || !etag || etag !== `"${version}"`) return
    setConfirm({ key: crypto.randomUUID(), etag, body: { decision, reason: values.reason } })
  }

  async function execute(command: Command) {
    if (pending.current) return
    const controller = new AbortController()
    pending.current = controller
    setConfirm(undefined)
    setFailure(undefined)
    setReceipt(undefined)
    setBusy(true)
    try {
      const result = await withStepUp(() => adminRequest<Receipt>(endpoint, {
        method: 'POST',
        body: command.body,
        headers: { 'If-Match': command.etag, 'Idempotency-Key': command.key },
        signal: controller.signal,
      }), controller.signal)
      if (!uuid.safeParse(result.data?.object_id).success || !Number.isSafeInteger(result.data.version)) {
        throw new ApiError({ code: 'INVALID_RESPONSE', unknownResult: true, requestId: result.requestId })
      }
      setUncertain(undefined)
      setReceipt(result.data)
      onAccepted?.(result.data)
      fields.reset()
      await reload()
    } catch (error) {
      if (controller.signal.aborted) return
      setFailure(error)
      if (error instanceof ApiError && error.unknownResult) {
        setUncertain(command)
      } else {
        setUncertain(undefined)
        if (error instanceof ApiError && [403, 404, 409, 412].includes(error.status)) await reload()
      }
    } finally {
      if (pending.current === controller) pending.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return (
    <section className="jobs-action" aria-label={publication ? pick('Управление публикацией', 'Bildirişi dolandyrmak') : pick('Решение по модерации', 'Moderasiýa karary')}>
      <h3>{publication ? pick('Управление публикацией', 'Bildirişi dolandyrmak') : pick('Решение по модерации', 'Moderasiýa karary')}</h3>
      {publication && <p className="jobs-muted">{pick('Изменение публикации сохраняет историю вакансии и откликов.', 'Bildirişiň üýtgedilmegi iş ornunyň we ýüz tutmalaryň taryhyny saklaýar.')}</p>}
      {receipt && !onAccepted && (
        <p role="status">
          {pick('Сервер принял решение. Версия', 'Serwer karary kabul etdi. Wersiýa')} {receipt.version}
        </p>
      )}
      {failure != null && <JobError error={failure} />}
      {uncertain && (
        <button type="button" disabled={busy} onClick={() => void execute(uncertain)}>
          {pick('Проверить результат и повторить ту же команду', 'Netijäni barlamak we şol buýrugy gaýtalamak')}
        </button>
      )}
      {!options.length && !uncertain && !receipt && (
        <p className="jobs-muted">{pick('Для этого статуса нет доступных команд.', 'Bu ýagdaýda elýeterli buýruk ýok.')}</p>
      )}
      {!!options.length && !uncertain && (
        <form className="jobs-form" onSubmit={fields.handleSubmit(prepare)}>
          <fieldset disabled={busy || etag !== `"${version}"`}>
            <label>
              {publication ? pick('Действие с публикацией', 'Bildiriş boýunça hereket') : pick('Решение', 'Karar')}
              <select {...fields.register('decision')} required>
                <option value="">{pick('Выберите решение', 'Karary saýlaň')}</option>
                {options.map((option) => <option key={option} value={option}>{jobLabel(option, pick)}</option>)}
              </select>
            </label>
            <label>
              {pick('Основание решения', 'Kararyň esasy')}
              <textarea {...fields.register('reason')} rows={3} required maxLength={500} />
            </label>
            {fields.formState.errors.reason && <p role="alert">{pick('Укажите основание решения.', 'Kararyň esasyny görkeziň.')}</p>}
            <button type="submit">{pick('Проверить решение', 'Karary barlamak')}</button>
          </fieldset>
        </form>
      )}
      {confirm && (
        <dialog className="jobs-dialog" ref={dialog} onCancel={() => setConfirm(undefined)}
          aria-labelledby="jobs-confirm-title">
          <h3 id="jobs-confirm-title">{pick('Подтверждение решения', 'Karary tassyklamak')}</h3>
          <p>{jobLabel(confirm.body.decision, pick)} · {pick('версия', 'wersiýa')} {confirm.etag.slice(1, -1)}</p>
          <p>{confirm.body.reason}</p>
          <div className="jobs-inline">
            <button type="button" autoFocus onClick={() => setConfirm(undefined)}>{pick('Назад', 'Yza')}</button>
            <button type="button" onClick={() => void execute(confirm)}>{pick('Подтвердить решение', 'Karary tassyklamak')}</button>
          </div>
        </dialog>
      )}
    </section>
  )
}

export function JobError({ error }: { error: unknown }) {
  const { pick } = useLanguage()
  let message = apiErrorMessage(error, pick)
  if (error instanceof ApiError) {
    if (error.status === 412) message = pick(
      'Версия изменилась. Сверьте обновлённую карточку и подтвердите решение заново.',
      'Wersiýa üýtgedi. Täzelenen maglumatlary barlap, karary gaýtadan tassyklaň.',
    )
    if (error.status === 409) message = error.code === 'REGION_NOT_LAUNCHED'
      ? pick('Территория недоступна для публикации.', 'Bu sebitde çap etmek elýeterli däl.')
      : pick('Сервер отклонил переход в текущем состоянии. Проверьте карточку.', 'Serwer häzirki ýagdaýdaky geçişi ret etdi. Maglumatlary barlaň.')
    if (error.unknownResult) message = pick(
      'Результат команды неизвестен. Проверьте её повторно с тем же ключом.',
      'Buýrugyň netijesi näbelli. Ony şol açar bilen gaýtadan barlaň.',
    )
  }
  return <div className="jobs-error" role="alert">
    <p>{message}</p>
    {error instanceof ApiError && error.requestId && (
      <small>{pick('ID запроса', 'Soragyň ID-si')} · {error.requestId}</small>
    )}
  </div>
}
