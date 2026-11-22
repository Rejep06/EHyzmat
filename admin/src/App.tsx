import { lazy, Suspense, useState } from 'react'
import { Activity, ArrowUpRight, Banknote, BriefcaseBusiness, CalendarDays, ClipboardCheck, CreditCard, Globe2, LayoutDashboard, ListTree,
  LogOut, MapPinned, Menu, MessageSquareWarning, Package, Scale, Shield, ShieldCheck, Star, UsersRound, WalletCards, Wrench } from 'lucide-react'
import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { ApiError, apiErrorMessage } from './api/http'
import { LoginPage, SessionUnavailable } from './auth/LoginPage'
import { EffectiveAccessProvider, useEffectiveAccess } from './auth/effective-access'
import { AuthProvider, useAuth } from './auth/session'
import { useLanguage, type Locale } from './i18n'
import { DashboardPage } from './shared/workspace-pages'

const LaunchPage = lazy(() => import('./launch/launch').then(m => ({ default: m.LaunchPage })))
const ManualSmsPage = lazy(() => import('./launch/ManualSmsPage').then(m => ({ default: m.ManualSmsPage })))
const GeoPage = lazy(() => import('./geo/GeoWorkspace').then(m => ({ default: m.GeoWorkspace })))

const VerificationList = lazy(() => import('./users/verification').then(module => ({ default: module.VerificationList })))
const VerificationCase = lazy(() => import('./users/verification').then(module => ({ default: module.VerificationCase })))
const OrdersWorkspace = lazy(() => import('./orders/OrdersWorkspace').then(module => ({ default: module.OrdersWorkspace })))
const AppointmentsWorkspace = lazy(() => import('./appointments/AppointmentsWorkspace').then(module => ({ default: module.AppointmentsWorkspace })))
const PeopleWorkspace = lazy(() => import('./people/PeopleWorkspace').then(module => ({ default: module.PeopleWorkspace })))
const CatalogRoutes = lazy(() => import('./catalog/CatalogRoutes').then(module => ({ default: module.CatalogRoutes })))
const TerritoryPage = lazy(() => import('./territory/territory').then(module => ({ default: module.TerritoryPage })))
const GrantsPage = lazy(() => import('./territory/territory').then(module => ({ default: module.GrantsPage })))
const JobsWorkspace = lazy(() => import('./jobs/JobsWorkspace').then(module => ({ default: module.JobsWorkspace })))
const ComplaintsPage = lazy(() => import('./complaints/ComplaintsPage').then(module => ({ default: module.ComplaintsPage })))
const ComplaintPage = lazy(() => import('./complaints/ComplaintsPage').then(module => ({ default: module.ComplaintPage })))
const RestrictionsPage = lazy(() => import('./safety/SafetyWorkspace').then(module => ({ default: module.RestrictionsPage })))
const IssueRestrictionPage = lazy(() => import('./safety/SafetyWorkspace').then(module => ({ default: module.IssueRestrictionPage })))
const RestrictionPage = lazy(() => import('./safety/SafetyWorkspace').then(module => ({ default: module.RestrictionPage })))
const RestrictionAppealsPage = lazy(() => import('./safety/SafetyWorkspace').then(module => ({ default: module.RestrictionAppealsPage })))
const RestrictionAppealPage = lazy(() => import('./safety/SafetyWorkspace').then(module => ({ default: module.RestrictionAppealPage })))
const ReviewsPage = lazy(() => import('./safety/SafetyWorkspace').then(module => ({ default: module.ReviewsPage })))
const RemedialPage = lazy(() => import('./safety/SafetyWorkspace').then(module => ({ default: module.RemedialPage })))
const PaymentsRoutes = lazy(() => import('./payments/PaymentsRoutes').then(module => ({ default: module.PaymentsRoutes })))
const InsuranceWorkspace = lazy(() => import('./insurance/InsuranceWorkspace').then(module => ({ default: module.InsuranceWorkspace })))
const BillingRoutes = lazy(() => import('./billing/BillingRoutes').then(module => ({ default: module.BillingRoutes })))
const FinanceWorkspace = lazy(() => import('./finance/FinanceWorkspace').then(module => ({ default: module.FinanceWorkspace })))
const OperationsWorkspace = lazy(() => import('./operations/OperationsWorkspace').then(module => ({ default: module.OperationsWorkspace })))

