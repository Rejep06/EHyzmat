import { describe, expect, it } from 'vitest'
import { prepareDecision, proofGroups, type DecisionDraft } from './decision'
import type { VerificationDetails, VerificationDocument } from './verification-api'

const uploaded: VerificationDocument = {
  id: 'document-a',
  requirement_id: null,
  content_type: 'image/png',
  size_bytes: 100,
  created_at: '2026-11-14T00:00:00Z',
}
const identity: VerificationDetails = {
  id: 'case',
  kind: 'IDENTITY',
  state: 'UNDER_REVIEW',
  category_id: null,
  service_id: null,
  vehicle: null,
  profile_id: 'profile',
  region_id: 'region',
  created_at: '2026-11-14T00:00:00Z',
  updated_at: '2026-11-14T00:00:00Z',
  documents: [uploaded],
  requirements: [],
}
const approval: DecisionDraft = {
  decision: 'APPROVED',
  reason: '  Confirmed by evidence.  ',
  proofs: [{ documentId: uploaded.id, expiresAt: '' }],
}

describe('verification decision payload', () => {
  it('requires one identity document from the current application', () => {
    const draft = { ...approval, proofs: [{ documentId: 'other', expiresAt: '' }] }
    expect(prepareDecision(draft, proofGroups(identity))).toMatchObject({
      index: 0,
      field: 'documentId',
    })
  })

  it('keeps a missing expiry null and interprets local expiry in Ashgabat', () => {
    const groups = proofGroups(identity)
    expect(prepareDecision(approval, groups)).toEqual({
      decision: 'APPROVED',
      reason: 'Confirmed by evidence.',
      proofs: [{ document_id: uploaded.id, valid_until: null }],
    })
    const draft = { ...approval, proofs: [{ documentId: uploaded.id, expiresAt: '2026-12-01T14:30' }] }
    expect(prepareDecision(draft, groups, Date.parse('2026-11-15T00:00:00Z'))).toMatchObject({
      proofs: [{ document_id: uploaded.id, valid_until: '2026-12-01T09:30:00.000Z' }],
    })
    expect(prepareDecision(draft, groups, Date.parse('2026-12-01T09:31:00Z'))).toMatchObject({
      index: 0,
      field: 'expiresAt',
    })
  })

  it('submits no proof data on a request for further information', () => {
    expect(prepareDecision({ ...approval, decision: 'NEEDS_INFORMATION' }, proofGroups(identity))).toEqual({
      decision: 'NEEDS_INFORMATION',
      reason: 'Confirmed by evidence.',
    })
  })

  it('restricts each category proof to the documents matching its requirement', () => {
    const category: VerificationDetails = {
      ...identity,
      kind: 'CATEGORY',
      category_id: 'category',
      documents: [
        { ...uploaded, requirement_id: 'license' },
        { ...uploaded, id: 'document-b', requirement_id: 'other-requirement' },
      ],
      requirements: [
        { id: 'license', code: 'LICENSE', kind: 'DOCUMENT', name_ru: 'Лицензия', name_tk: 'Ygtyýarnama', is_required: true },
      ],
    }
    const draft = { ...approval, proofs: [{ documentId: 'document-b', expiresAt: '' }] }
    expect(prepareDecision(draft, proofGroups(category))).toMatchObject({
      index: 0,
      field: 'documentId',
    })
  })
})
