import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { Link, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { ApiError } from '../api/http'
import type { components } from '../api/schema'
import { useEffectiveAccess } from '../auth/effective-access'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice, FetchStatus, localDate, OpPage, Panel, RefreshButton, useScopedRead } from '../shared/operations'
import { useAdminConfig } from '../shared/workspace-pages'
import { AccessWorkspace } from './AccessWorkspace'
import { AuditWorkspace } from './AuditWorkspace'
import { readProbe, type ProbePath } from './probes'
import './operations-workspace.css'

type Text = readonly [string, string]
type Flags = components['schemas']['PublicFeatureFlags']
type AdminOperations = components['schemas']['AdminOperations']

const statuses = {
  ready: ['Работает', 'Işleýär'],
  degraded: ['Требует проверки', 'Barlag gerek'],
  unknown: ['Состояние не проверено', 'Ýagdaý barlanmady'],
  test_only: ['Тестовый режим', 'Synag tertibi'],
  not_configured: ['Не подключено', 'Birikdirilmedik'],
} as const satisfies Record<components['schemas']['OperationsStatusEnum'], Text>

const integrations = {
  sms: ['SMS', 'SMS'],
  push: ['Push-уведомления', 'Push habarnamalary'],
  payments: ['Платежи', 'Tölegler'],
  insurance: ['Страхование', 'Ätiýaçlandyryş'],
  turn: ['Аудиозвонки и TURN', 'Sesli jaňlar we TURN'],
  routing: ['Маршруты', 'Ugrukdyrmak'],
  private_files: ['Защищённое хранилище', 'Goragly ammar'],
  scanner: ['Проверка файлов', 'Faýllary barlamak'],
} as const satisfies Record<components['schemas']['KeyEnum'], Text>

function useOperations(key: string) {
  const { can } = useEffectiveAccess()
  const allowed = can('admin.operations.read')
  const query = useScopedRead<AdminOperations>(['operations', key], allowed ? '/api/v1/admin/operations' : null)
  return { query, allowed, observation: query.isError ? undefined : query.data?.data }
}

function useProbe(path: ProbePath) {
  return useQuery({
    queryKey: ['public-operations-probe', path],
    queryFn: ({ signal }) => readProbe(path, signal),
    gcTime: 0,
    retry: false,
  })
}

function ProbeCard({ path, probe }: { path: ProbePath; probe: ReturnType<typeof useProbe> }) {
  const { pick, locale } = useLanguage()
  const ready = path === '/health/ready'
  const heading = ready ? pick('Готовность API', 'API-niň taýýarlygy') : pick('Доступность процесса API', 'API prosesiniň elýeterliligi')
  const note = ready
    ? pick('Проверяет PostgreSQL, необходимые миграции и Redis.', 'PostgreSQL, zerur migrasiýalary we Redis-i barlaýar.')
    : pick('Проверяет ответ процесса API.', 'API prosesiniň jogabyny barlaýar.')
  const observedAt = Math.max(probe.dataUpdatedAt, probe.errorUpdatedAt)
  return (
    <Panel title={heading}>
      <p className="op-muted">{note}</p>
      {probe.isFetching
        ? <p role="status">{pick('Проверяется…', 'Barlanýar…')}</p>
        : probe.isSuccess
          ? <p className="system-tag system-good" role="status">
            {ready ? pick('API готов', 'API taýýar') : pick('Процесс отвечает', 'Proses jogap berýär')} · HTTP {probe.data.status}
          </p>
          : <>
            <p className="system-tag system-bad" role="status">
              {probe.error instanceof ApiError && probe.error.status === 503
                ? pick('API не готов · HTTP 503', 'API taýýar däl · HTTP 503')
                : pick('Проверка не получена', 'Barlag netijesi alynmady')}
            </p>
            <ApiNotice error={probe.error} />
          </>}
      <dl className="op-facts system-probe-details">
        <div><dt>{pick('Проверено · Ашхабад', 'Barlandy · Aşgabat')}</dt>
          <dd>{observedAt ? localDate(new Date(observedAt).toISOString(), locale) : '—'}</dd></div>
        {probe.isSuccess && probe.data.requestId && <div><dt>{pick('ID запроса', 'Talabyň ID-si')}</dt><dd>{probe.data.requestId}</dd></div>}
      </dl>
    </Panel>
  )
}