const roles: Record<string, [string, string]> = {
  SUPER_ADMIN: ['Владелец', 'Eýe'],
  REGIONAL_MANAGER: ['Управляющий регионом', 'Sebit dolandyryjysy'],
  CATEGORY_MANAGER: ['Управляющий категорией', 'Kategoriýa dolandyryjysy'],
  SUPPORT: ['Поддержка', 'Goldaw'],
  MODERATOR: ['Модератор', 'Moderator'],
  FINANCE_VIEWER: ['Просмотр финансов', 'Maliýe maglumatlaryny görmek'],
  INSURANCE_OPERATOR: ['Оператор страхования', 'Ätiýaçlandyryş operatory'],
}

const groups = [
  ['work', 'Ежедневная работа', 'Gündelik işler'],
  ['management', 'Управление', 'Dolandyryş'],
  ['administration', 'Финансы и система', 'Maliýe we ulgam'],
] as const

type MenuItem = {
  path: string
  icon: typeof LayoutDashboard
  labels: readonly [string, string]
  group: typeof groups[number][0] | 'home'
  actions?: readonly string[]
  advanced?: boolean
}

const menu: readonly MenuItem[] = [
  { path: '/launch', icon: Activity, group: 'home', labels: ['Запуск и настройки', 'Işe goýberiş we sazlamalar'] },
  { path: '/sms', icon: MessageSquareWarning, group: 'work', labels: ['SMS-коды входа', 'Giriş SMS kodlary'], actions: ['auth.otp.manual_handoff'] },
  { path: '/map', icon: MapPinned, group: 'management', labels: ['Карта и адреса', 'Karta we salgylar'], actions: ['geo.territories.manage'] },
  { path: '/', icon: LayoutDashboard, group: 'home', labels: ['Обзор', 'Syn'] },
  { path: '/executors/verification', icon: ClipboardCheck, group: 'work', labels: ['Проверка исполнителей', 'Hünärmenleri barlamak'], actions: ['executor.verify.review', 'executor.identity.review'] },
  { path: '/complaints', icon: MessageSquareWarning, group: 'work', labels: ['Обращения', 'Ýüz tutmalar'], actions: ['complaints.review'] },
  { path: '/orders', icon: Package, group: 'work', labels: ['Заказы', 'Sargytlar'], actions: ['orders.admin.read'] },
  { path: '/appointments', icon: CalendarDays, group: 'work', labels: ['Салоны и запись', 'Salonlar we ýazylmak'], actions: ['appointments.admin.read'] },
  { path: '/people', icon: UsersRound, group: 'management', labels: ['Пользователи и исполнители', 'Ulanyjylar we hünärmenler'], actions: ['admin.users.read', 'admin.executors.read'] },
  { path: '/catalog', icon: ListTree, group: 'management', labels: ['Каталог', 'Katalog'], actions: ['catalog.categories.manage', 'catalog.proposals.review'] },
  { path: '/territories', icon: MapPinned, group: 'management', labels: ['Территории', 'Sebitler'], actions: ['geo.territories.manage', 'catalog.categories.manage'] },
  { path: '/jobs', icon: BriefcaseBusiness, group: 'management', labels: ['Вакансии', 'Iş orunlary'], actions: ['jobs.vacancies.moderate', 'jobs.applications.read', 'jobs.applications.export'] },
  { path: '/restrictions', icon: Shield, group: 'management', labels: ['Ограничения', 'Çäklendirmeler'], actions: ['access.restrictions.manage'] },
  { path: '/restriction-appeals', icon: Scale, group: 'management', labels: ['Апелляции', 'Şikaýatlar'], actions: ['access.restriction_appeals.review'] },
  { path: '/reviews', icon: Star, group: 'management', labels: ['Отзывы', 'Teswirler'], actions: ['reviews.moderate'] },
  { path: '/remedial', advanced: true, icon: Wrench, group: 'management', labels: ['Исправительные визиты', 'Düzediş saparlary'], actions: ['complaints.review'] },
  { path: '/payments', icon: CreditCard, group: 'administration', labels: ['Платежи', 'Tölegler'], actions: ['payments.transactions.read'] },
  { path: '/insurance', advanced: true, icon: ShieldCheck, group: 'administration', labels: ['Страхование', 'Ätiýaçlandyryş'], actions: ['insurance.configure', 'insurance.cases.read', 'insurance.cases.manage', 'insurance.records.read'] },
  { path: '/finance', advanced: true, icon: Banknote, group: 'administration', labels: ['Финансы', 'Maliýe'], actions: ['finance.reports.read', 'rewards.accruals.read', 'rewards.rules.manage', 'rewards.settlements.manage'] },
  { path: '/billing', icon: WalletCards, group: 'administration', labels: ['Подписки и бесплатный режим', 'Agzalyk we mugt tertip'], actions: ['billing.configure', 'billing.grants.manage', 'billing.history.read'] },
  { path: '/staff/grants', icon: UsersRound, group: 'administration', labels: ['Назначения', 'Bellemeler'], actions: ['access.grants.manage'] },
  { path: '/operations', icon: Activity, group: 'administration', labels: ['Эксплуатация', 'Ulanmak'] },
]

