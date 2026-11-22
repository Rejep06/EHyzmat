import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { adminRequest, ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice, FetchStatus, OpPage, Panel, localDate } from '../shared/operations'
import { useLaunchConfig } from './launch'

const base = '/api/v1/admin/operations/sms'
type Row = { id: string; phone: string; expires_at: string; created_at: string; state: 'WAITING' | 'RELEASED' | 'SENT'; mine: boolean }
type Queue = { results: Row[]; server_time: string; limit: number }
type Revealed = { id: string; phone: string; message: string; code: string; expires_at: string; server_time: string }

export function ManualSmsPage() {
  const { pick, locale } = useLanguage()
  const { withStepUp, scopeKey } = useAuth()
  const config = useLaunchConfig()
  const [opened, setOpened] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [secret, setSecret] = useState<Revealed | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<unknown>(null)
  const [hiddenNotice, setHiddenNotice] = useState(false)
  const [seconds, setSeconds] = useState(0)
  const active = useRef<AbortController | null>(null)
  const queue = useQuery({ queryKey: ['manual-sms-queue', scopeKey], enabled: opened,
    retry: false, gcTime: 0, refetchInterval: 15000, refetchIntervalInBackground: false,
    queryFn: ({ signal }) => adminRequest<Queue>(base, { signal }).then(r => r.data) })

  useEffect(() => {
    const hide = () => { setSecret(null); setHiddenNotice(true) }
    const visibility = () => { if (document.visibilityState !== 'visible') hide() }
    window.addEventListener('blur', hide)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      window.removeEventListener('blur', hide)
      document.removeEventListener('visibilitychange', visibility)
      active.current?.abort()
    }
  }, [])
  useEffect(() => {
    setSecret(null); setOpened(false); setConfirmed(false)
    active.current?.abort()
  }, [scopeKey])
  useEffect(() => {
    if (!secret) return
    const expiry = Date.now() + Math.max(0, Date.parse(secret.expires_at) - Date.parse(secret.server_time))
    const tick = () => {
      const left = Math.max(0, Math.ceil((expiry - Date.now()) / 1000))
      setSeconds(left)
      if (!left) setSecret(null)
    }
    tick()
    const timer = window.setInterval(tick, 1000)
    return () => clearInterval(timer)
  }, [secret])

  async function unlock() {
    setBusy(true); setFailure(null)
    try {
      await withStepUp(() => adminRequest<Queue>(base))
      setOpened(true)
      void queue.refetch()
    } catch (error) { setFailure(error) } finally { setBusy(false) }
  }
  async function reveal(row: Row) {
    if (!confirmed || busy) return
    const abort = new AbortController(); active.current = abort
    setSecret(null); setHiddenNotice(false); setFailure(null); setBusy(true)
    try {
      const result = await withStepUp(() => adminRequest<Omit<Revealed, 'id'>>(`${base}/${row.id}/reveal`, {
        method: 'POST', body: { phone_confirmed: true }, signal: abort.signal,
      }), abort.signal)
      if (!abort.signal.aborted) setSecret({ id: row.id, ...result.data })
    } catch (error) { if (!abort.signal.aborted) setFailure(error) }
    finally { setBusy(false); void queue.refetch() }
  }
  async function sent(id: string) {
    setBusy(true); setFailure(null)
    try {
      await withStepUp(() => adminRequest(`${base}/${id}/sent`, { method: 'POST', body: {} }))
      setSecret(null); void queue.refetch()
    } catch (error) { setFailure(error) } finally { setBusy(false) }
  }
  return <OpPage title={pick('SMS-коды для входа', 'Giriş üçin SMS kodlary')}
    description={pick('Клиент запрашивает код → оператор получает заявку здесь → отправляет SMS на указанный номер со своего телефона.', 'Müşderi kod soraýar → operator şu ýerde talaby görýär → görkezilen belgä öz telefonyndan SMS iberýär.')}>
    <Panel title={pick('Безопасная отправка', 'Howpsuz ibermek')}>
      <p>{pick('Код виден только один раз. Отправляйте его только SMS на номер из заявки, не в чат и не по просьбе звонящего. Код нельзя использовать для входа сотрудника.', 'Kod diňe bir gezek görkezilýär. Diňe talapdaky belgä SMS iberiň; çata ýa-da jaň edene bermäň. Işgärler bu kod bilen girip bilmeýär.')}</p>
      <p>{pick('Это временный ручной режим. Оператор должен быть на связи. Кнопка «Отправил» фиксирует ваше подтверждение, а не доставку оператором связи.', 'Bu wagtlaýyn el bilen iş tertibidir. «Iberdim» düwmesi diňe siziň tassyklamaňyzy ýazga alýar.')}</p>
      {config.data?.sms_mode !== 'operator' && <p role="status">{pick('Ручной режим не подключён. Настройка сервера: HYZMAT_SMS_BACKEND=manual_operator.', 'El bilen tertip birikdirilmedik.')}</p>}
      <button type="button" className="button button-primary" disabled={busy || config.data?.sms_mode !== 'operator'} onClick={() => void unlock()}>{pick('Открыть очередь с подтверждением MFA', 'MFA bilen nobaty açmak')}</button>
      <label className="launch-check"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />{pick('Отправлю SMS только на номер в выбранной заявке', 'SMS-i diňe saýlanan talapdaky belgä ibererin')}</label>
    </Panel>
    {failure != null && <><ApiNotice error={failure} />{failure instanceof ApiError && failure.unknownResult && <p role="alert">{pick('Ответ мог потеряться. Код повторно не раскрывается. Обновите очередь; клиенту может понадобиться новый запрос.', 'Jogap ýitip biler. Kod gaýtadan açylmaýar. Müşderiden täze talap gerek bolup biler.')}</p>}</>}
    {secret && <Panel title={pick('Отправьте сейчас', 'Häzir iberiň')}>
      <p><strong>{secret.phone}</strong> · {pick('Осталось', 'Galan wagt')}: {seconds} s</p>
      <p className="sms-message">{secret.message}</p>
      <div className="op-actions">
        <a className="button button-primary" href={`sms:${encodeURIComponent(secret.phone)}?body=${encodeURIComponent(secret.message)}`}>{pick('Открыть SMS на этом телефоне', 'Bu telefonda SMS açmak')}</a>
        <button type="button" className="button" onClick={() => { setSecret(null); setHiddenNotice(true) }}>{pick('Скрыть код', 'Kody gizlemek')}</button>
        <button type="button" className="button" disabled={busy} onClick={() => void sent(secret.id)}>{pick('SMS отправлено с моего телефона', 'SMS-i telefonymdan iberdim')}</button>
      </div>
      <small>{pick('На компьютере наберите это сообщение на своём телефоне. При уходе со страницы или потере фокуса код скрывается.', 'Kompýuterde bolsaňyz habary öz telefonyňyzda ýazyň. Penjireden çyksaňyz kod gizlener.')}</small>
    </Panel>}
    {hiddenNotice && !secret && <p role="status">{pick('Код скрыт. Он не сохраняется в браузере; повторно раскрыть его нельзя.', 'Kod gizlenen. Brauzerde saklanmaýar we gaýtadan açylmaýar.')}</p>}
    {opened && <Panel title={pick('Живые заявки · обновление каждые 15 секунд', 'Işjeň talaplar · her 15 sekuntda täzelenýär')}>
      <FetchStatus pending={queue.isPending} error={queue.error} retry={() => void unlock()} />
      {!queue.isError && queue.data?.results.length === 0 && <p>{pick('Нет ожидающих заявок.', 'Garaşýan talap ýok.')}</p>}
      {!queue.isError && <div className="sms-queue">{queue.data?.results.map(row => <article key={row.id} className="launch-card">
        <strong>{row.phone}</strong><span>{pick('Действует до', 'Möhleti')}: {localDate(row.expires_at, locale)}</span>
        <span>{row.state === 'WAITING' ? pick('Ожидает оператора', 'Operatora garaşýar') : row.state === 'SENT' ? pick('Оператор отметил отправку', 'Operator iberendigini belledi') : pick('Код уже получен оператором', 'Operator kody aldy')}</span>
        {row.state === 'WAITING' && <button type="button" className="button" disabled={!confirmed || busy} onClick={() => void reveal(row)}>{pick('Получить код и отправить SMS', 'Kody alyp SMS ibermek')}</button>}
        {row.state === 'RELEASED' && row.mine && <button type="button" className="button" disabled={busy} onClick={() => void sent(row.id)}>{pick('Я уже отправил SMS', 'SMS-i iberdim')}</button>}
      </article>)}</div>}
    </Panel>}
  </OpPage>
}
