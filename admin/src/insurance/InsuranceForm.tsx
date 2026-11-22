import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useForm } from 'react-hook-form'
import type { z } from 'zod'
import { useLanguage } from '../i18n'
import { ApiNotice, useCommand, type Command } from '../shared/operations'
import type { Label } from './contract'

export type Field = {
  name: string
  label: Label
  type?: 'datetime-local' | 'number' | 'textarea' | 'decision'
  optional?: boolean
  help?: Label
  maxLength?: number
}

function FormField({ field, error, register }: {
  field: Field
  error: boolean
  register: ReturnType<ReturnType<typeof useForm<Record<string, string>>>['register']>
}) {
  const { pick } = useLanguage()
  const options = { ...register, required: !field.optional, 'aria-invalid': error, maxLength: field.maxLength }
  return (
    <label>
      {pick(...field.label)}
      {field.type === 'textarea' ? <textarea {...options} rows={3} /> : field.type === 'decision' ? (
        <select {...options}>
          <option value="">{pick('Выберите решение страховщика', 'Ätiýaçlandyryjynyň kararyny saýlaň')}</option>
          <option value="true">{pick('Одобрено', 'Tassyklandy')}</option>
          <option value="false">{pick('Отклонено', 'Ret edildi')}</option>
        </select>
      ) : <input {...options} type={field.type ?? 'text'}
        min={field.type === 'number' ? 1 : undefined} step={field.type ? 1 : undefined}
        spellCheck={false}
      />}
      {field.help && <small className="op-muted">{pick(...field.help)}</small>}
      {error && <small role="alert">{pick('Проверьте это поле и допустимый формат.', 'Bu meýdany we rugsat berlen görnüşi barlaň.')}</small>}
    </label>
  )
}

export function InsuranceForm<Input extends object, Output>({
  identity, schema, fields, action, command, renderReceipt, onSaved, onConflict,
}: {
  identity: string
  schema: z.ZodType<Input>
  fields: readonly Field[]
  action: Label
  command: (values: Input) => Command
  renderReceipt?: (result: Output) => ReactNode
  onSaved?: (result: Output) => void
  onConflict?: () => void
}) {
  const { pick } = useLanguage()
  const mutation = useCommand<Output>(identity)
  const [candidate, setCandidate] = useState<{ values: Input; fields: Record<string, string> }>()
  const [receipt, setReceipt] = useState<Output>()
  const [errors, setErrors] = useState<string[]>([])
  const dialog = useRef<HTMLDialogElement>(null)
  const form = useForm<Record<string, string>>()
  const busy = mutation.feedback.state === 'busy'

  useEffect(() => {
    if (candidate) dialog.current?.showModal()
  }, [candidate])

  function prepare(raw: Record<string, string>) {
    const parsed = schema.safeParse(raw)
    if (!parsed.success) {
      const errorFields = parsed.error.issues.map((issue) => String(issue.path[0] ?? ''))
      setErrors(errorFields)
      if (errorFields[0]) form.setFocus(errorFields[0])
      return
    }
    setErrors([])
    setCandidate({ values: parsed.data, fields: raw })
  }

  function saved(result: Output) {
    setReceipt(result)
    form.reset()
    onSaved?.(result)
  }

  return (
    <div className="op-stack">
      <form className="op-form" onSubmit={form.handleSubmit(prepare)}>
        <fieldset className="insurance-fields" disabled={busy || mutation.pending}>
          {fields.map((field) => (
            <FormField key={field.name} field={field} error={errors.includes(field.name)} register={form.register(field.name)} />
          ))}
          <button type="submit" className="button button-secondary">
            {pick('Проверить запись', 'Ýazgyny barlamak')}
          </button>
        </fieldset>
      </form>
      {busy && <p role="status">{pick('Отправляем подтверждение…', 'Tassyklama iberilýär…')}</p>}
      {mutation.feedback.error != null && <ApiNotice error={mutation.feedback.error} />}
      {mutation.pending && !busy && (
        <div role="status" className="op-notice op-blocked">
          <p>{pick('У запроса ещё нет подтверждения. Для повтора используется тот же ключ.', 'Talap entek tassyklanmady. Gaýtalamak üçin şol bir açar ulanylýar.')}</p>
          <button type="button" className="button button-secondary" onClick={() => void mutation.retry(saved, onConflict)}>
            {pick('Повторить тот же запрос', 'Şol talaby gaýtalamak')}
          </button>
        </div>
      )}
      {receipt && <div className="op-notice op-success" role="status">
        <div>
          <strong>{pick('Сервер подтвердил запись', 'Serwer ýazgyny tassyklady')}</strong>
          {renderReceipt?.(receipt)}
        </div>
      </div>}
      {candidate && (
        <dialog ref={dialog} className="insurance-dialog" aria-labelledby="insurance-confirm-title" onCancel={() => setCandidate(undefined)}>
          <h3 id="insurance-confirm-title">{pick(...action)}</h3>
          <dl className="op-facts">
            {fields.filter((field) => candidate.fields[field.name]).map((field) => (
              <div key={field.name}>
                <dt>{pick(...field.label)}</dt>
                <dd>{field.type === 'decision'
                  ? candidate.fields[field.name] === 'true' ? pick('Одобрено', 'Tassyklandy') : pick('Отклонено', 'Ret edildi')
                  : candidate.fields[field.name]}</dd>
              </div>
            ))}
          </dl>
          <div className="op-actions">
            <button type="button" autoFocus className="button button-secondary" onClick={() => setCandidate(undefined)}>
              {pick('Вернуться', 'Yza dolanmak')}
            </button>
            <button className="button" type="button" onClick={() => {
              setCandidate(undefined)
              void mutation.execute(command(candidate.values), saved, onConflict)
            }}>
              {pick('Подтвердить запись', 'Ýazgyny tassyklamak')}
            </button>
          </div>
        </dialog>
      )}
    </div>
  )
}
