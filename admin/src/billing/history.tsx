import { useState, type FormEvent, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useEffectiveAccess } from '../auth/effective-access'
import type { components } from '../api/schema'
import { useLanguage } from '../i18n'
import { AuditedProjection } from '../shared/AuditedProjection'
import { CursorNav, localDate, Panel, queryPath, uuid } from '../shared/operations'
import { flag, planName, policyStatus, ReadStatus, useBillingRead } from './billing-shared'

type Schema = components['schemas']
type Translate = ReturnType<typeof useLanguage>['pick']

const historyReasons = [
  ['Billing records review', ['Проверка истории доступа', 'Elýeterlilik taryhyny barlamak']],
  ['Subscription support review', ['Разбор обращения по подписке', 'Agzalyk boýunça ýüz tutmany seljermek']],
] as const

const accessSources = ['PAID', 'MANUAL', 'TRIAL', 'MIGRATION_GRACE'] as const satisfies readonly Schema['AccessPeriodRecordSourceEnum'][]

function sourceLabel(source: Schema['AccessPeriodRecordSourceEnum'], pick: Translate) {
  if (source === 'PAID') return pick('Оплаченный период', 'Tölegli döwür')
  if (source === 'MANUAL') return pick('Ручное предоставление', 'El bilen bermek')
  if (source === 'TRIAL') return pick('Пробный период', 'Synag döwri')
  return pick('Переходный период', 'Geçiş döwri')
}

function periodState(state: Schema['AccessPeriodRecordStateEnum'], pick: Translate) {
  if (state === 'ACTIVE_INTERVAL') return pick('Текущий интервал', 'Häzirki aralyk')
  if (state === 'ENDED') return pick('Завершён', 'Tamamlandy')
  if (state === 'REVOKED') return pick('Отозван', 'Yzyna alyndy')
  return pick('Запланирован', 'Meýilleşdirildi')
}

function noticeState(state: Schema['TransitionNoticeRecordStateEnum'], pick: Translate) {
  if (state === 'INBOX_AVAILABLE') return pick('Опубликовано во входящих', 'Gelýänlerde çap edildi')
  if (state === 'QUEUED') return pick('Задание в очереди', 'Wezipe nobatda')
  return pick('Связь с уведомлением не подтверждена', 'Habarnama bilen baglanyşyk tassyklanmady')
}

function RecordsTable({ headings, children }: { headings: string[]; children: ReactNode }) {
  const { pick } = useLanguage()
  return <div className="op-table billing-history-table" tabIndex={0} role="region" aria-label={pick('Таблица истории', 'Taryh tablisasy')}>
    <table><thead><tr>{headings.map((item) => <th scope="col" key={item}>{item}</th>)}</tr></thead><tbody>{children}</tbody></table>
  </div>
}

