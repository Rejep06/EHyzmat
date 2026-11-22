import { ReferenceInput } from '../shared/ReferenceInput'
import { useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import type { components } from '../api/schema'
import { useLanguage } from '../i18n'
import { catalogApi, useCatalogCommand, useCatalogRead, type Availability, type AvailabilityInput } from './catalog-api'
import { CatalogField, CatalogPageStatus, CatalogPanel, CommandNotice, InvalidFields, useCatalogForm, uuid } from './catalog-ui'

const scopeSchema = z.object({ category_id: uuid, region_id: uuid, city_id: uuid.nullable() })
type Scope = z.output<typeof scopeSchema>

function AvailabilityState({ scope }: { scope: Scope }) {
  const { pick } = useLanguage()
  const command = useCatalogCommand(`category:${scope.category_id}:availability:${scope.region_id}:${scope.city_id ?? 'region'}`)
  const queryParams = new URLSearchParams({ region_id: scope.region_id })
  if (scope.city_id) queryParams.set('city_id', scope.city_id)
  const path = catalogApi.category(scope.category_id) + '/availability'
  const query = useCatalogRead<Availability>(`${path}?${queryParams}`)
  const available = !query.isError && !query.isFetching && query.isFetchedAfterMount ? query.data?.data : undefined
  const etag = query.data?.headers.get('ETag') ?? null
  function setAvailability(enabled: boolean) {
    if (!etag || !available) return
    const body: AvailabilityInput = { region_id: scope.region_id, city_id: scope.city_id, is_enabled: enabled }
    void command.execute({ path, method: 'PUT', etag, body })
  }
  return (
    <div className="catalog-stack">
      <CommandNotice command={command} />
      <CatalogPageStatus query={query} hasRows={!!available} />
      {available && (
        <>
          <p role="status">{available.is_enabled === null
            ? pick('Для этой территории отдельная настройка отсутствует.', 'Bu sebit üçin aýratyn sazlama ýok.')
            : available.is_enabled
              ? pick('Для этой территории категория разрешена настройкой.', 'Bu sebit üçin kategoriýa sazlamada rugsat edilen.')
              : pick('Для этой территории категория отключена настройкой.', 'Bu sebit üçin kategoriýa sazlamada öçürilen.')}</p>
          <p className="verification-muted">{pick('Фактический приём новых заказов также зависит от запуска территории и публикации категории.', 'Täze sargytlary kabul etmek sebitiň işe goýberilmegine we kategoriýanyň çap edilmegine hem bagly.')}</p>
          <div className="catalog-actions">
            <button className="button button-primary" type="button" disabled={!etag || command.busy || command.unknown || available.is_enabled === true}
              onClick={() => setAvailability(true)}>{pick('Разрешить в территории', 'Sebitde rugsat bermek')}</button>
            <button className="button button-secondary" type="button" disabled={!etag || command.busy || command.unknown || available.is_enabled === false}
              onClick={() => setAvailability(false)}>{pick('Отключить в территории', 'Sebitde öçürmek')}</button>
          </div>
        </>
      )}
    </div>
  )
}

export function CategoryAvailability({ categoryId }: { categoryId?: string }) {
  const { pick } = useLanguage()
  const [search, setSearch] = useSearchParams()
  const values = {
    category_id: categoryId ?? search.get('category_id') ?? '',
    region_id: search.get('region_id') ?? '',
    city_id: search.get('city_id') ?? null,
  }
  const scope = scopeSchema.safeParse(values)
  const regions = useCatalogRead<components['schemas']['RegionPage']>('/api/v1/regions?limit=100', true)
  const categories = useCatalogRead<components['schemas']['CategoryPage']>(categoryId ? null : '/api/v1/categories?limit=100', true)
  const cities = useCatalogRead<components['schemas']['CityPage']>(uuid.safeParse(values.region_id).success
    ? `/api/v1/cities?limit=100&region_id=${encodeURIComponent(values.region_id)}` : null, true)
  const form = useCatalogForm(scopeSchema, (input) => {
    const next = new URLSearchParams(search)
    if (!categoryId) next.set('category_id', input.category_id)
    next.set('region_id', input.region_id)
    if (input.city_id) next.set('city_id', input.city_id)
    else next.delete('city_id')
    setSearch(next)
  }, (data) => ({ ...Object.fromEntries(data), category_id: categoryId ?? data.get('category_id'), city_id: data.get('city_id') || null }))

  return (
    <CatalogPanel title={pick('Доступность категории по территории', 'Kategoriýanyň sebitdäki elýeterliligi')}>
      <form className="catalog-form" onSubmit={form.onSubmit} key={`${values.category_id}:${values.region_id}:${values.city_id}`}>
        <div className="catalog-fields">
          {!categoryId && <CatalogField label={pick('ID категории', 'Kategoriýanyň ID-si')}>
            <ReferenceInput kind="categories" name="category_id" list="availability-categories" required defaultValue={values.category_id} aria-invalid={form.invalidFields.includes('category_id')} />
            <datalist id="availability-categories">{categories.data?.data.results.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</datalist>
          </CatalogField>}
          <CatalogField label={pick('ID региона', 'Sebitiň ID-si')}>
            <ReferenceInput kind="regions" name="region_id" list="availability-regions" required defaultValue={values.region_id} aria-invalid={form.invalidFields.includes('region_id')} />
            <datalist id="availability-regions">{regions.data?.data.results.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</datalist>
          </CatalogField>
          <CatalogField label={pick('ID города', 'Şäheriň ID-si')}>
            <ReferenceInput kind="cities" name="city_id" list="availability-cities" defaultValue={values.city_id ?? ''} aria-invalid={form.invalidFields.includes('city_id')} />
            <datalist id="availability-cities">{cities.data?.data.results.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</datalist>
            <small>{pick('Пустое поле выбирает настройку всего региона.', 'Boş meýdan tutuş sebitiň sazlamasyny saýlaýar.')}</small>
          </CatalogField>
        </div>
        <InvalidFields count={form.invalidFields.length} />
        <div className="catalog-actions">
          <button className="button button-primary" type="submit">{pick('Прочитать настройку', 'Sazlamany okamak')}</button>
        </div>
      </form>
      {scope.success && <AvailabilityState key={`${scope.data.category_id}:${scope.data.region_id}:${scope.data.city_id}`} scope={scope.data} />}
    </CatalogPanel>
  )
}
