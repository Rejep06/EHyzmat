import { adminRequest } from '../api/http'
import type { components, operations } from '../api/schema'

export type Summary = components['schemas']['AdminComplaintSummary']
export type Detail = components['schemas']['AdminComplaintDetail']
export type ActionInput = components['schemas']['AdminCaseActionInputRequest']
export type Command = ActionInput['command']
export type HistoryItem = components['schemas']['AdminCaseHistory']
export type Evidence = components['schemas']['AdminEvidenceReceipt']
export type Filters = NonNullable<operations['listAdminComplaints']['parameters']['query']>
export type ComplaintReceipt = components['schemas']['ComplaintReceipt']
export type ActionState = components['schemas']['AdminComplaintActionState']
export type Purpose = components['schemas']['AccessPurposeRequest']

export const queuePath = '/complaints'
const endpoint = '/api/v1/admin/complaints'

export const detailPath = (id: string) => `${queuePath}/${encodeURIComponent(id)}`
const detailEndpoint = (id: string) => `${endpoint}/${encodeURIComponent(id)}`
const fileEndpoint = (id: string, fileId: string) => `${detailEndpoint(id)}/evidence/${encodeURIComponent(fileId)}`
const access = (reason: string) => ({ 'X-Access-Reason': reason })
const query = (fields: Filters) => new URLSearchParams(
  Object.entries(fields).flatMap(([key, value]) => value === undefined ? [] : [[key, String(value)]]),
)
export const versionHeader = (version: number) => `"${version}"`

export async function listComplaints(filters: Filters, signal?: AbortSignal) {
  const suffix = query(filters).toString()
  const response = await adminRequest<components['schemas']['AdminComplaintPage']>(
    suffix ? `${endpoint}?${suffix}` : endpoint, { signal },
  )
  return response.data
}

export function readComplaint(id: string, body: Purpose, signal?: AbortSignal) {
  return adminRequest<Detail>(detailEndpoint(id), { method: 'POST', body, signal })
}

export function readActionState(id: string, signal?: AbortSignal) {
  return adminRequest<ActionState>(`${detailEndpoint(id)}/action-state`, { signal })
}

export async function readCandidates(id: string, body: Purpose, cursor: string | null, signal?: AbortSignal) {
  const response = await adminRequest<components['schemas']['AdminComplaintCandidatePage']>(
    `${detailEndpoint(id)}/assignment-candidates?${query({ cursor: cursor ?? undefined, limit: 25 })}`,
    { method: 'POST', body, signal },
  )
  return response.data
}

export async function readHistory(id: string, body: Purpose, cursor: string | null, signal?: AbortSignal) {
  const response = await adminRequest<components['schemas']['AdminCaseHistoryPage']>(
    `${detailEndpoint(id)}/history?${query({ cursor: cursor ?? undefined, limit: 25 })}`,
    { method: 'POST', body, signal },
  )
  return response.data
}

export async function readStatements(id: string, body: Purpose, cursor: string | null, signal?: AbortSignal) {
  const response = await adminRequest<components['schemas']['AdminComplaintStatementPage']>(
    `${detailEndpoint(id)}/statements?${query({ cursor: cursor ?? undefined, limit: 25 })}`,
    { method: 'POST', body, signal },
  )
  return response.data
}

export function sendAction(id: string, key: string, version: string, body: ActionInput, signal?: AbortSignal) {
  return adminRequest<ComplaintReceipt>(`${detailEndpoint(id)}/actions`, {
    method: 'POST',
    headers: { 'Idempotency-Key': key, 'If-Match': version },
    body,
    signal,
  })
}

export async function listEvidence(id: string, body: Purpose, cursor: string | null, signal?: AbortSignal) {
  const response = await adminRequest<components['schemas']['AdminEvidencePage']>(
    `${detailEndpoint(id)}/evidence?${query({ cursor: cursor ?? undefined, limit: 25 })}`,
    { method: 'POST', body, signal },
  )
  return response.data
}

export async function fileContent(id: string, evidenceId: string, purpose: Purpose | string, signal: AbortSignal, expectedMime?: string) {
  const { data } = await adminRequest<Blob>(`${fileEndpoint(id, evidenceId)}/content`, {
    ...(typeof purpose === 'string' ? { headers: access(purpose) } : { method: 'POST' as const, body: purpose }),
    responseType: 'blob', signal,
  })
  const mime = data.type.split(';')[0]
  if (!mime || !['image/jpeg', 'image/png', 'text/plain'].includes(mime) ||
      (expectedMime && mime !== expectedMime) || !data.size || data.size > 5 * 1024 * 1024) {
    throw new Error('Unexpected evidence response')
  }
  return { blob: data, mime }
}

export function changeHold(id: string, file: Evidence, reason: string, holdUntil: string | null, signal?: AbortSignal) {
  const body: components['schemas']['EvidenceHoldRequest'] = { hold_until: holdUntil }
  return adminRequest<Evidence>(`${fileEndpoint(id, file.id)}/hold`, {
    method: 'PUT', body,
    headers: { ...access(reason), 'If-Match': versionHeader(file.version) },
    signal,
  })
}