function SystemStatus() {
  const { pick, locale } = useLanguage()
  const live = useProbe('/health/live')
  const ready = useProbe('/health/ready')
  const { query, allowed, observation } = useOperations('status')
  const seconds = observation?.outbox.oldest_age_seconds
  return (
    <>
      <div className="op-actions"><RefreshButton onClick={() => {
        void live.refetch()
        void ready.refetch()
        if (allowed) void query.refetch()
      }} disabled={live.isFetching || ready.isFetching || query.isFetching} /></div>
      <div className="op-grid system-probes">
        <ProbeCard path="/health/live" probe={live} />
        <ProbeCard path="/health/ready" probe={ready} />
      </div>
      <Panel title={pick('Фоновые задачи', 'Fon işleri')}>
        {allowed ? <FetchStatus pending={query.isPending} error={query.error} retry={() => void query.refetch()} /> :
          <p>{pick('Диагностика фоновых задач доступна дежурному администратору.',
            'Fon işlerini diňe nobatçy administrator barlap biler.')}</p>}
        {observation && <dl className="op-facts">
          <div><dt>{pick('Ожидают отправки · заказы и вакансии в вашей области', 'Sargytlar we iş orunlary boýunça iberilmegine garaşýan wakalar')}</dt><dd>{observation.outbox.pending}</dd></div>
          <div><dt>{pick('Старейшее событие ожидает', 'Iň köne waka garaşýar')}</dt><dd>{seconds == null ? '—' : seconds < 60
            ? pick('Меньше минуты', 'Bir minutdan az') : pick(`${Math.floor(seconds / 60)} мин`, `${Math.floor(seconds / 60)} min`)}</dd></div>
          <div><dt>{pick('Обработка событий', 'Wakalary işlemek')}</dt><dd>{observation.worker
            ? pick(statuses[observation.worker.status][0], statuses[observation.worker.status][1]) : pick('Вне вашей области доступа', 'Ygtyýaryňyzyň daşynda')}</dd></div>
          {observation.worker?.last_heartbeat_at && <div><dt>{pick('Последний сигнал', 'Soňky signal')}</dt><dd>{localDate(observation.worker.last_heartbeat_at, locale)}</dd></div>}
          <div><dt>{pick('Проверено · Ашхабад', 'Barlandy · Aşgabat')}</dt><dd>{localDate(observation.observed_at, locale)}</dd></div>
        </dl>}
        {observation?.incident_summary && <p>{observation.incident_summary}</p>}
        <p><Link to="/operations/runbooks#worker">{pick('Процедура проверки воркера', 'Işleýji prosesi barlamak tertibi')}</Link></p>
      </Panel>
    </>
  )
}

function Integrations() {
  const { pick, locale } = useLanguage()
  const { query, allowed, observation } = useOperations('integrations')
  return <Panel title={pick('Интеграции', 'Integrasiýalar')}>
    {allowed ? <FetchStatus pending={query.isPending} error={query.error} retry={() => void query.refetch()} /> :
      <p>{pick('Статусы интеграций доступны дежурному администратору.',
        'Integrasiýalaryň ýagdaýy nobatçy administratora elýeterli.')}</p>}
    {observation && (observation.integrations.length === 0
      ? <p>{pick('Статусы интеграций находятся вне вашей области доступа.', 'Integrasiýalaryň ýagdaýy ygtyýaryňyzyň daşynda.')}</p>
      : <dl className="system-integrations">{observation.integrations.map(item => <div key={item.key}>
        <dt>{pick(integrations[item.key][0], integrations[item.key][1])}</dt>
        <dd><strong>{pick(statuses[item.status][0], statuses[item.status][1])}</strong>
          {item.checked_at && <span>{localDate(item.checked_at, locale)}</span>}</dd>
      </div>)}</dl>)}
  </Panel>
}

const settings = [
  ['platform_subscription_sales_enabled', 'Продажа подписок', 'Abunalyk satuwy'],
  ['executor_paid_access_enforced', 'Платный Standard', 'Tölegli Standard'],
  ['client_pro_catalog_enabled', 'Каталог Client Pro', 'Client Pro katalogy'],
  ['executor_pro_catalog_enabled', 'Каталог Executor Pro', 'Executor Pro katalogy'],
  ['insurance_new_enrollment_enabled', 'Новое страховое оформление', 'Täze ätiýaçlandyryş'],
  ['job_paid_postings_enforced', 'Платные вакансии', 'Tölegli iş orunlary'],
  ['job_paid_promotions_enabled', 'Платное продвижение вакансий', 'Iş orunlaryny tölegli öňe sürmek'],
  ['appointment_booking_enabled', 'Запись на услуги', 'Hyzmata ýazylmak'],
] as const satisfies ReadonlyArray<readonly [keyof Flags, string, string]>