function MenuLink({ item: { path, icon: Icon, labels }, close }: { item: MenuItem; close: () => void }) {
  const { pick } = useLanguage()
  return <NavLink to={path} end={path === '/'} className="site-nav-link" onClick={close}>
    <Icon size={18} strokeWidth={1.8} aria-hidden="true" />{pick(...labels)}
  </NavLink>
}

function Brand() {
  return (
    <span className="brand">
      <img width="36" height="36" src="/favicon.svg" alt="" />
      <span>Hyzmat <small>Admin</small></span>
    </span>
  )
}

function LanguageSelect() {
  const { locale, setLocale, pick } = useLanguage()
  return (
    <label className="language-select">
      <Globe2 size={16} aria-hidden="true" />
      <select aria-label={pick('Язык интерфейса', 'Interfeýsiň dili')} value={locale}
        onChange={event => setLocale(event.target.value as Locale)}>
        <option value="ru">Русский</option>
        <option value="tk">Türkmençe</option>
      </select>
    </label>
  )
}

function BusyPage() {
  const { pick } = useLanguage()
  return <p className="page-busy" role="status">{pick('Проверяем сессию…', 'Sessiýa barlanýar…')}</p>
}

function SignIn() {
  const { status } = useAuth()
  const { pick } = useLanguage()
  const location = useLocation()
  if (status === 'loading') return <BusyPage />
  if (status === 'authenticated') {
    const requested: unknown = location.state?.from
    const target = typeof requested === 'string' && requested.startsWith('/') &&
      !requested.startsWith('//') && !requested.includes('\\') &&
      menu.some(({ path }) => requested === path || requested.startsWith(path + '?') ||
        (path !== '/' && requested.startsWith(path + '/'))) ? requested : '/'
    return <Navigate replace to={target} />
  }
  return (
    <div className="signin">
      <aside className="signin-identity">
        <Brand />
        <section className="signin-intro">
          <ShieldCheck size={26} strokeWidth={1.6} aria-hidden="true" />
          <h2>{pick('Панель управления Hyzmat', 'Hyzmat dolandyryş paneli')}</h2>
          <p>{pick('Рабочие очереди каталога, модерации и поддержки.',
            'Katalog, moderator we goldaw toparlarynyň iş nobatlary.')}</p>
        </section>
      </aside>
      <main className="signin-main">
        <div className="signin-top"><LanguageSelect /></div>
        <div className="signin-card">
          {status === 'unavailable' ? <SessionUnavailable /> : <LoginPage />}
        </div>
      </main>
    </div>
  )
}

