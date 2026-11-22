import { useId, type ReactNode } from 'react'
import { FileWarning } from 'lucide-react'
import { Link, Route, Routes, useParams, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice, Crumb, CursorNav, OpPage, Panel, RefreshButton, localDate, queryPath, uuid } from '../shared/operations'
import {
  canReadLedger, canReadReconciliation, ledgerApi, minorAmount, paymentParams, reconciliationApi,
  type LedgerItem, type LedgerPage, type ReconciliationItem, type ReconciliationPage,
} from './payment-model'
import { usePaymentProjection } from './usePaymentProjection'
import { PaymentIntentDetail, PaymentIntentList, PaymentRefundRecords } from './PaymentRecords'
import './payments.css'

const base = '/payments'
const ledgerRoute = base + '/transactions'
const reconciliationRoute = base + '/reconciliation'
type PaymentSection = 'ledger' | 'reconciliation'
type Pick = ReturnType<typeof useLanguage>['pick']
type Projection<T> = ReturnType<typeof usePaymentProjection<T>>

function title(section: PaymentSection, pick: Pick) {
  return section === 'ledger' ? pick('Платежи платформе', 'Platforma tölegleri') : pick('Сверка платёжных событий', 'Töleg wakalaryny deňeşdirmek')
}

function kind(kindCode: ReconciliationItem['kind'], pick: Pick) {
  if (kindCode === 'CAPTURED') return pick('Сообщение о списании', 'Pul tutulandygy barada habar')
  if (kindCode === 'REFUNDED') return pick('Сообщение о возврате', 'Puluň gaýtarylandygy barada habar')
  return pick('Неизвестный тип', 'Näbelli görnüş')
}

function outcome(value: ReconciliationItem['outcome'], pick: Pick) {
  if (value === 'APPLIED') return pick('Применено', 'Ulanyldy')
  if (value === 'WAITING_CAPTURE') return pick('Ожидает списания', 'Puluň tutulmagyna garaşýar')
  if (value === 'REVIEW_REQUIRED') return pick('Требуется сверка', 'Deňeşdirmek zerur')
  return pick('Неизвестный исход', 'Näbelli netije')
}

function SyntheticBanner() {
  const { pick } = useLanguage()
  return (
    <div className="op-notice op-blocked" role="status">
      <FileWarning size={19} aria-hidden="true" />
      <div>
        <strong>{pick('Тестовые записи · DEV/TEST', 'Synag ýazgylary · DEV/TEST')}</strong>
        <div>{pick('Синтетические квитанции и события предназначены для проверки интеграции. Денежного перевода по ним нет.',
          'Sintetiki kwitansiýalar we wakalar integrasiýany barlamak üçin niýetlenendir. Olar boýunça pul geçirmesi ýok.')}</div>
      </div>
    </div>
  )
}

function PaymentFilters({ section }: { section: PaymentSection }) {
  const { pick } = useLanguage()
  const { user } = useAuth()
  const [search, setSearch] = useSearchParams()
  const { synthetic, limit } = paymentParams(search)
  const modeId = useId()
  const countId = useId()
  function change(key: 'synthetic' | 'limit', value: string) {
    const next = new URLSearchParams(search)
    next.delete('cursor')
    if (key === 'synthetic' && value === 'false') next.delete(key)
    else next.set(key, value)
    setSearch(next)
  }

  const options = [...new Set([10, 25, 50, 100, limit])].sort((a, b) => a - b)
  const listSuffix = queryPath('', { synthetic: synthetic ? 'true' : null, limit })
  return (
    <div className="payment-filters">
      <nav className="op-actions" aria-label={pick('Виды записей', 'Ýazgy görnüşleri')}>
        <Link to={base + listSuffix} aria-current={section === 'ledger' ? 'page' : undefined}>{pick('Подтверждённые платежи', 'Tassyklanan tölegler')}</Link>
        <Link to={base + '/intents' + listSuffix}>{pick('Платёжные намерения', 'Töleg niýetleri')}</Link>
        {canReadReconciliation(user?.roles ?? []) && <Link to={reconciliationRoute + listSuffix}
          aria-current={section === 'reconciliation' ? 'page' : undefined}>{pick('Сверка', 'Deňeşdirmek')}</Link>}
      </nav>
      <div className="payment-filter-controls">
        <label htmlFor={modeId}>{pick('Вид данных', 'Maglumat görnüşi')}</label>
        <select id={modeId} value={String(synthetic)} onChange={(event) => change('synthetic', event.target.value)}>
          <option value="false">{pick('Рабочие записи', 'Iş ýazgylary')}</option>
          <option value="true">{pick('Тестовые записи DEV/TEST', 'DEV/TEST synag ýazgylary')}</option>
        </select>
        <label htmlFor={countId}>{pick('Размер страницы', 'Sahypanyň ululygy')}</label>
        <select id={countId} value={limit} onChange={(event) => change('limit', event.target.value)}>
          {options.map((size) => <option key={size} value={size}>{size}</option>)}
        </select>
      </div>
    </div>
  )
}

