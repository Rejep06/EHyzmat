import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { z } from 'zod'
import { adminRequest } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice, localDate, Panel, queryPath, useCommand, uuid } from '../shared/operations'
import { label, type EscalationInput, type EscalationReceipt, type Order, type OrderContacts, type OrderTracking, type ProtectedOrderInput } from './model'

const caseInput = z.object({ case_id: uuid, reason: z.string().trim().min(1).max(500) })
const reasonInput = caseInput.extend({ purpose: z.enum(['CASE_REVIEW', 'SAFETY_REVIEW']) })
const roles = {
  CLIENT: ['Клиент', 'Müşderi'],
  EXECUTOR: ['Исполнитель', 'Ýerine ýetiriji'],
  SENDER: ['Отправитель', 'Iberiji'],
  RECIPIENT: ['Получатель', 'Alyjy'],
} as const
type ReadKind = 'contacts' | 'tracking'
type PrivateResult = { kind: 'contacts'; data: OrderContacts } | { kind: 'tracking'; data: OrderTracking }

function CaseFields({ order }: { order: Order }) {
  const { pick } = useLanguage()
  return (
    <>
      <label>{pick('ID открытого обращения', 'Açyk ýüz tutmanyň ID-si')}
        <input name="case_id" required maxLength={36} autoComplete="off" />
      </label>
      <Link to={queryPath('/complaints', { target_type: 'ORDER', region_id: order.region_id, category_id: order.category_id })}>
        {pick('Найти обращение в очереди', 'Nobatda ýüz tutmany tapmak')}
      </Link>
      <label>{pick('Основание', 'Esasy')}
        <textarea name="reason" required maxLength={500} rows={2} />
      </label>
    </>
  )
}

function TrackingResult({ data }: { data: OrderTracking }) {
  const { pick, locale } = useLanguage()
  const { position } = data
  if (!position) return <p role="status">{pick('Доступной позиции нет.', 'Elýeterli ýerleşiş ýok.')}</p>
  return (
    <dl className="op-facts">
      <div><dt>{pick('Координаты', 'Koordinatlar')}</dt><dd>{position.latitude}, {position.longitude}</dd></div>
      <div><dt>{pick('Точность, м', 'Takyklygy, m')}</dt><dd>{position.accuracy_m}</dd></div>
      <div><dt>{pick('Зафиксирована', 'Hasaba alyndy')} · Asia/Ashgabat</dt><dd>{localDate(position.captured_at, locale)}</dd></div>
      <div><dt>{pick('Получена', 'Alyndy')} · Asia/Ashgabat</dt><dd>{localDate(position.received_at, locale)}</dd></div>
      <div><dt>{pick('Актуальность', 'Täzeligi')}</dt><dd>{position.fresh ? pick('Свежая', 'Täze') : pick('Устарела', 'Köne')}</dd></div>
    </dl>
  )
}