function RequireSession() {
  const { status } = useAuth()
  const location = useLocation()
  if (status === 'loading') return <BusyPage />
  if (status !== 'authenticated') {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  }
  return <Outlet />
}

function Shell() {
  const { user, logout, scopeKey } = useAuth()
  const { can, status, refresh } = useEffectiveAccess()
  const { pathname } = useLocation()
  const { pick } = useLanguage()
  const [navOpen, setNavOpen] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const [loggingOut, setLoggingOut] = useState(false)
  const [logoutError, setLogoutError] = useState<{ error: unknown } | null>(null)
  const closeMenu = () => setNavOpen(false)
  const visible = menu.filter(item => !item.actions || item.actions.some(can))
  const destination = menu.find(({ path }) => pathname === path || (path !== '/' && pathname.startsWith(path + '/')))
  const needsAccess = !!destination?.actions
  const denied = needsAccess && status === 'ready' && !destination.actions?.some(can)

  const roleNames = user?.roles.map(role => {
    const labels = Object.hasOwn(roles, role) ? roles[role] : undefined
    return labels ? pick(...labels) : role
  }).join(' · ')

  async function signOut() {
    setLoggingOut(true)
    setLogoutError(null)
    try {
      await logout()
    } catch (error) {
      setLogoutError({ error })
    } finally {
      setLoggingOut(false)
    }
  }

  return (
    <div className="workspace">
      <a className="skip-link" href="#main-content">{pick('К содержимому', 'Mazmuna geç')}</a>
      <aside className="sidebar">
        <Link to="/" className="brand-link" aria-label="Hyzmat Admin"><Brand /></Link>
        <button className="mobile-menu-button" type="button" aria-controls="workspace-nav" aria-expanded={navOpen}
          onClick={() => setNavOpen(open => !open)}>
          <Menu size={18} aria-hidden="true" />{pick('Разделы', 'Bölümler')}
        </button>
        <nav id="workspace-nav" data-open={navOpen} aria-label={pick('Разделы', 'Bölümler')}>
          {visible.filter(item => item.group === 'home').map(item => <MenuLink key={item.path} item={item} close={closeMenu} />)}
          {groups.map(([id, ru, tk]) => {
            const items = visible.filter(item => item.group === id && (advanced || !item.advanced))
            return items.length > 0 && <div className="nav-group" key={id}>
              <h2>{pick(ru, tk)}</h2>
              {items.map(item => <MenuLink key={item.path} item={item} close={closeMenu} />)}
            </div>
          })}
          <button type="button" className="nav-more" aria-expanded={advanced} onClick={() => setAdvanced(v => !v)}>{pick('Дополнительные модули', 'Goşmaça modullar')}</button>
        </nav>
      </aside>
      <header className="workspace-top">
        <span className="workspace-role">{roleNames || pick('Сотрудник', 'Işgär')}</span>
        <div className="workspace-controls">
          <LanguageSelect />
          <button type="button" className="exit-button" disabled={loggingOut} onClick={() => void signOut()}>
            <LogOut size={17} aria-hidden="true" />
            {pick('Выйти', 'Çykmak')}
          </button>
        </div>
      </header>
      <main id="main-content" className="workspace-main" tabIndex={-1}>
        {logoutError && (
          <p className="workspace-alert" role="alert">
            {pick('Не удалось завершить сессию.', 'Sessiýany tamamlamak başartmady.')} {apiErrorMessage(logoutError.error, pick)}
            {logoutError.error instanceof ApiError && logoutError.error.requestId && (
              <small className="request-id">{pick('Код запроса', 'Talabyň kody')} {logoutError.error.requestId}</small>
            )}
          </p>
        )}
        {status === 'loading' && <p role="status">{pick('Проверяем права доступа…', 'Ygtyýarlar barlanýar…')}</p>}
        {status === 'unavailable' && <div className="workspace-alert" role="alert">
          <p>{pick('Не удалось проверить права. Попробуйте ещё раз.', 'Ygtyýarlar barlanmady. Gaýtadan synanyşyň.')}</p>
          <button type="button" className="button button-secondary" onClick={refresh}>{pick('Проверить снова', 'Gaýtadan barlamak')}</button>
        </div>}
        {denied && <section className="unknown-page">
          <h1>{pick('Нет доступа к разделу', 'Bölüme rugsat ýok')}</h1>
          <p>{pick('Если этот раздел нужен для работы, обратитесь к администратору с правом назначать доступ.',
            'Bu bölüm iş üçin gerek bolsa, ygtyýar belleýän administratoryňyza ýüz tutuň.')}</p>
          <Link to="/">{pick('Вернуться к обзору', 'Syna dolanmak')}</Link>
        </section>}
        {!denied && (!needsAccess || status === 'ready') &&
          <Suspense key={scopeKey} fallback={<p role="status">{pick('Загрузка раздела…', 'Bölüm ýüklenýär…')}</p>}><Outlet /></Suspense>}
      </main>
    </div>
  )
}

