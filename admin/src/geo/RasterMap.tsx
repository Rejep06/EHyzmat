import { useEffect, useRef, useState } from 'react'
import type { Coordinate, RoadRoute } from './contract'
import { fromWorldPixel, MAP_HEIGHT, MAP_WIDTH, tileUrl, worldPixel } from './model'
import { useLanguage } from '../i18n'

export function RasterMap({ center, zoom, origin, destination, route, template, onPoint, onMove, onZoom }: {
  center: Coordinate
  zoom: number
  origin: Coordinate | null
  destination: Coordinate | null
  route: RoadRoute | null
  template: string
  onPoint: (point: Coordinate) => void
  onMove: (point: Coordinate) => void
  onZoom: (zoom: number) => void
}) {
  const { pick } = useLanguage()
  const [tileFailed, setTileFailed] = useState(false)
  const [reload, setReload] = useState(0)
  const drag = useRef<{ id: number; x: number; y: number; cx: number; cy: number; moved: boolean } | null>(null)
  useEffect(() => { setTileFailed(false) }, [zoom, template, reload])
  const [cx, cy] = worldPixel(center, zoom)
  const left = cx - MAP_WIDTH / 2, top = cy - MAP_HEIGHT / 2
  const screen = (point: Coordinate) => {
    const [x, y] = worldPixel(point, zoom)
    return [x - left, y - top] as const
  }
  const tiles: { x: number; y: number; url: string }[] = []
  for (let x = Math.floor(left / 256); x <= Math.floor((left + MAP_WIDTH) / 256); x++) {
    for (let y = Math.floor(top / 256); y <= Math.floor((top + MAP_HEIGHT) / 256); y++) {
      const url = tileUrl(template, zoom, x, y)
      if (url) tiles.push({ x, y, url })
    }
  }
  const line = route?.geometry?.coordinates.map(([longitude, latitude]) => screen({ longitude, latitude }).join(',')).join(' ')
  const move = (x: number, y: number) => onMove(fromWorldPixel(cx + x, cy + y, zoom))
  return <div className="geo-map-shell">
    <div className="geo-map-tools" aria-label={pick('Управление картой', 'Kartany dolandyrmak')}>
      <button type="button" onClick={() => onZoom(Math.min(18, zoom + 1))} disabled={zoom >= 18} aria-label={pick('Приблизить', 'Ýakynlaşdyr')}>+</button>
      <button type="button" onClick={() => onZoom(Math.max(5, zoom - 1))} disabled={zoom <= 5} aria-label={pick('Отдалить', 'Uzaklaşdyr')}>−</button>
      <button type="button" onClick={() => move(-240, 0)} aria-label={pick('К западу', 'Günbatara')}>←</button>
      <button type="button" onClick={() => move(240, 0)} aria-label={pick('К востоку', 'Gündogara')}>→</button>
      <button type="button" onClick={() => move(0, -180)} aria-label={pick('К северу', 'Demirgazyga')}>↑</button>
      <button type="button" onClick={() => move(0, 180)} aria-label={pick('К югу', 'Günorta')}>↓</button>
      <span>{pick('Масштаб', 'Masştab')}: {zoom}</span>
    </div>
    {!template && <p role="status">{pick('Подложка не подключена. Ниже только схема координат, не карта дорог.', 'Kartanyň esasy birikdirilmedik. Aşakda diňe koordinatalar görkezilýär.')}</p>}
    {tileFailed && <p role="alert">{pick('Часть карты не загрузилась. Проверьте сервер тайлов и соединение.', 'Kartanyň bir bölegi ýüklenmedi. Serweri we aragatnaşygy barlaň.')}</p>}
    {tileFailed && <button type="button" className="button" onClick={() => setReload(n => n + 1)}>{pick('Повторить загрузку карты', 'Kartany täzeden ýüklemek')}</button>}
    <svg className="geo-map" viewBox={`0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`} role="img"
      aria-label={pick('Карта: выберите точку мышью или введите координаты в форме', 'Karta: nokady saýlaň ýa-da koordinatalary ýazyň')}
      tabIndex={0} style={{ touchAction: 'none', cursor: 'grab' }}
      onKeyDown={event => {
        const moves: Record<string, [number, number]> = { ArrowLeft: [-100, 0], ArrowRight: [100, 0], ArrowUp: [0, -100], ArrowDown: [0, 100] }
        const direction = moves[event.key]
        if (direction) { event.preventDefault(); move(...direction) }
      }}
      onPointerDown={event => {
        if (event.button !== 0) return
        event.currentTarget.setPointerCapture(event.pointerId)
        drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, cx, cy, moved: false }
      }}
      onPointerMove={event => {
        const state = drag.current
        if (!state || state.id !== event.pointerId) return
        const rect = event.currentTarget.getBoundingClientRect()
        if (!rect.width || !rect.height) return
        const dx = event.clientX - state.x, dy = event.clientY - state.y
        if (Math.hypot(dx, dy) > 5) state.moved = true
        if (state.moved) onMove(fromWorldPixel(state.cx - dx / rect.width * MAP_WIDTH, state.cy - dy / rect.height * MAP_HEIGHT, zoom))
      }}
      onPointerCancel={() => { drag.current = null }}
      onPointerUp={event => {
        const state = drag.current; drag.current = null
        if (!state || state.id !== event.pointerId || state.moved) return
        const rect = event.currentTarget.getBoundingClientRect()
        if (!rect.width || !rect.height) return
        const point = fromWorldPixel(left + (event.clientX - rect.left) / rect.width * MAP_WIDTH,
          top + (event.clientY - rect.top) / rect.height * MAP_HEIGHT, zoom)
        if (point.latitude >= 35 && point.latitude <= 43 && point.longitude >= 52 && point.longitude <= 67) onPoint(point)
      }}>
      <title>{pick('Маршрут и выбранные точки', 'Ugurlar we saýlanan nokatlar')}</title>
      <rect width={MAP_WIDTH} height={MAP_HEIGHT} className="geo-map-background" />
      {tiles.map(tile => <image key={`${tile.url}:${reload}`} href={tile.url} x={tile.x * 256 - left} y={tile.y * 256 - top}
        width={256} height={256} onError={() => setTileFailed(true)} />)}
      {line && <polyline className="geo-route-line" points={line} />}
      {([['A', origin], ['B', destination]] as const).map(([label, point]) => {
        if (!point) return null
        const [x, y] = screen(point)
        return <g key={label} transform={`translate(${x},${y})`}>
          <circle r={16} className={label === 'A' ? 'geo-origin' : 'geo-destination'} />
          <text className="geo-pin-label" textAnchor="middle" dominantBaseline="central">{label}</text>
        </g>
      })}
    </svg>
    <div className="geo-attribution">© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a> · ODbL · <a href="https://openmaptiles.org/" target="_blank" rel="noopener noreferrer">OpenMapTiles</a></div>
  </div>
}
