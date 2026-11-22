import { useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import type { components } from '../api/schema'
import { useLanguage } from '../i18n'
import { FetchStatus, localDate, Panel, queryPath, useScopedRead, uuid } from '../shared/operations'
import { useScopeLabels } from '../users/verification-presentation'
import { ashgabatInput, finance, reportRange, type Report } from './model'
import { Money } from './presentation'

type Pair = [string, string]

const ledgerLabels: Record<keyof components['schemas']['PlatformLedgerReport'], Pair> = {
  receipts_minor: ['Подтверждённые поступления по подпискам', 'Abuna boýunça tassyklanan girdejiler'],
  refunds_minor: ['Подтверждённые возвраты', 'Tassyklanan yzyna gaýtarmalar'],
  fees_minor: ['Удержания платёжного провайдера', 'Töleg üpjün edijiniň tutumlary'],
  insurance_transit_minor: ['Транзитные средства страховщика', 'Ätiýaçlandyryjynyň üstaşyr serişdeleri'],
  net_platform_revenue_minor: ['Чистая выручка Hyzmat', 'Hyzmatyň arassa girdejisi'],
  allocated_minor: ['Выручка, распределённая по утверждённым долям', 'Tassyklanan paýlar boýunça bölünen girdeji'],
  unallocated_minor: ['Нераспределённая выручка', 'Paýlanmadyk girdeji'],
  manager_accruals_minor: ['Начислено управляющим по правилам', 'Dolandyryjylara düzgün boýunça hasaplandy'],
  external_settlements_minor: ['Внешние расчёты с зарегистрированным подтверждением', 'Tassyknamasy bellige alnan daşarky hasaplaşyklar'],
}

function Facts({ rows }: { rows: ReadonlyArray<[string, ReactNode]> }) {
  return <dl className="finance-facts">{rows.map(([title, value]) => <div key={title}><dt>{title}</dt><dd>{value}</dd></div>)}</dl>
}

function ReportDetails({ data }: { data: Report }) {
  const { pick, locale } = useLanguage()
  const activity = data.service_activity
  const ledger = data.platform
  return (
    <>
      <p className="finance-muted">
        {localDate(data.start_at, locale)} → {localDate(data.end_at, locale)} · {pick('Ашхабад', 'Aşgabat')}
      </p>
      {data.synthetic_only && <p className="finance-test">{pick('Отчёт по синтетическим записям', 'Synag ýazgylarynyň hasabaty')}</p>}
      {ledger && (
        <Panel title={pick('Поступления и выручка платформы', 'Platformanyň girdejileri')}>
          <Facts rows={Object.entries(ledgerLabels).map(([key, title]) =>
            [pick(...title), <Money amount={ledger[key as keyof typeof ledger]} currency={data.currency} />])} />
        </Panel>
      )}
      {activity && (
        <Panel title={pick('Услуги и прямые расчёты сторон', 'Hyzmatlar we taraplaryň göni hasaplaşyklary')}>
          <p>{pick('Клиент и исполнитель рассчитываются напрямую. Сообщения исполнителей о получении денег не подтверждаются банком.',
            'Müşderi we ýerine ýetiriji gönüden-göni hasaplaşýar. Ýerine ýetirijiniň töleg habaryny bank tassyklamaýar.')}</p>
          <Facts rows={[
            [pick('Завершённые заказы', 'Tamamlanan sargytlar'), activity.completed_orders],
            [pick('Завершённые заказы с согласованной ценой', 'Bahasy ylalaşylan tamamlanan sargytlar'), activity.completed_orders_with_agreed_amount],
            [pick('Согласованная стоимость завершённых заказов', 'Tamamlanan sargytlaryň ylalaşylan bahasy'), <Money amount={activity.completed_order_agreed_amount_minor} currency={data.currency} />],
            [pick('Сообщения исполнителей об оплате', 'Ýerine ýetirijileriň töleg habarlary'), activity.executor_reported_payments],
            [pick('Сумма по сообщениям исполнителей', 'Ýerine ýetirijileriň habarlarynda görkezilen jem'), <Money amount={activity.executor_reported_amount_minor} currency={data.currency} />],
          ]} />
        </Panel>
      )}
      {!ledger && (
        <Panel title={pick('Поступления платформы', 'Platformanyň girdejileri')}>
          <p>{pick('Отчёт по региону или категории показывает только деятельность по услугам. Поступления платформы доступны в общем отчёте при наличии прав.',
            'Sebit ýa-da kategoriýa hasabaty diňe hyzmat işjeňligini görkezýär. Platforma girdejileri hukuk bar bolsa umumy hasabatda elýeterli.')}</p>
        </Panel>
      )}
    </>
  )
}

function reportDefaults() {
  const now = new Date()
  return { start: ashgabatInput(new Date(now.getTime() - 30 * 86_400_000)), end: ashgabatInput(now) }
}

export function FinanceReports({ synthetic }: { synthetic: boolean }) {
  const { pick } = useLanguage()
  const [search, setSearch] = useSearchParams()
  const names = useScopeLabels()
  const [error, setError] = useState(false)
  const [defaults] = useState(reportDefaults)
  const start = search.get('from') ?? ''
  const end = search.get('to') ?? ''
  const region = search.get('region_id') ?? ''
  const category = search.get('category_id') ?? ''
  const range = useMemo(() => reportRange(start, end), [start, end])
  const scopeOk = (!region || uuid.safeParse(region).success) && (!category || uuid.safeParse(category).success)
  const path = range && scopeOk && (!synthetic || (!region && !category)) ? queryPath(finance + '/reports', {
    ...range, region_id: region, category_id: category, synthetic_only: String(synthetic),
  }) : null
  const query = useScopedRead<Report>(['finance-report'], path, true)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const from = String(form.get('from') ?? '')
    const to = String(form.get('to') ?? '')
    const regionId = String(form.get('region') ?? '').trim()
    const categoryId = String(form.get('category') ?? '').trim()
    if (!reportRange(from, to) || [regionId, categoryId].some((value) => value && !uuid.safeParse(value).success)) {
      setError(true)
      return
    }
    setError(false)
    const next = new URLSearchParams({ from, to })
    if (regionId) next.set('region_id', regionId)
    if (categoryId) next.set('category_id', categoryId)
    if (synthetic) next.set('synthetic', 'true')
    if (next.toString() === search.toString()) void query.refetch()
    else setSearch(next)
  }

  return (
    <>
      <Panel title={pick('Период отчёта', 'Hasabat döwri')}>
        <form className="finance-form" onSubmit={submit} key={`${start}:${end}:${region}:${category}:${synthetic}`}>
          <div className="finance-fields">
            <label>{pick('Начало периода · Ашхабад', 'Döwrüň başy · Aşgabat')}
              <input type="datetime-local" name="from" required defaultValue={start || defaults.start} /></label>
            <label>{pick('Конец периода, не включительно · Ашхабад', 'Döwrüň soňy, goşulmaýar · Aşgabat')}
              <input type="datetime-local" name="to" required defaultValue={end || defaults.end} /></label>
            {!synthetic && (
              <>
                <label>{pick('ID территории', 'Sebitiň ID-si')}
                  <input name="region" list="finance-regions" defaultValue={region} /></label>
                <datalist id="finance-regions">{names.regions.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</datalist>
                <label>{pick('ID категории', 'Kategoriýanyň ID-si')}
                  <input name="category" list="finance-categories" defaultValue={category} /></label>
                <datalist id="finance-categories">{names.categories.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</datalist>
              </>
            )}
          </div>
          {!synthetic && <p className="finance-muted">{pick('Без территории и категории запрашивается отчёт по платформе.',
            'Sebit we kategoriýa görkezilmese, platforma boýunça hasabat soralýar.')}</p>}
          <button type="submit" className="button button-primary">{pick('Загрузить отчёт', 'Hasabaty ýükle')}</button>
        </form>
        {(error || (start && end && !path)) && <p role="alert">{pick('Укажите период длительностью до 92 дней и проверьте область.',
          '92 günden köp bolmadyk döwri görkeziň we çägi barlaň.')}</p>}
      </Panel>
      {path && <FetchStatus pending={query.isFetching} error={query.isError ? query.error : null} retry={() => void query.refetch()} />}
      {!query.isFetching && !query.isError && query.data && <ReportDetails data={query.data.data} />}
    </>
  )
}
