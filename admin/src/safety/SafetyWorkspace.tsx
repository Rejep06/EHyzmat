import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { adminRequest } from '../api/http'
import type { components, operations } from '../api/schema'
import { useEffectiveAccess } from '../auth/effective-access'
import { useAuth } from '../auth/session'
import { AppealEvidence } from '../complaints/ComplaintEvidence'
import { AuditedProjection } from '../shared/AuditedProjection'
import { useLanguage } from '../i18n'
import {
  ApiNotice, ashgabatToUtc, Crumb, CursorNav, FetchStatus, idSegment, localDate,
  OpPage, Panel, queryPath, RefreshButton, useCommand, useScopedRead, uuid,
} from '../shared/operations'

type Schemas = components['schemas']
type Restriction = Schemas['AdminRestriction']
type Appeal = Schemas['AdminRestrictionAppeal']
type Review = Schemas['StaffReview']
type Complaint = Schemas['AdminComplaintDetail']
type EvidencePage = Schemas['AdminEvidencePage']
type Issue = operations['adminRestrictionsIssue']['requestBody']['content']['application/json']
type AppealDecision = operations['adminRestrictionAppealsDecide']['requestBody']['content']['application/json']
type ReviewDecision = operations['moderateOrderReview']['requestBody']['content']['application/json']
type Message = [string, string]

const restrictionsApi = '/api/v1/admin/restrictions'
const appealApi = '/api/v1/admin/restriction-appeals'
const reviewApi = '/api/v1/admin/reviews'

const measures = {
  WARNING: ['Предупреждение', 'Duýduryş'],
  CATEGORY_PAUSE: ['Пауза в категории', 'Kategoriýadaky arakesme'],
  NEW_ORDERS_PAUSE: ['Пауза новых заказов', 'Täze sargytlary duruzmak'],
  TEMPORARY_ACCOUNT_RESTRICTION: ['Временное ограничение аккаунта', 'Hasaby wagtlaýyn çäklendirmek'],
  PERMANENT_RESTRICTION: ['Бессрочное ограничение аккаунта', 'Hasaby möhletsiz çäklendirmek'],
} satisfies Record<Issue['sanction'], Message>

const statuses: Record<string, Message> = {
  SUBMITTED: ['Подана', 'Tabşyryldy'],
  UNDER_REVIEW: ['На рассмотрении', 'Seredilýär'],
  UPHELD: ['Удовлетворена', 'Kabul edildi'],
  REJECTED: ['Отклонена', 'Ret edildi'],
  NO_TEXT: ['Без текста', 'Tekstsiz'],
  PENDING: ['На модерации', 'Moderator barlagynda'],
  PUBLISHED: ['Опубликован', 'Çap edildi'],
  HIDDEN: ['Скрыт', 'Gizlenen'],
}

function useStatusLabel() {
  const { pick } = useLanguage()
  return (code: string) => Object.hasOwn(statuses, code) ? pick(...statuses[code]!) : code
}

function Facts({ entries }: { entries: Array<[ReactNode, ReactNode]> }) {
  return <dl className="op-facts">{entries.map(([label, value], index) => (
    <div key={index}><dt>{label}</dt><dd>{value ?? '—'}</dd></div>
  ))}</dl>
}

