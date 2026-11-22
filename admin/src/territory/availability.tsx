import { ReferenceInput } from '../shared/ReferenceInput'
import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { readTerritoryAvailability } from './api'
import { TerritoryNotice } from './ui'

const scopeShape = z.object({
  category_id: z.uuid(),
  region_id: z.uuid(),
  city_id: z.union([z.uuid(), z.literal('')]),
})

type AvailabilityInput = z.infer<typeof scopeShape>

function ScopeForm({ defaults, onSubmit }: { defaults: AvailabilityInput; onSubmit: (fields: AvailabilityInput) => void }) {
  const { pick } = useLanguage()
  const { register, handleSubmit, formState: { errors } } = useForm<AvailabilityInput>({ resolver: zodResolver(scopeShape), defaultValues: defaults })
  return (
    <form className="territory-fields" onSubmit={handleSubmit(onSubmit)}>
      <label className="field">{pick('UUID категории', 'Kategoriýanyň UUID-si')}
        <ReferenceInput kind="categories" {...register('category_id')} aria-invalid={Boolean(errors.category_id)} required />
      </label>
      <label className="field">{pick('UUID региона', 'Sebitiň UUID-si')}
        <ReferenceInput kind="regions" {...register('region_id')} aria-invalid={Boolean(errors.region_id)} required />
      </label>
      <label className="field">{pick('UUID города', 'Şäheriň UUID-si')}
        <ReferenceInput kind="cities" {...register('city_id')} aria-invalid={Boolean(errors.city_id)} />
      </label>
      {Object.keys(errors).length > 0 && <p role="alert">{pick('Проверьте UUID региона, категории и города.', 'Sebitiň, kategoriýanyň we şäheriň UUID-ni barlaň.')}</p>}
      <button type="submit" className="button button-secondary">{pick('Проверить доступность', 'Elýeterliligi barla')}</button>
    </form>
  )
}

export function TerritoryAvailability() {
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const [search, setSearch] = useSearchParams()
  const initial = {
    category_id: search.get('category_id') ?? '',
    region_id: search.get('region_id') ?? '',
    city_id: search.get('city_id') ?? '',
  }
  const selected = scopeShape.safeParse(initial).data
  const query = useQuery({
    queryKey: ['territory-availability', scopeKey, selected],
    enabled: Boolean(selected),
    queryFn: ({ signal }) => readTerritoryAvailability(selected!.category_id, selected!, signal),
    gcTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
  })
  const result = !query.isFetching && !query.isError && query.isFetchedAfterMount ? query.data?.data : undefined

  return (
    <section className="territory-panel">
      <h2>{pick('Настройка доступности категории', 'Kategoriýanyň elýeterlilik sazlamasy')}</h2>
      <p>{pick('Проверяется отдельная настройка категории для региона или города. Открытие города само по себе не даёт права принимать заказы.',
        'Kategoriýanyň sebit ýa-da şäher boýunça aýratyn sazlamasy barlanýar. Şäheriň açylmagy sargyt kabul etmäge hukuk bermeýär.')}</p>
      <ScopeForm key={JSON.stringify(initial)} defaults={initial} onSubmit={(fields) => {
        if (selected?.category_id === fields.category_id && selected.region_id === fields.region_id && selected.city_id === fields.city_id) {
          void query.refetch()
          return
        }
        setSearch((current) => {
          const next = new URLSearchParams(current)
          for (const [key, value] of Object.entries(fields)) {
            if (value) next.set(key, value)
            else next.delete(key)
          }
          return next
        })
      }} />
      {selected && query.isFetching && <p role="status">{pick('Загрузка настройки…', 'Sazlama ýüklenýär…')}</p>}
      {query.isError && <TerritoryNotice error={query.error} retry={() => void query.refetch()} />}
      {result && <div className="territory-notice" role="status">
        <strong>{result.is_enabled === null ? pick('Явная настройка отсутствует', 'Aýratyn sazlama ýok')
          : result.is_enabled ? pick('Явно включена', 'Aýratyn açyk') : pick('Явно выключена', 'Aýratyn ýapyk')}</strong>
        <span>{pick('Версия категории', 'Kategoriýanyň wersiýasy')} {result.category_version}</span>
      </div>}
    </section>
  )
}