function ReadFeedback<T>({ projection, allowed }: { projection: Projection<T>; allowed: boolean }) {
  const { pick } = useLanguage()
  const { error, busy, retry } = projection
  if (!allowed) return <ApiNotice error={new ApiError({ code: 'FORBIDDEN_SCOPE', status: 403 })} />
  if (error) {
    const mfaNeeded = error instanceof ApiError && error.code === 'ADMIN_REAUTH_REQUIRED'
    return (
      <div className="op-stack">
        <ApiNotice error={error} />
        {mfaNeeded ? (
          <button type="button" className="button button-primary payment-retry" disabled={busy} onClick={() => void retry()}>
            {pick('Продолжить с MFA', 'MFA bilen dowam et')}
          </button>
        ) : <div><RefreshButton onClick={() => void retry()} disabled={busy} /></div>}
      </div>
    )
  }
  if (busy) return <p role="status">{pick('Загрузка защищённых данных…', 'Goralýan maglumatlar ýüklenýär…')}</p>
  return null
}

function DataTable({ headers, children, label }: {
  headers: string[]; children: ReactNode; label: string
}) {
  return <div className="op-table payment-table" role="region" aria-label={label} tabIndex={0}>
    <table>
      <thead><tr>{headers.map((header) => <th key={header} scope="col">{header}</th>)}</tr></thead>
      <tbody>{children}</tbody>
    </table>
  </div>
}

function EmptyHistory({ synthetic }: { synthetic: boolean }) {
  const { pick } = useLanguage()
  return <p role="status">{synthetic
    ? pick('Нет доступных тестовых записей.', 'Elýeterli synag ýazgylary ýok.')
    : pick('История пока пуста.', 'Taryh häzirlikçe boş.')}</p>
}

function LedgerList() {
  const { user } = useAuth()
  const { locale, pick } = useLanguage()
  const [search] = useSearchParams()
  const { synthetic, limit, cursor } = paymentParams(search)
  const allowed = canReadLedger(user?.roles ?? [])
  const ledger = usePaymentProjection<LedgerPage>(allowed ? queryPath(ledgerApi, { synthetic: String(synthetic), limit, cursor }) : null)
  const screenTitle = title('ledger', pick)
  const detailQuery = queryPath('', { synthetic: synthetic ? 'true' : null, limit, cursor })

  return (
    <OpPage title={screenTitle} description={pick(
      'Здесь отражаются платежи платформе по подпискам. Клиент и исполнитель оплачивают услуги напрямую.',
      'Bu ýerde abuna ýazylmalary boýunça platforma tölegleri görkezilýär. Hyzmat üçin müşderi ýerine ýetirijä gönüden-göni töleýär.',
    )}>
      {allowed && <PaymentFilters section="ledger" />}
      {synthetic && allowed && <SyntheticBanner />}
      <Panel title={pick('Подтверждённые операции', 'Tassyklanan amallar')}>
        <ReadFeedback projection={ledger} allowed={allowed} />
        {ledger.data && (ledger.data.results.length === 0
          ? <EmptyHistory synthetic={synthetic} />
          : <DataTable label={screenTitle} headers={[
            pick('Подтверждено · Ашхабад', 'Tassyklandy · Aşgabat'),
            pick('Сумма, мин. ед.', 'Pul möçberi, iň kiçi birlik'),
            pick('Возвраты, мин. ед.', 'Gaýtarylan, iň kiçi birlik'),
            pick('Валюта', 'Pul birligi'),
            pick('Квитанция', 'Kwitansiýa'),
          ]}>
            {ledger.data.results.map((item) => <tr key={item.id}>
              <td>{localDate(item.confirmed_at, locale)}</td>
              <td className="payment-amount">{minorAmount(item.amount_minor, locale)}</td>
              <td className="payment-amount">{minorAmount(item.refunded_minor, locale)}</td>
              <td>{item.currency || '—'}</td>
              <td><Link to={ledgerRoute + '/' + item.id + detailQuery}>{item.is_test || synthetic
                ? pick('Тестовая квитанция', 'Synag kwitansiýasy') : pick('Квитанция', 'Kwitansiýa')}</Link></td>
            </tr>)}
          </DataTable>)}
        {ledger.data && <CursorNav next={ledger.data.next_cursor} />}
      </Panel>
    </OpPage>
  )
}