function PrivateRead({ order, path, kind, onClose }: { order: Order; path: string; kind: ReadKind; onClose: () => void }) {
  const { pick } = useLanguage()
  const { withStepUp } = useAuth()
  const controller = useRef<AbortController | null>(null)
  const [output, setOutput] = useState<PrivateResult | null>(null)
  const [error, setError] = useState<unknown>()
  const [invalid, setInvalid] = useState(false)
  const [pending, setPending] = useState(false)
  const form = useRef<HTMLFormElement>(null)

  useEffect(() => {
    const clear = () => {
      controller.current?.abort()
      controller.current = null
      setPending(false)
      setOutput(null)
      form.current?.reset()
    }
    const visibility = () => {
      if (document.visibilityState === 'hidden') clear()
    }
    window.addEventListener('blur', clear)
    window.addEventListener('pagehide', clear)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      controller.current?.abort()
      window.removeEventListener('blur', clear)
      window.removeEventListener('pagehide', clear)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [])

  useEffect(() => {
    if (!output) return
    const limit = window.setTimeout(() => setOutput(null), 60_000)
    return () => window.clearTimeout(limit)
  }, [output])

  async function read(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (controller.current) return
    const input = reasonInput.safeParse(Object.fromEntries(new FormData(event.currentTarget)))
    setInvalid(!input.success)
    setError(undefined)
    setOutput(null)
    if (!input.success) return
    const body: ProtectedOrderInput = input.data
    const active = new AbortController()
    controller.current = active
    setPending(true)
    try {
      if (kind === 'contacts') {
        const result = await withStepUp(() => adminRequest<OrderContacts>(path + '/contacts', {
          body, method: 'POST', signal: active.signal,
        }), active.signal)
        active.signal.throwIfAborted()
        setOutput({ kind, data: result.data })
      } else {
        const result = await withStepUp(() => adminRequest<OrderTracking>(path + '/tracking', {
          body, method: 'POST', signal: active.signal,
        }), active.signal)
        active.signal.throwIfAborted()
        setOutput({ kind, data: result.data })
      }
      form.current?.reset()
    } catch (failure) {
      if (!active.signal.aborted) setError(failure)
    } finally {
      if (controller.current === active) {
        controller.current = null
        setPending(false)
      }
    }
  }

  return (
    <div className="op-stack">
      <p className="op-muted">{pick('Сервер проверяет право по назначенному обращению и записывает цель и основание в аудит.',
        'Serwer bellenen ýüz tutma boýunça ygtyýary barlaýar we maksady hem-de esasy žurnala ýazýar.')}</p>
      <form ref={form} className="op-form order-form" onSubmit={(event) => void read(event)}>
        <fieldset disabled={pending}>
          <CaseFields order={order} />
          <label>{pick('Цель доступа', 'Elýeterliligiň maksady')}
            <select name="purpose" required defaultValue="">
              <option value="">{pick('Выберите цель', 'Maksady saýlaň')}</option>
              <option value="CASE_REVIEW">{pick('Рассмотрение обращения', 'Ýüz tutmany seljermek')}</option>
              <option value="SAFETY_REVIEW">{pick('Проверка безопасности', 'Howpsuzlygy barlamak')}</option>
            </select>
          </label>
          {invalid && <p role="alert">{pick('Укажите корректный ID обращения, цель и основание.', 'Ýüz tutmanyň dogry ID-sini, maksady we esasy görkeziň.')}</p>}
          <div className="op-actions">
            <button className="button button-primary" type="submit">{pick('Запросить защищённые данные', 'Goralýan maglumatlary soramak')}</button>
            <button className="button button-secondary" type="button" onClick={onClose}>{pick('Закрыть защищённые данные', 'Goralýan maglumatlary ýapmak')}</button>
          </div>
        </fieldset>
      </form>
      {error != null && <ApiNotice error={error} />}
      {output && <div className="op-stack" role="status">
        {output.kind === 'contacts' ? (
          <dl className="op-facts">
            {output.data.contacts.map((contact, index) => <div key={`${contact.role}:${index}`}>
              <dt>{label(roles, contact.role, pick)}</dt><dd>{contact.phone}</dd>
            </div>)}
          </dl>
        ) : <TrackingResult data={output.data} />}
        <small>{pick('Данные закроются при смене вкладки или через минуту.', 'Maglumatlar goýma üýtgände ýa-da bir minutdan ýapylar.')}</small>
        <div><button type="button" className="button button-secondary" onClick={() => setOutput(null)}>
          {pick('Скрыть полученные данные', 'Alnan maglumatlary gizlemek')}
        </button></div>
      </div>}
    </div>
  )
}

function Escalation({ order, path, etag, refresh }: { order: Order; path: string; etag: string | null; refresh: () => void }) {
  const { pick } = useLanguage()
  const [confirm, setConfirm] = useState(false)
  const [invalid, setInvalid] = useState(false)
  const action = useCommand<EscalationReceipt>(path + '/escalate')
  const allowed = order.available_actions.includes('ESCALATE')
  if (!allowed && !action.pending && action.feedback.state === 'idle') return null
  const result = () => {
    setConfirm(false)
    refresh()
  }
  function execute(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const validated = caseInput.safeParse(Object.fromEntries(new FormData(event.currentTarget)))
    setInvalid(!validated.success)
    if (!validated.success || !etag || !allowed || !confirm) return
    const body: EscalationInput = validated.data
    void action.execute({ path: path + '/escalate', body, etag, idempotent: true }, result, refresh)
  }
  return (
    <Panel title={pick('Служебная эскалация', 'Gulluk boýunça ýokary derejä geçirmek')}>
      <div className="op-stack">
        <p className="op-muted">{pick('Эскалация добавляет служебную запись в открытое обращение. Условия, назначение и состояние заказа сохраняются.',
          'Ýokary derejä geçirmek açyk ýüz tutma gulluk ýazgysyny goşýar. Şertler, belleniş we sargydyň ýagdaýy saklanýar.')}</p>
        {allowed && !confirm && <div><button type="button" className="button button-secondary" disabled={!etag || action.pending} onClick={() => setConfirm(true)}>
          {pick('Подготовить эскалацию', 'Ýokary derejä geçirmegi taýýarlamak')}
        </button></div>}
        {allowed && confirm && <form className="op-form order-form" onSubmit={execute}>
          <fieldset disabled={!etag || action.pending || action.feedback.state === 'busy'}>
            <CaseFields order={order} />
            {invalid && <p role="alert">{pick('Укажите корректный ID обращения и основание.', 'Ýüz tutmanyň dogry ID-sini we esasy görkeziň.')}</p>}
            <div className="op-actions">
              <button className="button button-primary" type="submit">{pick('Подтвердить эскалацию', 'Ýokary derejä geçirmegi tassyklamak')}</button>
              <button className="button button-secondary" type="button" onClick={() => setConfirm(false)}>{pick('Отменить', 'Ýatyrmak')}</button>
            </div>
          </fieldset>
        </form>}
        {action.feedback.error != null && <ApiNotice error={action.feedback.error} />}
        {action.feedback.state === 'success' && <p className="op-notice op-success" role="status">{pick('Эскалация зарегистрирована.', 'Ýokary derejä geçirmek hasaba alyndy.')}</p>}
        {action.pending && action.feedback.state !== 'busy' && (
          <div className="op-actions">
            <button type="button" className="button button-secondary" onClick={() => void action.retry(result, refresh)}>
              {pick('Повторить с тем же ключом', 'Şol açar bilen gaýtalamak')}
            </button>
            <span className="op-muted">{pick('Квитанция исходной команды не получена.', 'Ilkinji hereketiň kwitansiýasy alynmady.')}</span>
          </div>
        )}
      </div>
    </Panel>
  )
}

export function OrderActions({ order, path, etag, refresh }: { order: Order; path: string; etag: string | null; refresh: () => void }) {
  const { pick } = useLanguage()
  const [selected, setSelected] = useState<ReadKind | null>(null)
  const contacts = order.available_actions.includes('READ_CONTACTS')
  const tracking = order.available_actions.includes('READ_TRACKING')
  return (
    <>
      {(contacts || tracking) && (
        <Panel title={pick('Защищённые данные по обращению', 'Ýüz tutma boýunça goralýan maglumatlar')}>
          <div className="op-stack">
            <div className="op-actions">
              {contacts && <button type="button" className="button button-secondary" aria-expanded={selected === 'contacts'}
                onClick={() => setSelected(selected === 'contacts' ? null : 'contacts')}>{pick('Запрос контактов', 'Habarlaşmak maglumatlaryny soramak')}</button>}
              {tracking && <button type="button" className="button button-secondary" aria-expanded={selected === 'tracking'}
                onClick={() => setSelected(selected === 'tracking' ? null : 'tracking')}>{pick('Запрос геопозиции', 'Ýerleşişi soramak')}</button>}
            </div>
            {selected && (selected === 'contacts' ? contacts : tracking) && (
              <PrivateRead key={selected} kind={selected} order={order} path={path} onClose={() => setSelected(null)} />
            )}
          </div>
        </Panel>
      )}
      <Escalation order={order} path={path} etag={etag} refresh={refresh} />
    </>
  )
}
