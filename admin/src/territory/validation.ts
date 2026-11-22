import { z } from 'zod'
import { regionKinds, type GrantInput, type GrantRole, type Permission, type Territory, type TerritoryKind, type TerritoryWrite } from './api'

const slug = z.string().trim().min(1).max(64).regex(/^[-a-zA-Z0-9_]+$/)
const name = z.string().trim().min(1).max(120)
const uuidOrBlank = z.union([z.uuid(), z.literal('')])
const coordinates = z.array(z.array(z.array(z.tuple([z.number().min(-180).max(180), z.number().min(-90).max(90)]))
  .min(4).refine((ring) => ring[0]?.[0] === ring.at(-1)?.[0] && ring[0]?.[1] === ring.at(-1)?.[1]))
  .min(1)).min(1)

const boundary = z.strictObject({ type: z.literal('MultiPolygon'), coordinates }).refine(({ coordinates }) => (
  coordinates.flat().reduce((count, ring) => count + ring.length, 0) <= 5000
))

export function parseBoundary(value: string) {
  if (!value.trim()) return null
  try {
    if (value.length > 100_000) return undefined
    const parsed = boundary.safeParse(JSON.parse(value))
    return parsed.success ? parsed.data : undefined
  } catch {
    return undefined
  }
}

export const territorySchema = z.object({
  code: slug,
  nameRu: name,
  nameTk: name,
  source: z.string().trim().max(240),
  active: z.boolean(),
  regionKind: z.enum(regionKinds),
  parentId: uuidOrBlank,
  regionId: uuidOrBlank,
  cityId: uuidOrBlank,
  boundary: z.string().max(100_000),
})

export type TerritoryFormInput = z.infer<typeof territorySchema>

export function territoryDefaults(item?: Territory): TerritoryFormInput {
  return {
    code: item?.code ?? '',
    nameRu: item?.name_ru ?? '',
    nameTk: item?.name_tk ?? '',
    source: item?.source_reference ?? '',
    active: item ? ('city' in item ? item.is_active : item.is_launched) ?? false : false,
    regionKind: item && 'kind' in item ? item.kind : 'VELAYAT',
    parentId: item && 'kind' in item ? item.parent ?? '' : '',
    regionId: item && 'region' in item ? item.region : '',
    cityId: item && 'city' in item ? item.city : '',
    boundary: item && 'city' in item && item.boundary ? JSON.stringify(item.boundary, null, 2) : '',
  }
}

export function buildTerritoryWrite(kind: TerritoryKind, fields: TerritoryFormInput, canChangeLaunch: boolean): TerritoryWrite | null {
  const base = { code: fields.code, name_ru: fields.nameRu, name_tk: fields.nameTk, source_reference: fields.source }
  if (kind === 'regions') {
    if (fields.regionKind === 'DISTRICT' && !fields.parentId) return null
    const patch = { ...base, ...(canChangeLaunch ? { is_launched: fields.active } : {}) }
    return { kind, patch, create: { ...patch, kind: fields.regionKind, parent: fields.regionKind === 'DISTRICT' ? fields.parentId : null } }
  }
  if (kind === 'cities') {
    if (!fields.regionId) return null
    const patch = { ...base, ...(canChangeLaunch ? { is_launched: fields.active } : {}) }
    return { kind, patch, create: { ...patch, region: fields.regionId } }
  }
  if (!fields.cityId) return null
  const geometry = parseBoundary(fields.boundary)
  if (geometry === undefined) return null
  const patch = { ...base, boundary: geometry, ...(canChangeLaunch ? { is_active: fields.active } : {}) }
  return { kind, patch, create: { ...patch, city: fields.cityId } }
}

export const grantRoles = ['REGIONAL_MANAGER', 'CATEGORY_MANAGER', 'SUPPORT', 'MODERATOR', 'FINANCE_VIEWER', 'INSURANCE_OPERATOR'] as const satisfies readonly GrantRole[]

// Mirrored from access_control.models.OWNER_ONLY_ACTIONS in Stage 9x.
export const ownerOnlyPermissions = [
  'access.grants.manage', 'platform.free_mode.activate', 'billing.configure', 'billing.grants.manage',
  'billing.history.read', 'payments.reconcile', 'insurance.configure', 'rewards.rules.manage',
  'rewards.accruals.manage', 'rewards.settlements.manage',
] as const satisfies readonly Permission[]

