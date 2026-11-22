import { useState, type FormEvent, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { useLanguage } from '../i18n'
import { Panel, queryPath, useScopedRead } from '../shared/operations'
import { useScopeLabels } from '../users/verification-presentation'
import {
  appointmentApis, appointmentRange, ashgabatInput, localAppointmentTime,
  type AppointmentPage, type Branch, type Provider, type Resource, type Service,
} from './appointment-model'

export type FieldName = 'branch_id' | 'provider_id' | 'service_id' | 'resource_id' | 'region_id' | 'category_id'
type FieldSpec = { name: FieldName; required?: boolean }

const fieldLabels: Record<FieldName, [string, string]> = {
  branch_id: ['Филиал', 'Şahamça'],
  provider_id: ['Поставщик', 'Üpjün ediji'],
  service_id: ['Услуга', 'Hyzmat'],
  resource_id: ['Мастер или ресурс', 'Ussa ýa-da resurs'],
  region_id: ['Регион', 'Sebit'],
  category_id: ['Категория', 'Kategoriýa'],
}
type NamedOption = { id: string; name: string }

function useAppointmentOptions<T>(kind: 'branches' | 'providers' | 'resources' | 'services', enabled: boolean, branchId?: string) {
  const query = useScopedRead<AppointmentPage<T>>(['appointment-filter-options', kind],
    enabled ? queryPath(appointmentApis[kind], { branch_id: branchId, limit: 50 }) : null)
  return query.isError ? [] : query.data?.data.results ?? []
}

export function useAppointmentNames(fields: readonly FieldSpec[], branchId?: string): Record<FieldName, NamedOption[]> {
  const has = (name: FieldName) => fields.some(field => field.name === name)
  const { regions, categories } = useScopeLabels()
  const branches = useAppointmentOptions<Branch>('branches', has('branch_id'))
  const providers = useAppointmentOptions<Provider>('providers', has('provider_id'))
  const resources = useAppointmentOptions<Resource>('resources', has('resource_id'), branchId)
  const services = useAppointmentOptions<Service>('services', has('service_id'), branchId)
  return {
    branch_id: branches,
    provider_id: providers.map(row => ({ id: row.id, name: row.display_name })),
    service_id: services,
    resource_id: resources.map(row => ({ id: row.id, name: row.display_name })),
    region_id: regions,
    category_id: categories,
  }
}

export const scopeFields = [{ name: 'region_id' }, { name: 'category_id' }] as const satisfies readonly FieldSpec[]
export const inventoryFields = [...scopeFields, { name: 'branch_id' }, { name: 'service_id' }] as const satisfies readonly FieldSpec[]

export function committedFilters(search: URLSearchParams, fields: readonly string[]) {
  return Object.fromEntries(fields.map((field) => [field, search.get(field) ?? undefined]))
}

type Props = { fields: readonly FieldSpec[]; time?: boolean; calendar?: boolean; extra?: ReactNode; names?: Record<FieldName, NamedOption[]> }

export function AppointmentFilters(props: Props) {
  const [search] = useSearchParams()
  const values = new URLSearchParams(search)
  values.delete('cursor')
  return <AppointmentFilterForm key={values.toString()} {...props} />
}

function AppointmentFilterForm({ fields, time = false, calendar = false, extra, names }: Props) {
  const { pick } = useLanguage()
  const [search, setSearch] = useSearchParams()
  const fallbacks = useAppointmentNames(names ? [] : fields, search.get('branch_id') ?? undefined)
  const options = names ?? fallbacks
  const [invalid, setInvalid] = useState(false)
  const [mode, setMode] = useState(search.get('state') === 'AVAILABLE' ? 'AVAILABLE' : 'BOOKING')

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const result = new URLSearchParams()
    for (const field of fields) {
      const entered = String(data.get(field.name) ?? '').trim()
      const matching = options[field.name].filter(option => option.name.toLocaleLowerCase() === entered.toLocaleLowerCase())
      const value = matching.length === 1 ? matching[0]!.id : entered
      if (value && !z.uuid().safeParse(value).success) {
        setInvalid(true)
        return
      }
      if (value) result.set(field.name, value)
    }
    for (const field of ['status', 'state']) {
      const value = data.get(field)
      if (value) result.set(field, String(value))
    }
    const startInput = String(data.get('starts_at') ?? '')
    const endInput = String(data.get('ends_at') ?? '')
    const start = startInput ? localAppointmentTime(startInput) : null
    const end = endInput ? localAppointmentTime(endInput) : null
    if ((startInput && !start) || (endInput && !end) || (start && end && !appointmentRange(start, end))) {
      setInvalid(true)
      return
    }
    if (start) result.set('starts_at', start)
    if (end) result.set('ends_at', end)
    setInvalid(false)
    setSearch(result)
  }

  return <Panel title={pick('Фильтры', 'Süzgüçler')}>
    <form className="op-form appointment-filters" onSubmit={apply}>
      {fields.map(({ name, required }) => <div key={name}>
        <label htmlFor={'appointment-filter-' + name}>
          {pick(fieldLabels[name][0], fieldLabels[name][1])}
          <input id={'appointment-filter-' + name} name={name} defaultValue={search.get(name) ?? ''}
            list={'appointment-options-' + name} placeholder={pick('Название или ID', 'Ady ýa-da ID')}
            required={required || (calendar && mode === 'AVAILABLE' && (name === 'service_id' || name === 'resource_id'))} />
        </label>
        <datalist id={'appointment-options-' + name}>
          {options[name].map(option => <option key={option.id} value={option.id} label={option.name} />)}
        </datalist>
      </div>)}
      {calendar && <label htmlFor="appointment-filter-state">{pick('Вид календаря', 'Senenamanyň görnüşi')}
        <select id="appointment-filter-state" name="state" value={mode} onChange={(event) => setMode(event.target.value === 'AVAILABLE' ? 'AVAILABLE' : 'BOOKING')}>
          <option value="BOOKING">{pick('Брони', 'Bellikler')}</option>
          <option value="AVAILABLE">{pick('Свободные интервалы', 'Boş wagt aralyklary')}</option>
        </select>
      </label>}
      {time && <>
        <label htmlFor="appointment-filter-start">{pick('Начало окна · Ашхабад', 'Aralygyň başy · Aşgabat')}
          <input id="appointment-filter-start" name="starts_at" type="datetime-local" required={calendar} defaultValue={ashgabatInput(search.get('starts_at') ?? '')} />
        </label>
        <label htmlFor="appointment-filter-end">{pick('Конец окна · Ашхабад', 'Aralygyň soňy · Aşgabat')}
          <input id="appointment-filter-end" name="ends_at" type="datetime-local" required={calendar} defaultValue={ashgabatInput(search.get('ends_at') ?? '')} />
        </label>
      </>}
      {extra}
      {invalid && <p role="alert" className="appointment-filter-error">{pick(
        'Выберите запись из списка или проверьте ID. Период должен быть не длиннее 31 дня.',
        'UUID-ni we wagty barlaň. Aralyk 31 günden köp bolmaly däl.',
      )}</p>}
      <div className="op-actions"><button type="submit" className="button button-primary">{pick('Применить', 'Ulan')}</button>
        <button type="button" className="button button-secondary" onClick={() => setSearch({})}>{pick('Сбросить', 'Arassala')}</button></div>
    </form>
  </Panel>
}
