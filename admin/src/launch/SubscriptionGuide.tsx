import { Link } from 'react-router-dom'
import { useLanguage } from '../i18n'
import { Panel } from '../shared/operations'
import { useLaunchConfig } from './launch'

export function SubscriptionGuide() {
  const { pick } = useLanguage()
  const config = useLaunchConfig()
  return <Panel title={pick('Как включить подписки', 'Agzalygy nädip açmaly')}>
    <p><strong>{config.data?.subscription_mode === 'free' ? pick('Сейчас обязательная подписка отключена.', 'Häzir hökmany agzalyk öçük.') : config.data?.subscription_mode === 'paid' ? pick('Платный доступ действует.', 'Tölegli ygtyýar hereket edýär.') : pick('Читаем режим сервера…', 'Serweriň tertibi okalýar…')}</strong> {pick('Бесплатный режим платформы не делает поездки и услуги бесплатными: их цену согласуют клиент и исполнитель.', 'Platformanyň mugt tertibi sapary mugt etmeýär: bahany müşderi we ýerine ýetiriji ylalaşýar.')}</p>
    <div className="launch-cards">
      <Link to="/billing/plans" className="launch-card"><strong>{pick('1. Подготовьте тариф', '1. Nyrhy taýýarlaň')}</strong><span>{pick('Standard исполнителя: цена и срок. Сохранение тарифа само по себе не включает оплату.', 'Baha we möhlet. Nyrhy saklamak tölegi awtomatik açmaýar.')}</span></Link>
      <Link to="/launch" className="launch-card"><strong>{pick('2. Подключите оплату', '2. Tölegi birikdiriň')}</strong><span>{config.data?.online_payments_available ? pick('Канал настроен; нужна приёмка платежа и возврата.', 'Kanal sazlanan; töleg we yzyna gaýtarmak barlanmaly.') : pick('Провайдер пока не подключён. Оплаченный доступ не включаем, чтобы не заблокировать исполнителей.', 'Üpjin ediji birikdirilmedik. Ýerine ýetirijileri petiklemezlik üçin tölegli ygtyýary açmaýarys.')}</span></Link>
      <Link to="/billing/policies/new" className="launch-card"><strong>{pick('3. Включите по плану', '3. Meýilnama boýunça açyň')}</strong><span>{pick('Создайте политику → посмотрите влияние → назначьте дату. Сервер проверит тариф, оплату и переходный период.', 'Düzgün dörediň → täsirini görüň → senäni belläň.')}</span></Link>
    </div>
    <p>{pick('Для бесплатного старта ничего включать не нужно. Вернуть бесплатный режим можно ниже на вкладке «Режим запуска». Ручной доступ — это отдельное бесплатное разрешение человеку, не подтверждение оплаты.', 'Mugt başlangyç üçin hiç zat açmak gerek däl. Mugt tertibe şu sahypada dolanyp bolýar. El bilen ygtyýar töleg tassyklamasy däldir.')}</p>
  </Panel>
}
