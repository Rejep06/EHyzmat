import { ReferenceInput } from '../shared/ReferenceInput'
import { TaxiCheckoutPanel } from './TaxiCheckoutPanel'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, Route, Routes, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { CursorNav, FetchStatus, idSegment, localDate, OpPage, Panel, RefreshButton, useScopedRead, uuid } from '../shared/operations'
import { OrderActions } from './OrderActions'
import { OrderHistory, OrderHistoryPreview } from './OrderHistory'
import { useOrderCursorReset } from './order-navigation'
import {
  ashgabatField, formFilters, label, orderPath, ordersApi, phases, queryFilters, serviceKinds, statuses, workflows,
  type Order, type OrderPage, type OrderRow,
} from './model'
import './orders.css'

function OrderFilters({ search, onApply }: { search: URLSearchParams; onApply: (next: URLSearchParams) => void }) {
  const { pick } = useLanguage()
  const [invalid, setInvalid] = useState(false)
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const filters = formFilters(new FormData(event.currentTarget))
    setInvalid(!filters)
    if (filters) onApply(filters)
  }
  return (
    <form className="op-form order-form order-filters" onSubmit={submit}>
      <div className="op-grid">
        <label>{pick('Сценарий', 'Ssenariý')}
          <select name="workflow" defaultValue={search.get('workflow') ?? ''}>
            <option value="">{pick('Все сценарии', 'Ähli ssenariýler')}</option>
            {Object.keys(workflows).map((key) => <option key={key} value={key}>{label(workflows, key, pick)}</option>)}
          </select>
        </label>
        <label>{pick('Статус заказа', 'Sargydyň ýagdaýy')}
          <select name="status" defaultValue={search.get('status') ?? ''}>
            <option value="">{pick('Все статусы', 'Ähli ýagdaýlar')}</option>
            {Object.keys(statuses).map((key) => <option key={key} value={key}>{label(statuses, key, pick)}</option>)}
          </select>
        </label>
        <label>{pick('ID региона', 'Sebitiň ID-si')}<ReferenceInput kind="regions" name="region_id" defaultValue={search.get('region_id') ?? ''} maxLength={36} /></label>
        <label>{pick('ID категории', 'Kategoriýanyň ID-si')}<ReferenceInput kind="categories" name="category_id" defaultValue={search.get('category_id') ?? ''} maxLength={36} /></label>
        <label>{pick('Обновлён с', 'Şu wagtdan täzelendi')} · Asia/Ashgabat
          <input name="updated_from" type="datetime-local" defaultValue={ashgabatField(search.get('updated_from'))} />
        </label>
        <label>{pick('Обновлён до', 'Şu wagta çenli täzelendi')} · Asia/Ashgabat
          <input name="updated_to" type="datetime-local" defaultValue={ashgabatField(search.get('updated_to'))} />
        </label>
      </div>
      {invalid && <p role="alert">{pick('Введите действительные UUID и интервал до 366 дней с началом раньше окончания.',
        'Dogry UUID-leri we başlanmagy soňundan öň bolan 366 güne çenli aralygy giriziň.')}</p>}
      <div className="op-actions">
        <button type="submit" className="button button-primary">{pick('Применить фильтры', 'Süzgüçleri ulanmak')}</button>
        <Link to="/orders">{pick('Сбросить', 'Arassalamak')}</Link>
      </div>
    </form>
  )
}

