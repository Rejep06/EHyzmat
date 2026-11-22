import { useQuery } from '@tanstack/react-query'
import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import { useLanguage } from '../i18n'
import { adminRequest } from '../api/http'
import { useAuth } from '../auth/session'
import { useEffectiveAccess } from '../auth/effective-access'
import type { components } from '../api/schema'
import { JobsModeration } from './JobsModeration'
import { JobsApplications } from './JobsApplications'
import { JobsExports } from './JobsExports'
import './jobs.css'

function JobsPolicy() {
  const { pick } = useLanguage()
  const config = useQuery({
    queryKey: ['public-config', 'admin'],
    queryFn: ({ signal }) => adminRequest<components['schemas']['AppConfig']>(
      '/api/v1/app-config?client_type=admin', { signal },
    ).then(({ data }) => data),
    staleTime: 300_000,
    retry: false,
  })
  const flags = config.data?.feature_flags
  if (!flags) return config.isError ? (
    <p className="jobs-policy">{pick('Режим публикаций не подтверждён.', 'Bildiriş tertibi tassyklanmady.')}</p>
  ) : null
  const board = flags.job_board_enabled
    ? pick('Доска доступна', 'Bildiriş tagtasy elýeterli')
    : pick('Доска выключена', 'Bildiriş tagtasy öçürilen')
  const postings = flags.job_new_postings_enabled
    ? pick('Приём новых публикаций включён', 'Täze bildirişler kabul edilýär')
    : pick('Приём новых публикаций выключен', 'Täze bildirişler kabul edilmeýär')
  const paid = flags.job_paid_postings_enforced
    ? pick('Сервер требует оплату публикаций', 'Serwer çap etmek üçin töleg talap edýär')
    : pick('Платное размещение выключено', 'Tölegli çap etmek öçürilen')
  const promotions = flags.job_paid_promotions_enabled
    ? pick('Платное продвижение включено', 'Tölegli mahabat işleýär')
    : pick('Платное продвижение выключено', 'Tölegli mahabat öçürilen')
  return <p className="jobs-policy">{[board, postings, paid, promotions].join(' · ')}</p>
}

export function JobsWorkspace() {
  const { scopeKey } = useAuth()
  return <Workspace key={scopeKey} />
}

function Workspace() {
  const { pick } = useLanguage()
  const { access, status } = useEffectiveAccess()
  const allowed = (action: string) => access?.rules.some(rule => rule.category_id === null && rule.actions.includes(action)) ?? false
  const moderate = allowed('jobs.vacancies.moderate')
  const applications = allowed('jobs.applications.read')
  const exports = allowed('jobs.applications.export')
  const denied = <p role="status">{pick('Этот раздел недоступен по вашим полномочиям.', 'Bu bölüm siziň ygtyýaryňyz boýunça elýeterli däl.')}</p>
  const tabs = [
    ['vacancies', pick('Вакансии', 'Iş orunlary'), moderate],
    ['employers', pick('Работодатели', 'Iş berijiler'), moderate],
    ['reports', pick('Жалобы на вакансии', 'Iş orunlary barada şikaýatlar'), moderate],
    ['applications', pick('Отклики', 'Ýüz tutmalar'), applications],
    ['exports', pick('Экспорт откликов', 'Ýüz tutmalaryň eksporty'), exports],
  ] as const
  const visible = tabs.filter((tab) => tab[2])
  const start = visible[0]?.[0]
  if (status === 'loading') return <p role="status">{pick('Проверяем права…', 'Ygtyýarlyklar barlanýar…')}</p>
  return (
    <section className="jobs-workspace">
      <header className="jobs-heading">
        <h1>{pick('Вакансии', 'Iş orunlary')}</h1>
        <JobsPolicy />
      </header>
      <nav className="jobs-tabs" aria-label={pick('Разделы вакансий', 'Iş orunlarynyň bölümleri')}>
        {visible.map(([path, label]) => <NavLink key={path} to={`/jobs/${path}`}>{label}</NavLink>)}
      </nav>
      <Routes>
        <Route index element={start ? <Navigate to={`/jobs/${start}`} replace /> : denied} />
        <Route path="vacancies" element={moderate ? <JobsModeration key="vacancies" kind="vacancies" /> : denied} />
        <Route path="employers" element={moderate ? <JobsModeration key="employers" kind="employers" /> : denied} />
        <Route path="reports" element={moderate ? <JobsModeration key="reports" kind="reports" /> : denied} />
        <Route path="applications" element={applications ? <JobsApplications /> : denied} />
        <Route path="exports" element={<JobsExports />} />
        <Route path="*" element={start ? <Navigate to={`/jobs/${start}`} replace /> : denied} />
      </Routes>
    </section>
  )
}
