import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { adminRequest, ApiError } from '../api/http'
import type { components, operations } from '../api/schema'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'

type Schema = components['schemas']
type Input<Operation extends keyof operations> = NonNullable<operations[Operation]['requestBody']> extends
  { content: { 'application/json': infer Body } } ? Body : never

export type Group = Schema['AdminGroup']
export type Category = Schema['AdminCategory']
export type Proposal = Schema['Proposal']
export type Requirement = Schema['Requirement']
export type Policy = Schema['WorkflowConfig']
export type DeliveryPolicy = Schema['AdminDeliveryPolicy']
export type Availability = Schema['CategoryAvailabilityState']
export type Workflow = Schema['WorkflowEnum']
export type Assignment = Schema['AssignmentModeEnum']
export type Price = Schema['PricingModelEnum']
export type ProposalStatus = Schema['CategoryProposalStatusEnum']
export type GroupInput = Input<'adminCreateCategoryGroup'>
export type CategoryInput = Input<'adminCreateCategory'>
export type CategoryPatch = Input<'adminUpdateCategory'>
export type RequirementInput = Input<'adminReviseCategoryRequirement'>
export type PolicyInput = Input<'adminCreateCategoryPolicy'>
export type AvailabilityInput = Input<'adminSetCategoryAvailability'>
export type PublicationInput = Input<'adminSetCategoryPublication'>
export type ProposalInput = Input<'adminTransitionCategoryProposal'>
export type DeliveryPolicyInput = Input<'adminCreateDeliveryPolicy'>
export type DeliveryApprovalInput = Input<'adminApproveDeliveryPolicy'>

const admin = '/api/v1/admin'
const id = encodeURIComponent
export const catalogApi = {
  groups: admin + '/category-groups',
  group: (value: string) => `${admin}/category-groups/${id(value)}`,
  categories: admin + '/categories',
  category: (value: string) => `${admin}/categories/${id(value)}`,
  proposals: admin + '/category-proposals',
  proposal: (value: string) => `${admin}/category-proposals/${id(value)}`,
} as const

export function useCatalogRead<T>(path: string | null, isPublic = false) {
  const { scopeKey } = useAuth()
  const { locale } = useLanguage()
  return useQuery({
    queryKey: ['catalog', isPublic ? 'public' : scopeKey, path, isPublic ? locale : null],
    queryFn: ({ signal }) => {
      if (!path) throw new Error('Missing catalog path')
      return adminRequest<T>(path, { signal })
    },
    enabled: path !== null,
    gcTime: isPublic ? 300_000 : 0,
    staleTime: isPublic ? 60_000 : 0,
    refetchOnMount: isPublic ? true : 'always',
    refetchOnWindowFocus: isPublic ? false : 'always',
    retry: false,
  })
}

export function useCatalogPage<T>(path: string, param = 'cursor') {
  const [search, setSearch] = useSearchParams()
  const cursor = search.get(param)
  const params = new URLSearchParams({ limit: '25' })
  if (cursor) params.set('cursor', cursor)
  const query = useCatalogRead<{ results: T[]; next_cursor: string | null }>(`${path}?${params}`)
  const page = !query.isError && !query.isFetching && query.isFetchedAfterMount ? query.data?.data : undefined
  function changeCursor(value?: string) {
    const next = new URLSearchParams(search)
    if (value) next.set(param, value)
    else next.delete(param)
    setSearch(next)
  }
  return { query, page, cursor, changeCursor }
}

export type CatalogCommand = {
  path: string
  method: 'POST' | 'PATCH' | 'PUT'
  body: object
  etag?: string
  idempotent?: boolean
  stepUp?: boolean
}
type Attempt = CatalogCommand & { idempotencyKey?: string }

export function useCatalogCommand(purpose: string) {
  const { scopeKey, withStepUp } = useAuth()
  const queryClient = useQueryClient()
  const pendingKey = ['catalog-pending', scopeKey, purpose] as const
  const { data: pending } = useQuery<Attempt | null>({
    queryKey: pendingKey,
    queryFn: skipToken,
    gcTime: Infinity,
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [receipt, setReceipt] = useState<string | null>(null)
  const controllerRef = useRef<AbortController | null>(null)
  useEffect(() => () => controllerRef.current?.abort(), [])

  async function execute<T>(request?: CatalogCommand) {
    const retained = queryClient.getQueryData<Attempt | null>(pendingKey)
    if (controllerRef.current || (request && retained)) return undefined
    const operation = request
      ? { ...request, idempotencyKey: request.idempotent ? crypto.randomUUID() : undefined }
      : retained
    if (!operation) return undefined
    const controller = new AbortController()
    controllerRef.current = controller
    setBusy(true)
    setError(null)
    setReceipt(null)
    const headers = new Headers()
    if (operation.etag) headers.set('If-Match', operation.etag)
    if (operation.idempotencyKey) headers.set('Idempotency-Key', operation.idempotencyKey)
    const send = () => {
      controller.signal.throwIfAborted()
      queryClient.setQueryData(pendingKey, operation)
      return adminRequest<T>(operation.path, {
        method: operation.method, body: operation.body, headers, signal: controller.signal,
      })
    }
    try {
      const response = operation.stepUp ? await withStepUp(send, controller.signal) : await send()
      controller.signal.throwIfAborted()
      queryClient.setQueryData(pendingKey, null)
      setReceipt(response.requestId ?? '')
      await queryClient.invalidateQueries({ queryKey: ['catalog', scopeKey] })
      return response.data
    } catch (failure) {
      if (controller.signal.aborted) return undefined
      const uncertain = failure instanceof ApiError && failure.unknownResult
      const retentiveFailure = !request && failure instanceof ApiError &&
        ([429, 503].includes(failure.status) || ['CSRF_FAILED', 'MFA_CANCELLED'].includes(failure.code))
      if (!uncertain && !retentiveFailure) queryClient.setQueryData(pendingKey, null)
      setError(failure)
      if (uncertain) {
        void queryClient.invalidateQueries({ queryKey: ['catalog', scopeKey] })
      } else if (failure instanceof ApiError && [403, 404, 409, 412].includes(failure.status)) {
        await queryClient.invalidateQueries({ queryKey: ['catalog', scopeKey] })
      }
      return undefined
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  function acknowledge() {
    queryClient.setQueryData(pendingKey, null)
    setError(null)
  }

  const unknown = !busy && !!pending
  return { execute, acknowledge, busy, error, receipt, unknown, canReplay: unknown && !!pending?.idempotencyKey }
}

export type CommandState = ReturnType<typeof useCatalogCommand>