function ReconciliationList() {
  const { user } = useAuth()
  const { locale, pick } = useLanguage()
  const [search] = useSearchParams()
  const { synthetic, limit, cursor } = paymentParams(search)
  const allowed = canReadReconciliation(user?.roles ?? [])
  const events = usePaymentProjection<ReconciliationPage>(allowed ? queryPath(reconciliationApi, { synthetic: String(synthetic), limit, cursor }) : null)
  const screenTitle = title('reconciliation', pick)
  const detailQuery = queryPath('', { synthetic: synthetic ? 'true' : null, limit, cursor })

  return (
    <OpPage title={screenTitle} description={pick(
      'Журнал входящих сообщений провайдера и результатов их обработки.',
      'Prowaýderden gelýän habarlaryň we olaryň işleniş netijeleriniň žurnaly.',
    )}>
      {allowed && <PaymentFilters section="reconciliation" />}
      {synthetic && allowed && <SyntheticBanner />}
      <Panel title={pick('События провайдера', 'Prowaýderiň wakalary')}>
        <ReadFeedback projection={events} allowed={allowed} />
        {events.data && (events.data.results.length === 0
          ? <EmptyHistory synthetic={synthetic} />
          : <DataTable label={screenTitle} headers={[
            pick('Получено · Ашхабад', 'Alyndy · Aşgabat'),
            pick('Вид события', 'Wakanyň görnüşi'),
            pick('Исход обработки', 'Işleniş netijesi'),
            pick('Сумма, мин. ед.', 'Pul möçberi, iň kiçi birlik'),
            pick('Валюта', 'Pul birligi'),
            pick('Действие', 'Hereket'),
          ]}>
            {events.data.results.map((item) => <tr key={item.id}>
              <td>{localDate(item.received_at, locale)}</td>
              <td>{kind(item.kind, pick)}</td>
              <td>{outcome(item.outcome, pick)}</td>
              <td className="payment-amount">{minorAmount(item.amount_minor, locale)}</td>
              <td>{item.currency || '—'}</td>
              <td><Link to={reconciliationRoute + '/' + item.id + detailQuery}>{pick('Открыть событие', 'Wakany açmak')}</Link></td>
            </tr>)}
          </DataTable>)}
        {events.data && <CursorNav next={events.data.next_cursor} />}
      </Panel>
    </OpPage>
  )
}

