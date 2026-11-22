import { zodResolver } from '@hookform/resolvers/zod'
import { useEffect, useRef, useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { z } from 'zod'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ErrorNotice } from '../users/verification-presentation'
import { readCandidates, sendAction, type ActionInput, type ActionState, type Command, type Detail, type Summary } from './api'
import { commands, label } from './labels'

const assignable = new Set<Command>(['ASSIGN', 'REASSIGN'])
const participantCommands = new Set<Command>(['REQUEST_STATEMENTS', 'PROPOSE_RESOLUTION', 'RESOLVE', 'REJECT'])

type PendingAction = { key: string; version: string; body: ActionInput }
type Props = {
  id: string
  item?: Summary | Detail
  state: ActionState
  version: string | null
  readCurrent: (signal: AbortSignal) => Promise<string | null>
  refresh: (result?: { version: number; replayed: boolean }) => void
}
type Form = { command: Command; reason: string; assignee: string; note: string; invite: boolean }
type Candidates = { version: string; command: Command; ids: string[]; next: string | null }

export function ComplaintActions({ id, item, state, version, readCurrent, refresh }: Props) {
  const { pick } = useLanguage()
  const { withStepUp, user } = useAuth()
  const choices = state.available_actions
    .filter((action) => action.allowed && Object.hasOwn(commands, action.command))
    .map((action) => action.command)
  const restricted = state.available_actions.filter((action) => !action.allowed &&
    (action.unavailable_reason === 'FORBIDDEN_SCOPE' || action.unavailable_reason === 'CONFLICT_OF_INTEREST'))
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<PendingAction | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [conflict, setConflict] = useState(false)
  const [confirm, setConfirm] = useState<PendingAction | null>(null)
  const [candidates, setCandidates] = useState<Candidates | null>(null)
  const [candidateError, setCandidateError] = useState<unknown>(null)
  const [candidateBusy, setCandidateBusy] = useState(false)
  const active = useRef<AbortController | null>(null)
  const candidateRead = useRef<AbortController | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => () => {
    active.current?.abort()
    candidateRead.current?.abort()
  }, [])
  useEffect(() => {
    if (confirm) dialog.current?.showModal()
  }, [confirm])

  const required = pick('Заполните поле.', 'Meýdany dolduryň.')
  const schema = z.object({
    command: z.custom<Command>((value) => typeof value === 'string' && choices.includes(value as Command), required),
    reason: z.string().trim().min(1, required).max(500),
    assignee: z.string().trim().refine((value) => value === '' || z.uuid().safeParse(value).success,
      pick('Укажите корректный UUID сотрудника.', 'Işgäriň dogry UUID-sini giriziň.')),
    note: z.string().trim().max(1000),
    invite: z.boolean(),
  }).superRefine((form, ctx) => {
    if (participantCommands.has(form.command) && !form.note) {
      ctx.addIssue({ code: 'custom', path: ['note'], message: required })
    }
    if (form.command === 'REASSIGN' && !form.assignee) {
      ctx.addIssue({ code: 'custom', path: ['assignee'], message: required })
    }
    if (assignable.has(form.command) && form.assignee &&
        (candidates?.version !== version || candidates?.command !== form.command || !candidates.ids.includes(form.assignee))) {
      ctx.addIssue({ code: 'custom', path: ['assignee'], message: pick('Выберите сотрудника из актуального списка.', 'Häzirki sanawdan işgäri saýlaň.') })
    }
  })
  const { register, control, setValue, handleSubmit, formState: { errors } } = useForm<Form>({
    resolver: zodResolver(schema),
    defaultValues: { command: choices[0], reason: '', assignee: '', note: '', invite: false },
  })
  const current = useWatch({ control, name: 'command' })
  const auditReason = useWatch({ control, name: 'reason' })
  const shownCandidates = candidates?.version === version && candidates?.command === current ? candidates : null
  useEffect(() => {
    if (!choices.includes(current) && choices[0]) setValue('command', choices[0])
  }, [choices, current, setValue])
  useEffect(() => {
    setValue('assignee', '')
    return () => candidateRead.current?.abort()
  }, [current, version, setValue])
  const showInvite = (item?.target_type === 'ORDER' || item?.target_type === 'JOB_APPLICATION') &&
    'reported_user_id' in item && Boolean(item.reported_user_id) &&
    (current === 'REQUEST_STATEMENTS' || current === 'PROPOSE_RESOLUTION')

  async function loadCandidates(next: string | null = null) {
    if (!version || candidateRead.current || !auditReason.trim() || !assignable.has(current)) return
    const controller = new AbortController()
    candidateRead.current = controller
    const { signal } = controller
    setCandidateError(null)
    setCandidateBusy(true)
    try {
      const page = await withStepUp(() => readCandidates(id, { purpose: 'CASE_REVIEW', reason: auditReason.trim() }, next, signal), signal)
      signal.throwIfAborted()
      setCandidates({
        version, command: current, ids: [...new Set([...(next ? shownCandidates?.ids ?? [] : []), ...page.results.map((row) => row.id)])],
        next: page.next_cursor,
      })
    } catch (failure) {
      if (!signal.aborted) {
        setCandidates(null)
        setCandidateError(failure)
      }
    } finally {
      if (candidateRead.current === controller) candidateRead.current = null
      setCandidateBusy(false)
    }
  }

  function prepare(fields: Form) {
    if (!version || busy) return
    setError(null)
    setConflict(false)
    const body: ActionInput = { command: fields.command, reason: fields.reason, invite_respondent: showInvite && fields.invite }
    if (assignable.has(fields.command) && fields.assignee) body.assignee_id = fields.assignee
    if (participantCommands.has(fields.command)) body.participant_note = fields.note
    setConfirm({ key: crypto.randomUUID(), version, body })
  }

  async function send(command: PendingAction, retry = false) {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    const { signal } = controller
    setBusy(true)
    setError(null)
    setConflict(false)
    let sent = false
    try {
      const latest = await readCurrent(signal)
      signal.throwIfAborted()
      if (!retry && latest !== command.version) {
        refresh()
        setConflict(true)
        return
      }
      const response = await withStepUp(() => {
        signal.throwIfAborted()
        sent = true
        return sendAction(id, command.key, command.version, command.body, signal)
      }, signal)
      signal.throwIfAborted()
      setPending(null)
      refresh(response.data)
    } catch (failure) {
      if (signal.aborted) return
      setError(failure)
      if (failure instanceof ApiError &&
          ([409, 412, 428].includes(failure.status))) {
        setPending(null)
        setConflict(true)
        refresh()
      } else if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) {
        setPending(null)
        refresh()
      } else if (retry || (sent && failure instanceof ApiError &&
          (failure.unknownResult || failure.status === 429))) {
        setPending(command)
      }
    } finally {
      if (active.current === controller) active.current = null
      if (!signal.aborted) setBusy(false)
    }
  }

  if (!choices.length && !pending && !restricted.length) return null
  return (
    <section className="case-card case-actions">
      <h2>{pick('Действия по обращению', 'Ýüzlenme boýunça hereketler')}</h2>
      {conflict && <ErrorNotice error={error} description={pick(
        'Состояние дела изменилось или переход недоступен. Проверьте обновлённое дело перед новым решением.',
        'Işiň ýagdaýy üýtgedi ýa-da geçiş elýeterli däl. Täze karardan öň täzelenen işi barlaň.',
      )} />}
      {!conflict && error != null && <ErrorNotice error={error} />}
      {pending && (
        <div>
          <p>{pick('Сервер не подтвердил результат. После проверки состояния можно повторить ту же команду с исходным ключом.',
            'Serwer netijäni tassyklamady. Ýagdaý barlanandan soň şol buýrugy öňki açar bilen gaýtalap bolýar.')}</p>
          <button className="button button-secondary" disabled={busy} onClick={() => void send(pending, true)}>
            {pick('Проверить и повторить команду', 'Buýrugy barlamak we gaýtalamak')}
          </button>
        </div>
      )}
      {!pending && choices.length > 0 && (
        <form className="case-form" onSubmit={handleSubmit(prepare)} noValidate>
          <fieldset disabled={busy || !version}>
            <label htmlFor="complaint-command">{pick('Действие', 'Hereket')}</label>
            <select id="complaint-command" {...register('command')} aria-invalid={!!errors.command}>
              {choices.map((code) => <option key={code} value={code}>{label(pick, commands, code)}</option>)}
            </select>
            <label htmlFor="complaint-reason">{pick('Служебное основание действия', 'Hereketiň gulluk esasy')}</label>
            <textarea id="complaint-reason" {...register('reason')} rows={2} maxLength={500}
              aria-invalid={!!errors.reason} aria-describedby={errors.reason ? 'complaint-reason-error' : undefined} />
            {errors.reason && <small id="complaint-reason-error" role="alert">{errors.reason.message}</small>}
            {assignable.has(current) && (
              <>
                <label htmlFor="complaint-assignee">{pick('Ответственный сотрудник', 'Jogapkär işgär')}</label>
                <select id="complaint-assignee" {...register('assignee')}
                  aria-invalid={!!errors.assignee} aria-describedby={errors.assignee ? 'complaint-assignee-error' : undefined}>
                  <option value="">{current === 'ASSIGN' ? pick('Назначить себя', 'Özüme bellemek') : pick('Выберите сотрудника', 'Işgäri saýlaň')}</option>
                  {shownCandidates?.ids.filter((candidate) => current !== 'ASSIGN' || candidate !== user?.id).map((candidate) =>
                    <option value={candidate} key={candidate}>{candidate === user?.id ? pick('Я', 'Men') + ' · ' + candidate : candidate}</option>)}
                </select>
                <div className="case-buttons">
                  <button className="button button-secondary" type="button" onClick={() => void loadCandidates()}
                    disabled={candidateBusy || !auditReason.trim()}>
                    {pick('Загрузить кандидатов', 'Dalaşgärleri ýüklemek')}
                  </button>
                  {shownCandidates?.next && <button className="button button-secondary" type="button"
                    onClick={() => void loadCandidates(shownCandidates.next)} disabled={candidateBusy || !auditReason.trim()}>
                    {pick('Ещё кандидаты', 'Ýene dalaşgärler')}
                  </button>}
                </div>
                <small className="case-muted">{pick('Для подбора укажите служебное основание. Сервер проверит право, область и MFA.',
                  'Saýlamak üçin gulluk sebäbini görkeziň. Serwer ygtyýary, çägi we MFA-ny barlar.')}</small>
                {candidateError != null && <ErrorNotice error={candidateError} />}
                {shownCandidates && !shownCandidates.ids.length && <p role="status">{pick('Кандидатов нет.', 'Dalaşgär ýok.')}</p>}
                {errors.assignee && <small id="complaint-assignee-error" role="alert">{errors.assignee.message}</small>}
              </>
            )}
            {participantCommands.has(current) && (
              <>
                <label htmlFor="complaint-participant-note">{pick('Сообщение для сторон', 'Taraplara habar')}</label>
                <textarea id="complaint-participant-note" {...register('note')} rows={3} maxLength={1000}
                  aria-invalid={!!errors.note} aria-describedby={errors.note ? 'complaint-note-error' : undefined} />
                {errors.note && <small id="complaint-note-error" role="alert">{errors.note.message}</small>}
              </>
            )}
            {showInvite && (
              <label className="case-checkbox">
                <input type="checkbox" {...register('invite')} />
                {pick('Открыть обращение второй стороне', 'Ýüzlenmäni beýleki tarapa açmak')}
              </label>
            )}
            <p className="case-muted">{pick('Сервер проверит полномочия, назначение и текущую версию.',
              'Serwer ygtyýary, bellenmäni we häzirki wersiýany barlar.')}</p>
            <button className="button button-primary" type="submit">{pick('Проверить действие', 'Hereketi barlamak')}</button>
          </fieldset>
        </form>
      )}
      {restricted.length > 0 && <>
        <details><summary>{pick('Ограничения по действиям', 'Hereketleriň çäklendirmeleri')}</summary>
          <ul>{restricted.map((action) => <li key={action.command}>
            {label(pick, commands, action.command)} · {action.unavailable_reason === 'CONFLICT_OF_INTEREST'
              ? pick('Конфликт интересов', 'Bähbitleriň çaknyşygy') : pick('Требуется отдельное право', 'Aýratyn ygtyýar gerek')}
          </li>)}</ul>
        </details>
      </>}
      {confirm && (
        <dialog ref={dialog} className="case-dialog" aria-labelledby="case-command-title" onCancel={() => setConfirm(null)}>
          <h2 id="case-command-title">{pick('Подтверждение действия', 'Hereketi tassyklamak')}</h2>
          <p>{label(pick, commands, confirm.body.command)}</p>
          <p className="case-message">{confirm.body.reason}</p>
          {confirm.body.participant_note && <blockquote className="case-message">{confirm.body.participant_note}</blockquote>}
          <div className="case-buttons">
            <button className="button button-secondary" type="button" autoFocus onClick={() => setConfirm(null)}>
              {pick('Отмена', 'Ýatyr')}
            </button>
            <button className="button button-primary" type="button" onClick={() => {
              setConfirm(null)
              void send(confirm)
            }}>{pick('Подтвердить действие', 'Hereketi tassyklamak')}</button>
          </div>
        </dialog>
      )}
    </section>
  )
}
