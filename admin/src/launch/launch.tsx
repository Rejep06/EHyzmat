import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { adminRequest } from '../api/http'
import { useAuth } from '../auth/session'
import { useEffectiveAccess } from '../auth/effective-access'
import { useLanguage } from '../i18n'
import { FetchStatus, OpPage, Panel } from '../shared/operations'
import './launch.css'

export type LaunchConfig = {
  sms_mode: 'operator' | 'provider' | 'unavailable'
  sms_notice: string
  subscription_mode: 'free' | 'paid'
  online_payments_available: boolean
  insurance_available: boolean
  map_tiles_configured: boolean
  address_search_configured: boolean
  routing_configured: boolean
  release: string
}

export function useLaunchConfig() {
  const { scopeKey } = useAuth()
  return useQuery({ queryKey: ['launch-config', scopeKey], gcTime: 0, retry: false,
    queryFn: ({ signal }) => adminRequest<LaunchConfig>('/api/v1/admin/launch-config', { signal }).then(r => r.data) })
}

export function LaunchSummary() {
  const { pick } = useLanguage()
  const { can } = useEffectiveAccess()
  const config = useLaunchConfig()
  return <Panel title={pick('Быстрые действия', 'Çalt hereketler')}>
    <FetchStatus pending={config.isPending} error={config.error} retry={() => void config.refetch()} />
    <div className="launch-cards">
      {can('billing.configure') && <Link to="/billing" className="launch-card">
        <strong>{pick('Подписки и бесплатный режим', 'Agzalyk we mugt tertip')}</strong>
        <span>{config.data ? config.data.subscription_mode === 'free' ? pick('Сейчас без обязательной подписки', 'Häzir hökmany agzalyk ýok') : pick('Платный доступ включён', 'Tölegli ygtyýar açyk') : '—'}</span>
      </Link>}
      {can('auth.otp.manual_handoff') && <Link to="/sms" className="launch-card">
        <strong>{pick('SMS-коды для входа', 'Giriş üçin SMS kodlary')}</strong>
        <span>{pick('Очередь → получить код → отправить с телефона', 'Nobat → kody almak → telefondan ibermek')}</span>
      </Link>}
      {can('geo.territories.manage') && <Link to="/map" className="launch-card">
        <strong>{pick('Карта и адреса', 'Karta we salgylar')}</strong>
        <span>{pick('Выберите откуда и куда, постройте маршрут', 'Nireden we nirä saýlap, ugry hasaplaň')}</span>
      </Link>}
      {can('catalog.categories.manage') && <Link to="/catalog/taxi-pricing" className="launch-card">
        <strong>{pick('Стоимость такси', 'Taksiniň bahasy')}</strong>
        <span>{pick('Тариф каждого города и время ожидания', 'Her şäheriň nyrhy we garaşmak wagty')}</span>
      </Link>}
    </div>
  </Panel>
}

export function LaunchPage() {
  const { pick } = useLanguage()
  const query = useLaunchConfig()
  const config = query.data
  const configured = (value: boolean) => value ? pick('Настроено — требуется проверка', 'Sazlanan — barlamak gerek') : pick('Не подключено', 'Birikdirilmedik')
  return <OpPage title={pick('Запуск и настройки', 'Işe goýberiş we sazlamalar')}
    description={pick('Здесь видно, что включено. Настроенный сервис нужно проверить реальным действием.', 'Işjeň hyzmatlar şu ýerde görkezilýär. Her hyzmaty hakyky hereket bilen barlaň.')}>
    <LaunchSummary />
    <Panel title={pick('Сервисы запуска', 'Işe goýberiş hyzmatlary')}>
      <FetchStatus pending={query.isPending} error={query.error} retry={() => void query.refetch()} />
      {config && <dl className="op-facts">
        <div><dt>{pick('Подложка карты', 'Kartanyň esasy')}</dt><dd>{configured(config.map_tiles_configured)}</dd></div>
        <div><dt>{pick('Адресный поиск', 'Salgy gözlegi')}</dt><dd>{configured(config.address_search_configured)}</dd></div>
        <div><dt>{pick('Маршруты по дорогам', 'Ýol ugurlary')}</dt><dd>{configured(config.routing_configured)}</dd></div>
        <div><dt>SMS</dt><dd>{config.sms_mode === 'operator' ? pick('Отправляет оператор с телефона', 'Operator telefondan iberýär') : config.sms_mode === 'provider' ? configured(true) : configured(false)}</dd></div>
        <div><dt>{pick('Онлайн-оплата подписок', 'Agzalygyň onlaýn tölegi')}</dt><dd>{configured(config.online_payments_available)}</dd></div>
      </dl>}
    </Panel>
    <Panel title={pick('Что означают разделы', 'Bölümler nämäni aňladýar')}>
      <p><strong>{pick('Подписки', 'Agzalyk')}.</strong> {pick('Это плата за доступ к платформе, а не цена поездки. При бесплатном запуске исполнителям не нужна оплаченная подписка. Тариф поездки настраивается отдельно в «Каталог → Такси: цены».', 'Bu platforma üçin tölegdir, saparyň bahasy däl. Mugt işe goýberişde tölegli agzalyk gerek däl. Saparyň bahasy katalogda sazlanýar.')}</p>
      <p><strong>{pick('Страхование', 'Ätiýaçlandyryş')}.</strong> {pick('Необязательный модуль договоров и страховых обращений. Он не создаёт реальную страховку сам по себе. Пока нет страховщика и договоров, оставьте его выключенным.', 'Şertnamalar we ýüz tutmalar üçin goşmaça bölüm. Ätiýaçlandyryjy ýok wagty ony öçük saklaň.')}</p>
      <p><strong>{pick('Финансы', 'Maliýe')}.</strong> {pick('Отчёты и расчёты с партнёрами. Запись в реестре не является банковским переводом.', 'Hasabatlar we hyzmatdaşlar bilen hasaplaşyklar. Sanawdaky ýazgy bank geçirmesi däldir.')}</p>
      <p><strong>{pick('Назначения', 'Bellemeler')}.</strong> {pick('Права сотрудников. Выбирайте регион и категорию из подсказок; выдавайте только необходимые права.', 'Işgärleriň ygtyýarlary. Sebiti we kategoriýany saýlap, diňe zerur ygtyýarlary beriň.')}</p>
      <p>{pick('Скрытые дополнительные разделы можно открыть кнопкой «Дополнительные модули» в меню. Это настройка навигации, не обход прав.', 'Goşmaça bölümler menýudaky düwme bilen açylýar. Bu ygtyýarlary üýtgetmeýär.')}</p>
    </Panel>
  </OpPage>
}
