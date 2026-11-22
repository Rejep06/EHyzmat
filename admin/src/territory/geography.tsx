import { ReferenceInput } from '../shared/ReferenceInput'
import { useState } from 'react'
import { ArrowLeft, ArrowRight, MapPin } from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useEffectiveAccess } from '../auth/effective-access'
import { useLanguage } from '../i18n'
import { listTerritories, readTerritory, regionKinds, territoryKinds, writeTerritory, type RegionKind, type Territory, type TerritoryKind, type TerritoryWrite } from './api'
import { TerritoryAvailability } from './availability'
import { GeoWorkspace } from '../geo/GeoWorkspace'
import { TerritoryConfirm, TerritoryNotice } from './ui'
import { buildTerritoryWrite, territoryDefaults, territorySchema, type TerritoryFormInput } from './validation'

const labels = {
  regions: ['Регионы', 'Sebitler'],
  cities: ['Города', 'Şäherler'],
  'service-areas': ['Зоны обслуживания', 'Hyzmat zolaklary'],
} as const

const regionLabels = {
  VELAYAT: ['Велаят', 'Welaýat'],
  INDEPENDENT_CITY: ['Город с отдельным статусом', 'Aýratyn hukukly şäher'],
  DISTRICT: ['Подчинённая территория', 'Tabynlykdaky çäk'],
} as const satisfies Record<RegionKind, readonly [string, string]>

function useTerritoryList(kind: TerritoryKind, cursor: string | null, enabled = true) {
  const { scopeKey } = useAuth()
  return useQuery({
    queryKey: ['territories', scopeKey, kind, cursor],
    enabled,
    queryFn: ({ signal }) => listTerritories(kind, cursor, signal),
    gcTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
  })
}

