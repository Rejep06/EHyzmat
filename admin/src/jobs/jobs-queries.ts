import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { z } from 'zod'
import { adminRequest } from '../api/http'
import { useAuth } from '../auth/session'
import type { components } from '../api/schema'

export const jobsApi = '/api/v1/admin/jobs'
export const jobsPath = '/jobs'
export const uuid = z.uuid()
export type Vacancy = components['schemas']['JobVacancyReviewCard']
export type VacancyDetail = components['schemas']['JobVacancyReviewDetail']
export type VacancyRevision = components['schemas']['JobVacancyRevisionReviewCard']
export type Employer = components['schemas']['JobEmployerReviewCard']
export type Report = components['schemas']['JobVacancyReportCard']
export type ReportDetail = components['schemas']['JobVacancyReportReviewCard']
export type History = components['schemas']['JobModerationHistoryItem']
export type Receipt = components['schemas']['JobCommandReceipt']
export type JobPage<T> = { results: T[]; next_cursor: string | null }

export function useJobList<T>(endpoint: string, params: URLSearchParams, enabled = true) {
  const { scopeKey } = useAuth()
  const queryString = params.toString()
  const query = useQuery({
    queryKey: ['jobs-list', scopeKey, endpoint, queryString],
    queryFn: ({ signal }) => adminRequest<JobPage<T>>(
      `${jobsApi}${endpoint}?${queryString}`, { signal },
    ).then(({ data }) => data),
    enabled,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnMount: 'always',
  })
  useJobFocusRefresh(query.refetch, enabled)
  return query
}

export function useJobFocusRefresh(refresh: () => Promise<unknown>, enabled = true) {
  useEffect(() => {
    if (!enabled) return
    function revalidate() {
      if (document.visibilityState === 'visible') void refresh()
    }
    window.addEventListener('focus', revalidate)
    document.addEventListener('visibilitychange', revalidate)
    return () => {
      window.removeEventListener('focus', revalidate)
      document.removeEventListener('visibilitychange', revalidate)
    }
  }, [refresh, enabled])
}

export const vacancyStatuses = ['DRAFT', 'PENDING_REVIEW', 'PUBLISHED', 'PAUSED', 'REJECTED', 'CLOSED', 'EXPIRED'] as const satisfies readonly Vacancy['status'][]
export const employerStatuses = ['DRAFT', 'PENDING_REVIEW', 'NEEDS_INFORMATION', 'VERIFIED', 'REJECTED', 'SUSPENDED'] as const satisfies readonly Employer['status'][]
export const reportStatuses = ['OPEN', 'UPHELD', 'DISMISSED'] as const satisfies readonly Report['status'][]
export const reportCategories = ['FRAUD', 'PAYMENT_DEMAND', 'DISCRIMINATION', 'SPAM', 'FAKE_COMPANY', 'OTHER'] as const satisfies readonly Report['category'][]
export const reviewStates = ['PENDING', 'NEEDS_INFORMATION', 'APPROVED', 'REJECTED', 'SUPERSEDED'] as const satisfies readonly NonNullable<Vacancy['review_state']>[]

export type EmployerDecision = components['schemas']['EmployerReviewInputRequest']
export type VacancyDecision = components['schemas']['VacancyReviewInputRequest']
export type ReportDecision = components['schemas']['VacancyReportDecisionInputRequest']
export type VacancyIntervention = components['schemas']['VacancyInterventionInputRequest']
export type JobDecision = (EmployerDecision | VacancyDecision | ReportDecision | VacancyIntervention)['decision']

export function vacancyInterventions(item: Pick<VacancyDetail, 'available_interventions'>) {
  return item.available_interventions.filter((action) => action === 'PAUSE' || action === 'CLOSE')
}

export function employerDecisions(status: Employer['status']): readonly EmployerDecision['decision'][] {
  switch (status) {
    case 'PENDING_REVIEW': return ['VERIFY', 'NEEDS_INFORMATION', 'REJECT']
    case 'VERIFIED': return ['SUSPEND']
    case 'SUSPENDED': return ['VERIFY']
    default: return []
  }
}

export function vacancyDecisions(item: Pick<Vacancy, 'status' | 'review_state'>): readonly VacancyDecision['decision'][] {
  return item.status === 'PENDING_REVIEW' && item.review_state === 'PENDING'
    ? ['PUBLISH', 'NEEDS_INFORMATION', 'REJECT']
    : []
}

export function reportDecisions(status: ReportDetail['status']): readonly ReportDecision['decision'][] {
  return status === 'OPEN' ? ['UPHOLD', 'DISMISS'] : []
}
