import type { ReactNode } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/http'
import type { components } from '../api/schema'
import { useEffectiveAccess } from '../auth/effective-access'
import { useLanguage } from '../i18n'
import { ApiNotice, Crumb, CursorNav, localDate, OpPage, Panel, queryPath, uuid } from '../shared/operations'
import { AuditedProjection } from '../shared/AuditedProjection'
import { ledgerApi, paymentParams } from './payment-model'
import { preciseMinorAmount } from '../shared/money'

type Intent = components['schemas']['AdminIntentRecord']
type Refund = components['schemas']['AdminRefundRecord']
type IntentPage = components['schemas']['AdminIntentRecordsPage']
type RefundPage = components['schemas']['AdminRefundRecordsPage']
type PickLabel = ReturnType<typeof useLanguage>['pick']

const intentsApi = '/api/v1/admin/payment-intents'
const intentsRoute = '/payments/intents'
const reasons = [
  ['Verify recorded payment intent or refund', ['Сверка записи об оплате или возврате', 'Töleg ýa-da gaýtaryş ýazgysyny deňeşdirmek']],
  ['Investigate a payment support case', ['Проверка обращения об оплате', 'Töleg baradaky ýüz tutmany barlamak']],
] as const

function intentStatus(value: Intent['status'], pick: PickLabel) {
  switch (value) {
    case 'PENDING': return pick('Ожидает платежа', 'Tölege garaşýar')
    case 'EXPIRED': return pick('Срок истёк', 'Möhleti gutardy')
    case 'CONFIRMED': return pick('Платёж подтверждён', 'Töleg tassyklandy')
    case 'PARTIALLY_REFUNDED': return pick('Частичный возврат', 'Bölekleýin gaýtaryldy')
    case 'REFUNDED': return pick('Полный возврат', 'Doly gaýtaryldy')
    default: return pick('Статус неизвестен', 'Ýagdaý näbelli')
  }
}
function AuditedRecord<T>({ path, bodyPurpose, children }: {
  path: string | null
  bodyPurpose?: boolean
  children: (value: T) => ReactNode
}) {
  const { access, status } = useEffectiveAccess()
  const allowed = access?.rules.some(rule =>
    (rule.role === 'SUPER_ADMIN' || rule.role === 'FINANCE_VIEWER') && rule.region_id === null
    && rule.category_id === null && rule.actions.includes('payments.transactions.read'),
  ) ?? false
  if (!path) return <ApiNotice error={new ApiError({ code: 'NOT_FOUND', status: 404 })} />
  return <AuditedProjection<T> path={path} allowed={allowed} loading={status === 'loading'}
    bodyPurpose={bodyPurpose ? 'COMPLIANCE_REVIEW' : undefined} reasons={reasons}>{children}</AuditedProjection>
}

function ModeNotice({ test }: { test: boolean }) {
  const { pick } = useLanguage()
  return test ? <p className="op-notice op-blocked">{pick('Тестовые записи · DEV/TEST', 'Synag ýazgylary · DEV/TEST')}</p> : null
}

function Amount({ value, currency }: { value: string; currency: string }) {
  const { locale } = useLanguage()
  return <>{preciseMinorAmount(value, locale)} {currency}</>
}

function IntentFacts({ item }: { item: Intent }) {
  const { pick, locale } = useLanguage()
  const link = item.transaction_id ? queryPath('/payments/transactions/' + item.transaction_id, { synthetic: item.is_test ? 'true' : null }) : null
  return <>
    <dl className="op-facts">
      <div><dt>{pick('Статус', 'Ýagdaý')}</dt><dd>{intentStatus(item.status, pick)}</dd></div>
      <div><dt>{pick('Сумма, мин. ед.', 'Möçber, iň kiçi birlik')}</dt><dd><Amount value={item.amount_minor} currency={item.currency} /></dd></div>
      <div><dt>{pick('Создано · Ашхабад', 'Döredildi · Aşgabat')}</dt><dd>{localDate(item.created_at, locale)}</dd></div>
      <div><dt>{pick('Истекает · Ашхабад', 'Möhleti · Aşgabat')}</dt><dd>{localDate(item.expires_at, locale)}</dd></div>
      <div><dt>{pick('Версия тарифа', 'Nyrhyň wersiýasy')}</dt><dd className="payment-private">{item.plan_version_id}</dd></div>
    </dl>
    {link && <Link to={link}>{pick('Открыть связанную квитанцию', 'Baglanyşykly kwitansiýany açmak')}</Link>}
  </>
}

function useRecordParams() {
  const [search, setSearch] = useSearchParams()
  return { ...paymentParams(search), setSearch }
}

