import type { components, operations } from '../api/schema'
import { adminRequest } from '../api/http'

export type VerificationPage = components['schemas']['AdminVerificationPage']
export type VerificationSummary = components['schemas']['AdminVerificationOutput']
export type VerificationDetails = components['schemas']['VerificationDetails']
export type VerificationDocument = components['schemas']['DocumentOutput']
export type VerificationState = components['schemas']['VerificationStateEnum']
export type DecisionInput = components['schemas']['DecisionInputRequest']
export type CaseReceipt = components['schemas']['CaseCommandOutput']
export type Filters = NonNullable<operations['listAdminExecutorVerifications']['parameters']['query']>

export type VerificationSnapshot = {
  item: components['schemas']['AdminVerificationDetails']
  etag: string | null
}

type CommandBase = {
  caseId: string
  key: string
  etag: string
}

export type VerificationCommand = CommandBase & (
  | { operation: 'start' }
  | { operation: 'decision'; body: DecisionInput }
  | { operation: 'reassign'; body: components['schemas']['AccessReasonInputRequest'] }
)

export const queuePath = '/executors/verification'
const endpoint = '/api/v1/admin/executor-verification'

export const verificationStates = [
  'SUBMITTED', 'UNDER_REVIEW', 'NEEDS_INFORMATION', 'APPROVED', 'REJECTED', 'DRAFT',
] as const satisfies readonly VerificationState[]

export function casePath(caseId: string) {
  return `${queuePath}/${encodeURIComponent(caseId)}`
}

function caseEndpoint(caseId: string) {
  return `${endpoint}/${encodeURIComponent(caseId)}`
}

export function serializeFilters(filters: Filters) {
  const params = new URLSearchParams()
  for (const key of ['state', 'region_id', 'category_id', 'cursor', 'page_size', 'overdue', 'sort', 'submitted_since', 'submitted_before'] as const) {
    const value = filters[key]
    if (value !== undefined) params.set(key, String(value))
  }
  return params
}

export async function listVerifications(filters: Filters, signal?: AbortSignal) {
  const query = serializeFilters(filters).toString()
  const response = await adminRequest<VerificationPage>(query ? `${endpoint}?${query}` : endpoint, { signal })
  return response.data
}

export async function readVerification(caseId: string, signal?: AbortSignal): Promise<VerificationSnapshot> {
  const response = await adminRequest<VerificationSnapshot['item']>(caseEndpoint(caseId), { signal })
  return { item: response.data, etag: response.headers.get('ETag') }
}

export async function sendVerificationCommand(command: VerificationCommand, signal?: AbortSignal) {
  const response = await adminRequest<CaseReceipt>(`${caseEndpoint(command.caseId)}/${command.operation}`, {
    method: 'POST',
    headers: { 'Idempotency-Key': command.key, 'If-Match': command.etag },
    body: command.operation === 'start' ? undefined : command.body,
    signal,
  })
  return response.data
}

export async function readVerificationDocument(
  caseId: string, documentId: string, reason: string, signal: AbortSignal,
) {
  const body: components['schemas']['KycDocumentAccessInputRequest'] = { reason, purpose: 'CASE_REVIEW' }
  const response = await adminRequest<Blob>(
    `${caseEndpoint(caseId)}/documents/${encodeURIComponent(documentId)}/content`,
    { method: 'POST', body, signal, responseType: 'blob' },
  )
  if (!['image/png', 'image/jpeg'].includes(response.data.type) || !response.data.size) {
    throw new Error('Unexpected verification document response.')
  }
  return response.data
}


export async function readVerificationReceipt(caseId: string, idempotencyKey: string, signal?: AbortSignal) {
  const { data } = await adminRequest<components['schemas']['VerificationReceiptOutput']>(`${caseEndpoint(caseId)}/receipt`, {
    method: 'POST', body: { idempotency_key: idempotencyKey }, signal,
  })
  return data
}

export async function readVerificationHistory(caseId: string, cursor: string | null, signal?: AbortSignal) {
  const params = new URLSearchParams({ page_size: '20' })
  if (cursor) params.set('cursor', cursor)
  const { data } = await adminRequest<components['schemas']['AdminVerificationHistoryPage']>(
    `${caseEndpoint(caseId)}/history?${params}`, { signal },
  )
  return data
}