function AuthorizedShell() {
  const { user } = useAuth()
  return <EffectiveAccessProvider key={user?.id}><Shell /></EffectiveAccessProvider>
}

function UnknownPage() {
  const { pick } = useLanguage()
  return (
    <section className="unknown-page">
      <h1>{pick('Страница не найдена', 'Sahypa tapylmady')}</h1>
      <Link to="/">
        {pick('Вернуться к обзору', 'Syna dolanmak')} <ArrowUpRight size={16} aria-hidden="true" />
      </Link>
    </section>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<SignIn />} />
          <Route element={<RequireSession />}>
            <Route element={<AuthorizedShell />}>
              <Route index element={<DashboardPage />} />
              <Route path="launch" element={<LaunchPage />} />
              <Route path="sms" element={<ManualSmsPage />} />
              <Route path="map" element={<GeoPage />} />
              <Route path="executors/verification" element={<VerificationList />} />
              <Route path="executors/verification/:verificationId" element={<VerificationCase />} />
              <Route path="catalog/*" element={<CatalogRoutes />} />
              <Route path="territories/*" element={<TerritoryPage />} />
              <Route path="staff/grants" element={<GrantsPage />} />
              <Route path="orders/*" element={<OrdersWorkspace />} />
              <Route path="appointments/*" element={<AppointmentsWorkspace />} />
              <Route path="people/*" element={<PeopleWorkspace />} />
              <Route path="jobs/*" element={<JobsWorkspace />} />
              <Route path="complaints" element={<ComplaintsPage />} />
              <Route path="complaints/:complaintId" element={<ComplaintPage />} />
              <Route path="restrictions" element={<RestrictionsPage />} />
              <Route path="restrictions/new" element={<IssueRestrictionPage />} />
              <Route path="restrictions/:id" element={<RestrictionPage />} />
              <Route path="restriction-appeals" element={<RestrictionAppealsPage />} />
              <Route path="restriction-appeals/:id" element={<RestrictionAppealPage />} />
              <Route path="reviews" element={<ReviewsPage />} />
              <Route path="remedial" element={<RemedialPage />} />
              <Route path="billing/*" element={<BillingRoutes />} />
              <Route path="payments/*" element={<PaymentsRoutes />} />
              <Route path="insurance/*" element={<InsuranceWorkspace />} />
              <Route path="finance/*" element={<FinanceWorkspace />} />
              <Route path="operations/*" element={<OperationsWorkspace />} />
              <Route path="*" element={<UnknownPage />} />
            </Route>
          </Route>
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  )
}
