import { describe, expect, expectTypeOf, it } from 'vitest'
import type { Permission } from './api'
import { assignablePermissions, buildGrantInput, buildTerritoryWrite, ownerOnlyPermissions, parseBoundary, territoryDefaults, type GrantFormInput } from './validation'

const regionId = '9de96ec2-cb22-4201-975b-8d1ab81c5a10'
const categoryId = '7010c1dd-9630-4e74-aa59-b6e673d59f63'
const actorId = 'ea5c4a01-ac65-40f5-9d0d-96342d15d085'
const recipientId = '99079870-7dbc-41d8-b51a-760665a6487a'

const delegatedPermission: GrantFormInput = {
  userId: recipientId,
  role: 'MODERATOR',
  regionId,
  categoryId,
  permissions: ['executor.verify.review'],
  expiry: '',
  reason: 'Проверка назначенной категории',
}

describe('scoped grants', () => {
  it('keeps region and category together in the same grant', () => {
    expect(buildGrantInput(delegatedPermission, actorId)).toEqual({
      user_id: recipientId,
      role: 'MODERATOR',
      region_id: regionId,
      category_id: categoryId,
      permissions: ['executor.verify.review'],
      expires_at: null,
      reason: 'Проверка назначенной категории',
    })
  })

  it('rejects the current user and mixed manager scopes', () => {
    expect(buildGrantInput({ ...delegatedPermission, userId: actorId.toUpperCase() }, actorId)).toBe('SELF')
    expect(buildGrantInput({ ...delegatedPermission, role: 'REGIONAL_MANAGER' }, actorId)).toBe('REGIONAL')
    expect(buildGrantInput({ ...delegatedPermission, role: 'CATEGORY_MANAGER' }, actorId)).toBe('CATEGORY')
    expect(buildGrantInput({ ...delegatedPermission, regionId: '', role: 'CATEGORY_MANAGER' }, actorId)).toMatchObject({
      region_id: null, category_id: categoryId,
    })
  })

  it('rejects assigning any Jobs permission to a category manager', () => {
    for (const permission of assignablePermissions.filter((code) => code.startsWith('jobs.'))) {
      expect(buildGrantInput({
        ...delegatedPermission, role: 'CATEGORY_MANAGER', regionId: '', permissions: [permission],
      }, actorId)).toBe('JOBS')
    }
  })

  it('covers the Stage 9x permission enum without duplicates or owner-only actions', () => {
    expectTypeOf<(typeof assignablePermissions)[number]>()
      .toEqualTypeOf<Exclude<Permission, (typeof ownerOnlyPermissions)[number]>>()
    expect(new Set(assignablePermissions).size).toBe(assignablePermissions.length)
    for (const action of ownerOnlyPermissions) {
      expect(buildGrantInput({
        ...delegatedPermission, permissions: [action] as unknown as GrantFormInput['permissions'],
      }, actorId)).toBe('INVALID')
    }
    expect(buildGrantInput({
      ...delegatedPermission, permissions: ['orders.admin.read', 'orders.admin.read'],
    }, actorId)).toBe('INVALID')
  })
})

describe('geography writes', () => {
  it('sends the city relationship only for creation', () => {
    const command = buildTerritoryWrite('cities', { ...territoryDefaults(), regionId }, false)
    expect(command?.create).toHaveProperty('region', regionId)
    expect(command?.patch).not.toHaveProperty('region')
    expect(command?.patch).not.toHaveProperty('is_launched')
  })

  it('validates closed longitude/latitude rings and treats an empty boundary as null', () => {
    const ring = [[58.3, 37.9], [58.4, 37.9], [58.4, 37.95], [58.3, 37.9]]
    const valid = { type: 'MultiPolygon', coordinates: [[ring]] }
    expect(parseBoundary(JSON.stringify(valid))).toEqual(valid)
    expect(parseBoundary(JSON.stringify({ type: 'MultiPolygon', coordinates: [[ring.slice(0, -1)]] }))).toBeUndefined()
    expect(parseBoundary(JSON.stringify({ type: 'MultiPolygon', coordinates: [[[[203, 51], ...ring.slice(1)]]] }))).toBeUndefined()
    expect(parseBoundary('')).toBeNull()
  })
})