function Settings() {
  const { pick } = useLanguage()
  const { user } = useAuth()
  const config = useAdminConfig()
  const data = config.isError ? undefined : config.data
  return <Panel title={pick('Состояние настроек', 'Sazlamalaryň ýagdaýy')}>
    <FetchStatus pending={config.isPending} error={config.error} retry={() => void config.refetch()} />
    {data && <>
      <dl className="op-facts">
        <div><dt>{pick('Версия конфигурации', 'Sazlama wersiýasy')}</dt><dd>{data.config_version}</dd></div>
        <div><dt>{pick('Деловой часовой пояс', 'Iş wagt zolagy')}</dt><dd>{data.default_time_zone}</dd></div>
        {settings.map(([flag, ru, tk]) => <div key={flag}>
          <dt>{pick(ru, tk)}</dt>
          <dd>{data.feature_flags[flag] ? pick('Включено', 'Açyk') : pick('Выключено', 'Öçürilen')}</dd>
        </div>)}
      </dl>
      <p>{user?.roles.includes('SUPER_ADMIN')
        ? <Link to="/billing">{pick('Настройки владельца в разделе монетизации', 'Monetizasiýa bölüminde eýesiniň sazlamalary')}</Link>
        : pick('Изменение политики доступно владельцу с серверным правом.', 'Syýasaty üýtgetmek serwer ygtyýary bolan eýesine elýeterli.')}</p>
    </>}
  </Panel>
}

function Runbooks() {
  const { pick } = useLanguage()
  const { hash } = useLocation()
  useEffect(() => {
    if (['#unavailable', '#worker', '#provider'].includes(hash)) {
      document.getElementById(hash.slice(1))?.focus()
    }
  }, [hash])
  return <Panel title={pick('Операционные процедуры', 'Amallar tertibi')}>
    <section id="unavailable" tabIndex={-1}>
      <h3>{pick('API не готов', 'API taýýar däl')}</h3>
      <ol>
        <li>{pick('Зафиксируйте HTTP-статус, время и ID запроса со страницы проверки.', 'Barlag sahypasyndan HTTP ýagdaýyny, wagty we talap belgisini ýazyň.')}</li>
        <li>{pick('Передайте дежурному результат. Он проверит БД, миграции и Redis в закрытом контуре.', 'Netijäni nobatça iberiň. Ol ýapyk ulgamda maglumat binýadyny, migrasiýalary we Redis-i barlar.')}</li>
      </ol>
    </section>
    <section id="worker" tabIndex={-1}>
      <h3>{pick('Экспорт или доставка задерживается', 'Eksport ýa-da eltmek gijikýär')}</h3>
      <ol>
        <li>{pick('Сверьте текущее состояние задачи на её странице и сохраните ID запроса.', 'Işiň sahypasynda häzirki ýagdaýy barlaň we talap belgisini ýatda saklaň.')}</li>
        <li>{pick('Дежурный проверяет heartbeat воркера и возраст старейшего события через серверный runbook.', 'Nobatçy serwer görkezmesi arkaly işleýji prosesi we iň köne wakanyň ýaşyny barlaýar.')}</li>
      </ol>
    </section>
    <section id="provider" tabIndex={-1}>
      <h3>{pick('Подозрение на отказ интеграции', 'Integrasiýa näsazlygyna şübhe')}</h3>
      <p>{pick('Зафиксируйте наблюдаемое действие, среду и время. Проверка на тестовом устройстве и диагностика провайдера проводятся в разрешённом контуре.',
        'Görlen hereketi, gurşawy we wagty ýazyň. Synag enjamyndaky barlag we üpjün edijiniň anyklaýşy rugsatly ulgamda geçirilýär.')}</p>
    </section>
  </Panel>
}

const tabs = [
  ['', 'Доступность', 'Elýeterlilik'], ['integrations', 'Интеграции', 'Integrasiýalar'],
  ['settings', 'Настройки', 'Sazlamalar'], ['audit', 'Журнал действий', 'Hereketleriň žurnaly'],
  ['access', 'Мои права', 'Meniň ygtyýarlarym'],
  ['runbooks', 'Процедуры', 'Tertipler'],
] as const

export function OperationsWorkspace() {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const { can } = useEffectiveAccess()
  return <OpPage title={pick('Эксплуатация', 'Ulanmak')}>
    <nav aria-label={pick('Разделы эксплуатации', 'Ulanmak bölümleri')} className="op-actions system-nav">
      {tabs.filter(([path]) => path !== 'audit' || can('admin.audit.read')).map(([path, ru, tk]) => <NavLink key={path} to={path ? `/operations/${path}` : '/operations'}
        end={!path} className="button button-secondary">{pick(ru, tk)}</NavLink>)}
    </nav>
    <Routes key={scopeKey}>
      <Route index element={<SystemStatus />} />
      <Route path="integrations" element={<Integrations />} />
      <Route path="settings" element={<Settings />} />
      <Route path="audit" element={<AuditWorkspace />} />
      <Route path="access" element={<AccessWorkspace />} />
      <Route path="runbooks" element={<Runbooks />} />
      <Route path="*" element={<p role="alert">{pick('Раздел не найден.', 'Bölüm tapylmady.')}</p>} />
    </Routes>
  </OpPage>
}
