import { useEffect, useRef, useState, type FormEvent } from 'react'
import { TaxiClient, displayTmt, parseTmt, type BookingCommand, type QuoteLease, type Receipt, type RideMode } from './taxi-client'

/** Reference React screen, NOT an integrated Android/iOS app.
 * Mount with key=lease.quote.quote_id; route changes must unmount this form.
 * onBooked must navigate to the actual order / offer-selection screen.
 */
export function TaxiRequestForm({ client, lease, onRefresh, onBooked }: {
  client: TaxiClient; lease: QuoteLease; onRefresh: () => void; onBooked: (result: Receipt) => void
}) {
  const [price, setPrice] = useState(displayTmt(lease.quote.recommended_amount_minor))
  const [mode, setMode] = useState<RideMode>(lease.quote.default_mode)
  const [seconds, setSeconds] = useState(client.secondsLeft(lease))
  const [pending, setPending] = useState<BookingCommand | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const inFlight = useRef(false)
  const captured = useRef<BookingCommand | null>(null)
  useEffect(() => {
    const timer = setInterval(() => setSeconds(client.secondsLeft(lease)), 1000)
    return () => clearInterval(timer)
  }, [client, lease])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (inFlight.current) return
    setError('')
    let command: BookingCommand
    try { command = captured.current ?? client.prepareBooking(lease, { mode, amount_minor: parseTmt(price) }) }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Проверьте данные.'); return }
    captured.current = command
    inFlight.current = true
    setPending(command)
    setBusy(true)
    try { onBooked(await client.book(command)) }
    catch {
      // Conservative unknown-result state: never issue a second key automatically.
      // The host app should distinguish definitive HTTP errors from lost transport responses.
      setError('Ответ не получен или заказ отклонён. Повторите ту же команду либо проверьте активный заказ. Цена и режим заблокированы, чтобы не создать дубль.')
    } finally { inFlight.current = false; setBusy(false) }
  }
  return <form onSubmit={submit}>
    <h2>Заказать такси</h2>
    <p>Рекомендация сервера: <strong>{displayTmt(lease.quote.recommended_amount_minor)} TMT</strong></p>
    <p>{(lease.quote.distance_m / 1000).toFixed(1)} км · около {Math.ceil(lease.quote.duration_seconds / 60)} мин по маршруту, без пробок. Это не время подачи.</p>
    <fieldset disabled={busy || !!pending || seconds === 0}>
      <legend>Цена и способ поиска</legend>
      <label>Ваша цена, TMT <input inputMode="decimal" value={price} onChange={event => setPrice(event.target.value)} required /></label>
      <p>От {displayTmt(lease.quote.minimum_offer_minor)} до {displayTmt(lease.quote.maximum_offer_minor)} TMT; шаг {displayTmt(lease.quote.rounding_minor)} TMT.</p>
      <label><input type="radio" checked={mode === 'URGENT'} onChange={() => setMode('URGENT')} /> Срочно</label>
      <p>Первый подходящий водитель, согласившийся на вашу цену, получает заказ. Поиск — до {lease.quote.rules.urgent_search_seconds} секунд. Срочный режим не гарантирует подачу.</p>
      <label><input type="radio" checked={mode === 'STANDARD'} onChange={() => setMode('STANDARD')} /> Не срочно</label>
      <p>Выберите предложение и явно подтвердите сумму. Поиск — до {lease.quote.rules.standard_search_seconds} секунд; ответ на предложение — до {lease.quote.rules.offer_seconds} секунд, но не позже конца поиска.</p>
    </fieldset>
    {!pending && <p role="status">Расчёт действует ещё {seconds} сек.</p>}
    {seconds === 0 && !pending && <button type="button" onClick={onRefresh}>Обновить стоимость</button>}
    {error && <p role="alert">{error}</p>}
    <button type="submit" disabled={busy || (!pending && seconds === 0)}>
      {busy ? 'Отправляем…' : pending ? 'Повторить ту же команду' : mode === 'URGENT' ? 'Искать водителя по этой цене' : 'Получить предложения водителей'}
    </button>
  </form>
}
