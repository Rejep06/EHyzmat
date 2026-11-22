import { useQuery } from '@tanstack/react-query'
import { AlertCircle } from 'lucide-react'
import { adminRequest, ApiError, apiErrorMessage } from '../api/http'
import type { components } from '../api/schema'
import { useLanguage, type Locale } from '../i18n'
import type { VerificationState } from './verification-api'
import './verification.css'

type PickLanguage = ReturnType<typeof useLanguage>['pick']

const states: Record<VerificationState, [string, string]> = {
  DRAFT: ['Черновик', 'Garalama'],
  SUBMITTED: ['На рассмотрении', 'Seredilmegine garaşýar'],
  UNDER_REVIEW: ['Проверяется', 'Barlanylýar'],
  NEEDS_INFORMATION: ['Нужно уточнение', 'Goşmaça maglumat gerek'],
  APPROVED: ['Одобрена', 'Tassyklandy'],
  REJECTED: ['Отклонена', 'Ret edildi'],
}

export function stateLabel(state: string | undefined, pick: PickLanguage) {
  const label = Object.hasOwn(states, state ?? '') ? states[state as VerificationState] : undefined
  return label ? pick(...label) : pick('Неизвестный статус', 'Näbelli ýagdaý')
}

export function kindLabel(kind: string, pick: PickLanguage) {
  if (kind === 'IDENTITY') return pick('Проверка личности', 'Şahsyýeti barlamak')
  if (kind === 'CATEGORY') return pick('Допуск к категории', 'Kategoriýa rugsady')
  return pick('Неизвестный вид проверки', 'Barlagyň görnüşi näbelli')
}

export function VerificationStatus({ state }: { state?: string }) {
  const { pick } = useLanguage()
  const variant = state && Object.hasOwn(states, state) ? state.toLowerCase() : 'unknown'
  return <span className={`verification-status verification-status-${variant}`}>{stateLabel(state, pick)}</span>
}

export function formatDate(value: string | null | undefined, locale: Locale) {
  if (!value || !Number.isFinite(Date.parse(value))) return '—'
  return new Intl.DateTimeFormat(locale === 'tk' ? 'tk-TM' : 'ru-RU', {
    dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Ashgabat',
  }).format(new Date(value))
}

export function ErrorNotice({ error, description }: { error?: unknown; description?: string }) {
  const { pick } = useLanguage()
  return (
    <div className="verification-notice verification-error" role="alert">
      <AlertCircle size={18} aria-hidden="true" />
      <div>
        <p>{description ?? apiErrorMessage(error, pick)}</p>
        {error instanceof ApiError && error.requestId && <small>{pick('ID запроса', 'Soragyň ID-si')}{' · '}{error.requestId}</small>}
      </div>
    </div>
  )
}

export function useScopeLabels() {
  const { locale } = useLanguage()
  const regions = useQuery({
    queryKey: ['public-verification-regions', locale],
    queryFn: ({ signal }) => adminRequest<components['schemas']['RegionPage']>('/api/v1/regions?limit=100', { signal })
      .then(({ data }) => data.results),
    staleTime: 300_000,
    retry: false,
  }).data ?? []
  const categories = useQuery({
    queryKey: ['public-verification-categories', locale],
    queryFn: ({ signal }) => adminRequest<components['schemas']['CategoryPage']>('/api/v1/categories?limit=100', { signal })
      .then(({ data }) => data.results),
    staleTime: 300_000,
    retry: false,
  }).data ?? []

  return {
    regions,
    categories,
    regionName: (id: string) => regions.find((region) => region.id === id)?.name ?? id,
    categoryName: (id: string) => categories.find((category) => category.id === id)?.name ?? id,
  }
}