function HistoryFilters({ user, source, notices, synthetic, onChange }: {
  user: string; source: Schema['AccessPeriodRecordSourceEnum']; notices: boolean; synthetic: boolean
  onChange: (values: Record<string, string | undefined>) => void
}) {
  const { pick } = useLanguage()
  const [isNotices, setIsNotices] = useState(notices)
  const [selected, setSelected] = useState(source)
  const [error, setError] = useState(false)
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const id = uuid.safeParse(form.get('user_id')).data
    if (!id) {
      setError(true)
      return
    }
    setError(false)
    onChange({
      user_id: id, view: isNotices ? 'notices' : undefined,
      source: isNotices ? undefined : selected,
      synthetic: !isNotices && selected === 'PAID' && form.get('synthetic') ? 'true' : undefined,
    })
  }
  return <form className="op-form" onSubmit={submit}>
    <label htmlFor="billing-history-user">{pick('UUID пользователя', 'Ulanyjynyň UUID-si')}
      <input id="billing-history-user" name="user_id" required defaultValue={user} />
    </label>
    <label htmlFor="billing-history-view">{pick('Раздел истории', 'Taryh bölümi')}
      <select id="billing-history-view" value={isNotices ? 'notices' : 'periods'} onChange={(event) => setIsNotices(event.target.value === 'notices')}>
        <option value="periods">{pick('Периоды доступа', 'Elýeterlilik döwürleri')}</option>
        <option value="notices">{pick('Уведомления о переходе', 'Geçiş habarnamalary')}</option>
      </select>
    </label>
    {!isNotices && <label htmlFor="billing-history-source">{pick('Источник периода', 'Döwrüň çeşmesi')}
      <select id="billing-history-source" value={selected} onChange={(event) => setSelected(accessSources.find((code) => code === event.target.value) ?? 'PAID')}>
        {accessSources.map((code) => <option key={code} value={code}>{sourceLabel(code, pick)}</option>)}
      </select>
    </label>}
    {!isNotices && selected === 'PAID' && <label className="billing-check">
      <input type="checkbox" name="synthetic" defaultChecked={synthetic} />
      {pick('Только синтетические периоды DEV/TEST', 'Diňe DEV/TEST sintetiki döwürleri')}
    </label>}
    {error && <p role="alert">{pick('Проверьте UUID пользователя.', 'Ulanyjynyň UUID-sini barlaň.')}</p>}
    <div><button type="submit" className="button button-secondary">{pick('Выбрать историю', 'Taryhy saýla')}</button></div>
  </form>
}

function PeriodsTable({ data }: { data: Schema['AccessPeriodRecordPage'] }) {
  const { locale, pick } = useLanguage()
  return <>
    <p>{pick('Текущий интервал описывает историческую запись. Фактический доступ зависит от действующих условий.',
      'Häzirki aralyk taryhy ýazgyny suratlandyrýar. Hakyky elýeterlilik hereket edýän şertlere bagly.')}</p>
    {data.results.length ? <RecordsTable headings={[
      pick('Источник', 'Çeşme'), pick('План и версия', 'Meýilnama we wersiýa'),
      pick('Интервал · Ашхабад', 'Aralyk · Aşgabat'), pick('Состояние', 'Ýagdaý'),
    ]}>{data.results.map((row) => <tr key={row.id}>
      <td>{sourceLabel(row.source, pick)}{row.synthetic && ' · DEV/TEST'}</td>
      <td>{row.plan_code ? planName(row.plan_code, pick) : '—'} · {row.plan_version_number ?? '—'}</td>
      <td>{localDate(row.starts_at, locale)} → {localDate(row.ends_at, locale)}</td>
      <td>{periodState(row.state, pick)}{row.revoked_at && <> · {localDate(row.revoked_at, locale)}</>}</td>
    </tr>)}</RecordsTable> : <p role="status">{pick('Перечень периодов пуст.', 'Döwür sanawy boş.')}</p>}
    <CursorNav next={data.next_cursor} />
  </>
}

function NoticesTable({ data }: { data: Schema['TransitionNoticeRecordPage'] }) {
  const { locale, pick } = useLanguage()
  return <>
    {data.results.length ? <RecordsTable headings={[
      pick('Политика', 'Düzgün'), pick('Состояние уведомления', 'Habarnamanyň ýagdaýy'),
      pick('Последнее событие · Ашхабад', 'Soňky waka · Aşgabat'), pick('Во входящих · Ашхабад', 'Gelýänlerde · Aşgabat'),
      pick('Доставка внешним каналом', 'Daşarky kanal arkaly gowşuryş'),
    ]}>{data.results.map((row) => <tr key={row.id}>
      <td><Link to={'/billing/policies/' + row.policy_id}>{policyStatus(row.policy_state, pick)}</Link></td>
      <td>{noticeState(row.state, pick)}</td><td>{localDate(row.latest_event_at, locale)}</td>
      <td>{localDate(row.inbox_published_at, locale)}</td>
      <td>{row.external_delivery_verified ? pick('Подтверждена', 'Tassyklandy') : pick('Не подтверждена', 'Tassyklanmady')}</td>
    </tr>)}</RecordsTable> : <p role="status">{pick('Уведомлений о переходе нет.', 'Geçiş habarnamalary ýok.')}</p>}
    <CursorNav next={data.next_cursor} />
  </>
}

