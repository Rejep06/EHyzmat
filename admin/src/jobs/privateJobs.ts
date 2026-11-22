import { z } from 'zod'
import type { components, operations } from '../api/schema'

export const applicationStatuses = [
  'SUBMITTED', 'VIEWED', 'SHORTLISTED', 'INTERVIEW', 'REJECTED', 'WITHDRAWN', 'HIRED',
] as const satisfies readonly components['schemas']['JobApplicationStatusEnum'][]

export type JobAccessPurpose = components['schemas']['AccessPurposeRequest']

export const applicationPurposes = [
  'CASE_REVIEW', 'APPEAL_REVIEW', 'SAFETY_REVIEW', 'COMPLIANCE_REVIEW',
] as const satisfies readonly JobAccessPurpose['purpose'][]

type ApplicationFilters = NonNullable<operations['queryAdminJobApplications']['parameters']['query']>
export type ApplicationPage = operations['queryAdminJobApplications']['responses'][200]['content']['application/json']
export type ApplicationResume = operations['readAdminJobApplicationResume']['responses'][200]['content']['application/json']
export type ExportInput = operations['requestAdminJobApplicationsExport']['requestBody']['content']['application/json']
export type ExportReceipt = operations['requestAdminJobApplicationsExport']['responses'][202]['content']['application/json']
export type ExportSnapshot = operations['getAdminJobApplicationsExport']['responses'][200]['content']['application/json']

export const applicationPath = '/api/v1/admin/jobs/applications'
export const applicationQueryPath = `${applicationPath}/query` as const
export const exportPath = `${applicationPath}/export` as const
export const reasonSchema = z.string().trim().min(1).max(500)
export const uuidSchema = z.uuid()
const optionalUuid = z.union([uuidSchema, z.literal('')])
const optionalStatus = z.union([z.enum(applicationStatuses), z.literal('')])

export const jobAccessForm = z.object({
  purpose: z.enum(applicationPurposes),
  reason: reasonSchema,
})

export const applicationsForm = jobAccessForm.extend({
  region_id: optionalUuid,
  vacancy_id: optionalUuid,
  status: optionalStatus,
})

export function resumePath(applicationId: string) {
  return `${applicationPath}/${uuidSchema.parse(applicationId)}/resume`
}

export function parseApplicationFilters(params: URLSearchParams): ApplicationFilters {
  const region = uuidSchema.safeParse(params.get('region_id'))
  const vacancy = uuidSchema.safeParse(params.get('vacancy_id'))
  const status = z.enum(applicationStatuses).safeParse(params.get('status'))
  const cursor = params.get('cursor')
  return {
    region_id: region.success ? region.data : undefined,
    vacancy_id: vacancy.success ? vacancy.data : undefined,
    status: status.success ? status.data : undefined,
    cursor: cursor || undefined,
  }
}

export function serializeApplicationFilters(filters: ApplicationFilters) {
  const params = new URLSearchParams()
  if (filters.region_id) params.set('region_id', filters.region_id)
  if (filters.vacancy_id) params.set('vacancy_id', filters.vacancy_id)
  if (filters.status) params.set('status', filters.status)
  if (filters.cursor) params.set('cursor', filters.cursor)
  return params
}

const ashgabatInput = z.iso.datetime({ local: true, precision: -1 })
const maxExportDuration = 31 * 24 * 60 * 60 * 1000

export const exportForm = z.object({
  region_id: uuidSchema,
  created_from: ashgabatInput,
  created_before: ashgabatInput,
  reason: reasonSchema,
}).superRefine(({ created_from, created_before }, context) => {
  const start = Date.parse(`${created_from}:00+05:00`)
  const end = Date.parse(`${created_before}:00+05:00`)
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start || end - start > maxExportDuration) {
    context.addIssue({ code: 'custom', message: 'invalid-range', path: ['created_before'] })
  }
}).transform(({ created_from, created_before, ...fields }): ExportInput => ({
  ...fields,
  created_from: new Date(`${created_from}:00+05:00`).toISOString(),
  created_before: new Date(`${created_before}:00+05:00`).toISOString(),
}))

type Pick = (russian: string, turkmen: string) => string

export function applicationPurposeLabel(purpose: JobAccessPurpose['purpose'], pick: Pick) {
  switch (purpose) {
    case 'CASE_REVIEW': return pick('Рассмотрение дела', 'Işe seretmek')
    case 'APPEAL_REVIEW': return pick('Рассмотрение жалобы на решение', 'Karara şikaýata seretmek')
    case 'SAFETY_REVIEW': return pick('Проверка безопасности', 'Howpsuzlygy barlamak')
    case 'COMPLIANCE_REVIEW': return pick('Проверка соблюдения правил', 'Düzgünleriň berjaý edilişini barlamak')
  }
}

export function applicationStatusLabel(status: string, pick: Pick) {
  switch (status) {
    case 'SUBMITTED': return pick('Подан', 'Iberildi')
    case 'VIEWED': return pick('Просмотрен', 'Görüldi')
    case 'SHORTLISTED': return pick('В шорт-листе', 'Gysga sanawda')
    case 'INTERVIEW': return pick('Собеседование', 'Söhbetdeşlik')
    case 'REJECTED': return pick('Отклонён', 'Ret edildi')
    case 'WITHDRAWN': return pick('Отозван', 'Yzyna alyndy')
    case 'HIRED': return pick('Отмечен наём', 'Işe kabul edildi diýlip bellendi')
    default: return pick('Неизвестный статус', 'Näbelli ýagdaý')
  }
}

export function exportStatusLabel(status: string, pick: Pick) {
  switch (status) {
    case 'PENDING': return pick('В очереди на подготовку', 'Taýýarlyk nobatynda')
    case 'READY': return pick('Готов к скачиванию', 'Ýükläp almaga taýýar')
    case 'DENIED': return pick('Доступ отклонён', 'Elýeterlilik ret edildi')
    case 'TOO_LARGE': return pick('Больше 500 строк. Сократите период.', '500 setirden köp. Döwri gysgaldyň.')
    default: return pick('Неизвестный статус', 'Näbelli ýagdaý')
  }
}
