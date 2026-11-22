import { LaunchSummary } from '../launch/launch'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { ArrowUpRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { adminRequest } from '../api/http'
import type { components } from '../api/schema'
import { useEffectiveAccess } from '../auth/effective-access'
import { useLanguage } from '../i18n'
import { FetchStatus, localDate, OpPage, Panel, RefreshButton, useScopedRead } from './operations'

type AppConfig = components['schemas']['AppConfig']
type QueueSummary = components['schemas']['AdminQueueSummary']
type QueueKind = components['schemas']['AdminQueueCounterKindEnum']

export function useAdminConfig() {
  return useQuery({
    queryKey: ['public-config', 'admin'],
    staleTime: 300_000,
    retry: false,
    queryFn: async ({ signal }) => {
      const result = await adminRequest<AppConfig>('/api/v1/app-config?client_type=admin', { signal })
      return result.data
    },
  })
}

const queues = {
  executor_verification: ['/executors/verification', 'Проверка исполнителей', 'Hünärmenleri barlamak',
    'Заявки ожидают проверки или уже проверяются', 'Barlaga garaşýan ýa-da barlanýan arzalar'],
  complaints: ['/complaints', 'Открытые обращения', 'Açyk ýüz tutmalar',
    'Обращения, по которым ещё требуется решение', 'Entek karar talap edýän ýüz tutmalar'],
  orders: ['/orders', 'Активные заказы', 'Işjeň sargytlar',
    'Услуги, такси и доставка', 'Hyzmatlar, taksi we eltip bermek'],
  appointments: ['/appointments', 'Активные записи', 'Işjeň ýazgylar',
    'Подтверждённые записи и начатые визиты', 'Tassyklanan ýazgylar we başlanan saparlar'],
  category_proposals: ['/catalog/proposals', 'Предложения категорий', 'Kategoriýa teklipleri',
    'Предложения ожидают решения', 'Karara garaşýan teklipler'],
  jobs_vacancies: ['/jobs', 'Вакансии на модерации', 'Barlagdaky iş orunlary',
    'Объявления ожидают проверки', 'Barlaga garaşýan bildirişler'],
  jobs_reports: ['/jobs/reports', 'Жалобы на вакансии', 'Iş orunlary boýunça şikaýatlar',
    'Открытые жалобы на объявления', 'Bildirişler barada açyk şikaýatlar'],
  jobs_employers: ['/jobs/employers', 'Проверка работодателей', 'Iş berijileri barlamak',
    'Профили работодателей ожидают проверки', 'Barlaga garaşýan iş berijiler'],
} as const satisfies Record<QueueKind, readonly [string, string, string, string, string]>

export function DashboardPage() {
  const { pick, locale } = useLanguage()
  const { access, status, refresh } = useEffectiveAccess()
  const summary = useScopedRead<QueueSummary>(
    ['dashboard-queues', access?.access_revision],
    status === 'ready' ? '/api/v1/admin/operations/queues' : null,
  )
  const mismatch = !!summary.data && summary.data.data.access_revision !== access?.access_revision
  const data = !summary.isError && !mismatch ? summary.data?.data : undefined
  useEffect(() => {
    if (mismatch) refresh()
  }, [mismatch, refresh])
  const available = data?.queues.filter(queue => queue.count !== null)
  return (
    <OpPage title={pick('Обзор', 'Syn')}
      description={pick('Откройте очередь, чтобы увидеть записи и продолжить работу.',
        'Ýazgylary görmek we işi dowam etdirmek üçin nobaty açyň.')}>
      <LaunchSummary />
      <Panel>
        <header className="dashboard-queue-heading">
          <div>
            <h2>{pick('Рабочие очереди', 'Iş nobatlary')}</h2>
            {data && <p className="op-muted">{pick('Обновлено', 'Täzelendi')} {localDate(data.as_of, locale)}</p>}
          </div>
          {status === 'ready' && <RefreshButton disabled={summary.isFetching} onClick={() => void summary.refetch()} />}
        </header>
        {status === 'ready' && <FetchStatus pending={summary.isPending} error={summary.error}
          retry={() => void summary.refetch()} />}
        {available?.length === 0 && <p>{pick('Для вашей учётной записи рабочих очередей пока нет.',
          'Hasabyňyz üçin häzir iş nobaty ýok.')}</p>}
        {available && available.length > 0 && <div className="op-grid dashboard-queues">
          {available.map(queue => {
            const [path, ru, tk, hintRu, hintTk] = queues[queue.kind]
            return <Link className="op-card-link dashboard-queue" to={path} key={queue.kind}>
              <span className="dashboard-queue-title"><strong>{pick(ru, tk)}</strong><ArrowUpRight size={17} aria-hidden="true" /></span>
              <span className="dashboard-queue-count">{queue.count}</span>
              <span>{pick(hintRu, hintTk)}</span>
            </Link>
          })}
        </div>}
      </Panel>
    </OpPage>
  )
}
