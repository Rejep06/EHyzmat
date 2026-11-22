import { z } from 'zod'
import type { Assignment, Price, ProposalInput, ProposalStatus, Workflow } from './catalog-api'

export const requirements = ['DOCUMENT', 'QUALIFICATION', 'VEHICLE', 'DECLARATION'] as const
export const assignments: Record<Workflow, readonly Assignment[]> = {
  HOME_SERVICE: ['DIRECT', 'FIRST_AVAILABLE'],
  TAXI: ['DIRECT', 'FIRST_AVAILABLE', 'BIDDING'],
  DELIVERY: ['DIRECT', 'FIRST_AVAILABLE'],
  APPOINTMENT: ['DIRECT'],
}
export const pricing: Record<Workflow, readonly Price[]> = {
  HOME_SERVICE: ['FIXED', 'NEGOTIATED', 'DIAGNOSTIC_THEN_QUOTE'],
  TAXI: ['FIXED', 'NEGOTIATED'],
  DELIVERY: ['FIXED', 'NEGOTIATED'],
  APPOINTMENT: ['FIXED'],
}

export function proposalSteps(status: ProposalStatus): ProposalInput['to_status'][] {
  if (status === 'SUBMITTED') return ['IN_REVIEW']
  if (status === 'IN_REVIEW') return ['NEEDS_INFORMATION', 'APPROVED', 'REJECTED']
  return []
}

const title = z.string().trim().min(1).max(120).optional()
const choice = z.strictObject({
  type: z.literal('string'), title,
  enum: z.array(z.string().min(1).max(120)).min(1).max(30),
}).refine((field) => new Set(field.enum).size === field.enum.length)
const shortText = z.strictObject({
  type: z.literal('string'), title,
  minLength: z.number().int().min(0).max(240).optional(),
  maxLength: z.number().int().min(1).max(240),
}).refine((field) => (field.minLength ?? 0) <= field.maxLength)
const dateTime = z.strictObject({
  type: z.literal('string'), title, format: z.enum(['date', 'date-time']),
})
const number = z.strictObject({
  type: z.enum(['number', 'integer']), title, minimum: z.number(), maximum: z.number(),
}).refine((field) => field.minimum <= field.maximum)
const bool = z.strictObject({ type: z.literal('boolean'), title })
const fields = z.union([choice, shortText, dateTime, number, bool])
const fieldCode = z.string().regex(/^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/)
const clientForm = z.strictObject({
  type: z.literal('object'),
  properties: z.record(fieldCode, fields),
  required: z.array(fieldCode).optional(),
  additionalProperties: z.literal(false).optional(),
}).refine((schema) => {
  const required = schema.required ?? []
  return new Set(required).size === required.length && required.every((field) => Object.hasOwn(schema.properties, field))
})
type SafeSchema = z.output<typeof clientForm>

export function parseOrderForm(value: string): { valid: true; schema: Record<string, never> | SafeSchema } | { valid: false } {
  if (!value.trim()) return { valid: true, schema: {} }
  if (value.length > 16_000) return { valid: false }
  try {
    const raw = JSON.parse(value) as unknown
    if (raw !== null && typeof raw === 'object' && !Array.isArray(raw) && Object.keys(raw).length === 0) return { valid: true, schema: {} }
    const result = clientForm.safeParse(raw)
    return result.success ? { valid: true, schema: result.data } : { valid: false }
  } catch {
    return { valid: false }
  }
}