function TerritoryEditor({ kind, item, etag, rechecked, onSaved, onRecheck, onClose }: {
  kind: TerritoryKind
  item?: Territory
  etag?: string | null
  rechecked?: boolean
  onSaved: (item: Territory) => void
  onRecheck: () => void
  onClose: () => void
}) {
  const { pick, locale } = useLanguage()
  const { user } = useAuth()
  const isOwner = user?.roles.includes('SUPER_ADMIN') ?? false
  const wasActive = item ? ('city' in item ? item.is_active : item.is_launched) ?? false : false
  const canChangeLaunch = isOwner || wasActive
  const { register, reset, watch, handleSubmit, formState: { errors } } = useForm<TerritoryFormInput>({
    resolver: zodResolver(territorySchema),
    defaultValues: territoryDefaults(item),
  })
  const [pending, setPending] = useState<{ command: TerritoryWrite; target: { id: string; etag: string } | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [validation, setValidation] = useState('')
  const [requiresReview, setRequiresReview] = useState(false)
  const formActive = watch('active')

  function prepare(values: TerritoryFormInput) {
    setValidation('')
    setError(null)
    const command = buildTerritoryWrite(kind, values, canChangeLaunch)
    if (!command) {
      setValidation(pick('Проверьте связь с родительской территорией и GeoJSON.', 'Ene çäk bilen baglanyşygy we GeoJSON maglumatyny barlaň.'))
      return
    }
    if ((values.active || (kind === 'service-areas' && values.boundary.trim())) && !values.source) {
      setValidation(pick('Укажите источник данных для запуска или границы.', 'Açylyş ýa-da araçäk üçin maglumat çeşmesini görkeziň.'))
      return
    }
    if (item && !etag) return
    setPending({ command, target: item && etag ? { id: item.id, etag } : null })
  }

  async function save() {
    if (!pending || busy) return
    setBusy(true)
    try {
      const result = await writeTerritory(pending.command, pending.target)
      setPending(null)
      onSaved(result.data)
    } catch (failure) {
      setPending(null)
      setError(failure)
      if (failure instanceof ApiError && (failure.status === 412 || failure.status === 404 || failure.unknownResult)) {
        setRequiresReview(true)
        onRecheck()
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="territory-panel">
      <div className="territory-panel-head">
        <div>
          <h2>{item ? (locale === 'ru' ? item.name_ru : item.name_tk) : pick('Новая запись', 'Täze ýazgy')}</h2>
          {item && <p className="territory-meta">{item.id} · {pick('Версия', 'Wersiýa')} {item.version}</p>}
        </div>
        <button type="button" className="button button-secondary" onClick={onClose}>{pick('Закрыть', 'Ýap')}</button>
      </div>
      {error != null && <TerritoryNotice error={error} />}
      {error instanceof ApiError && error.unknownResult && <p role="status">{pick(
        'Сервер мог сохранить запись. Список и карточка запрошены повторно. Перед новой командой проверьте код и версию.',
        'Serwer ýazgyny saklan bolup biler. Sanaw we karta täzeden soraldy. Täze buýrukdan öň kody we wersiýany barlaň.',
      )}</p>}
      {requiresReview && <button type="button" className="button button-secondary" disabled={Boolean(item && !rechecked)} onClick={() => {
        setRequiresReview(false)
        setError(null)
        reset(territoryDefaults(item))
      }}>{pick('Загрузить текущие данные в форму', 'Häzirki maglumatlary forma ýükle')}</button>}
      {item && !etag && <TerritoryNotice message={pick('Версия для сохранения недоступна. Обновите карточку.', 'Saklamak üçin wersiýa elýeterli däl. Kartany täzeläň.')} retry={onRecheck} />}
      <form className="territory-fields" onSubmit={handleSubmit(prepare)}>
        <fieldset className="territory-fields" disabled={busy || requiresReview}>
          <label className="field">{pick('Код', 'Kod')}<input {...register('code')} required maxLength={64} aria-invalid={Boolean(errors.code)} /></label>
          <label className="field">{pick('Название на русском', 'Rusça ady')}<input {...register('nameRu')} required maxLength={120} aria-invalid={Boolean(errors.nameRu)} /></label>
          <label className="field">{pick('Название на туркменском', 'Türkmençe ady')}<input {...register('nameTk')} required maxLength={120} aria-invalid={Boolean(errors.nameTk)} /></label>
          {kind === 'regions' && (
            <>
              {item && 'kind' in item ? (
                <p className="territory-meta">{pick('Тип региона', 'Sebitiň görnüşi')}: {pick(regionLabels[item.kind][0], regionLabels[item.kind][1])}</p>
              ) : (
                <div className="field"><label htmlFor="territory-region-kind">{pick('Тип региона', 'Sebitiň görnüşi')}</label>
                  <select id="territory-region-kind" {...register('regionKind')}>
                    {regionKinds.map((region) => <option key={region} value={region}>{pick(regionLabels[region][0], regionLabels[region][1])}</option>)}
                  </select>
                </div>
              )}
              {watch('regionKind') === 'DISTRICT' && <label className="field">{pick('UUID головного региона', 'Esasy sebitiň UUID-si')}
                <ReferenceInput kind="regions" {...register('parentId')} readOnly={Boolean(item)} required aria-invalid={Boolean(errors.parentId)} />
              </label>}
            </>
          )}
          {kind === 'cities' && <label className="field">{pick('UUID региона', 'Sebitiň UUID-si')}
            <ReferenceInput kind="regions" {...register('regionId')} readOnly={Boolean(item)} required aria-invalid={Boolean(errors.regionId)} />
          </label>}
          {kind === 'service-areas' && (
            <>
              <label className="field">{pick('UUID города', 'Şäheriň UUID-si')}
                <ReferenceInput kind="cities" {...register('cityId')} readOnly={Boolean(item)} required aria-invalid={Boolean(errors.cityId)} />
              </label>
              <label className="field">GeoJSON MultiPolygon · EPSG:4326
                <textarea {...register('boundary')} readOnly={wasActive && formActive && !isOwner} rows={6} maxLength={100_000} aria-invalid={Boolean(errors.boundary)} />
              </label>
            </>
          )}
          <label className="field">{pick('Источник данных', 'Maglumat çeşmesi')}
            <input {...register('source')} maxLength={240} readOnly={wasActive && formActive && !isOwner} aria-invalid={Boolean(errors.source)} />
          </label>
          {canChangeLaunch && <label className="territory-check"><input type="checkbox" {...register('active')} />
            {kind === 'service-areas' ? pick('Активная зона', 'Işjeň zolak') : pick('Территория запущена', 'Çäk açyk')}
          </label>}
          {!isOwner && !wasActive && <p className="territory-meta">{pick('Запуск подтверждает владелец.', 'Açylyşy eýe tassyklaýar.')}</p>}
          {(validation || Object.keys(errors).length > 0) && <p role="alert">{validation || pick('Проверьте выделенные поля и формат идентификаторов.', 'Bellenen meýdanlary we UUID görnüşini barlaň.')}</p>}
          <button className="button button-primary" type="submit" disabled={Boolean(item && !etag)}>
            {pick('Сохранить', 'Sakla')}
          </button>
        </fieldset>
      </form>
      {pending && <TerritoryConfirm title={pick('Подтвердить изменение территории', 'Çäk üýtgetmesini tassykla')} busy={busy}
        onCancel={() => setPending(null)} onConfirm={() => void save()}>
        <p>{pending.command.create.name_ru} · {pending.command.create.code}</p>
        <p>{formActive ? pick('После сохранения запись будет открыта.', 'Saklanandan soň ýazgy açyk bolar.')
          : pick('Запись сохранится в закрытом состоянии.', 'Ýazgy ýapyk ýagdaýda saklanar.')}</p>
      </TerritoryConfirm>}
    </section>
  )
}

function TerritoryDirectory() {
  const { locale, pick } = useLanguage()
  const { user, scopeKey } = useAuth()
  const queryClient = useQueryClient()
  const [search, setSearch] = useSearchParams()
  const selected = search.get('type')
  const kind = territoryKinds.find((candidate) => candidate === selected) ?? 'regions'
  const cursor = search.get('cursor')
  const rawId = search.get('id')
  const id = rawId ? z.uuid().safeParse(rawId).data : undefined
  const creating = search.get('new') === '1'
  const list = useTerritoryList(kind, cursor)
  const isOwner = user?.roles.includes('SUPER_ADMIN') ?? false
  const parents = useTerritoryList(kind === 'cities' ? 'regions' : 'cities', null, !isOwner && kind !== 'regions')
  const writableParent = parents.isFetchedAfterMount && !parents.isError && (parents.data?.data.results.length ?? 0) > 0
  const detail = useQuery({
    queryKey: ['territory-detail', scopeKey, kind, id],
    enabled: Boolean(id),
    queryFn: ({ signal }) => readTerritory(kind, id!, signal),
    gcTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
  })
  const [savedRecord, setSavedRecord] = useState<{ kind: TerritoryKind; id: string } | null>(null)
  const rows = list.isFetchedAfterMount && !list.isError && !list.isFetching ? list.data?.data : undefined
  const record = detail.isFetchedAfterMount && !detail.isError ? detail.data : undefined
  const canCreate = !list.isError && (isOwner || (kind !== 'regions' && writableParent))

  function scopedSearch(changes: Record<string, string | null>) {
    const next = new URLSearchParams(search)
    for (const [key, value] of Object.entries(changes)) {
      if (value === null) next.delete(key)
      else next.set(key, value)
    }
    return '?' + next.toString()
  }

  function afterSave(saved: Territory) {
    setSavedRecord({ kind, id: saved.id })
    void queryClient.invalidateQueries({ queryKey: ['territories', scopeKey, kind] })
    void queryClient.invalidateQueries({ queryKey: ['territory-availability', scopeKey] })
    if (saved.id === id) void detail.refetch()
    else setSearch(scopedSearch({ id: saved.id, new: null }))
  }

  return (
    <>
      <div className="territory-tabs" role="navigation" aria-label={pick('Тип территории', 'Çägiň görnüşi')}>
        {territoryKinds.map((tab) => <Link key={tab} to={scopedSearch({ type: tab, cursor: null, id: null, new: null })}
          aria-current={kind === tab ? 'page' : undefined}>{pick(labels[tab][0], labels[tab][1])}</Link>)}
      </div>
      <section className="territory-panel">
        <div className="territory-panel-head">
          <h2>{pick(labels[kind][0], labels[kind][1])}</h2>
          {canCreate && <Link className="button button-primary" to={scopedSearch({ new: '1', id: null })}>{pick('Создать запись', 'Ýazgy döret')}</Link>}
        </div>
        {savedRecord?.kind === kind && savedRecord.id === id && <TerritoryNotice message={pick('Сервер подтвердил сохранение.', 'Serwer saklanandygyny tassyklady.')} />}
        {list.isError && <TerritoryNotice error={list.error} retry={() => void list.refetch()} />}
        {list.isFetching && <p role="status">{pick('Загрузка территорий…', 'Çäkler ýüklenýär…')}</p>}
        {rows?.results.length === 0 && <p role="status">{pick('В доступном списке нет записей.', 'Elýeterli sanawda ýazgy ýok.')}</p>}
        {!!rows?.results.length && (
          <div className="territory-table" role="region" tabIndex={0} aria-label={pick('Список территорий', 'Çäkleriň sanawy')}>
            <table>
              <thead><tr><th scope="col">{pick('Название', 'Ady')}</th><th scope="col">{pick('Код', 'Kod')}</th>
                <th scope="col">{pick('Состояние', 'Ýagdaýy')}</th><th scope="col">{pick('Действие', 'Hereket')}</th></tr></thead>
              <tbody>{rows.results.map((item) => <tr key={item.id}>
                <td>{locale === 'ru' ? item.name_ru : item.name_tk}</td><td>{item.code}</td>
                <td>{('city' in item ? item.is_active : item.is_launched) ? pick('Открыта', 'Açyk') : pick('Закрыта', 'Ýapyk')}</td>
                <td><Link to={scopedSearch({ id: item.id, new: null })}>{pick('Открыть', 'Aç')}</Link></td>
              </tr>)}</tbody>
            </table>
          </div>
        )}
        {rows && (cursor || rows.next_cursor) && (
          <nav className="territory-pagination" aria-label={pick('Страницы справочника', 'Sanaw sahypalary')}>
            {cursor && <Link to={scopedSearch({ cursor: null })}><ArrowLeft size={16} />{pick('В начало', 'Başyna')}</Link>}
            {rows.next_cursor && <Link to={scopedSearch({ cursor: rows.next_cursor })}>{pick('Следующая страница', 'Indiki sahypa')}<ArrowRight size={16} /></Link>}
          </nav>
        )}
      </section>
      {rawId && !id && <TerritoryNotice message={pick('Некорректный UUID территории.', 'Çägiň UUID-si nädogry.')} />}
      {id && detail.isError && <TerritoryNotice error={detail.error} retry={() => void detail.refetch()} />}
      {id && !record && detail.isFetching && <p role="status">{pick('Загрузка карточки…', 'Karta ýüklenýär…')}</p>}
      {creating && !canCreate && !id && !parents.isFetching && <TerritoryNotice error={new ApiError({ code: 'FORBIDDEN_SCOPE', status: 403 })} />}
      {((creating && canCreate) || record) && (
        <div hidden={Boolean(id && detail.isFetching)}>
        <TerritoryEditor key={kind + ':' + (record?.data.id ?? 'new')} kind={kind} item={record?.data}
          etag={record?.headers.get('ETag')} rechecked={!detail.isFetching} onSaved={afterSave} onRecheck={() => {
            if (id) void detail.refetch()
            void list.refetch()
          }} onClose={() => setSearch(scopedSearch({ id: null, new: null }))} />
        </div>
      )}
    </>
  )
}

export function TerritoryPage() {
  const [geoOpen, setGeoOpen] = useState(false)
  const { pick } = useLanguage()
  const { scopeKey } = useAuth()
  const { can } = useEffectiveAccess()
  return (
    <section className="territory-page">
      <header className="territory-heading">
        <MapPin size={22} aria-hidden="true" />
        <h1>{pick('Территории и запуск', 'Çäkler we açylyş')}</h1>
      </header>
      {can('geo.territories.manage') && <details onToggle={event => setGeoOpen(event.currentTarget.open)}>
        <summary>{pick('Карта и маршрутизация', 'Karta we ugurlar')}</summary>
        {geoOpen && <GeoWorkspace key={scopeKey} />}
      </details>}
      {can('geo.territories.manage') && <TerritoryDirectory key={scopeKey} />}
      {can('catalog.categories.manage') && <TerritoryAvailability key={scopeKey} />}
    </section>
  )
}
