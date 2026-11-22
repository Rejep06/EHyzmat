import { useQuery } from '@tanstack/react-query'
import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import { adminRequest } from '../api/http'
import type { components } from '../api/schema'
import { useAuth } from '../auth/session'
import { useEffectiveAccess } from '../auth/effective-access'
import { useLanguage } from '../i18n'
import { FetchStatus, OpPage } from '../shared/operations'
import { InsuranceClaimRoute, InsuranceClaims } from './InsuranceClaims'
import { InsuranceRegisters } from './InsuranceRegisters'
import { insuranceRoute, useInsuranceWrites } from './contract'
import './insurance.css'

export function InsuranceWorkspace() {
  const { scopeKey } = useAuth()
  return <Workspace key={scopeKey} />
}

function Workspace() {
  const { pick } = useLanguage()
  const { user } = useAuth()
  const { access } = useEffectiveAccess()
  const administrativeRole = user?.roles.some(role => role === 'SUPER_ADMIN' || role === 'INSURANCE_OPERATOR') ?? false
  const permitted = (action: string) => access?.rules.some(rule =>
    (rule.role === 'SUPER_ADMIN' || rule.role === 'INSURANCE_OPERATOR') && rule.actions.includes(action),
  ) ?? false
  const administrator = access?.rules.some(rule =>
    rule.role === 'SUPER_ADMIN' && rule.region_id === null && rule.category_id === null && rule.actions.includes('insurance.configure'),
  ) ?? false
  const config = useQuery({
    queryKey: ['public-config', 'admin'],
    queryFn: ({ signal }) => adminRequest<components['schemas']['AppConfig']>(
      '/api/v1/app-config?client_type=admin', { signal },
    ).then(({ data }) => data),
    staleTime: 300_000,
    retry: false,
  })
  const testEnvironment = __HYZMAT_LOCAL_TEST_UPSTREAM__ && config.data?.features.mobile_otp === true
  const writes = useInsuranceWrites() && testEnvironment && administrativeRole
  const tabs = [
    ['claims', pick('Заявления и апелляции', 'Arzalar we şikaýatlar')],
    ['partners', pick('Партнёры', 'Hyzmatdaşlar')],
    ['products', pick('Программы', 'Maksatnamalar')],
    ['policies', pick('Полисы', 'Polisler')],
    ['coverage', pick('Покрытие заказа', 'Sargydyň goragy')],
  ]
  const enroll = config.data?.feature_flags.insurance_new_enrollment_enabled
  return (
    <OpPage title={pick('Страховая защита', 'Ätiýaçlandyryş goragy')} description={enroll === false ? pick(
      'Оформление новых полисов выключено. Документально подтверждённые записи доступны в пределах ваших прав.',
      'Täze polisleri bermek öçürildi. Resminama bilen tassyklanan ýazgylar ygtyýaryňyzyň çäginde elýeterli.',
    ) : enroll === true ? pick(
      'Сервер сообщил, что флаг оформления включён. Защиту конкретного случая подтверждают отдельные документы.',
      'Serwer resmileşdiriş sazlamasynyň açykdygyny habar berdi. Belli bir wakanyň goragyny aýratyn resminamalar tassyklaýar.',
    ) : pick('Состояние нового оформления не подтверждено.', 'Täze resmileşdirişiň ýagdaýy tassyklanmady.')}>
      <FetchStatus pending={config.isPending} error={config.error} retry={() => void config.refetch()} />
      {testEnvironment && <div className="op-notice op-blocked" role="status">
        <strong>{pick('Изолированный тестовый режим', 'Aýratyn synag tertibi')}</strong>
        {writes && <span>{pick(
          'Используйте только синтетические документы. Записи фиксируют результаты проверки на тестовом стенде.',
          'Diňe synag resminamalaryny ulanyň. Ýazgylar synag gurşawyndaky barlagyň netijelerini görkezýär.',
        )}</span>}
      </div>}
      <nav className="insurance-tabs" aria-label={pick('Разделы страховой защиты', 'Ätiýaçlandyryş goragynyň bölümleri')}>
        {tabs.map(([path, name]) => <NavLink key={path} to={`${insuranceRoute}/${path}`}>{name}</NavLink>)}
      </nav>
      <Routes>
        <Route index element={<Navigate to={`${insuranceRoute}/claims`} replace />} />
        <Route path="claims" element={<InsuranceClaims administrativeRole={administrativeRole} />} />
        <Route path="claims/:claimId" element={<InsuranceClaimRoute writes={writes} administrativeRole={administrativeRole} />} />
        <Route path="partners" element={<InsuranceRegisters key="partners" section="partners" writes={writes} administrator={administrator} />} />
        <Route path="products" element={<InsuranceRegisters key="products" section="products" writes={writes} administrator={administrator} />} />
        <Route path="policies" element={<InsuranceRegisters key="policies" section="policies" writes={writes && permitted('insurance.cases.manage')} administrator={administrator} />} />
        <Route path="coverage" element={<InsuranceRegisters key="coverage" section="coverage" writes={writes && permitted('insurance.cases.manage')} administrator={administrator} />} />
        <Route path="*" element={<Navigate to={`${insuranceRoute}/claims`} replace />} />
      </Routes>
    </OpPage>
  )
}