type DelegatedPermission = Exclude<Permission, (typeof ownerOnlyPermissions)[number]>

export const assignablePermissionGroups = [
  { id: 'registry', labels: ['Реестры и проверка исполнителей', 'Sanawlar we ýerine ýetirijileri barlamak'], actions: [
    'admin.users.read', 'admin.executors.read', 'executor.verify.review', 'executor.verify.documents.read',
    'executor.identity.review', 'executor.identity.documents.read',
  ] },
  { id: 'operations', labels: ['Система и аудит', 'Ulgam we audit'], actions: [
    'admin.operations.read', 'admin.audit.read', 'admin.audit.export', 'auth.otp.manual_handoff',
  ] },
  { id: 'catalog', labels: ['Территории и каталог', 'Çäkler we katalog'], actions: [
    'geo.territories.manage', 'catalog.categories.manage', 'catalog.proposals.review',
  ] },
  { id: 'orders', labels: ['Заказы и запись', 'Sargytlar we ýazylma'], actions: [
    'orders.admin.read', 'orders.admin.escalate', 'orders.admin.contacts.read', 'orders.admin.tracking.read',
    'appointments.admin.read', 'appointments.admin.cancel', 'appointments.admin.reschedule',
  ] },
  { id: 'jobs', labels: ['Вакансии и отклики', 'Iş orunlary we arza'], actions: [
    'jobs.vacancies.moderate', 'jobs.vacancies.intervene', 'jobs.applications.read', 'jobs.applications.resume.read',
    'jobs.applications.export',
  ] },
  { id: 'complaints', labels: ['Обращения, ограничения и отзывы', 'Ýüzlenmeler, çäklendirmeler we synlar'], actions: [
    'complaints.review', 'complaints.arbitrate', 'complaints.evidence.read', 'complaints.evidence.hold',
    'complaints.statements.read', 'access.restrictions.manage', 'access.restriction_appeals.review', 'reviews.moderate',
  ] },
  { id: 'finance', labels: ['Платежи, финансы и страхование', 'Tölegler, maliýe we ätiýaçlandyryş'], actions: [
    'payments.transactions.read', 'finance.reports.read', 'rewards.accruals.read', 'insurance.cases.manage',
    'insurance.cases.read', 'insurance.records.read', 'insurance.payouts.record',
  ] },
] as const satisfies readonly { id: string; labels: readonly [string, string]; actions: readonly DelegatedPermission[] }[]

export const assignablePermissions = assignablePermissionGroups.flatMap((group) => [...group.actions])

export const grantSchema = z.object({
  userId: z.uuid(),
  role: z.enum(grantRoles),
  regionId: uuidOrBlank,
  categoryId: uuidOrBlank,
  permissions: z.array(z.enum(assignablePermissions)).min(1)
    .refine((actions) => new Set(actions).size === actions.length),
  expiry: z.union([z.iso.datetime({ offset: true }), z.literal('')]),
  reason: z.string().trim().min(1).max(500),
})

export type GrantFormInput = z.infer<typeof grantSchema>

export function buildGrantInput(input: GrantFormInput, actorId: string): GrantInput | string {
  const valid = grantSchema.safeParse(input)
  if (!valid.success) return 'INVALID'
  const { userId, role, regionId, categoryId, permissions, expiry, reason } = valid.data
  if (userId.toLowerCase() === actorId.toLowerCase()) return 'SELF'
  if (role === 'REGIONAL_MANAGER' && (!regionId || categoryId)) return 'REGIONAL'
  if (role === 'CATEGORY_MANAGER' && (regionId || !categoryId)) return 'CATEGORY'
  if (role === 'CATEGORY_MANAGER' && permissions.some((code) => code.startsWith('jobs.'))) return 'JOBS'
  if (expiry && new Date(expiry).getTime() <= Date.now()) return 'EXPIRY'
  return {
    user_id: userId,
    role,
    region_id: regionId || null,
    category_id: categoryId || null,
    permissions,
    expires_at: expiry || null,
    reason,
  }
}
