import { z } from 'zod'
import type { DecisionInput, VerificationDetails, VerificationDocument } from './verification-api'

export const reviewDecisions = ['APPROVED', 'REJECTED', 'NEEDS_INFORMATION'] as const

export const decisionSchema = z.object({
  decision: z.enum(reviewDecisions),
  reason: z.string().trim().min(1).max(800),
  proofs: z.array(z.object({ documentId: z.string(), expiresAt: z.string() })),
})

export type DecisionDraft = z.input<typeof decisionSchema>

export type ProofGroup = {
  id: string
  name: { ru: string; tk: string }
  required: boolean
  documents: VerificationDocument[]
}

export function proofGroups(item: VerificationDetails): ProofGroup[] {
  if (item.kind === 'IDENTITY') {
    return [{
      id: 'identity',
      name: { ru: 'Подтверждение личности', tk: 'Şahsyýeti tassyklaýan resminama' },
      required: true,
      documents: item.documents.filter((document) => document.requirement_id === null),
    }]
  }
  if (item.kind !== 'CATEGORY') return []
  return item.requirements.map((requirement) => ({
    id: requirement.id,
    name: { ru: requirement.name_ru, tk: requirement.name_tk },
    required: requirement.is_required === true,
    documents: item.documents.filter((document) => document.requirement_id === requirement.id),
  }))
}

type ProofError = { index: number; field: 'documentId' | 'expiresAt'; code: 'required' | 'expiry' }

export function prepareDecision(
  draft: DecisionDraft, groups: ProofGroup[], now: number = Date.now(),
): DecisionInput | ProofError | 'too-many-proofs' {
  const payload: DecisionInput = { decision: draft.decision, reason: draft.reason.trim() }
  if (payload.decision !== 'APPROVED') return payload

  const proofs: NonNullable<DecisionInput['proofs']> = []
  for (const [index, group] of groups.entries()) {
    const choice = draft.proofs[index]
    if (!choice?.documentId && !group.required) continue
    if (!choice || !group.documents.some((document) => document.id === choice.documentId)) {
      return { index, field: 'documentId', code: 'required' }
    }
    const validUntil = choice.expiresAt
      ? Date.parse(`${choice.expiresAt}:00+05:00`)
      : null
    if (validUntil !== null && (!Number.isFinite(validUntil) || validUntil <= now)) {
      return { index, field: 'expiresAt', code: 'expiry' }
    }
    proofs.push({ document_id: choice.documentId, valid_until: validUntil === null ? null : new Date(validUntil).toISOString() })
  }
  return proofs.length > 10 ? 'too-many-proofs' : { ...payload, proofs }
}