function OrderList() {
  const { pick, locale } = useLanguage()
  const [search, setSearch] = useSearchParams()
  const params = queryFilters(search)
  const query = useScopedRead<OrderPage<OrderRow>>(['orders', 'list'], `${ordersApi}?${params}`)
  useOrderCursorReset(query.error)
  const page = query.isSuccess && query.isFetchedAfterMount && !query.isFetching ? query.data.data : null
  const formKey = new URLSearchParams(params)
  formKey.delete('cursor')
  return (
    <OpPage title={pick('Заказы', 'Sargytlar')}
      description={pick('Операционные заказы в доступной вам области.', 'Size elýeterli çäkdäki iş sargytlary.')}
      actions={<RefreshButton onClick={() => void query.refetch()} disabled={query.isFetching} />}>
      <Panel title={pick('Фильтры заказов', 'Sargyt süzgüçleri')}>
        <OrderFilters key={formKey.toString()} search={search} onApply={setSearch} />
      </Panel>
      <Panel title={pick('Список заказов', 'Sargytlaryň sanawy')}>
        <div className="op-stack">
          <FetchStatus pending={query.isPending || query.isFetching} error={query.error} retry={() => void query.refetch()} />
          {page && (page.results.length ? (
            <div className="op-table" role="region" tabIndex={0} aria-label={pick('Таблица заказов', 'Sargyt tablisasy')}>
              <table>
                <thead><tr>
                  <th scope="col">{pick('Заказ', 'Sargyt')}</th>
                  <th scope="col">{pick('Сценарий', 'Ssenariý')}</th>
                  <th scope="col">{pick('Статус', 'Ýagdaý')}</th>
                  <th scope="col">{pick('Назначение', 'Belleniş')}</th>
                  <th scope="col">{pick('Обновление', 'Täzeleniş')} · Asia/Ashgabat</th>
                </tr></thead>
                <tbody>{page.results.map((order) => <tr key={order.id}>
                  <td><Link className="order-id" to={orderPath(order.id)} state={{ ordersListSearch: search.toString() }}>{order.id}</Link></td>
                  <td>{label(workflows, order.workflow, pick)}</td><td>{label(statuses, order.status, pick)}</td>
                  <td>{order.assigned ? pick('Есть', 'Bar') : pick('Отсутствует', 'Ýok')}</td>
                  <td>{localDate(order.updated_at, locale)}</td>
                </tr>)}</tbody>
              </table>
            </div>
          ) : <p role="status">{pick('В доступной области по этим фильтрам заказов нет.', 'Elýeterli çäkde bu süzgüçler boýunça sargyt ýok.')}</p>)}
          <CursorNav next={page?.next_cursor} />
        </div>
      </Panel>
    </OpPage>
  )
}

function OrderFacts({ order }: { order: Order }) {
  const { pick, locale } = useLanguage()
  return (
    <Panel title={pick('Состояние заказа', 'Sargydyň ýagdaýy')}>
      <dl className="op-facts">
        <div><dt>{pick('Сценарий', 'Ssenariý')}</dt><dd>{label(workflows, order.workflow, pick)}</dd></div>
        <div><dt>{pick('Статус', 'Ýagdaý')}</dt><dd>{label(statuses, order.status, pick)}</dd></div>
        <div><dt>{pick('Версия состояния', 'Ýagdaýyň wersiýasy')}</dt><dd>{order.version}</dd></div>
        <div><dt>{pick('Регион', 'Sebit')}</dt><dd className="order-id">{order.region_id}</dd></div>
        <div><dt>{pick('Категория', 'Kategoriýa')}</dt><dd className="order-id">{order.category_id}</dd></div>
        <div><dt>{pick('Обновлён', 'Täzelendi')} · Asia/Ashgabat</dt><dd>{localDate(order.updated_at, locale)}</dd></div>
        <div><dt>{pick('Начало планового окна', 'Meýilleşdirilen aralygyň başy')} · Asia/Ashgabat</dt><dd>{localDate(order.scheduled_at, locale)}</dd></div>
        <div><dt>{pick('Конец планового окна', 'Meýilleşdirilen aralygyň soňy')} · Asia/Ashgabat</dt><dd>{localDate(order.scheduled_until, locale)}</dd></div>
        <div><dt>{pick('Действующая версия условий', 'Şertleriň hereket edýän wersiýasy')}</dt><dd>{order.active_agreement_version ?? '—'}</dd></div>
        <div><dt>{pick('Предложенная версия условий', 'Şertleriň teklip edilen wersiýasy')}</dt><dd>{order.pending_agreement_version ?? '—'}</dd></div>
        {order.phase && <div><dt>{pick('Этап', 'Tapgyr')}</dt><dd>{label(phases, order.phase, pick)}</dd></div>}
        {order.outcome && <div><dt>{pick('Исход', 'Netije')}</dt><dd>{label(phases, order.outcome, pick)}</dd></div>}
        {order.service_kind && <div><dt>{pick('Вид услуги', 'Hyzmatyň görnüşi')}</dt><dd>{label(serviceKinds, order.service_kind, pick)}</dd></div>}
        {order.workflow === 'TAXI' && <>
          <div><dt>{pick('Пассажиры', 'Ýolagçylar')}</dt><dd>{order.passenger_count ?? '—'}</dd></div>
          <div><dt>{pick('Дорожное ETA', 'Ýolda garaşylýan wagt')}</dt>
            <dd>{order.road_eta_seconds == null ? pick('Не рассчитано', 'Hasaplanmady') : `${order.road_eta_seconds} ${pick('с', 'sek')}`}</dd></div>
        </>}
      </dl>
    </Panel>
  )
}

