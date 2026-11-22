import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { useLanguage } from '../i18n'
import { Crumb, CursorNav, FetchStatus, idSegment, localDate, OpPage, Panel, queryPath, useScopedRead } from '../shared/operations'
import { label, orderMoney, orderPath, ordersApi, type Order, type OrderEvent, type OrderPage, type Term } from './model'
import { useOrderCursorReset } from './order-navigation'

const termKinds = {
  TRIP: ['Поездка', 'Gatnaw'],
  DELIVERY: ['Доставка', 'Eltip bermek'],
  AMENDMENT: ['Изменение условий доставки', 'Eltip beriş şertleriniň üýtgemegi'],
  RETURN: ['Возврат отправления', 'Iberileniň yzyna gaýtarylmagy'],
  DIAGNOSTIC_VISIT: ['Диагностический выезд', 'Anyklamak sapary'],
  WORK: ['Работа', 'Iş'],
} as const

export function EventRows({ events }: { events: OrderEvent[] }) {
  const { pick, locale } = useLanguage()
  if (!events.length) return <p role="status">{pick('Событий нет.', 'Waka ýok.')}</p>
  return (
    <ul className="order-history">
      {events.map((event, index) => <li key={`${event.type}:${event.order_version}:${event.entity_version}:${event.occurred_at}:${index}`}>
        <strong>{event.type}</strong>
        <span>{localDate(event.occurred_at, locale)} · Asia/Ashgabat</span>
        <small>{pick('Версия заказа', 'Sargydyň wersiýasy')} {event.order_version} · {pick('Версия события', 'Wakanyň wersiýasy')} {event.entity_version}</small>
      </li>)}
    </ul>
  )
}

export function TermRows({ terms, order }: { terms: Term[]; order: Pick<Order, 'active_agreement_version' | 'pending_agreement_version'> }) {
  const { pick, locale } = useLanguage()
  if (!terms.length) return <p role="status">{pick('Версий условий нет.', 'Şertleriň wersiýasy ýok.')}</p>
  return (
    <ul className="order-history">
      {terms.map((term) => {
        const state = term.rejected_at ? pick('Отклонена', 'Ret edilen')
          : term.version === order.pending_agreement_version ? pick('Предложена', 'Teklip edilen')
            : term.version === order.active_agreement_version ? pick('Действующая согласованная', 'Hereket edýän ylalaşyk')
              : pick('Историческая версия', 'Öňki wersiýa')
        return (
          <li key={term.version}>
            <strong>{label(termKinds, term.kind, pick)} · {pick('Версия', 'Wersiýa')} {term.version}</strong>
            <span>{state} · {localDate(term.created_at, locale)} · Asia/Ashgabat</span>
            <dl className="op-facts">
              <div><dt>{pick('Сумма условий', 'Şertleriň möçberi')}</dt><dd>{orderMoney(term.amount_minor, term.currency, locale)}</dd></div>
              {term.diagnostic_fee_minor !== null && <div><dt>{pick('Диагностика', 'Anyklama')}</dt><dd>{orderMoney(term.diagnostic_fee_minor, term.currency, locale)}</dd></div>}
              {term.work_amount_minor !== null && <div><dt>{pick('Работы', 'Işler')}</dt><dd>{orderMoney(term.work_amount_minor, term.currency, locale)}</dd></div>}
              {term.return_amount_minor !== null && <div><dt>{pick('Возврат отправления', 'Iberileniň yzyna gaýtarylmagy')}</dt><dd>{orderMoney(term.return_amount_minor, term.currency, locale)}</dd></div>}
              {term.rejected_at && <div><dt>{pick('Отклонена', 'Ret edilen')} · Asia/Ashgabat</dt><dd>{localDate(term.rejected_at, locale)}</dd></div>}
            </dl>
          </li>
        )
      })}
    </ul>
  )
}

export function OrderHistory({ order, kind }: { order: Order; kind: 'events' | 'terms' }) {
  const { pick } = useLanguage()
  const [search] = useSearchParams()
  const { state } = useLocation()
  const path = queryPath(`${ordersApi}/${idSegment(order.id)}/${kind}`, { cursor: search.get('cursor'), limit: 40 })
  const events = useScopedRead<OrderPage<OrderEvent>>(['orders', 'events', order.id], kind === 'events' ? path : null)
  const terms = useScopedRead<OrderPage<Term>>(['orders', 'terms', order.id], kind === 'terms' ? path : null)
  const query = kind === 'events' ? events : terms
  useOrderCursorReset(query.error)
  const available = query.isSuccess && !query.isFetching && query.isFetchedAfterMount ? query.data.data : null
  return (
    <OpPage title={kind === 'events' ? pick('История событий заказа', 'Sargyt wakalarynyň taryhy') : pick('Версии условий заказа', 'Sargyt şertleriniň wersiýalary')}>
      <Link className="op-crumb" to={orderPath(order.id)} state={state}>{pick('К карточке заказа', 'Sargydyň kartasyna')}</Link>
      <Panel>
        <div className="op-stack">
          <FetchStatus pending={query.isFetching || query.isPending} error={query.error} retry={() => void query.refetch()} />
          {available && (kind === 'events' && events.isSuccess
            ? <EventRows events={events.data.data.results} />
            : terms.isSuccess && <TermRows terms={terms.data.data.results} order={order} />)}
          <CursorNav next={available?.next_cursor} />
        </div>
      </Panel>
    </OpPage>
  )
}

export function OrderHistoryPreview({ order }: { order: Order }) {
  const { pick, locale } = useLanguage()
  const { state } = useLocation()
  return (
    <>
      <Panel title={pick('Последние условия', 'Soňky şertler')}>
        <TermRows terms={order.latest_terms} order={order} />
        <Link className="order-all" to={`${orderPath(order.id)}/terms`} state={state}>{pick('Все версии условий', 'Şertleriň ähli wersiýalary')}</Link>
      </Panel>
      <Panel title={pick('Последние события', 'Soňky wakalar')}>
        <EventRows events={order.latest_events} />
        <Link className="order-all" to={`${orderPath(order.id)}/events`} state={state}>{pick('Все события', 'Ähli wakalar')}</Link>
      </Panel>
      <Panel title={pick('Эскалации', 'Ýokary derejä geçirilen işler')}>
        {order.escalations.length ? <ul className="order-history">
          {order.escalations.map((action) => <li key={action.id}>
            <Crumb to={`/complaints/${encodeURIComponent(action.case_id)}`}>{pick('Открыть обращение', 'Ýüz tutmany açmak')}</Crumb>
            <time dateTime={action.created_at}>{localDate(action.created_at, locale)} · Asia/Ashgabat</time>
          </li>)}
        </ul> : <p role="status">{pick('Эскалаций нет.', 'Ýokary derejä geçirilen iş ýok.')}</p>}
      </Panel>
    </>
  )
}