export function BillingAccessHistory() {
  const { pick } = useLanguage()
  const access = useEffectiveAccess()
  const [url, setUrl] = useSearchParams()
  const user = uuid.safeParse(url.get('user_id')).data
  const source = accessSources.find((code) => code === url.get('source')) ?? 'PAID'
  const notices = url.get('view') === 'notices'
  const synthetic = !notices && source === 'PAID' && url.get('synthetic') === 'true'
  const root = user ? '/api/v1/admin/billing/users/' + user : null
  const cursor = url.get('cursor')
  const allowed = access.can('billing.history.read')
  const gate = { allowed, loading: access.status === 'loading', reasons: historyReasons }
  const key = [user, notices, source, synthetic].join(':')
  return <div className="op-stack">
    <Panel title={pick('История доступа пользователя', 'Ulanyjynyň elýeterlilik taryhy')}>
      {allowed && <HistoryFilters key={key} user={user ?? ''} source={source} notices={notices} synthetic={synthetic}
        onChange={(values) => setUrl(queryPath('', values))} />}
      {!allowed && <AuditedProjection path={null} {...gate}>{() => null}</AuditedProjection>}
    </Panel>
    {root && allowed && <Panel title={notices ? pick('Уведомления о переходе', 'Geçiş habarnamalary') : pick('Периоды доступа', 'Elýeterlilik döwürleri')}>
      {synthetic && <p className="op-notice op-blocked">{pick('Синтетические периоды DEV/TEST', 'DEV/TEST sintetiki döwürleri')}</p>}
      {cursor && <button type="button" className="button button-secondary" onClick={() => setUrl((former) => {
        const next = new URLSearchParams(former)
        next.delete('cursor')
        return next
      })}>{pick('С первой страницы', 'Birinji sahypadan')}</button>}
      {notices ? <AuditedProjection<Schema['TransitionNoticeRecordPage']> key={key} {...gate}
        path={queryPath(root + '/transition-notices', { cursor, limit: 25 })}>{(data) => <NoticesTable data={data} />}</AuditedProjection>
        : <AuditedProjection<Schema['AccessPeriodRecordPage']> key={key} {...gate}
          path={queryPath(root + '/access-periods', { cursor, limit: 25, source, synthetic: synthetic ? 'true' : undefined })}>
          {(data) => <PeriodsTable data={data} />}
        </AuditedProjection>}
    </Panel>}
  </div>
}

const readinessActions: Record<Schema['ReadinessCommandCodeEnum'], [string, string]> = {
  ACTIVATE_SUBSCRIPTION_SALES: ['Продажа подписок', 'Agzalyk satmak'],
  ENFORCE_PAID_STANDARD: ['Обязательная оплата Standard', 'Standard üçin hökmany töleg'],
  ENABLE_CLIENT_PRO: ['Клиентский Pro', 'Müşderi Pro-sy'],
  ENABLE_EXECUTOR_PRO: ['Pro исполнителя', 'Ýerine ýetirijiniň Pro-sy'],
  ENABLE_PAID_JOBS: ['Платные вакансии', 'Tölegli iş orunlary'],
  ENABLE_INSURANCE_SALES: ['Новое страховое оформление', 'Täze ätiýaçlandyryş'],
}