function OrderAssignment({ order }: { order: Order }) {
  const { pick, locale } = useLanguage()
  return (
    <Panel title={pick('Текущее назначение', 'Häzirki belleniş')}>
      {order.assignment ? <dl className="op-facts">
        <div><dt>{pick('Назначен', 'Bellenen')} · Asia/Ashgabat</dt><dd>{localDate(order.assignment.assigned_at, locale)}</dd></div>
        <div><dt>{pick('Состояние назначения', 'Bellenişiň ýagdaýy')}</dt>
          <dd>{order.assignment.executing ? pick('Исполняется', 'Ýerine ýetirilýär') : pick('Работа ещё не начата', 'Iş entek başlanmady')}</dd></div>
      </dl> : <p role="status">{pick('Текущего назначения нет.', 'Häzirki belleniş ýok.')}</p>}
    </Panel>
  )
}

function orderListBack(value: unknown) {
  if (!value || typeof value !== 'object' || !('ordersListSearch' in value) || typeof value.ordersListSearch !== 'string') return '/orders'
  const params = queryFilters(new URLSearchParams(value.ordersListSearch))
  params.delete('limit')
  return params.size ? `/orders?${params}` : '/orders'
}

function OrderScreen({ id, history }: { id: string; history?: 'events' | 'terms' }) {
  const { pick } = useLanguage()
  const { state } = useLocation()
  const path = `${ordersApi}/${idSegment(id)}`
  const query = useScopedRead<Order>(['orders', 'detail', id], path)
  const entry = !query.isError && query.isFetchedAfterMount ? query.data : undefined
  const order = entry?.data
  const refresh = () => void query.refetch()
  if (history && order && !query.isFetching) return <OrderHistory order={order} kind={history} />
  const title = order && !query.isFetching ? `${pick('Заказ', 'Sargyt')} ${order.public_number}` : pick('Карточка заказа', 'Sargydyň kartasy')
  return (
    <OpPage title={title} actions={<RefreshButton onClick={refresh} disabled={query.isFetching} />}>
      <Link className="op-crumb" to={orderListBack(state)}>{pick('К списку заказов', 'Sargyt sanawyna')}</Link>
      <FetchStatus pending={query.isPending || query.isFetching} error={query.error} retry={refresh} />
      {order && !history && <div className="op-stack order-detail" hidden={query.isFetching}>
        <OrderFacts order={order} />
        {order.workflow === 'TAXI' && <TaxiCheckoutPanel orderId={id} />}
        <OrderAssignment order={order} />
        <OrderActions key={order.version} order={order} path={path} etag={!query.isFetching ? entry.headers.get('ETag') : null} refresh={refresh} />
        <OrderHistoryPreview order={order} />
      </div>}
    </OpPage>
  )
}

function OrderRoute({ history }: { history?: 'events' | 'terms' }) {
  const { orderId } = useParams()
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  if (!orderId || !uuid.safeParse(orderId).success) return (
    <OpPage title={pick('Карточка заказа', 'Sargydyň kartasy')}>
      <Link className="op-crumb" to="/orders">{pick('К списку заказов', 'Sargyt sanawyna')}</Link>
      <p role="alert">{pick('Заказ недоступен или не найден.', 'Sargyt elýeterli däl ýa-da tapylmady.')}</p>
    </OpPage>
  )
  return <OrderScreen key={`${scopeKey}:${orderId}:${history ?? 'detail'}`} id={orderId} history={history} />
}

export function OrdersWorkspace() {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const prior = useRef(scopeKey)
  const [search, setSearch] = useSearchParams()
  useEffect(() => {
    if (prior.current === scopeKey) return
    prior.current = scopeKey
    if (search.has('cursor')) {
      const next = new URLSearchParams(search)
      next.delete('cursor')
      setSearch(next, { replace: true })
    }
  }, [scopeKey, search, setSearch])
  return (
    <Routes>
      <Route index element={<OrderList />} />
      <Route path=":orderId" element={<OrderRoute />} />
      <Route path=":orderId/events" element={<OrderRoute history="events" />} />
      <Route path=":orderId/terms" element={<OrderRoute history="terms" />} />
      <Route path="*" element={<p role="alert">{pick('Раздел заказов не найден.', 'Sargyt bölümi tapylmady.')}</p>} />
    </Routes>
  )
}

