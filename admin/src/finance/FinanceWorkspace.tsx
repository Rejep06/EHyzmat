import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { NavLink, Navigate, useParams, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice, OpPage, queryPath, useScopedRead } from '../shared/operations'
import { FinanceCalculations } from './Calculations'
import { allowedTestFinance, finance, type Report } from './model'
import { FinanceReports } from './Reports'
import { FinanceRules } from './Rules'
import { FinanceAccruals, FinanceSettlements } from './Settlements'
import './finance.css'

const pages = {
  reports: ['Отчёт', 'Hasabat'],
  rules: ['Правила', 'Düzgünler'],
  calculations: ['Расчёты', 'Hasaplamalar'],
  accruals: ['Начисления', 'Hasaplanan sylaglar'],
  settlements: ['Внешние расчёты', 'Daşarky hasaplaşyklar'],
} as const

function FinancePanel() {
  const { pick } = useLanguage()
  const { user, scopeKey } = useAuth()
  const queryClient = useQueryClient()
  const route = useParams()['*'] || 'reports'
  const [params, setParams] = useSearchParams()
  const debug = allowedTestFinance()
  const synthetic = debug && params.get('synthetic') === 'true'
  const owner = user?.roles.includes('SUPER_ADMIN')
  const activeRoute = Object.hasOwn(pages, route)
  const [probeDates] = useState(() => {
    const now = Date.now()
    return { start_at: new Date(now - 86_400_000).toISOString(), end_at: new Date(now).toISOString() }
  })
  const testPath = synthetic && owner && route !== 'reports' ? queryPath(finance + '/reports', {
    ...probeDates, synthetic_only: 'true',
  }) : null
  const environment = useScopedRead<Report>(['finance-synthetic-authorization'], testPath, true)
  const testWrite = Boolean(testPath && !environment.isError && !environment.isFetching &&
    environment.data?.data.synthetic_only && environment.data.data.platform)

  useEffect(() => {
    function recheck() {
      if (document.visibilityState !== 'visible') return
      void queryClient.invalidateQueries({ predicate: ({ queryKey: [namespace, actor, key] }) =>
        namespace === 'admin-scope' && actor === scopeKey && typeof key === 'string' && key.startsWith('finance-') })
    }
    window.addEventListener('focus', recheck)
    document.addEventListener('visibilitychange', recheck)
    return () => {
      window.removeEventListener('focus', recheck)
      document.removeEventListener('visibilitychange', recheck)
    }
  }, [queryClient, scopeKey])

  if (!activeRoute) return <Navigate to="/finance/reports" replace />
  return (
    <OpPage title={pick('Финансы и вознаграждения', 'Maliýe we sylaglar')}
      description={pick('Поступления по подпискам, утверждённые правила распределения и подтверждённые внешние расчёты.',
        'Abuna boýunça girdejiler, tassyklanan paýlanyş düzgünleri we tassyklanan daşarky hasaplaşyklar.')}>
      <nav className="finance-tabs" aria-label={pick('Разделы финансов', 'Maliýe bölümleri')}>
        {Object.entries(pages).map(([path, [ru, tk]]) => (
          <NavLink key={path} end to={'/finance/' + path + (synthetic ? '?synthetic=true' : '')}
            aria-current={route === path ? 'page' : undefined}>{pick(ru, tk)}</NavLink>
        ))}
      </nav>
      {debug && (
        <label className="finance-test">
          <input type="checkbox" checked={synthetic} onChange={(event) => {
            setParams(event.target.checked ? { synthetic: 'true' } : {})
          }} />
          {pick('Синтетический контур', 'Synag gurşawy')}
        </label>
      )}
      {synthetic && <p className="finance-test" role="status">{pick('Тестовая среда. Отчёты и списки расчётов показывают синтетические записи.',
        'Synag gurşawy. Hasabatlar we hasaplama sanawlary synag ýazgylaryny görkezýär.')}</p>}
      {testPath && environment.isError && <ApiNotice error={environment.error} />}
      {testPath && environment.isFetching && <p role="status">{pick('Проверяем разрешение тестовой среды…', 'Synag gurşawynyň rugsady barlanylýar…')}</p>}
      {owner && route !== 'reports' && !testWrite && !environment.isFetching && (
        <p className="finance-muted">{pick('Режим чтения. Команды записи доступны в подтверждённом локальном синтетическом контуре.',
          'Okamak düzgüni. Ýazgy buýruklary tassyklanan ýerli synag gurşawynda elýeterli.')}</p>
      )}
      {route === 'reports' && <FinanceReports synthetic={synthetic} />}
      {route === 'rules' && <FinanceRules testWrite={testWrite} />}
      {route === 'calculations' && <FinanceCalculations synthetic={synthetic} testWrite={testWrite} />}
      {route === 'accruals' && <FinanceAccruals synthetic={synthetic} testWrite={testWrite} />}
      {route === 'settlements' && <FinanceSettlements synthetic={synthetic} />}
    </OpPage>
  )
}

export function FinanceWorkspace() {
  const { scopeKey } = useAuth()
  return <FinancePanel key={scopeKey} />
}