function ListTable({ labels, rows, next }: { labels: string[]; rows: ReactNode[][]; next?: string | null }) {
  const { pick } = useLanguage()
  return (
    <div className="op-stack">
      {rows.length ? (
        <div className="op-table" role="region" aria-label={pick('Результаты', 'Netijeler')} tabIndex={0}>
          <table><thead><tr>{labels.map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
            <tbody>{rows.map((row, index) => <tr key={index}>{row.map((value, column) => (
              <td key={column}>{value ?? '—'}</td>
            ))}</tr>)}</tbody>
          </table>
        </div>
      ) : <p role="status">{pick('В доступной области нет записей.', 'Elýeterli çäkde ýazgy ýok.')}</p>}
      <CursorNav next={next} />
    </div>
  )
}

function SizedReason({ label }: { label: string }) {
  return <label>{label}<textarea name="reason" required rows={3} maxLength={500} /></label>
}

function readReason(data: FormData) {
  return String(data.get('reason') ?? '').trim()
}

function CommandStatus<T>({ run, onSuccess, onConflict }: {
  run: ReturnType<typeof useCommand<T>>; onSuccess: (data: T) => void; onConflict?: () => void
}) {
  const { pick } = useLanguage()
  return (
    <>
      {run.feedback.state === 'failed' && <ApiNotice error={run.feedback.error} />}
      {run.feedback.state === 'success' && <p role="status" className="op-notice op-success">
        {pick('Сервер подтвердил действие.', 'Serwer hereketi tassyklady.')}
      </p>}
      {run.pending && run.feedback.state !== 'busy' && (
        <button type="button" className="button" onClick={() => void run.retry(onSuccess, onConflict)}>
          {pick('Повторить исходную команду', 'Ilkinji buýrugy gaýtalamak')}
        </button>
      )}
    </>
  )
}

function Confirm({ children, disabled }: { children?: ReactNode; disabled?: boolean }) {
  const { pick } = useLanguage()
  return <>
    <label className="op-check">
      <span><input type="checkbox" required /> {pick('Подтверждаю решение и его последствия.', 'Karary we onuň netijelerini tassyklaýaryn.')}</span>
    </label>
    <button className="button button-primary" disabled={disabled}>{children ?? pick('Отправить решение', 'Karary ibermek')}</button>
  </>
}

const validId = (input: string | null | undefined) => {
  const decoded = uuid.safeParse(input)
  return decoded.success ? decoded.data : null
}

function invalidIdText(pick: ReturnType<typeof useLanguage>['pick']) {
  return pick('Запись недоступна или идентификатор некорректен.', 'Ýazgy elýeterli däl ýa-da belgisi nädogry.')
}

export function RestrictionsPage() {
  const { pick, locale } = useLanguage()
  const [params] = useSearchParams()
  const query = useScopedRead<Schemas['AdminRestrictionPage']>(['restrictions'],
    queryPath(restrictionsApi, { cursor: params.get('cursor') }))
  return (
    <OpPage title={pick('Ограничения', 'Çäklendirmeler')}
      description={pick('Меры по рассмотренным делам и право на апелляцию.', 'Seredilen işler boýunça çäreler we şikaýat etmäge hukuk.')}
      actions={<Link to="/restrictions/new">{pick('Выдать по делу', 'Iş boýunça çäre görmek')}</Link>}>
      <Panel>
        <FetchStatus pending={query.isPending} error={query.error} retry={() => void query.refetch()} />
        {!query.isError && query.data && <ListTable next={query.data.data.next_cursor}
          labels={[pick('Мера', 'Çäre'), pick('Область', 'Çäk'), pick('Конец · Ашхабад', 'Soňy · Aşgabat'), pick('Дело', 'Iş')]}
          rows={query.data.data.results.map(row => [
            <Link to={`/restrictions/${row.id}`}>{pick(...measures[row.sanction])}</Link>,
            row.jobs_scope ? 'JOBS' : [row.region_id, row.category_id].filter(Boolean).join(' / ') || pick('Аккаунт / общая область', 'Hasap / umumy çäk'),
            row.revoked_at ? pick('Отозвана', 'Yza alyndy') : localDate(row.expires_at, locale),
            <Link to={`/complaints/${row.case_id}`}>{row.case_id}</Link>,
          ])} />}
      </Panel>
    </OpPage>
  )
}

export function RestrictionPage() {
  const { id } = useParams()
  const { pick, locale } = useLanguage()
  const { user } = useAuth()
  const parsed = validId(id)
  const endpoint = parsed ? `${restrictionsApi}/${idSegment(parsed)}` : null
  const query = useScopedRead<Restriction>(['restriction'], endpoint)
  const run = useCommand<Restriction>(`revoke-restriction:${id}`)
  const client = useQueryClient()
  const row = query.isError ? undefined : query.data?.data
  const etag = query.data?.headers.get('ETag')
  const reload = () => void query.refetch()
  const changed = () => {
    void client.invalidateQueries({ queryKey: ['admin-scope'] })
    reload()
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const reason = readReason(new FormData(event.currentTarget))
    if (endpoint && etag && reason) void run.execute({ path: endpoint + '/revoke', etag, idempotent: true, body: { reason } }, changed, reload)
  }
  return (
    <OpPage title={pick('Карточка ограничения', 'Çäklendirme kartasy')}>
      <Crumb to="/restrictions">{pick('К списку ограничений', 'Çäklendirmeleriň sanawyna')}</Crumb>
      {!parsed ? <p>{invalidIdText(pick)}</p> : <FetchStatus pending={query.isPending} error={query.error} retry={reload} />}
      {row && <>
        <Panel title={pick(...measures[row.sanction])}>
          <Facts entries={[
            [pick('Основание', 'Esas'), row.reason],
            [pick('Дело', 'Iş'), <Link to={`/complaints/${row.case_id}`}>{row.case_id}</Link>],
            [pick('Аккаунт', 'Hasap'), row.user_id], [pick('Сотрудник', 'Işgär'), row.issued_by_id],
            [pick('Регион', 'Sebit'), row.region_id], [pick('Категория', 'Kategoriýa'), row.category_id],
            [pick('Применяется к вакансиям', 'Iş orunlaryna degişli'), row.jobs_scope ? pick('Да', 'Hawa') : pick('Нет', 'Ýok')],
            [pick('Начало · Ашхабад', 'Başlangyç · Aşgabat'), localDate(row.starts_at, locale)],
            [pick('Конец · Ашхабад', 'Soňy · Aşgabat'), localDate(row.expires_at, locale)],
            [pick('Отозвана · Ашхабад', 'Yza alyndy · Aşgabat'), localDate(row.revoked_at, locale)],
            [pick('Апелляция до · Ашхабад', 'Şikaýat möhleti · Aşgabat'), localDate(row.appeal_deadline_at, locale)],
          ]} />
        </Panel>
        {!row.revoked_at && (row.issued_by_id === user?.id || user?.roles.includes('SUPER_ADMIN')) && (
          <Panel title={pick('Отозвать ограничение', 'Çäklendirmäni yzyna almak')}>
            <form className="op-form" onSubmit={submit} key={etag}>
              <SizedReason label={pick('Причина отзыва', 'Yza almagyň sebäbi')} />
              <Confirm disabled={!etag || run.pending || run.feedback.state === 'busy'}>{pick('Отозвать', 'Yza almak')}</Confirm>
            </form>
          </Panel>
        )}
        <CommandStatus run={run} onSuccess={changed} onConflict={reload} />
      </>}
    </OpPage>
  )
}

function useProtectedDetail<T>(purpose: Schemas['PrivateAccessPurposeEnum'], endpoint: string) {
  const { withStepUp, scopeKey } = useAuth()
  const [result, setResult] = useState<{ data: T; etag: string | null } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [loading, setLoading] = useState(false)
  const [request, setRequest] = useState<{ reason: string } | null>(null)
  useEffect(() => {
    if (!request) return
    const active = new AbortController()
    const read = () => adminRequest<T>(endpoint, {
      method: 'POST', body: { purpose, reason: request.reason }, signal: active.signal,
    })
    function clear() {
      active.abort()
      setResult(null)
      setRequest(null)
      setLoading(false)
    }
    function hidden() { if (document.visibilityState === 'hidden') clear() }
    document.addEventListener('visibilitychange', hidden)
    window.addEventListener('pagehide', clear)
    void withStepUp(read, active.signal).then(response => {
      if (!active.signal.aborted) setResult({ data: response.data, etag: response.headers.get('ETag') })
    }).catch((failure: unknown) => {
      if (!active.signal.aborted) setError(failure)
    }).finally(() => {
      if (!active.signal.aborted) setLoading(false)
    })
    return () => {
      active.abort()
      document.removeEventListener('visibilitychange', hidden)
      window.removeEventListener('pagehide', clear)
    }
  }, [endpoint, purpose, request, scopeKey, withStepUp])

  function open(reason: string) {
    const text = reason.trim()
    if (!text) return
    setError(null)
    setResult(null)
    setLoading(true)
    setRequest({ reason: text })
  }

  return { result, error, loading, open, refresh: () => { if (request) open(request.reason) } }
}

function ProtectedAccessForm({ label, loading, error, open }: {
  label: string; loading: boolean; error: unknown; open: (reason: string) => void
}) {
  const { pick } = useLanguage()
  return <>
    <form className="op-form" onSubmit={event => {
      event.preventDefault()
      const form = event.currentTarget
      open(readReason(new FormData(form)))
      form.reset()
    }}>
      <SizedReason label={pick('Служебная причина просмотра', 'Görüşiň iş sebäbi')} />
      <div className="op-actions"><button type="submit" className="button" disabled={loading}>{label}</button></div>
    </form>
    {loading && <p role="status">{pick('Проверяем доступ…', 'Ygtyýar barlanýar…')}</p>}
    {error != null && <ApiNotice error={error} />}
  </>
}

function IssueEditor({ item, etag, refresh, evidenceId }: {
  item: Complaint; etag: string | null; refresh: () => void; evidenceId?: string
}) {
  const { pick } = useLanguage()
  const { user } = useAuth()
  const [search, setSearch] = useSearchParams()
  const client = useQueryClient()
  const [sanction, setSanction] = useState<Issue['sanction']>('WARNING')
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<Restriction | null>(null)
  const run = useCommand<Restriction>(`issue-restriction:${item.id}`)
  const preview = useCommand<Schemas['AdminRestrictionPreview']>(`restriction-preview:${item.id}`)
  const [impact, setImpact] = useState<Schemas['AdminRestrictionPreview'] | null>(null)
  const formRevision = useRef(0)
  const { locale } = useLanguage()
  const evidence = useScopedRead<EvidencePage>(['evidence-for-restriction', item.id],
    queryPath(`/api/v1/admin/complaints/${idSegment(item.id)}/evidence`, { cursor: search.get('cursor') }), true,
    'Select case evidence supporting a restriction')
  const allowedState = ['IN_REVIEW', 'RESOLUTION_PROPOSED', 'RESOLVED'].includes(item.status)
  const changed = (created: Restriction) => {
    setResult(created)
    void client.invalidateQueries({ queryKey: ['admin-scope'] })
  }
  function previewImpact(form: HTMLFormElement | null) {
    if (!form) return
    const fields = new FormData(form)
    const reason = readReason(fields)
    const expires = ashgabatToUtc(String(fields.get('expiry') ?? ''))
    if (!reason || (sanction !== 'PERMANENT_RESTRICTION' && (!expires || Date.parse(expires) <= Date.now()))) {
      setError(pick('Для оценки укажите причину и, если нужен срок, будущую дату окончания.',
        'Bahalandyrmak üçin sebäbi we zerur bolsa geljekki möhleti ýazyň.'))
      return
    }
    setError(null)
    setImpact(null)
    const body: Schemas['AdminRestrictionPreviewInputRequest'] = {
      purpose: 'SAFETY_REVIEW', reason, expires_at: expires, sanction,
    }
    const revision = formRevision.current
    void preview.execute({
      path: `/api/v1/admin/complaints/${idSegment(item.id)}/restriction-preview`, body,
    }, data => { if (formRevision.current === revision) setImpact(data) })
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const reason = readReason(fields)
    const evidence = validId(String(fields.get('evidence_id') ?? ''))
    const expires = ashgabatToUtc(String(fields.get('expiry') ?? ''))
    if (!etag || !reason || !evidence || (sanction !== 'PERMANENT_RESTRICTION' && (!expires || Date.parse(expires) <= Date.now()))) {
      setError(pick('Проверьте основание, доказательство и будущую дату окончания.', 'Esasy, subutnamany we geljekki gutarýan senäni barlaň.'))
      return
    }
    setError(null)
    const body: Issue = { case_id: item.id, evidence_id: evidence, sanction, reason, expires_at: expires }
    void run.execute({ path: restrictionsApi, body, etag, idempotent: true }, changed, refresh)
  }
  return <>
    <Panel title={pick('Основание и область дела', 'Işiň esasy we çägi')}>
      <Facts entries={[
        [pick('Дело', 'Iş'), <Link to={`/complaints/${item.id}`}>{item.id}</Link>],
        [pick('Статус дела', 'Işiň ýagdaýy'), item.status],
        [pick('Сторона дела', 'Işiň tarapy'), item.reported_user_id],
        [pick('Регион', 'Sebit'), item.region_id],
        [pick('Категория', 'Kategoriýa'), item.category_id],
        [pick('Версия дела', 'Işiň wersiýasy'), item.version],
      ]} />
      <p>{pick('Сервер определяет область меры по делу. Жалоба сама по себе не подтверждает нарушение.', 'Serwer çäräniň çägini iş boýunça kesgitleýär. Şikaýatyň özi düzgün bozulandygyny tassyklamaýar.')}</p>
    </Panel>
    <Panel title={pick('Решение по ограничению', 'Çäklendirme boýunça karar')}>
      <FetchStatus pending={evidence.isPending} error={evidence.error} retry={() => void evidence.refetch()} />
      {result ? <Link to={`/restrictions/${result.id}`}>{pick('Открыть созданное ограничение', 'Döredilen çäklendirmäni açmak')}</Link>
        : !allowedState || !item.reported_user_id ? <p role="status">
          {pick('Состояние дела или отсутствие определённой стороны пока не позволяет выдать меру.', 'Işiň ýagdaýy ýa-da tarapynyň ýoklugy häzir çäre görmäge mümkinçilik bermeýär.')}
        </p> : !evidence.isError && evidence.data && (
          <form className="op-form" onSubmit={submit} key={`${etag}:${search.get('cursor')}`} onChange={() => {
            formRevision.current += 1
            setImpact(null)
          }}>
            <label>{pick('Подтверждающий материал', 'Tassyklaýjy material')}
              <select name="evidence_id" required defaultValue={evidenceId ?? ''}>
                <option value="">{pick('Выберите материал', 'Materialy saýlaň')}</option>
                {evidence.data.data.results.map(entry => <option key={entry.id} value={entry.id}>{entry.id}</option>)}
              </select>
            </label>
            <div className="op-actions">
              {search.has('cursor') && <button className="button" type="button" onClick={() => {
                const next = new URLSearchParams(search); next.delete('cursor'); setSearch(next)
              }}>{pick('Первые материалы', 'Ilkinji materiallar')}</button>}
              {evidence.data.data.next_cursor && <button className="button" type="button" onClick={() => {
                const next = new URLSearchParams(search); next.set('cursor', evidence.data.data.next_cursor!); setSearch(next)
              }}>{pick('Следующие материалы', 'Indiki materiallar')}</button>}
            </div>
            <label>{pick('Мера', 'Çäre')}<select value={sanction} onChange={event => setSanction(event.target.value as Issue['sanction'])}>
              {Object.entries(measures).filter(([name]) => ['WARNING', 'CATEGORY_PAUSE', 'NEW_ORDERS_PAUSE'].includes(name)
                || user?.roles.includes('SUPER_ADMIN')).map(([value, title]) => <option value={value} key={value}>{pick(...title)}</option>)}
            </select></label>
            {sanction !== 'PERMANENT_RESTRICTION' && <label>{pick('Окончание · Ашхабад', 'Soňy · Aşgabat')}<input name="expiry" type="datetime-local" required /></label>}
            <SizedReason label={pick('Причина для пользователя', 'Ulanyja görünýän sebäp')} />
            {error && <p role="alert">{error}</p>}
            <p className="op-muted">{pick('Пользователь может обжаловать меру.', 'Ulanyjy çäre barada şikaýat edip biler.')}</p>
            <div className="op-actions"><button className="button button-secondary" type="button"
              disabled={preview.feedback.state === 'busy' || run.feedback.state === 'busy'}
              onClick={event => previewImpact(event.currentTarget.form)}>
              {pick('Оценить последствия', 'Netijeleri bahalandyrmak')}
            </button></div>
            {preview.feedback.error != null && <ApiNotice error={preview.feedback.error} />}
            {impact && <div role="status">
              <h3>{pick('Последствия меры', 'Çäräniň netijeleri')}</h3>
              <p>{pick('Подать апелляцию можно до', 'Şikaýat möhleti')} {localDate(impact.appeal_deadline_at, locale)}</p>
              {impact.affected_workflows.length > 0 && <ul>{impact.affected_workflows.map(row => <li key={row.workflow}>
                {workflowName(row.workflow, pick)} · {row.active_orders ?? pick('число заказов недоступно', 'sargytlaryň sany elýeterli däl')}
              </li>)}</ul>}
              {impact.blocked_actions.length > 0 && <p>{pick('Действия, которые ограничит мера', 'Çäklendiriljek hereketler')} · {impact.blocked_actions.join(', ')}</p>}
            </div>}
            <Confirm disabled={!etag || run.pending || run.feedback.state === 'busy' || !evidence.data.data.results.length} />
          </form>
        )}
      <CommandStatus run={run} onSuccess={changed} onConflict={refresh} />
    </Panel>
  </>
}

function OpenRestrictionCase({ id, evidenceId }: { id: string; evidenceId?: string }) {
  const { pick } = useLanguage()
  const detail = useProtectedDetail<Complaint>('SAFETY_REVIEW', `/api/v1/admin/complaints/${idSegment(id)}`)
  return <>
    <Panel title={pick('Проверка актуальной версии дела', 'Işiň häzirki wersiýasyny barlamak')}>
      <p>{pick('Цель просмотра · оценка материала дела перед вынесением ограничения.', 'Görüş maksady · çäklendirme goýmazdan öň işiň materialyny bahalandyrmak.')}</p>
      <ProtectedAccessForm {...detail} label={pick('Открыть дело для оценки меры', 'Çärä baha bermek üçin işi açmak')} />
    </Panel>
    {detail.result && <IssueEditor item={detail.result.data} etag={detail.result.etag} refresh={detail.refresh} evidenceId={evidenceId} />}
  </>
}

export function IssueRestrictionPage() {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const [params, setParams] = useSearchParams()
  const caseId = validId(params.get('case_id'))
  return <OpPage title={pick('Выдать ограничение', 'Çäklendirme goýmak')}>
    <Crumb to="/restrictions">{pick('К списку ограничений', 'Çäklendirmeleriň sanawyna')}</Crumb>
    <Panel>
      <form className="op-form" onSubmit={event => {
        event.preventDefault()
        const value = validId(String(new FormData(event.currentTarget).get('case') ?? '').trim())
        if (value) setParams({ case_id: value })
      }}>
        <label>{pick('ID жалобы', 'Şikaýatyň ID-si')}
          <input key={caseId ?? ''} name="case" required defaultValue={caseId ?? ''} pattern="[0-9a-fA-F-]{36}" />
        </label>
        <button className="button">{pick('Выбрать дело', 'Işi saýlamak')}</button>
      </form>
    </Panel>
    {caseId && <OpenRestrictionCase key={`${scopeKey}:${caseId}`} id={caseId} evidenceId={validId(params.get('evidence_id')) ?? undefined} />}
  </OpPage>
}

export function RestrictionAppealsPage() {
  const { pick, locale } = useLanguage()
  const label = useStatusLabel()
  const [params] = useSearchParams()
  const query = useScopedRead<Schemas['AdminRestrictionAppealPage']>(['restriction-appeals'],
    queryPath(appealApi, { cursor: params.get('cursor') }))
  return <OpPage title={pick('Апелляции на ограничения', 'Çäklendirmeler boýunça şikaýatlar')}
    description={pick('Независимый пересмотр с проверкой полномочий на сервере.', 'Serwerde ygtyýary barlap, garaşsyz gaýtadan seretmek.')}>
    <Panel>
      <FetchStatus pending={query.isPending} error={query.error} retry={() => void query.refetch()} />
      {!query.isError && query.data && <ListTable next={query.data.data.next_cursor}
        labels={[pick('Апелляция', 'Şikaýat'), pick('Статус', 'Ýagdaý'), pick('Подана · Ашхабад', 'Tabşyryldy · Aşgabat')]}
        rows={query.data.data.results.map(row => [
          <Link to={`/restriction-appeals/${row.id}`}>{row.id}</Link>, label(row.status), localDate(row.created_at, locale),
        ])} />}
    </Panel>
  </OpPage>
}

function AppealReview({ id, appeal, etag, refresh }: { id: string; appeal: Appeal; etag: string | null; refresh: () => void }) {
  const { pick } = useLanguage()
  const { user } = useAuth()
  const label = useStatusLabel()
  const command = useCommand<Appeal>(`review-appeal:${id}`)
  const client = useQueryClient()
  const [receipt, setReceipt] = useState<Appeal | null>(null)
  const row = receipt ?? appeal
  const needsAssignment = row.status === 'SUBMITTED'
  const mayDecide = row.status === 'UNDER_REVIEW' && row.reviewer_id === user?.id
  const changed = (next: Appeal) => {
    setReceipt(next)
    void client.invalidateQueries({ queryKey: ['admin-scope'] })
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const reason = readReason(fields)
    const decision: AppealDecision['decision'] = needsAssignment ? 'OPEN_REVIEW'
      : fields.get('decision') === 'UPHOLD_APPEAL' ? 'UPHOLD_APPEAL' : 'REJECT_APPEAL'
    const version = receipt ? `"${row.version}"` : etag
    if (version && reason && (needsAssignment || mayDecide)) {
      const body: AppealDecision = { reason, decision }
      void command.execute({ path: `${appealApi}/${idSegment(id)}`, body, etag: version, idempotent: true }, changed, refresh)
    }
  }
  return <>
    <Panel title={pick('Заявление и решение', 'Arza we karar')}>
      <Facts entries={[
        [pick('Статус', 'Ýagdaý'), label(row.status)],
        [pick('Ограничение', 'Çäklendirme'), <Link to={`/restrictions/${row.restriction_id}`}>{row.restriction_id}</Link>],
        [pick('Дело', 'Iş'), <Link to={`/complaints/${row.case_id}`}>{row.case_id}</Link>],
        [pick('Материал', 'Material'), row.evidence_id],
        [pick('Причина решения', 'Kararyň sebäbi'), row.decision_reason || '—'],
      ]} />
      <p className="op-private-text">{row.statement}</p>
    </Panel>
    {(needsAssignment || mayDecide) && <Panel title={pick('Рассмотрение', 'Serediş')}>
      <form className="op-form" onSubmit={submit} key={row.version}>
        {!needsAssignment && <label>{pick('Решение', 'Karar')}<select name="decision" required defaultValue="">
          <option value="">{pick('Выберите', 'Saýlaň')}</option>
          <option value="UPHOLD_APPEAL">{pick('Удовлетворить и снять меру', 'Kabul etmek we çäräni ýatyrmak')}</option>
          <option value="REJECT_APPEAL">{pick('Отклонить', 'Ret etmek')}</option>
        </select></label>}
        <SizedReason label={pick('Причина для аудита', 'Audit üçin sebäp')} />
        <Confirm disabled={!etag || command.pending || command.feedback.state === 'busy'}>
          {needsAssignment ? pick('Начать пересмотр', 'Gaýtadan seretmäge başlamak') : undefined}
        </Confirm>
      </form>
    </Panel>}
    {mayDecide && <AppealEvidence complaint={row.case_id} evidenceId={row.evidence_id} />}
    <CommandStatus run={command} onSuccess={changed} onConflict={refresh} />
  </>
}

function ProtectedAppeal({ id }: { id: string }) {
  const { pick } = useLanguage()
  const detail = useProtectedDetail<Appeal>('APPEAL_REVIEW', `${appealApi}/${idSegment(id)}/read`)
  return <>
    <Panel>
      <p>{pick('Цель просмотра · независимый пересмотр ограничения. Сервер запросит подтверждение MFA при необходимости.', 'Görüş maksady · çäklendirmä garaşsyz gaýtadan seretmek. Zerur bolsa serwer MFA tassyklamasyny sorar.')}</p>
      <ProtectedAccessForm {...detail} label={pick('Открыть заявление для пересмотра', 'Gaýtadan seretmek üçin arzany açmak')} />
    </Panel>
    {detail.result && <AppealReview key={detail.result.data.version} id={id} appeal={detail.result.data} etag={detail.result.etag} refresh={detail.refresh} />}
  </>
}

export function RestrictionAppealPage() {
  const { id } = useParams()
  const { scopeKey } = useAuth()
  const { pick } = useLanguage()
  const parsed = validId(id)
  return <OpPage title={pick('Апелляция на ограничение', 'Çäklendirme boýunça şikaýat')}>
    <Crumb to="/restriction-appeals">{pick('К списку апелляций', 'Şikaýatlaryň sanawyna')}</Crumb>
    {parsed ? <ProtectedAppeal key={`${scopeKey}:${parsed}`} id={parsed} /> : <p>{invalidIdText(pick)}</p>}
  </OpPage>
}

function ReviewEditor({ row, refresh }: { row: Review; refresh: () => void }) {
  const { pick } = useLanguage()
  const command = useCommand<Schemas['ReputationReceipt']>(`moderate-review:${row.id}`)
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const reason = readReason(form)
    if (!reason) return
    const body: ReviewDecision = {
      text_state: row.text ? form.get('text') === 'PUBLISHED' ? 'PUBLISHED' : 'HIDDEN' : 'NO_TEXT',
      rating_included: form.get('rating') === 'include',
      reason,
    }
    void command.execute({ path: `${reviewApi}/${idSegment(row.id)}/moderation`, body,
      idempotent: true, etag: `"${row.version}"` }, refresh, refresh)
  }
  return <div className="op-stack">
    {row.text && <p className="op-private-text">{row.text}</p>}
    <form className="op-form" onSubmit={submit}>
      {row.text && <label>{pick('Публикация текста', 'Teksti çap etmek')}<select name="text" required defaultValue="">
        <option value="">{pick('Выберите', 'Saýlaň')}</option>
        <option value="PUBLISHED">{pick('Опубликовать', 'Çap etmek')}</option>
        <option value="HIDDEN">{pick('Скрыть', 'Gizlemek')}</option>
      </select></label>}
      <label>{pick('Учёт оценки в рейтинге', 'Bahany reýtinge goşmak')}<select name="rating" defaultValue={row.rating_included ? 'include' : 'exclude'}>
        <option value="include">{pick('Учитывать', 'Goşmak')}</option>
        <option value="exclude">{pick('Исключить', 'Aýyrmak')}</option>
      </select></label>
      <SizedReason label={pick('Основание модерации', 'Moderator kararynyň esasy')} />
      <Confirm disabled={command.pending || command.feedback.state === 'busy'} />
    </form>
    <CommandStatus run={command} onSuccess={refresh} onConflict={refresh} />
  </div>
}

