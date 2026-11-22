import { useState, type FormEvent } from 'react'
import { useLanguage } from '../i18n'
import type { Purpose } from './api'
import { accessPurposes, label } from './labels'

type AccessPurpose = keyof typeof accessPurposes

const auditedPurposes = {
  CASE_REVIEW: ['Рассмотрение обращения', 'Ýüz tutmany seljermek'],
  APPEAL_REVIEW: ['Рассмотрение апелляции', 'Şikaýaty seljermek'],
  SAFETY_REVIEW: ['Проверка безопасности', 'Howpsuzlygy barlamak'],
  COMPLIANCE_REVIEW: ['Проверка соблюдения правил', 'Düzgünleriň berjaý edilişini barlamak'],
} as const satisfies Record<Purpose['purpose'], readonly [string, string]>

export function AuditedCaseAccess({ id, opening, onSubmit, busy, purposes = ['CASE_REVIEW', 'SAFETY_REVIEW', 'APPEAL_REVIEW'] }: {
  id: string
  opening: string
  onSubmit: (value: Purpose) => void
  busy?: boolean
  purposes?: Purpose['purpose'][]
}) {
  const { pick } = useLanguage()
  const [error, setError] = useState(false)
  return <form className="case-form" onSubmit={(event) => {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const purpose = purposes.find((item) => item === fields.get('purpose'))
    const reason = String(fields.get('reason') ?? '').trim()
    if (!purpose || !reason || reason.length > 500) {
      setError(true)
      return
    }
    setError(false)
    onSubmit({ purpose, reason })
  }}>
    <label htmlFor={id}>{pick('Служебная цель доступа', 'Girişiň gulluk maksady')}</label>
    <select name="purpose" id={id} required defaultValue="">
      <option value="">{pick('Выберите цель', 'Maksady saýlaň')}</option>
      {purposes.map((purpose) => <option key={purpose} value={purpose}>{pick(auditedPurposes[purpose][0], auditedPurposes[purpose][1])}</option>)}
    </select>
    <label htmlFor={id + '-reason'}>{pick('Служебное основание доступа', 'Girişiň gulluk esasy')}</label>
    <textarea name="reason" id={id + '-reason'} rows={2} required maxLength={500} />
    {error && <p role="alert">{pick('Укажите цель и основание доступа.', 'Girişiň maksadyny we esasyny görkeziň.')}</p>}
    <button type="submit" className="button button-secondary" disabled={busy}>{opening}</button>
  </form>
}

export const accessBySection = {
  complaint: ['Assigned complaint review', 'Review pending complaint appeal'],
  evidence: ['Verify evidence for assigned complaint', 'Review pending complaint appeal'],
  hold: ['Assess legal hold for assigned complaint evidence', 'Review pending complaint appeal'],
} as const satisfies Record<string, readonly AccessPurpose[]>

export function PrivateAccess({ id, options, opening, onSubmit, busy }: {
  id: string
  options: readonly AccessPurpose[]
  opening: string
  onSubmit: (reason: string) => void
  busy?: boolean
}) {
  const { pick } = useLanguage()
  const [reason, setReason] = useState('')
  function open(event: FormEvent) {
    event.preventDefault()
    if (options.some((option) => option === reason)) onSubmit(reason)
  }
  return (
    <form className="case-form" onSubmit={open}>
      <label htmlFor={id}>{pick('Служебная цель доступа', 'Girişiň gulluk maksady')}</label>
      <select id={id} required value={reason} onChange={(event) => setReason(event.target.value)}>
        <option value="">{pick('Выберите цель', 'Maksady saýlaň')}</option>
        {options.map((purpose) => <option key={purpose} value={purpose}>{label(pick, accessPurposes, purpose)}</option>)}
      </select>
      <button className="button button-secondary" disabled={!reason || busy} type="submit">{opening}</button>
    </form>
  )
}
