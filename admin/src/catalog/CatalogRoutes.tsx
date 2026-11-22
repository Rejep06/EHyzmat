import { Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { useEffectiveAccess } from '../auth/effective-access'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { CategoryAvailability } from './availability'
import { CategoryList, CategoryView, GroupList, GroupView } from './entities'
import { ProposalList, ProposalView } from './proposals'
import { TaxiPricingPage } from './taxi-pricing'
import './catalog.css'

export function CatalogRoutes() {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const { can } = useEffectiveAccess()
  const canManage = can('catalog.categories.manage')
  const canReview = can('catalog.proposals.review')
  const denied = <p role="status">{pick('У вашей учётной записи нет доступа к этому разделу.',
    'Hasabyňyzda bu bölüme rugsat ýok.')}</p>
  return (
    <section className="verification-page catalog-page">
      <h1>{pick('Каталог', 'Katalog')}</h1>
      <nav className="catalog-tabs" aria-label={pick('Разделы каталога', 'Katalogyň bölümleri')}>
        {canManage && <>
          <NavLink to="/catalog/categories">{pick('Категории', 'Kategoriýalar')}</NavLink>
          <NavLink to="/catalog/groups">{pick('Группы', 'Toparlar')}</NavLink>
          <NavLink to="/catalog/taxi-pricing">{pick('Такси: цены', 'Taksi: bahalar')}</NavLink>
          <NavLink to="/catalog/availability">{pick('Доступность', 'Elýeterlilik')}</NavLink>
        </>}
        {canReview && <NavLink to="/catalog/proposals">{pick('Предложения', 'Teklipler')}</NavLink>}
      </nav>
      <Routes key={scopeKey}>
        <Route index element={<Navigate to={canManage ? "categories" : "proposals"} replace />} />
        <Route path="categories" element={canManage ? <CategoryList /> : denied} />
        <Route path="categories/new" element={canManage ? <CategoryView /> : denied} />
        <Route path="categories/:id" element={canManage ? <CategoryView /> : denied} />
        <Route path="groups" element={canManage ? <GroupList /> : denied} />
        <Route path="groups/new" element={canManage ? <GroupView /> : denied} />
        <Route path="groups/:id" element={canManage ? <GroupView /> : denied} />
        <Route path="taxi-pricing" element={canManage ? <TaxiPricingPage /> : denied} />
        <Route path="availability" element={canManage ? <CategoryAvailability /> : denied} />
        <Route path="proposals" element={canReview ? <ProposalList /> : denied} />
        <Route path="proposals/:id" element={canReview ? <ProposalView /> : denied} />
        <Route path="*" element={<p role="alert">{pick('Раздел каталога не найден.', 'Katalog bölümi tapylmady.')}</p>} />
      </Routes>
    </section>
  )
}
