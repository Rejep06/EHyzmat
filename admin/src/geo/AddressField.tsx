import { useEffect, useRef, useState } from 'react'
import { adminRequest, apiErrorMessage } from '../api/http'
import { useLanguage } from '../i18n'
import type { Place } from './contract'

export function AddressField({ label, city, enabled, selected, onSelect }: {
  label: string; city: string; enabled: boolean; selected: string; onSelect: (place: Place) => void
}) {
  const { locale, pick } = useLanguage()
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<Place[]>([])
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])
  useEffect(() => { controller.current?.abort(); setItems([]); setDone(false); setBusy(false) }, [city, locale])
  async function search() {
    if (query.trim().length < 2 || !enabled) return
    controller.current?.abort()
    const abort = new AbortController(); controller.current = abort
    setBusy(true); setDone(false); setItems([]); setError(null)
    const text = city && !query.toLocaleLowerCase().includes(city.toLocaleLowerCase()) ? `${query.trim()}, ${city}` : query.trim()
    try {
      const response = await adminRequest<{ results: Place[] }>('/api/v1/admin/geo/search', {
        method: 'POST', body: { query: text.slice(0, 200), language: locale }, signal: abort.signal,
      })
      if (!abort.signal.aborted) { setItems(response.data.results); setDone(true) }
    } catch (e) { if (!abort.signal.aborted) setError(e) }
    finally { if (!abort.signal.aborted) setBusy(false) }
  }
  return <section className="geo-address-field">
    <form onSubmit={e => { e.preventDefault(); void search() }}>
      <label>{label}<input value={query} minLength={2} maxLength={160} required autoComplete="off" disabled={!enabled}
        placeholder={pick('Улица, дом или название места', 'Köçe, jaý ýa-da ýeriň ady')}
        onChange={e => { controller.current?.abort(); setQuery(e.target.value); setItems([]); setDone(false); setBusy(false) }} /></label>
      <button type="submit" className="button button-secondary" disabled={!enabled || busy}>{busy ? pick('Ищем…', 'Gözlenýär…') : pick('Найти', 'Gözle')}</button>
    </form>
    {selected && <p className="geo-selected-place">{selected}</p>}
    {error != null && <p role="alert">{apiErrorMessage(error, pick)}</p>}
    {done && !items.length && <p role="status">{pick('Адреса нет в базе. Попробуйте ориентир или выберите точку на карте.', 'Salgy bazada ýok. Ýeriň adyny synanyşyň ýa-da kartada saýlaň.')}</p>}
    <div className="geo-search-results">{items.map((item, i) => <button key={`${item.latitude}:${item.longitude}:${i}`} type="button"
      onClick={() => { onSelect(item); setItems([]); setDone(false) }}>{item.label}</button>)}</div>
  </section>
}
