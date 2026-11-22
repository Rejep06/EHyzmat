import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useLanguage } from '../i18n'
import { adminRequest } from '../api/http'
import type { components } from '../api/schema'
import { useAuth } from '../auth/session'
import { useEffectiveAccess } from '../auth/effective-access'
import {
  Crumb, CursorNav, FetchStatus, localDate, Panel, queryPath, RefreshButton, useScopedRead,
} from '../shared/operations'
import { InsuranceForm, type Field } from './InsuranceForm'
import { evidenceField, reasonField, referenceField } from './InsuranceRegisters'
import {
  claimAction, claimStatus, decisionInput, insuranceApi, insuranceRoute, minorAmount, payoutInput,
  referralInput, uuid, type Claim, type ClaimDetail, type ClaimPage,
} from './contract'

const claimSection = `${insuranceRoute}/claims`
const claimsEndpoint = `${insuranceApi}/claims`

export function InsuranceClaims({ administrativeRole }: { administrativeRole: boolean }) {
  const { pick, locale } = useLanguage()
  const [params] = useSearchParams()
  const cursor = params.get('cursor')
  const query = useScopedRead<ClaimPage>(['insurance-claims'], administrativeRole
    ? queryPath(claimsEndpoint, { cursor: cursor && cursor.length <= 512 ? cursor : undefined, limit: 20 })
    : null)
  const page = query.isSuccess && !query.isFetching ? query.data.data : undefined

  if (!administrativeRole) return <Panel title={pick('Страховые заявления', 'Ätiýaçlandyryş arzalary')}>
    <p>{pick('Сервер разрешает здесь роль страховщика или владельца с отдельным полномочием.', 'Serwer diňe aýratyn ygtyýarly eýe ýa-da ätiýaçlandyryş işgärine rugsat berýär.')}</p>
  </Panel>

  return (
    <Panel title={pick('Страховые заявления', 'Ätiýaçlandyryş arzalary')}>
      <div className="op-stack">
        <RefreshButton onClick={() => void query.refetch()} disabled={query.isFetching} />
        <FetchStatus pending={query.isFetching} error={query.error} retry={() => void query.refetch()} />
        {page && (page.results.length ? (
          <div className="op-table" role="region" tabIndex={0} aria-label={pick('Список страховых заявлений', 'Ätiýaçlandyryş arzalarynyň sanawy')}>
            <table className="insurance-table">
              <thead><tr>
                <th scope="col">{pick('Заявление', 'Arza')}</th>
                <th scope="col">{pick('Риск', 'Töwekgelçilik')}</th>
                <th scope="col">{pick('Состояние', 'Ýagdaý')}</th>
                <th scope="col">{pick('Подано · Ашхабад', 'Iberildi · Aşgabat')}</th>
              </tr></thead>
              <tbody>{page.results.map((item) => (
                <tr key={item.id}>
                  <td>
                    <Link to={`${claimSection}/${item.id}`}>{item.id}</Link>
                    {item.synthetic && <p className="op-muted">{pick('Тестовая запись', 'Synag ýazgysy')}</p>}
                  </td>
                  <td>{item.risk_code}</td>
                  <td>{claimStatus(item.status, pick)}</td>
                  <td>{localDate(item.recorded_at, locale)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        ) : <p role="status">{pick('В вашей области нет доступных страховых заявлений.', 'Siziň çägiňizde ätiýaçlandyryş arzasy ýok.')}</p>)}
        {page && <CursorNav next={page.next_cursor} />}
      </div>
    </Panel>
  )
}

const purposes = [
  ['CASE_REVIEW', ['Проверка страхового заявления', 'Ätiýaçlandyryş arzasyny barlamak']],
  ['APPEAL_REVIEW', ['Рассмотрение страховой апелляции', 'Ätiýaçlandyryş şikaýatyna seretmek']],
  ['COMPLIANCE_REVIEW', ['Проверка подтверждения внешней выплаты', 'Daşarky töleg tassyklamasyny barlamak']],
] as const

export function InsuranceClaimRoute({ writes, administrativeRole }: { writes: boolean; administrativeRole: boolean }) {
  const { claimId } = useParams()
  const { pick } = useLanguage()
  const id = uuid.safeParse(claimId)
  return (
    <div className="op-stack">
      <Crumb to={claimSection}>{pick('К страховым заявлениям', 'Ätiýaçlandyryş arzalaryna')}</Crumb>
      {id.success && administrativeRole ? (
        <InsuranceClaim key={id.data} id={id.data} writes={writes} />
      ) : <Panel><p>{pick('Страховое заявление недоступно.', 'Ätiýaçlandyryş arzasy elýeterli däl.')}</p></Panel>}
    </div>
  )
}

function InsuranceClaim({ id, writes }: { id: string; writes: boolean }) {
  const { pick } = useLanguage()
  const { scopeKey, withStepUp } = useAuth()
  const [purpose, setPurpose] = useState('')
  const [reason, setReason] = useState('')
  const [access, setAccess] = useState<{ body: components['schemas']['AccessPurposeRequest']; submission: number }>()
  useEffect(() => {
    const close = () => setAccess(undefined)
    const closeWhenHidden = () => { if (document.visibilityState === 'hidden') close() }
    window.addEventListener('focus', close)
    document.addEventListener('visibilitychange', closeWhenHidden)
    return () => {
      window.removeEventListener('focus', close)
      document.removeEventListener('visibilitychange', closeWhenHidden)
    }
  }, [])
  const query = useQuery({
    queryKey: ['insurance-claim', scopeKey, id, access?.submission],
    enabled: Boolean(access),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    queryFn: ({ signal }) => {
      if (!access) throw new Error('A claim access purpose is required.')
      return withStepUp(() => adminRequest<ClaimDetail>(`${claimsEndpoint}/${id}`, {
        method: 'POST', body: access.body, signal,
      }), signal)
    },
  })
  const detail = access && query.isSuccess ? query.data : undefined

  return (
    <>
      <Panel title={pick('Защищённая карточка страхового заявления', 'Ätiýaçlandyryş arzasynyň goragly maglumatlary')}>
        <form className="op-form" onSubmit={(event) => {
          event.preventDefault()
          const code = purposes.find(([value]) => value === purpose)?.[0]
          const operationalReason = reason.trim()
          if (code && operationalReason && operationalReason.length <= 500) {
            setAccess((current) => ({ body: { purpose: code, reason: operationalReason }, submission: (current?.submission ?? 0) + 1 }))
          }
        }}>
          <label>
            {pick('Основание доступа', 'Elýeterliligiň sebäbi')}
            <select value={purpose} onChange={(event) => setPurpose(event.currentTarget.value)} required>
              <option value="">{pick('Выберите служебную цель', 'Iş maksadyny saýlaň')}</option>
              {purposes.map(([value, [ru, tk]]) => <option key={value} value={value}>{pick(ru, tk)}</option>)}
            </select>
          </label>
          <label>
            {pick('Краткая причина просмотра', 'Görmegiň gysga sebäbi')}
            <textarea required rows={2} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} />
          </label>
          <div className="op-actions">
            <button type="submit" className="button" disabled={query.isFetching}>{pick('Открыть заявление', 'Arzany açmak')}</button>
            {access && (
              <button type="button" className="button button-secondary" onClick={() => setAccess(undefined)}>
                {pick('Закрыть карточку', 'Maglumatlary ýapmak')}
              </button>
            )}
          </div>
        </form>
        {access && <FetchStatus pending={query.isFetching} error={query.error} retry={() => void query.refetch()} />}
      </Panel>
      {detail && (
        <div className="insurance-claim-detail" hidden={query.isFetching}>
          <ClaimRecord item={detail.data} etag={detail.headers.get('ETag')} writes={writes}
            reload={() => void query.refetch()} />
        </div>
      )}
    </>
  )
}

function ClaimRecord({ item, etag, writes, reload }: {
  item: ClaimDetail; etag: string | null; writes: boolean; reload: () => void
}) {
  const { pick, locale } = useLanguage()
  const selectedAction = claimAction(item.status)
  const { can } = useEffectiveAccess()
  const permitted = selectedAction ? can(selectedAction === 'payout' ? 'insurance.payouts.record' : 'insurance.cases.manage') : false
  const versioned = Boolean(etag && /^"[1-9]\d*"$/.test(etag))
  return (
    <>
      <Panel title={claimStatus(item.status, pick)}>
        <dl className="op-facts">
          <div><dt>{pick('ID заявления', 'Arzanyň ID-si')}</dt><dd>{item.id}</dd></div>
          <div><dt>{pick('ID заказа', 'Sargydyň ID-si')}</dt><dd>{item.order_id}</dd></div>
          <div><dt>{pick('ID страховщика', 'Ätiýaçlandyryjynyň ID-si')}</dt><dd>{item.partner_id}</dd></div>
          <div><dt>{pick('ID записи покрытия', 'Gorag ýazgysynyň ID-si')}</dt><dd>{item.coverage_id}</dd></div>
          <div><dt>{pick('ID заявителя', 'Arzaçynyň ID-si')}</dt><dd>{item.claimant_id}</dd></div>
          <div><dt>{pick('Код риска', 'Töwekgelçilik kody')}</dt><dd>{item.risk_code}</dd></div>
          <div><dt>{pick('Дата случая · Ашхабад', 'Wakanyň senesi · Aşgabat')}</dt><dd>{localDate(item.occurred_at, locale)}</dd></div>
          <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{item.version}</dd></div>
          {item.complaint_id && <div>
            <dt>{pick('Связанное обращение', 'Baglanyşykly ýüz tutma')}</dt>
            <dd><Link to={`/complaints/${item.complaint_id}`}>{item.complaint_id}</Link></dd>
          </div>}
        </dl>
        {item.synthetic && <p className="op-notice op-blocked">{pick('Тестовая запись. Страхового покрытия и фактической выплаты она не подтверждает.', 'Synag ýazgysy. Hakyky goragy ýa-da tölegi tassyklamaýar.')}</p>}
        <h3>{pick('Заявление пользователя', 'Ulanyjynyň arzasy')}</h3>
        <p className="op-private-text">{item.statement}</p>
        {item.appeal_statement && <>
          <h3>{pick('Апелляция пользователя', 'Ulanyjynyň şikaýaty')}</h3>
          <p className="op-private-text">{item.appeal_statement}</p>
        </>}
      </Panel>
      <Panel title={pick('Передача и решения страховщика', 'Ätiýaçlandyryja geçirmek we kararlar')}>
        {item.referral_reference && <p>{pick('Внешний номер передачи', 'Geçirişiň daşarky belgisi')} · {item.referral_reference}</p>}
        {!item.decisions.length ? <p>{pick('Сервер пока не вернул решения.', 'Serwer entek karar bermedi.')}</p> : (
          <ul className="insurance-trail">{item.decisions.map((decision) => (
            <li key={decision.sequence}>
              <strong>{decision.sequence === 1 ? pick('Первичное решение', 'Ilkinji karar') : pick('Решение по апелляции', 'Şikaýat boýunça karar')}</strong>
              <p>{decision.approved ? pick('Одобрено', 'Tassyklandy') : pick('Отклонено', 'Ret edildi')} · {localDate(decision.decided_at, locale)} · {pick('Ашхабад', 'Aşgabat')}</p>
              <p>{decision.decision_reference}</p>
              <p className="op-private-text">{decision.reason}</p>
            </li>
          ))}</ul>
        )}
      </Panel>
      <Panel title={pick('Внешняя выплата', 'Daşarky töleg')}>
        {item.payout && item.status === 'PAID' ? (
          <dl className="op-facts">
            <div><dt>{pick('Сумма', 'Mukdar')}</dt><dd>{minorAmount(item.payout.amount_minor, item.payout.currency, locale)}</dd></div>
            <div><dt>{pick('Дата · Ашхабад', 'Sene · Aşgabat')}</dt><dd>{localDate(item.payout.paid_at, locale)}</dd></div>
            <div><dt>{pick('Внешний номер', 'Daşarky belgi')}</dt><dd>{item.payout.external_reference}</dd></div>
          </dl>
        ) : <p>{pick('Подтверждение внешней выплаты отсутствует.', 'Daşarky tölegiň tassyklamasy ýok.')}</p>}
      </Panel>
      {selectedAction && (
        <Panel title={pick('Служебная запись', 'Iş ýazgysy')}>
          {writes && permitted && versioned && etag ? (
            <ClaimCommand key={`${item.id}:${selectedAction}`} item={item} action={selectedAction} etag={etag} reload={reload} />
          ) : !versioned ? (
            <p role="status">{pick('Обновите карточку, чтобы получить актуальную версию заявления.',
              'Arzanyň häzirki wersiýasyny almak üçin sahypany täzeläň.')}</p>
          ) : <p>{pick('Запись доступна в явно включённом изолированном тестовом режиме.', 'Ýazgy diňe açyk işjeňleşdirilen aýratyn synag tertibinde elýeterli.')}</p>}
        </Panel>
      )}
    </>
  )
}

const referralFields: Field[] = [
  evidenceField, referenceField,
  { name: 'referred_at', label: ['Дата передачи · Ашхабад', 'Geçiriş senesi · Aşgabat'], type: 'datetime-local' },
  reasonField,
]
const decisionFields: Field[] = [
  evidenceField,
  { name: 'decision_reference', label: ['Номер решения страховщика', 'Ätiýaçlandyryjynyň kararynyň belgisi'], maxLength: 160 },
  { name: 'approved', label: ['Решение страховщика', 'Ätiýaçlandyryjynyň karary'], type: 'decision' },
  { name: 'decided_at', label: ['Дата решения · Ашхабад', 'Kararyň senesi · Aşgabat'], type: 'datetime-local' },
  reasonField,
]
const payoutFields: Field[] = [
  evidenceField, referenceField,
  { name: 'amount_minor', label: ['Сумма · минимальные единицы TMT', 'Mukdar · TMT-niň iň kiçi birlikleri'], type: 'number' },
  { name: 'paid_at', label: ['Дата внешней выплаты · Ашхабад', 'Daşarky tölegiň senesi · Aşgabat'], type: 'datetime-local' },
  reasonField,
]

function ClaimCommand({ item, action, etag, reload }: {
  item: Claim; action: NonNullable<ReturnType<typeof claimAction>>; etag: string; reload: () => void
}) {
  const { pick } = useLanguage()
  const identity = `insurance:claim:${item.id}:${action}`
  const build = (body: object) => ({ path: `${claimsEndpoint}/${item.id}/${action}`, body, etag, idempotent: true })
  const props = { identity, command: build, onConflict: reload, onSaved: reload }
  if (action === 'referral') return (
    <InsuranceForm {...props} schema={referralInput} fields={referralFields}
      action={item.status === 'APPEALED'
        ? ['Зафиксировать передачу апелляции страховщику', 'Şikaýatyň ätiýaçlandyryja geçirilmegini ýazga almak']
        : ['Зафиксировать передачу страховщику', 'Ätiýaçlandyryja geçirilmegini ýazga almak']} />
  )
  if (action === 'decision') return (
    <InsuranceForm {...props} schema={decisionInput} fields={decisionFields}
      action={['Зафиксировать решение страховщика по документу', 'Ätiýaçlandyryjynyň kararyny resminama boýunça ýazga almak']} />
  )
  return (
    <>
      <p>{pick('Запись подтверждает уже проведённую страховщиком внешнюю выплату.', 'Ýazgy ätiýaçlandyryjynyň öň eden daşarky tölegini tassyklaýar.')}</p>
      <InsuranceForm {...props} schema={payoutInput} fields={payoutFields}
        action={['Зафиксировать подтверждённую внешнюю выплату', 'Tassyklanan daşarky tölegi ýazga almak']} />
    </>
  )
}
