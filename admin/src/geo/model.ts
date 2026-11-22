import type { Coordinate } from './contract'

export const MAP_WIDTH = 960
export const MAP_HEIGHT = 480
export const cityViews = {
  ashgabat: { latitude: 37.96, longitude: 58.38 },
  turkmenabat: { latitude: 39.08, longitude: 63.58 },
} satisfies Record<string, Coordinate>

export function parseCoordinate(latitude: string, longitude: string): Coordinate | null {
  const parse = (value: string) => {
    const cleaned = value.trim().replace(',', '.')
    return /^-?\d+(?:\.\d+)?$/.test(cleaned) ? Number(cleaned) : NaN
  }
  const lat = parse(latitude), lon = parse(longitude)
  if (!Number.isFinite(lat) || !Number.isFinite(lon) || lat < 35 || lat > 43 || lon < 52 || lon > 67) return null
  return { latitude: lat, longitude: lon }
}

export function worldPixel(point: Coordinate, zoom: number): [number, number] {
  const size = 256 * 2 ** zoom
  const lat = Math.max(-85.05112878, Math.min(85.05112878, point.latitude)) * Math.PI / 180
  return [(point.longitude + 180) / 360 * size,
    (1 - Math.log(Math.tan(lat) + 1 / Math.cos(lat)) / Math.PI) / 2 * size]
}

export function fromWorldPixel(x: number, y: number, zoom: number): Coordinate {
  const size = 256 * 2 ** zoom
  const latitude = Math.atan(Math.sinh(Math.PI * (1 - 2 * y / size))) * 180 / Math.PI
  return { latitude, longitude: x / size * 360 - 180 }
}

export function fitCoordinates(points: Coordinate[]): { center: Coordinate; zoom: number } | null {
  if (!points.length) return null
  let south = Infinity, north = -Infinity, west = Infinity, east = -Infinity
  for (const point of points) {
    south = Math.min(south, point.latitude); north = Math.max(north, point.latitude)
    west = Math.min(west, point.longitude); east = Math.max(east, point.longitude)
  }
  if (![south, north, west, east].every(Number.isFinite)) return null
  const center = { latitude: (north + south) / 2, longitude: (east + west) / 2 }
  for (let zoom = 17; zoom >= 5; zoom--) {
    const a = worldPixel({ latitude: north, longitude: west }, zoom)
    const b = worldPixel({ latitude: south, longitude: east }, zoom)
    if (b[0] - a[0] <= MAP_WIDTH - 100 && b[1] - a[1] <= MAP_HEIGHT - 100) return { center, zoom }
  }
  return { center, zoom: 5 }
}

export function tileUrl(template: string, z: number, x: number, y: number): string | null {
  // Never insert arbitrary provider URLs, credentials, HTML or javascript: links into the map.
  if (template !== '/maps/tiles/{z}/{x}/{y}.png' || ![z, x, y].every(Number.isInteger) ||
      z < 0 || z > 19 || x < 0 || y < 0 || x >= 2 ** z || y >= 2 ** z) return null
  return template.replace('{z}', String(z)).replace('{x}', String(x)).replace('{y}', String(y))
}
