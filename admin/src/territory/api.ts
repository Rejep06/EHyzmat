import { adminRequest } from '../api/http'
import type { components, operations } from '../api/schema'

type Schema = components['schemas']
export type TerritoryKind = 'regions' | 'cities' | 'service-areas'
type Output = { regions: Schema['AdminRegion']; cities: Schema['AdminCity']; 'service-areas': Schema['AdminServiceArea'] }
type Creation = {
  regions: Schema['AdminRegionRequest']
  cities: Schema['AdminCityRequest']
  'service-areas': Schema['AdminServiceAreaRequest']
}
type Update = {
  regions: Schema['PatchedAdminRegionRequest']
  cities: Schema['PatchedAdminCityRequest']
  'service-areas': Schema['PatchedAdminServiceAreaRequest']
}

export type Territory = Output[TerritoryKind]
export type TerritoryWrite = { [K in TerritoryKind]: { kind: K; create: Creation[K]; patch: Update[K] } }[TerritoryKind]
export type RegionKind = Schema['RegionKindEnum']
export type GeoBoundary = NonNullable<Schema['AdminServiceAreaRequest']['boundary']>
export type Grant = Schema['Grant']
export type GrantRole = Schema['GrantCreateRoleEnum']
export type Permission = Schema['PermissionsEnum']
export type GrantInput = Schema['GrantCreateRequest']

const root = '/api/v1/admin'

export const territoryKinds = ['regions', 'cities', 'service-areas'] as const satisfies readonly TerritoryKind[]
export const regionKinds = ['VELAYAT', 'INDEPENDENT_CITY', 'DISTRICT'] as const satisfies readonly RegionKind[]

const geographyEndpoints = {
  regions: '/api/v1/admin/regions',
  cities: '/api/v1/admin/cities',
  'service-areas': '/api/v1/admin/service-areas',
} as const

function withCursor(path: string, cursor: string | null) {
  return cursor ? path + '?' + new URLSearchParams({ cursor }) : path
}

export function listTerritories<K extends TerritoryKind>(kind: K, cursor: string | null, signal?: AbortSignal) {
  return adminRequest<{ results: Output[K][]; next_cursor: string | null }>(
    withCursor(geographyEndpoints[kind], cursor), { signal },
  )
}

export function readTerritory<K extends TerritoryKind>(kind: K, id: string, signal?: AbortSignal) {
  return adminRequest<Output[K]>(geographyEndpoints[kind] + '/' + encodeURIComponent(id), { signal })
}

export function writeTerritory(command: TerritoryWrite, target: { id: string; etag: string } | null) {
  const path = geographyEndpoints[command.kind]
  return target
    ? adminRequest<Territory>(path + '/' + encodeURIComponent(target.id), {
      method: 'PATCH', body: command.patch, headers: { 'If-Match': target.etag },
    })
    : adminRequest<Territory>(path, { method: 'POST', body: command.create })
}

type AvailabilityQuery = operations['adminGetCategoryAvailability']['parameters']['query']

export function readTerritoryAvailability(categoryId: string, scope: AvailabilityQuery, signal?: AbortSignal) {
  const query = new URLSearchParams({ region_id: scope.region_id })
  if (scope.city_id) query.set('city_id', scope.city_id)
  return adminRequest<Schema['CategoryAvailabilityState']>(
    root + '/categories/' + encodeURIComponent(categoryId) + '/availability?' + query, { signal },
  )
}

export function listGrants(cursor: string | null, signal?: AbortSignal) {
  return adminRequest<Schema['GrantPage']>(withCursor(root + '/grants', cursor), { signal })
}

export type GrantCommand =
  | { action: 'assign'; body: GrantInput; idempotencyKey: string }
  | { action: 'revoke'; grant: Grant; body: Schema['GrantRevokeRequest']; idempotencyKey: string }

export function sendGrant(command: GrantCommand, signal?: AbortSignal) {
  const path = command.action === 'assign' ? root + '/grants' : root + '/grants/' + encodeURIComponent(command.grant.id) + '/revoke'
  return adminRequest<Grant>(path, {
    method: 'POST', body: command.body, headers: { 'Idempotency-Key': command.idempotencyKey }, signal,
  })
}