export function ReviewsPage() {
  const { pick, locale } = useLanguage()
  const label = useStatusLabel()
  const [search, setSearch] = useSearchParams()
  const [opened, setOpened] = useState(false)
  const [selection, setSelection] = useState<string | null>(null)
  const rawState = search.get('text_state') ?? ''
  const state = ['PENDING', 'PUBLISHED', 'HIDDEN', 'NO_TEXT'].includes(rawState) ? rawState : ''
  const query = useScopedRead<Schemas['StaffReviewPage']>(['review-moderation'], opened ? queryPath(reviewApi, {
    text_state: state, category_id: validId(search.get('category_id')), cursor: search.get('cursor'),
  }) : null, true)
  const selected = query.data?.data.results.find(row => row.id === selection)
  useEffect(() => {
    function hide() {
      if (document.visibilityState === 'hidden') { setOpened(false); setSelection(null) }
    }
    document.addEventListener('visibilitychange', hide)
    return () => document.removeEventListener('visibilitychange', hide)
  }, [])
  return <OpPage title={pick('Модерация отзывов', 'Teswirleri barlamak')}
    description={pick('Текст и включение в рейтинг модерируются отдельно. Оценка автора сохраняется.', 'Tekst we reýtinge goşulmak aýratyn barlanýar. Awtoryň bahasy saklanýar.')}>
    <Panel>
      <form className="op-form" onSubmit={event => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        const next = new URLSearchParams()
        const state = String(data.get('state') ?? '')
        const category = validId(String(data.get('category') ?? '').trim())
        if (state) next.set('text_state', state)
        if (category) next.set('category_id', category)
        setSelection(null)
        setSearch(next)
        setOpened(true)
      }}>
        <div className="op-grid">
          <label>{pick('Статус текста', 'Tekstiň ýagdaýy')}<select name="state" defaultValue={state} key={state}>
            <option value="">{pick('Все', 'Ählisi')}</option>
            {['PENDING', 'PUBLISHED', 'HIDDEN', 'NO_TEXT'].map(code => <option key={code} value={code}>{label(code)}</option>)}
          </select></label>
          <label>{pick('ID категории', 'Kategoriýanyň ID-si')}
            <input name="category" defaultValue={search.get('category_id') ?? ''} pattern="[0-9a-fA-F-]{36}" key={search.get('category_id') ?? ''} />
          </label>
        </div>
        <button className="button">{pick('Загрузить отзывы', 'Teswirleri ýüklemek')}</button>
      </form>
    </Panel>
    {opened && <Panel>
      <FetchStatus pending={query.isPending} error={query.error} retry={() => void query.refetch()} />
      {!query.isError && query.data && <ListTable next={query.data.data.next_cursor}
        labels={[pick('Оценка', 'Baha'), pick('Категория и регион', 'Kategoriýa we sebit'), pick('Текст', 'Tekst'), pick('Создан · Ашхабад', 'Döredildi · Aşgabat'), pick('Действие', 'Hereket')]}
        rows={query.data.data.results.map(row => [
          row.score, <>{row.category_id}<br />{row.region_id}</>, label(row.text_state), localDate(row.created_at, locale),
          <button type="button" className="button" onClick={() => setSelection(row.id)}>{pick('Модерировать', 'Barlamak')}</button>,
        ])} />}
    </Panel>}
    {opened && !query.isError && selected && <Panel title={pick('Решение по отзыву', 'Teswir boýunça karar')}>
      <ReviewEditor row={selected} key={`${selected.id}:${selected.version}`} refresh={() => void query.refetch()} />
      <RefreshButton onClick={() => void query.refetch()} />
    </Panel>}
  </OpPage>
}

