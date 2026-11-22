import { SubscriptionGuide } from '../launch/SubscriptionGuide'
import { NavLink, Route, Routes } from 'react-router-dom'
import { useEffectiveAccess } from '../auth/effective-access'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { OpPage } from '../shared/operations'
import { BillingAccessHistory } from './history'
import { BillingGrants, BillingGrantView } from './grants'
import { BillingJobs, BillingOverview } from './overview'
import { BillingPlans, BillingPlanView } from './plans'
import { BillingPolicies, BillingPolicyView } from './policies'

export function BillingRoutes() {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const { can } = useEffectiveAccess()
  return (
    <OpPage title={pick('Подписки и доступ', 'Agzalyk we elýeterlilik')}
      description={pick('Действующие условия бесплатного запуска, версии тарифов и административные права доступа.',
        'Mugt işe goýbermegiň hereket edýän şertleri, nyrh wersiýalary we dolandyryş elýeterlilik hukuklary.')}>
      <SubscriptionGuide />
      <nav className="op-actions billing-tabs" aria-label={pick('Подразделы подписок', 'Agzalyk bölümleri')}>
        <NavLink to="/billing" end>{pick('Режим запуска', 'Işe goýberiş tertibi')}</NavLink>
        <NavLink to="/billing/plans">{pick('Тарифы', 'Nyrhlar')}</NavLink>
        <NavLink to="/billing/policies">{pick('Политики', 'Düzgünler')}</NavLink>
        <NavLink to="/billing/grants">{pick('Ручной доступ', 'El bilen ygtyýar')}</NavLink>
        {can('billing.history.read') && <NavLink to="/billing/history">{pick('История доступа', 'Elýeterlilik taryhy')}</NavLink>}
        <NavLink to="/billing/jobs">{pick('Монетизация вакансий', 'Iş orunlarynyň monetizasiýasy')}</NavLink>
      </nav>
      <Routes key={scopeKey}>
        <Route index element={<BillingOverview />} />
        <Route path="plans" element={<BillingPlans />} />
        <Route path="plans/new" element={<BillingPlanView />} />
        <Route path="plans/:id" element={<BillingPlanView />} />
        <Route path="policies" element={<BillingPolicies />} />
        <Route path="policies/new" element={<BillingPolicyView />} />
        <Route path="policies/:id" element={<BillingPolicyView />} />
        <Route path="grants" element={<BillingGrants />} />
        <Route path="grants/new" element={<BillingGrantView />} />
        <Route path="grants/:id" element={<BillingGrantView />} />
        <Route path="history" element={<BillingAccessHistory />} />
        <Route path="jobs" element={<BillingJobs />} />
        <Route path="*" element={<p role="alert">{pick('Раздел подписок не найден.', 'Agzalyk bölümi tapylmady.')}</p>} />
      </Routes>
    </OpPage>
  )
}
