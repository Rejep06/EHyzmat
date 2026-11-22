import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { adminRequest } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { minorToInput, remainingSeconds, type Checkout } from '../catalog/taxi-pricing-model'
import { ErrorNotice } from '../users/verification-presentation'

export function TaxiCheckoutPanel({ orderId }: { orderId: string }) {
  const { scopeKey } = useAuth()
  const { pick } = useLanguage()
  const [tick, setTick] = useState(0)
  const query = useQuery({ queryKey: ['taxi-checkout', scopeKey, orderId],
    queryFn: async ({ signal }) => {
      const response = await adminRequest<Checkout>(`/api/v1/admin/orders/${encodeURIComponent(orderId)}/taxi-checkout`, { signal })
      return { ...response.data, receivedAt: performance.now() }
    }, gcTime: 0, retry: false,
    refetchInterval: q => ['SEARCHING', 'NEGOTIATING'].includes(q.state.data?.status ?? '') ? 5000 : false,
  })
  const data = query.data
  useEffect(() => {
    if (!data?.search_expires_at) return
    const timer = window.setInterval(() => setTick(value => value + 1), 1000)
    return () => window.clearInterval(timer)
  }, [data?.search_expires_at])
  const remaining = data ? remainingSeconds(data.search_expires_at, data.server_time, performance.now() - data.receivedAt) : 0
  const amount = (value: number | null) => value == null ? '—' : `${minorToInput(value)} TMT`
  return <section className="verification-panel verification-card" aria-label={pick('Цена и ожидание такси', 'Taksiniň bahasy we garaşmak')}>
    <h2>{pick('Цена и ожидание такси', 'Taksiniň bahasy we garaşmak')}</h2>
    {query.error && <ErrorNotice error={query.error} />}
    {query.isPending && <p role="status">{pick('Загрузка…', 'Ýüklenýär…')}</p>}
    {!query.isError && data && <dl className="op-facts" data-tick={tick}>
      <div><dt>{pick('Режим', 'Düzgün')}</dt><dd>{data.ride_mode === 'URGENT' ? pick('Срочно: первое принятие цены', 'Gyssagly: bahany ilkinji kabul eden') : data.ride_mode === 'STANDARD' ? pick('Не срочно: выбор клиента', 'Adaty: müşderiniň saýlawy') : '—'}</dd></div>
      <div><dt>{pick('Рекомендация сервера', 'Serweriň teklibi')}</dt><dd>{amount(data.recommended_amount_minor)}</dd></div>
      <div><dt>{pick('Стартовая цена клиента', 'Müşderiniň başlangyç bahasy')}</dt><dd>{amount(data.initial_amount_minor)}</dd></div>
      <div><dt>{pick('Тариф: версия', 'Bahanyň wersiýasy')}</dt><dd>{data.tariff_version ?? '—'}</dd></div>
      <div><dt>{pick('Дорожное расстояние', 'Ýol uzaklygy')}</dt><dd>{data.distance_m == null ? '—' : `${(data.distance_m / 1000).toFixed(1)} km`}</dd></div>
      <div><dt>{pick('Оценка без пробок', 'Dyknyşyksyz çaklama')}</dt><dd>{data.duration_seconds == null ? '—' : `${Math.ceil(data.duration_seconds / 60)} min`}</dd></div>
      <div><dt>{pick('Осталось искать', 'Gözleg üçin galan wagt')}</dt><dd>{data.search_expires_at ? `${remaining} ${pick('с', 'sek')}` : '—'}</dd></div>
      <div><dt>{pick('Окно подтверждения предложения', 'Teklibi tassyklamak möhleti')}</dt><dd>{data.offer_seconds} {pick('с, не позднее конца поиска', 'sek, gözleg gutarmanka')}</dd></div>
    </dl>}
    <p>{pick('Окончательная согласованная сумма находится в истории условий. Истечение таймера не назначает водителя и не списывает деньги.',
      'Ylalaşylan soňky baha şertleriň taryhynda. Wagt gutaranda sürüji bellenmeýär we pul tutulmaýar.')}</p>
  </section>
}