const readinessBlockers: Record<string, [string, string]> = {
  FREE_LAUNCH_POLICY: ['Режим бесплатного запуска', 'Mugt işe goýberiş tertibi'],
  TERMS_APPROVAL_NOT_VERIFIED: ['Условия не подтверждены', 'Şertler tassyklanmady'],
  NOTIFICATION_PLAN_NOT_APPROVED: ['План уведомлений не утверждён', 'Habarnama meýilnamasy tassyklanmady'],
  RESPONSIBLE_APPROVAL_NOT_VERIFIED: ['Согласование ответственного не подтверждено', 'Jogapkär adamyň razylygy tassyklanmady'],
  PAYMENT_PROVIDER_NOT_VERIFIED: ['Платёжный провайдер не подтверждён', 'Töleg prowaýderi tassyklanmady'],
  CHECKOUT_APPROVAL_REFERENCE_REQUIRED: ['Нужно основание канала оплаты', 'Töleg kanaly üçin esas zerur'],
  APPROVED_PRICE_REQUIRED: ['Нужен утверждённый тариф', 'Tassyklanan nyrh zerur'],
  PERMISSION_REQUIRED: ['Нужно отдельное полномочие', 'Aýratyn ygtyýar zerur'],
  JOB_POLICY_RESERVED: ['Платные вакансии зарезервированы', 'Tölegli iş orunlary ätiýaçda'],
  INSURER_NOT_VERIFIED: ['Страховщик не подтверждён', 'Ätiýaçlandyryjy tassyklanmady'],
  INSURANCE_TERMS_NOT_APPROVED: ['Условия страхования не утверждены', 'Ätiýaçlandyryş şertleri tassyklanmady'],
}

function providerStatus(value: Schema['CommercialReadiness']['provider_status'], pick: Translate) {
  if (value === 'TEST_ONLY') return pick('Только DEV/TEST', 'Diňe DEV/TEST')
  if (value === 'NOT_CONFIGURED') return pick('Не настроен', 'Sazlanmadyk')
  return pick('Нет подтверждённых данных', 'Tassyklanan maglumat ýok')
}