function LedgerFacts({ item }: { item: LedgerItem }) {
  const { locale, pick } = useLanguage()
  const [search] = useSearchParams()
  const { synthetic } = paymentParams(search)
  return (
    <>
      {item.is_test && !synthetic && <SyntheticBanner />}
      <Panel title={pick('Подтверждённый платёж', 'Tassyklanan töleg')}>
        <dl className="op-facts payment-facts">
          <div><dt>{pick('Идентификатор квитанции', 'Kwitansiýanyň belgisi')}</dt><dd className="payment-private">{item.id}</dd></div>
          <div><dt>{pick('Подтверждено · Ашхабад', 'Tassyklandy · Aşgabat')}</dt><dd>{localDate(item.confirmed_at, locale)}</dd></div>
          <div><dt>{pick('Валюта', 'Pul birligi')}</dt><dd>{item.currency || '—'}</dd></div>
          <div><dt>{pick('Сумма в минимальных единицах', 'Iň kiçi birliklerdäki möçber')}</dt><dd data-testid="payment-amount" className="payment-amount">{minorAmount(item.amount_minor, locale)}</dd></div>
          <div><dt>{pick('Комиссия провайдера, мин. ед.', 'Prowaýderiň ýygymy, iň kiçi birlik')}</dt><dd>{minorAmount(item.fee_minor, locale)}</dd></div>
          <div><dt>{pick('Транзитная страховая часть, мин. ед.', 'Ätiýaçlandyryşa geçirilýän bölek, iň kiçi birlik')}</dt><dd>{minorAmount(item.insurance_transit_minor, locale)}</dd></div>
        </dl>
      </Panel>
      <Panel title={pick('Платёжное намерение', 'Töleg niýeti')}>
        <dl className="op-facts payment-facts">
          <div><dt>{pick('Идентификатор связанного намерения', 'Baglanyşykly töleg niýetiniň belgisi')}</dt><dd className="payment-private">{item.intent_id}</dd></div>
        </dl>
        <Link to={queryPath(ledgerRoute + '/' + item.id + '/intent', { synthetic: synthetic ? 'true' : null })}>
          {pick('Открыть статус намерения', 'Töleg niýetiniň ýagdaýyny açmak')}
        </Link>
      </Panel>
      <Panel title={pick('Возвраты', 'Gaýtaryşlar')}>
        <dl className="op-facts payment-facts">
          <div><dt>{pick('Возвращено по подтверждённым операциям, мин. ед.', 'Gaýtarylandygy tassyklanan jemi, iň kiçi birlik')}</dt><dd data-testid="payment-refunded" className="payment-amount">{minorAmount(item.refunded_minor, locale)}</dd></div>
        </dl>
        <Link to={queryPath(ledgerRoute + '/' + item.id + '/refunds', { synthetic: synthetic ? 'true' : null })}>
          {pick('Открыть квитанции возвратов', 'Gaýtaryş kwitansiýalaryny açmak')}
        </Link>
      </Panel>
    </>
  )
}

function ReconciliationFacts({ item }: { item: ReconciliationItem }) {
  const { locale, pick } = useLanguage()
  return (
    <>
      <Panel title={pick('Исход сверки', 'Deňeşdirmegiň netijesi')}>
        <dl className="op-facts payment-facts">
          <div><dt>{pick('Вид события', 'Wakanyň görnüşi')}</dt><dd>{kind(item.kind, pick)}</dd></div>
          <div><dt>{pick('Исход обработки', 'Işleniş netijesi')}</dt><dd>{outcome(item.outcome, pick)}</dd></div>
          <div><dt>{pick('Код исхода', 'Netijäniň kody')}</dt><dd>{item.result_code || '—'}</dd></div>
          <div><dt>{pick('Сумма события, мин. ед.', 'Wakanyň pul möçberi, iň kiçi birlik')}</dt><dd className="payment-amount">{minorAmount(item.amount_minor, locale)}</dd></div>
          <div><dt>{pick('Валюта события', 'Wakanyň pul birligi')}</dt><dd>{item.currency || '—'}</dd></div>
          <div><dt>{pick('Произошло · Ашхабад', 'Ýüze çykdy · Aşgabat')}</dt><dd>{localDate(item.occurred_at, locale)}</dd></div>
          <div><dt>{pick('Поступило · Ашхабад', 'Geldi · Aşgabat')}</dt><dd>{localDate(item.received_at, locale)}</dd></div>
        </dl>
      </Panel>
      <Panel title={pick('Связи с провайдером', 'Prowaýder bilen baglanyşyklar')}>
        <dl className="op-facts payment-facts">
          <div><dt>{pick('Провайдер', 'Prowaýder')}</dt><dd>{item.provider || '—'}</dd></div>
          <div><dt>{pick('Внешнее событие', 'Daşarky waka')}</dt><dd className="payment-private">{item.external_event_id || '—'}</dd></div>
          <div><dt>{pick('Внешняя транзакция', 'Daşarky amalyň belgisi')}</dt><dd className="payment-private">{item.external_transaction_id || '—'}</dd></div>
          <div><dt>{pick('Внешний возврат', 'Daşarky gaýtaryş')}</dt><dd className="payment-private">{item.external_refund_id || '—'}</dd></div>
          <div><dt>{pick('Связанное платёжное намерение', 'Baglanyşykly töleg niýeti')}</dt><dd className="payment-private">{item.intent_id}</dd></div>
          <div><dt>{pick('Внутреннее событие', 'Içerki waka')}</dt><dd className="payment-private">{item.id}</dd></div>
        </dl>
      </Panel>
    </>
  )
}