export function PaymentIntentList() {
  const { pick, locale } = useLanguage()
  const { synthetic, limit, cursor, setSearch } = useRecordParams()
  const path = queryPath(intentsApi, { synthetic: String(synthetic), limit, cursor })
  return <OpPage title={pick('Платёжные намерения', 'Töleg niýetleri')} actions={<Crumb to="/payments">{pick('К платежам', 'Töleglere dolanmak')}</Crumb>}>
    <Panel>
      <label className="payment-filter-controls">
        {pick('Вид данных', 'Maglumat görnüşi')}
        <select aria-label={pick('Вид данных', 'Maglumat görnüşi')} value={String(synthetic)} onChange={(event) => {
          setSearch(event.target.value === 'true' ? { synthetic: 'true' } : {})
        }}>
          <option value="false">{pick('Рабочие записи', 'Iş ýazgylary')}</option>
          <option value="true">{pick('Тестовые записи DEV/TEST', 'DEV/TEST synag ýazgylary')}</option>
        </select>
      </label>
      <ModeNotice test={synthetic} />
      <AuditedRecord<IntentPage> key={path} path={path}>{(page) => (
        page.results.length ? <>
          <div className="op-table">
            <table><thead><tr>
              <th scope="col">{pick('Статус', 'Ýagdaý')}</th>
              <th scope="col">{pick('Сумма, мин. ед.', 'Möçber, iň kiçi birlik')}</th>
              <th scope="col">{pick('Создано · Ашхабад', 'Döredildi · Aşgabat')}</th>
              <th scope="col">{pick('Запись', 'Ýazgy')}</th>
            </tr></thead><tbody>{page.results.map((item) => <tr key={item.id}>
              <td>{intentStatus(item.status, pick)}</td><td><Amount value={item.amount_minor} currency={item.currency} /></td>
              <td>{localDate(item.created_at, locale)}</td>
              <td><Link to={queryPath(intentsRoute + '/' + item.id, { synthetic: synthetic ? 'true' : null })}>
                {pick('Открыть намерение', 'Niýeti açmak')}
              </Link></td>
            </tr>)}</tbody></table>
          </div>
          <CursorNav next={page.next_cursor} />
        </> : <p role="status">{pick('Платёжных намерений нет.', 'Töleg niýeti ýok.')}</p>
      )}</AuditedRecord>
    </Panel>
  </OpPage>
}

export function PaymentIntentDetail({ byTransaction = false }: { byTransaction?: boolean }) {
  const { pick } = useLanguage()
  const { recordId } = useParams()
  const { synthetic } = useRecordParams()
  const id = uuid.safeParse(recordId).data
  const path = id ? queryPath(byTransaction ? ledgerApi + '/' + id + '/intent' : intentsApi + '/' + id, { synthetic: String(synthetic) }) : null
  const back = byTransaction && id ? '/payments/transactions/' + id : intentsRoute
  return <OpPage title={pick('Платёжное намерение', 'Töleg niýeti')} actions={<Crumb to={queryPath(back, { synthetic: synthetic ? 'true' : null })}>
    {pick('Назад', 'Yza')}
  </Crumb>}>
    <Panel>
      <ModeNotice test={synthetic} />
      <AuditedRecord<Intent> key={path} path={path} bodyPurpose={!byTransaction}>{(item) => <IntentFacts item={item} />}</AuditedRecord>
    </Panel>
  </OpPage>
}

export function PaymentRefundRecords() {
  const { pick, locale } = useLanguage()
  const { recordId, refundId } = useParams()
  const { synthetic, limit, cursor } = useRecordParams()
  const transaction = uuid.safeParse(recordId).data
  const refund = uuid.safeParse(refundId).data
  const route = '/payments/transactions/' + (transaction ?? '')
  const collection = transaction ? ledgerApi + '/' + transaction + '/refunds' : null
  const mode = { synthetic: String(synthetic) }
  const path = collection && (!refundId || refund) ? queryPath(
    refund ? collection + '/' + refund : collection, refund ? mode : { ...mode, limit, cursor },
  ) : null
  return <OpPage title={refundId ? pick('Квитанция возврата', 'Gaýtaryş kwitansiýasy') : pick('Возвраты по платежу', 'Töleg boýunça gaýtaryşlar')}
    actions={<Crumb to={queryPath(refundId ? route + '/refunds' : route, { synthetic: synthetic ? 'true' : null })}>{pick('Назад', 'Yza')}</Crumb>}>
    <Panel>
      <ModeNotice test={synthetic} />
      {refundId ? <AuditedRecord<Refund> key={path} path={path}>{(item) => <dl className="op-facts">
        <div><dt>{pick('Сумма, мин. ед.', 'Möçber, iň kiçi birlik')}</dt><dd><Amount value={item.amount_minor} currency={item.currency} /></dd></div>
        <div><dt>{pick('Подтверждено · Ашхабад', 'Tassyklandy · Aşgabat')}</dt><dd>{localDate(item.confirmed_at, locale)}</dd></div>
        <div><dt>{pick('Номер квитанции', 'Kwitansiýanyň belgisi')}</dt><dd className="payment-private">{item.id}</dd></div>
      </dl>}</AuditedRecord> : (
        <AuditedRecord<RefundPage> key={path} path={path}>{(page) => page.results.length ? <>
          <ul className="op-stack">
            {page.results.map((item) => <li key={item.id}>
              <Amount value={item.amount_minor} currency={item.currency} /> · {localDate(item.confirmed_at, locale)} ·{' '}
              <Link to={queryPath(route + '/refunds/' + item.id, { synthetic: synthetic ? 'true' : null })}>
                {pick('Открыть квитанцию возврата', 'Gaýtaryş kwitansiýasyny açmak')}
              </Link>
            </li>)}
          </ul>
          <CursorNav next={page.next_cursor} />
        </> : <p role="status">{pick('Подтверждённых возвратов нет.', 'Tassyklanan gaýtaryş ýok.')}</p>}</AuditedRecord>
      )}
    </Panel>
  </OpPage>
}
