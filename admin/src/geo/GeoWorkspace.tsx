import { AddressField } from './AddressField'
import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { adminRequest, ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import type { Coordinate, MapConfig, RoadRoute } from './contract'
import { cityViews, fitCoordinates, parseCoordinate } from './model'
import { RasterMap } from './RasterMap'
import './geo.css'

function errorText(error: unknown, pick: (ru: string, tk: string) => string) {
  if (error instanceof ApiError) {
    if (error.code === 'ROUTE_NOT_FOUND') return pick('Маршрут не найден. Проверьте, что обе точки находятся у доступной дороги.', 'Ugur tapylmady. Nokatlaryň ýola ýakyndygyny barlaň.')
    if (error.code.includes('NOT_CONFIGURED')) return pick('Провайдер не настроен на сервере.', 'Üpjin ediji serwerde sazlanmady.')
    if (error.code === 'RATE_LIMITED') return pick('Достигнут лимит запросов. Повторите позже.', 'Talap çägine ýetildi. Soňrak gaýtalaň.')
  }
  return pick('Не удалось получить данные. Проверьте соединение и состояние геосервиса.', 'Maglumat alynmady. Aragatnaşygy we geo hyzmatyny barlaň.')
}

export function GeoWorkspace() {
  const { pick, locale } = useLanguage()
  const { scopeKey } = useAuth()
  const config = useQuery({ queryKey: ['geo-config', scopeKey], gcTime: 0, retry: false,
    queryFn: ({ signal }) => adminRequest<MapConfig>('/api/v1/admin/geo/config', { signal }).then(response => response.data) })
  const [values, setValues] = useState({ aLat: '', aLon: '', bLat: '', bLon: '' })
  const [city, setCity] = useState<'ashgabat' | 'turkmenabat' | ''>('ashgabat')
  const [addresses, setAddresses] = useState({ A: '', B: '' })
  const [selecting, setSelecting] = useState<'A' | 'B'>('A')
  const [view, setView] = useState<{ center: Coordinate; zoom: number }>({ center: cityViews.ashgabat, zoom: 12 })
  const [result, setResult] = useState<RoadRoute | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [validation, setValidation] = useState('')
  const [busy, setBusy] = useState(false)
  const epoch = useRef(0)
  const routeAbort = useRef<AbortController | null>(null)
  useEffect(() => () => { routeAbort.current?.abort() }, [])
  const origin = parseCoordinate(values.aLat, values.aLon)
  const destination = parseCoordinate(values.bLat, values.bLon)

  function change(next: typeof values) {
    epoch.current++
    routeAbort.current?.abort()
    setValues(next); setResult(null); setError(null); setValidation(''); setBusy(false)
  }
  function choose(point: Coordinate) {
    setAddresses(current => ({ ...current, [selecting]: `${point.latitude.toFixed(6)}, ${point.longitude.toFixed(6)}` }))
    if (selecting === 'A') {
      change({ ...values, aLat: point.latitude.toFixed(6), aLon: point.longitude.toFixed(6) })
      setSelecting('B')
    } else change({ ...values, bLat: point.latitude.toFixed(6), bLon: point.longitude.toFixed(6) })
  }
  async function calculate() {
    if (!origin || !destination) {
      setValidation(pick('Укажите две точки: широта 35–43, долгота 52–67. Это грубая область карты, не граница страны.', 'Iki nokady giriziň: giňlik 35–43, uzaklyk 52–67.'))
      return
    }
    const active = ++epoch.current
    routeAbort.current?.abort()
    const abort = new AbortController(); routeAbort.current = abort
    setBusy(true); setError(null); setValidation(''); setResult(null)
    try {
      const response = await adminRequest<RoadRoute>('/api/v1/admin/geo/routes', {
        method: 'POST', body: { origin, destination }, signal: abort.signal,
      })
      if (active !== epoch.current) return
      setResult(response.data)
      const points = response.data.geometry?.coordinates.map(([longitude, latitude]) => ({ longitude, latitude })) ?? [origin, destination]
      const fit = fitCoordinates(points)
      if (fit) setView(fit)
    } catch (failure) {
      if (!abort.signal.aborted && active === epoch.current) setError(failure)
    } finally { if (active === epoch.current) setBusy(false) }
  }
  return <section className="geo-workspace">
    <h2>{pick('Карта и проверка маршрутов', 'Karta we ugurlary barlamak')}</h2>
    <p>{pick('Проверка не создаёт заказ и не изменяет цену. Реальную доступность дороги и зоны запуска нужно подтвердить отдельно.', 'Barlag sargyt döretmeýär we bahany üýtgetmeýär. Ýollary we hyzmat çäklerini aýratyn barlaň.')}</p>
    {config.isPending && <p role="status">{pick('Читаем конфигурацию…', 'Sazlamalar okalýar…')}</p>}
    {config.isError && <p role="alert">{errorText(config.error, pick)} <button type="button" onClick={() => void config.refetch()}>{pick('Повторить', 'Gaýtala')}</button></p>}
    {config.data && <p className="geo-status">{pick('Маршрутизация', 'Ugur hasaplamak')}: {config.data.routing_configured ? pick('настроена; доступность проверяется расчётом', 'sazlanan; hasaplama bilen barlanýar') : pick('не настроена', 'sazlanmady')} · {pick('Набор дорог', 'Ýol maglumatlary')}: {config.data.dataset_version || '—'}</p>}
    <div className="geo-addresses">
      <label>{pick('Где искать', 'Nirede gözlemeli')}<select value={city} onChange={e => {
        const selected = e.target.value as typeof city
        setCity(selected)
        if (selected) setView({ center: cityViews[selected], zoom: 12 })
      }}><option value="ashgabat">{pick('Ашхабад', 'Aşgabat')}</option><option value="turkmenabat">{pick('Туркменабат', 'Türkmenabat')}</option><option value="">{pick('Весь Туркменистан', 'Bütin Türkmenistan')}</option></select></label>
      {(['A', 'B'] as const).map(point => <AddressField key={point}
        label={point === 'A' ? pick('A · Откуда', 'A · Nireden') : pick('B · Куда', 'B · Nirä')}
        city={city === 'ashgabat' ? pick('Ашхабад', 'Aşgabat') : city === 'turkmenabat' ? pick('Туркменабат', 'Türkmenabat') : ''}
        enabled={!!config.data?.geocoding_configured && !config.isError} selected={addresses[point]}
        onSelect={place => {
          change(point === 'A' ? { ...values, aLat: String(place.latitude), aLon: String(place.longitude) } : { ...values, bLat: String(place.latitude), bLon: String(place.longitude) })
          setAddresses(current => ({ ...current, [point]: place.label }))
          setView({ center: place, zoom: 16 }); setSelecting(point === 'A' ? 'B' : 'A')
        }} />)}
    </div>
    <p>{pick('Найдите два адреса или выберите точки на карте. Перетаскивайте карту мышью или пальцем. Проверьте подъезд: адрес объекта может быть не у дороги.', 'Iki salgy tapyň ýa-da kartada nokatlary saýlaň. Kartany süýşüriň. Barmaly ýoluň elýeterliligini barlaň.')}</p>
    <div className="geo-controls">
      <button type="button" onClick={() => setView({ center: cityViews.ashgabat, zoom: 12 })}>{pick('Ашхабад', 'Aşgabat')}</button>
      <button type="button" onClick={() => setView({ center: cityViews.turkmenabat, zoom: 12 })}>{pick('Туркменабат', 'Türkmenabat')}</button>
      <label>{pick('Следующая точка', 'Indiki nokat')} <select value={selecting} onChange={event => setSelecting(event.target.value === 'A' ? 'A' : 'B')}>
        <option value="A">A · {pick('Откуда', 'Nireden')}</option><option value="B">B · {pick('Куда', 'Nirä')}</option>
      </select></label>
    </div>
    <RasterMap key={config.data?.tile_url_template ?? ''} {...view} origin={origin} destination={destination} route={result}
      template={config.isError ? '' : config.data?.tile_url_template ?? ''} onPoint={choose}
      onMove={center => setView(current => ({ ...current, center }))} onZoom={zoom => setView(current => ({ ...current, zoom }))} />
    <form noValidate className="geo-form" onSubmit={event => { event.preventDefault(); void calculate() }}>
      <details className="geo-coordinate-details"><summary>{pick('Точные координаты (необязательно)', 'Takyk koordinatalar (hökmany däl)')}</summary>
      {([['aLat', 'A · Широта', 'A · Giňlik'], ['aLon', 'A · Долгота', 'A · Uzaklyk'],
         ['bLat', 'B · Широта', 'B · Giňlik'], ['bLon', 'B · Долгота', 'B · Uzaklyk']] as const).map(([key, ru, tk]) => <label key={key}>
        {pick(ru, tk)}<input value={values[key]} inputMode="decimal" maxLength={20} required
          onChange={event => { change({ ...values, [key]: event.target.value }); setAddresses(current => ({ ...current, [key.startsWith('a') ? 'A' : 'B']: '' })) }} />
      </label>)}
      </details>
      <button type="submit" className="button button-primary" disabled={busy || !config.data?.routing_configured || config.isError}>
        {busy ? pick('Рассчитываем…', 'Hasaplanýar…') : pick('Рассчитать по дорогам', 'Ýol boýunça hasapla')}
      </button>
      <button type="button" className="button button-secondary" onClick={() => { change({ aLat: values.bLat, aLon: values.bLon, bLat: values.aLat, bLon: values.aLon }); setAddresses(current => ({ A: current.B, B: current.A })) }}>{pick('Поменять A и B', 'A we B çalyş')}</button>
    </form>
    {validation && <p role="alert">{validation}</p>}
    {error != null && <p role="alert">{errorText(error, pick)}{error instanceof ApiError && error.requestId && <small> ID: {error.requestId}</small>}</p>}
    {result && <div className="geo-result" role="status">
      <strong>{(result.distance_m / 1000).toLocaleString(locale === 'ru' ? 'ru-RU' : 'tk-TM', { maximumFractionDigits: 2 })} {pick('км по дорогам', 'km ýol boýunça')}</strong>
      <span>{Math.ceil(result.duration_seconds / 60)} {pick('минут · оценка без пробок', 'minut · dyknyşyksyz çaklama')}</span>
      <span>{pick('По прямой', 'Göni aralyk')}: {(result.straight_line_m / 1000).toFixed(2)} {pick('км', 'km')}</span>
      <span>{pick('Смещение к дороге A / B', 'Ýola süýşme A / B')}: {result.waypoints.map(point => `${point.offset_m} m`).join(' / ')}</span>
      <small>{result.dataset_version} · {result.computed_at} · {result.cached ? pick('кеш', 'keş') : pick('новый расчёт', 'täze hasaplama')}</small>
    </div>}
    {!config.data?.geocoding_configured && <p>{pick('Поиск адресов не подключён. Выберите точку на карте или введите координаты.', 'Salgy gözlegi birikdirilmedik. Kartada nokady saýlaň ýa-da koordinatalary giriziň.')}</p>}
  </section>
}