function Detail<T>({ section, heading, children }: {
  section: PaymentSection; heading: string; children: (item: T) => ReactNode
}) {
  const { user } = useAuth()
  const { pick } = useLanguage()
  const { recordId } = useParams()
  const [search] = useSearchParams()
  const { synthetic, limit, cursor } = paymentParams(search)
  const allowed = section === 'ledger' ? canReadLedger(user?.roles ?? []) : canReadReconciliation(user?.roles ?? [])
  const id = uuid.safeParse(recordId).data
  const endpoint = section === 'ledger' ? ledgerApi : reconciliationApi
  const back = section === 'ledger' ? base : reconciliationRoute
  const projection = usePaymentProjection<T>(allowed && id
    ? queryPath(endpoint + '/' + id, { synthetic: String(synthetic) }) : null)
  const notFound = allowed && !id
  return (
    <OpPage title={heading} actions={
      <Crumb to={queryPath(back, { synthetic: synthetic ? 'true' : null, limit, cursor })}>{pick('К списку', 'Sanawa dolanmak')}</Crumb>
    }>
      {synthetic && allowed && <SyntheticBanner />}
      {notFound ? <ApiNotice error={new ApiError({ code: 'NOT_FOUND', status: 404 })} />
        : <ReadFeedback projection={projection} allowed={allowed} />}
      {projection.data && children(projection.data)}
    </OpPage>
  )
}

function LedgerDetail() {
  const { pick } = useLanguage()
  return <Detail<LedgerItem> section="ledger" heading={pick('Квитанция платформы', 'Platformanyň kwitansiýasy')}>
    {(item) => <LedgerFacts item={item} />}
  </Detail>
}

function ReconciliationDetail() {
  const { pick } = useLanguage()
  return <Detail<ReconciliationItem> section="reconciliation" heading={pick('Платёжное событие', 'Töleg wakasy')}>
    {(item) => <ReconciliationFacts item={item} />}
  </Detail>
}

function PaymentNotFound() {
  const { pick } = useLanguage()
  return <OpPage title={pick('Страница платежей не найдена', 'Töleg sahypasy tapylmady')}>
    <Crumb to={base}>{pick('К платежам', 'Töleglere dolanmak')}</Crumb>
  </OpPage>
}

export function PaymentsRoutes() {
  const { scopeKey } = useAuth()
  return (
    <Routes key={scopeKey}>
      <Route index element={<LedgerList />} />
      <Route path="transactions" element={<LedgerList />} />
      <Route path="transactions/:recordId" element={<LedgerDetail />} />
      <Route path="transactions/:recordId/intent" element={<PaymentIntentDetail byTransaction />} />
      <Route path="transactions/:recordId/refunds" element={<PaymentRefundRecords />} />
      <Route path="transactions/:recordId/refunds/:refundId" element={<PaymentRefundRecords />} />
      <Route path="intents" element={<PaymentIntentList />} />
      <Route path="intents/:recordId" element={<PaymentIntentDetail />} />
      <Route path="reconciliation" element={<ReconciliationList />} />
      <Route path="reconciliation/:recordId" element={<ReconciliationDetail />} />
      <Route path="*" element={<PaymentNotFound />} />
    </Routes>
  )
}
