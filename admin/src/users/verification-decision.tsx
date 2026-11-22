import { useEffect, useRef, useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { ClipboardCheck } from 'lucide-react'
import { useForm, useWatch } from 'react-hook-form'
import { useLanguage } from '../i18n'
import { decisionSchema, prepareDecision, proofGroups, reviewDecisions, type DecisionDraft } from './decision'
import type { DecisionInput, VerificationSnapshot } from './verification-api'
import { documentName } from './verification-documents'
import { stateLabel } from './verification-presentation'

function ConfirmDecision({
  payload, onClose, onConfirm,
}: {
  payload: DecisionInput
  onClose: () => void
  onConfirm: () => void
}) {
  const { pick } = useLanguage()
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    dialog.current?.showModal()
  }, [])

  return (
    <dialog className="verification-dialog" ref={dialog} aria-labelledby="decision-title" onCancel={onClose}>
      <h2 id="decision-title">{pick('Подтверждение решения', 'Karary tassyklamak')}</h2>
      <p>{stateLabel(payload.decision, pick)}</p>
      <p className="verification-decision-reason">{payload.reason}</p>
      <div className="verification-form-actions">
        <button type="button" className="verification-button verification-secondary" onClick={onClose} autoFocus>
          {pick('Вернуться к форме', 'Forma dolanmak')}
        </button>
        <button type="button" className="verification-button verification-primary" onClick={onConfirm}>
          {pick('Подтвердить решение', 'Karary tassyklamak')}
        </button>
      </div>
    </dialog>
  )
}

export function VerificationDecision({
  snapshot, disabled, onConfirm,
}: {
  snapshot: VerificationSnapshot
  disabled: boolean
  onConfirm: (payload: DecisionInput, etag: string) => void
}) {
  const { pick, locale } = useLanguage()
  const { item, etag } = snapshot
  const groups = proofGroups(item)
  const [confirmation, setConfirmation] = useState<{ payload: DecisionInput; etag: string } | null>(null)
  const { register, control, handleSubmit, clearErrors, setError, formState: { errors } } = useForm<DecisionDraft>({
    resolver: zodResolver(decisionSchema),
    defaultValues: { reason: '', proofs: groups.map(() => ({ documentId: '', expiresAt: '' })) },
  })
  const decision = useWatch({ control, name: 'decision' })

  function prepare(draft: DecisionDraft) {
    if (!etag) return
    clearErrors('root')
    const payload = prepareDecision(draft, groups)
    if (payload === 'too-many-proofs') {
      setError('root', { message: pick('Можно отправить до 10 подтверждений.', '10-a çenli tassyklaýjy resminama iberip bolar.') })
    } else if ('index' in payload) {
      const message = payload.code === 'expiry'
        ? pick('Укажите дату и время в будущем.', 'Geljekki senäni we wagty görkeziň.')
        : pick('Выберите подтверждающий документ.', 'Tassyklaýjy resminamany saýlaň.')
      setError(`proofs.${payload.index}.${payload.field}`, { message }, { shouldFocus: true })
    } else {
      setConfirmation({ payload, etag })
    }
  }

  return (
    <section className="verification-panel verification-card">
      <h2><ClipboardCheck size={19} aria-hidden="true" />{pick('Решение по заявке', 'Arza boýunça karar')}</h2>
      <p className="verification-muted">
        {pick('Решение принимает сотрудник, который начал текущую проверку. Сервер проверит это при отправке.',
          'Karary şu barlagy başlan işgär kabul edýär. Serwer iberilende muny barlar.')}
      </p>
      <form onSubmit={handleSubmit(prepare)}>
        <fieldset disabled={disabled || !etag}>
          <label>
            {pick('Решение', 'Karar')}
            <select {...register('decision')} defaultValue="" required aria-invalid={!!errors.decision}>
              <option value="" disabled>{pick('Выберите решение', 'Karary saýlaň')}</option>
              {reviewDecisions.map((value) => <option key={value} value={value}>{stateLabel(value, pick)}</option>)}
            </select>
          </label>
          <label>
            {pick('Причина решения', 'Kararyň sebäbi')}
            <textarea {...register('reason')} rows={3} maxLength={800} required aria-invalid={!!errors.reason}
              aria-describedby={errors.reason ? 'decision-reason-error' : undefined} />
            {errors.reason && <span id="decision-reason-error" className="verification-field-error">{pick('Укажите причину решения.', 'Kararyň sebäbini görkeziň.')}</span>}
          </label>
          {decision === 'APPROVED' && groups.map((group, index) => (
            <fieldset key={group.id} className="verification-proof">
              <legend>{group.name[locale]} · {group.required ? pick('Обязательно', 'Hökmany') : pick('Необязательно', 'Islege görä')}</legend>
              <label>
                {pick('Выбрать подтверждение', 'Tassyklaýjy resminamany saýlamak')}
                <select {...register(`proofs.${index}.documentId`)}
                  aria-invalid={!!errors.proofs?.[index]?.documentId}
                  aria-describedby={errors.proofs?.[index]?.documentId ? `proof-document-error-${index}` : undefined}>
                  <option value="">{pick('Не выбрано', 'Saýlanmady')}</option>
                  {group.documents.map((document) => (
                    <option key={document.id} value={document.id}>{documentName(item.documents.indexOf(document), pick)}</option>
                  ))}
                </select>
                {errors.proofs?.[index]?.documentId && (
                  <span className="verification-field-error" id={`proof-document-error-${index}`}>{errors.proofs[index].documentId?.message}</span>
                )}
              </label>
              <label>
                {pick('Срок действия · Ашхабад', 'Güýjüniň möhleti · Aşgabat')}
                <input type="datetime-local" {...register(`proofs.${index}.expiresAt`)}
                  aria-invalid={!!errors.proofs?.[index]?.expiresAt}
                  aria-describedby={errors.proofs?.[index]?.expiresAt ? `proof-expiry-error-${index}` : undefined} />
                <small>{pick('Оставьте пустым, если срок не указан.', 'Möhlet görkezilmedik bolsa, boş goýuň.')}</small>
                {errors.proofs?.[index]?.expiresAt && (
                  <span className="verification-field-error" id={`proof-expiry-error-${index}`}>{errors.proofs[index].expiresAt?.message}</span>
                )}
              </label>
            </fieldset>
          ))}
          {errors.root && <p className="verification-field-error" role="alert">{errors.root.message}</p>}
          <button type="submit" className="verification-button verification-primary">{pick('Проверить решение', 'Karary barlamak')}</button>
        </fieldset>
      </form>
      {confirmation && (
        <ConfirmDecision payload={confirmation.payload} onClose={() => setConfirmation(null)} onConfirm={() => {
          setConfirmation(null)
          onConfirm(confirmation.payload, confirmation.etag)
        }} />
      )}
    </section>
  )
}