function workflowName(workflow: string, pick: ReturnType<typeof useLanguage>['pick']) {
  switch (workflow) {
    case 'HOME_SERVICE': return pick('Бытовые услуги', 'Durmuş hyzmatlary')
    case 'TAXI': return pick('Такси', 'Taksi')
    case 'DELIVERY': return pick('Доставка', 'Eltip bermek')
    case 'APPOINTMENT': return pick('Запись на услуги', 'Hyzmata ýazylmak')
    default: return workflow
  }
}

const visitStatuses: Record<Schemas['AdminRemedialVisitStatusEnum'], Message> = {
  PROPOSED: ['Предложен', 'Teklip edildi'],
  ACCEPTED: ['Согласован', 'Ylalaşyldy'],
  DECLINED: ['Отклонён', 'Ret edildi'],
  CANCELLED: ['Отменён', 'Ýatyryldy'],
  COMPLETED: ['Завершён', 'Tamamlandy'],
  EXPIRED: ['Срок истёк', 'Möhleti gutardy'],
}

export function RemedialPage() {
  const { pick, locale } = useLanguage()
  const { can } = useEffectiveAccess()
  const [params, setParams] = useSearchParams()
  const caseId = validId(params.get('case_id'))
  const path = caseId ? queryPath(`/api/v1/admin/complaints/${idSegment(caseId)}/remedial-visits`, {
    cursor: params.get('cursor'), limit: 20,
  }) : null
  return <OpPage title={pick('Исправительные визиты', 'Düzediş saparlary')}
    description={pick('Откройте назначенное вам обращение, чтобы проверить согласованные визиты.',
      'Ylalaşylan saparlary barlamak üçin size bellenen ýüz tutmany açyň.')}>
    <Crumb to={caseId ? `/complaints/${caseId}` : '/complaints'}>
      {caseId ? pick('К обращению', 'Ýüz tutma dolanmak') : pick('К списку обращений', 'Ýüz tutmalaryň sanawyna')}
    </Crumb>
    <Panel title={pick('Найти визиты по обращению', 'Ýüz tutma boýunça saparlary tapmak')}>
      <form className="op-form" onSubmit={event => {
        event.preventDefault()
        const id = validId(String(new FormData(event.currentTarget).get('case') ?? '').trim())
        if (id) setParams({ case_id: id })
      }}>
        <label>{pick('ID обращения', 'Ýüz tutmanyň ID-si')}
          <input key={caseId ?? ''} name="case" required defaultValue={caseId ?? ''} pattern="[0-9a-fA-F-]{36}" />
        </label>
        <div className="op-actions"><button type="submit" className="button">{pick('Выбрать обращение', 'Ýüz tutmany saýlamak')}</button></div>
      </form>
    </Panel>
    {caseId && <Panel title={pick('Согласованные визиты', 'Ylalaşylan saparlar')}>
      <AuditedProjection<Schemas['AdminRemedialVisitPage']> key={caseId} path={path} allowed={can('complaints.review')}
        bodyPurpose="CASE_REVIEW" reasons={[]}>
        {page => <ListTable next={page.next_cursor}
          labels={[pick('Статус', 'Ýagdaý'), pick('Начало · Ашхабад', 'Başlangyç · Aşgabat'),
            pick('Окончание · Ашхабад', 'Soňy · Aşgabat'), pick('Безопасность', 'Howpsuzlyk')]}
          rows={page.results.map(row => [
            pick(visitStatuses[row.status][0], visitStatuses[row.status][1]),
            localDate(row.starts_at, locale), localDate(row.ends_at, locale),
            row.safety_hold ? pick('Приостановлен по безопасности', 'Howpsuzlyk sebäpli saklandy') : pick('Без приостановки', 'Saklanmady'),
          ])} />}
      </AuditedProjection>
    </Panel>}
  </OpPage>
}
