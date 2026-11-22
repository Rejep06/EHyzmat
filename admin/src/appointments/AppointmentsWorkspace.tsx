import { NavLink, Route, Routes } from 'react-router-dom'
import { useLanguage } from '../i18n'
import { OpPage } from '../shared/operations'
import { BookingPage, RevisionsPage } from './appointment-booking'
import { BookingsPage, BranchesPage, CalendarPage, ProviderPage, ProvidersPage, ResourcesPage, ServicesPage } from './appointment-lists'
import './appointments.css'

const pages = [
  ['', 'Записи', 'Ýazgylar'],
  ['calendar', 'Календарь', 'Senenama'],
  ['providers', 'Поставщики', 'Üpjün edijiler'],
  ['branches', 'Филиалы', 'Şahamçalar'],
  ['resources', 'Мастера и ресурсы', 'Ussalar we resurslar'],
  ['services', 'Услуги', 'Hyzmatlar'],
] as const

export function AppointmentsWorkspace() {
  const { pick } = useLanguage()
  return <div className="op-stack">
    <nav className="op-actions appointment-tabs" aria-label={pick('Разделы услуг по записи', 'Ýazgy hyzmatlarynyň bölümleri')}>
      {pages.map(([page, ru, tk]) => <NavLink end={!page} key={page} to={'/appointments' + (page ? '/' + page : '')}>
        {pick(ru, tk)}
      </NavLink>)}
    </nav>
    <Routes>
      <Route index element={<BookingsPage />} />
      <Route path="calendar" element={<CalendarPage />} />
      <Route path="providers" element={<ProvidersPage />} />
      <Route path="providers/:providerId" element={<ProviderPage />} />
      <Route path="branches" element={<BranchesPage />} />
      <Route path="resources" element={<ResourcesPage />} />
      <Route path="services" element={<ServicesPage />} />
      <Route path="bookings/:bookingId" element={<BookingPage />} />
      <Route path="bookings/:bookingId/revisions" element={<RevisionsPage />} />
      <Route path="*" element={<OpPage title={pick('Страница услуг по записи не найдена', 'Ýazgy hyzmatynyň sahypasy tapylmady')}><p>{pick('Выберите раздел услуг по записи.', 'Ýazgy hyzmatlarynyň bölümini saýlaň.')}</p></OpPage>} />
    </Routes>
  </div>
}