export function CommercialReadinessPanel({ policyPath }: { policyPath: string }) {
  const { pick, locale } = useLanguage()
  const query = useBillingRead<Schema['CommercialReadiness']>(policyPath + '/commercial-readiness')
  const row = query.isSuccess && !query.isFetching ? query.data.data : undefined
  return <Panel title={pick('Готовность коммерческих функций', 'Täjirçilik funksiýalarynyň taýýarlygy')}>
    <div className="op-stack">
      <ReadStatus query={query} />
      {row && <>
        <dl className="op-facts">
          <div><dt>{pick('Наблюдение · Ашхабад', 'Syn · Aşgabat')}</dt><dd>{localDate(row.observed_at, locale)}</dd></div>
          <div><dt>{pick('Версия политики', 'Düzgüniň wersiýasy')}</dt><dd>{row.policy_version} · {policyStatus(row.policy_state, pick)}</dd></div>
          <div><dt>{pick('Версия конфигурации', 'Sazlamanyň wersiýasy')}</dt><dd>{row.configuration_version}</dd></div>
          <div><dt>{pick('Продажа подписок действует', 'Agzalyk satmak hereket edýär')}</dt><dd>{flag(row.effective_sales_enabled, pick)}</dd></div>
          <div><dt>{pick('Обязательная оплата Standard', 'Standard üçin hökmany töleg')}</dt><dd>{flag(row.effective_paid_standard, pick)}</dd></div>
          <div><dt>{pick('Каталоги Pro, клиент / исполнитель', 'Pro kataloglary, müşderi / ýerine ýetiriji')}</dt><dd>{flag(row.effective_client_pro_catalog, pick)} / {flag(row.effective_executor_pro_catalog, pick)}</dd></div>
          <div><dt>{pick('Пробный / переходный период, дней', 'Synag / geçiş döwri, gün')}</dt><dd>{row.trial_days} / {row.grace_days}</dd></div>
          <div><dt>{pick('Утверждённые планы', 'Tassyklanan meýilnamalar')}</dt><dd>{row.current_approved_plan_codes.map((code) => planName(code, pick)).join(', ') || '—'}</dd></div>
          <div><dt>{pick('Предварительная оценка исполнителей', 'Ýerine ýetirijileriň deslapky bahasy')}</dt><dd>{row.preview_eligible_executors}</dd></div>
          <div><dt>{pick('Группы пользователей по политике', 'Düzgün boýunça ulanyjy toparlary')}</dt><dd>{row.affected_user_kinds.map((kind) => kind === 'CLIENT' ? pick('Клиенты', 'Müşderiler') : pick('Исполнители', 'Ýerine ýetirijiler')).join(', ') || '—'}</dd></div>
          <div><dt>{pick('Платёжный провайдер', 'Töleg prowaýderi')}</dt><dd>{providerStatus(row.provider_status, pick)}</dd></div>
          <div><dt>{pick('Страховой провайдер', 'Ätiýaçlandyryş prowaýderi')}</dt><dd>{providerStatus(row.insurance_provider_status, pick)}</dd></div>
          <div><dt>{pick('Основание канала оплаты есть', 'Töleg kanalynyň esasy bar')}</dt><dd>{flag(row.checkout_approval_reference_present, pick)}</dd></div>
          <div><dt>{pick('Условия / план уведомлений / ответственный подтверждены', 'Şertler / habar meýilnamasy / jogapkär tassyklandy')}</dt>
            <dd>{flag(row.contract_approval_verified, pick)} / {flag(row.notification_approval_verified, pick)} / {flag(row.responsible_approval_verified, pick)}</dd></div>
          <div><dt>{pick('Внешняя доставка уведомлений подтверждена', 'Daşarky habar gowşuryşy tassyklandy')}</dt><dd>{flag(row.external_delivery_verified, pick)}</dd></div>
        </dl>
        <RecordsTable headings={[pick('Действие', 'Hereket'), pick('Запрошено / есть право', 'Soraldy / ygtyýar bar'), pick('Доступ', 'Elýeterlilik'), pick('Причины', 'Sebäpler')]}>
          {row.commands.map((command) => {
            const label = readinessActions[command.code]
            return <tr key={command.code}>
              <td>{label ? pick(label[0], label[1]) : command.code}</td>
              <td>{flag(command.requested_by_policy, pick)} / {flag(command.has_permission, pick)}</td>
              <td>{command.allowed ? pick('Разрешено по проверке', 'Barlagda rugsat berildi') : pick('Заблокировано', 'Petiklendi')}</td>
              <td>{command.blockers.map((code) => {
                const blocker = readinessBlockers[code]
                return blocker ? pick(blocker[0], blocker[1]) : code
              }).join(' · ') || '—'}</td>
            </tr>
          })}
        </RecordsTable>
      </>}
    </div>
  </Panel>
}

export function BillingJobsHistory() {
  const { pick } = useLanguage()
  const query = useBillingRead<Schema['JobBoardHistory']>('/api/v1/admin/billing/job-board-policy/history')
  const rows = query.isSuccess && !query.isFetching ? query.data.data.results : undefined
  return <Panel title={pick('Сохранённые версии политики вакансий', 'Iş orunlarynyň saklanan düzgün wersiýalary')}>
    <ReadStatus query={query} />
    {rows && (rows.length ? <RecordsTable headings={[
      pick('Версия', 'Wersiýa'), pick('Платное размещение', 'Tölegli ýerleşdirmek'), pick('Платное продвижение', 'Tölegli öňe sürmek'),
    ]}>{rows.map((row) => <tr key={row.version}>
      <td>{row.version}</td><td>{flag(row.job_paid_postings_enforced, pick)}</td><td>{flag(row.job_paid_promotions_enabled, pick)}</td>
    </tr>)}</RecordsTable> : <p role="status">{pick('Сохранённых версий нет.', 'Saklanan wersiýa ýok.')}</p>)}
  </Panel>
}
