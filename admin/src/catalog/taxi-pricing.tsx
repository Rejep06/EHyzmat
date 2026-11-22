import { useState, type FormEvent } from 'react'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { useCatalogCommand, useCatalogPage, useCatalogRead, type Category } from './catalog-api'
import { CatalogField, CatalogPager, CatalogPanel, CatalogPageStatus, CommandNotice } from './catalog-ui'
import { minorToInput, tmtToMinor, type FareRules, type Tariff, type TariffPage } from './taxi-pricing-model'

type City = { id: string; name_ru: string; name_tk: string }
const moneyFields = [
  ['base_minor', 'Посадка, TMT', 'Başlangyç, TMT'],
  ['per_km_minor', 'За километр, TMT', 'Kilometr üçin, TMT'],
  ['per_minute_minor', 'За минуту маршрута, TMT', 'Ýol minudy üçin, TMT'],
  ['minimum_minor', 'Минимальная цена, TMT', 'Iň pes baha, TMT'],
  ['maximum_minor', 'Максимальная цена, TMT', 'Iň ýokary baha, TMT'],
  ['rounding_minor', 'Шаг изменения цены, TMT', 'Baha ädimi, TMT'],
] as const
const numberFields = [
  ['offer_floor_bps', 'Нижняя граница: 5000 = 50%', 'Aşaky çäk: 5000 = 50%', 5000, 1000, 10000],
  ['offer_ceiling_bps', 'Верхняя граница: 30000 = 300%', 'Ýokarky çäk: 30000 = 300%', 30000, 10000, 50000],
  ['quote_seconds', 'Срок расчёта, секунд', 'Hasabyň möhleti, sekunt', 300, 30, 900],
  ['urgent_search_seconds', 'Поиск «Срочно», секунд', 'Gyssagly gözleg, sekunt', 120, 30, 900],
  ['standard_search_seconds', 'Поиск «Не срочно», секунд', 'Adaty gözleg, sekunt', 300, 30, 900],
  ['invitation_seconds', 'Ответ водителя, секунд', 'Sürüjiniň jogaby, sekunt', 30, 10, 120],
  ['offer_seconds', 'Подтверждение клиента, секунд', 'Müşderiniň tassyklamasy, sekunt', 60, 15, 180],
  ['max_distance_m', 'Максимальный путь, метров', 'Iň uzak ýol, metr', 100000, 100, 300000],
] as const

function TariffForm({ current, path, etag }: { current: Tariff | null; path: string; etag: string }) {
  const { pick } = useLanguage()
  const command = useCatalogCommand(`taxi-tariff:${path}`)
  const [error, setError] = useState('')
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (command.busy || command.unknown) return
    setError('')
    const form = new FormData(event.currentTarget)
    try {
      const values: Record<string, number> = {}
      for (const [key] of moneyFields) values[key] = tmtToMinor(String(form.get(key) ?? ''))
      for (const [key, , , , minimum, maximum] of numberFields) {
        const raw = String(form.get(key) ?? '')
        if (!/^\d+$/.test(raw)) throw new Error('integer')
        const value = Number(raw)
        if (!Number.isSafeInteger(value) || value < minimum || value > maximum) throw new Error('bounds')
        values[key] = value
      }
      void command.execute({ path, method: 'POST', etag, idempotent: true, stepUp: true,
        body: { enabled: form.get('enabled') === 'on', rules: values as FareRules,
          reason: String(form.get('reason') ?? '').trim() } })
    } catch {
      setError(pick('Проверьте суммы и целые значения времени. Для денег допустимы два знака после запятой.',
        'Bahalary we wagty barlaň. Pul üçin oturdan soň iki san rugsat berilýär.'))
    }
  }
  return <form className="catalog-stack" onSubmit={submit}>
    <p>{pick('Сервер считает: посадка + километры + минуты маршрута, затем минимум и округление вверх. Это оценка без пробок, не таксометр.',
      'Serwer başlangyç bahany, kilometrleri we ýol minutlaryny hasaplaýar. Bu dyknyşyksyz çaklamadyr, taksometr däl.')}</p>
    <p>{pick('Коммерческие ставки не заполнены автоматически: утвердите их отдельно для каждого города. Изменения создают новую неизменяемую версию.',
      'Her şäheriň bahalaryny aýratyn tassyklaň. Üýtgeşmeler täze, üýtgemeýän wersiýa döredýär.')}</p>
    <fieldset disabled={command.busy || command.unknown} className="catalog-stack">
      <legend>{pick('Цена и ожидание', 'Baha we garaşmak')}</legend>
      {moneyFields.map(([key, ru, tk]) => <CatalogField key={key} label={pick(ru, tk)}>
        <input name={key} inputMode="decimal" required autoComplete="off"
          defaultValue={current ? minorToInput(current.rules[key]) : key === 'rounding_minor' ? '1.00' : ''} />
      </CatalogField>)}
      {numberFields.map(([key, ru, tk, fallback, minimum, maximum]) => <CatalogField key={key} label={pick(ru, tk)}>
        <input name={key} type="number" min={minimum} max={maximum} step="1" required defaultValue={current?.rules[key] ?? fallback} />
      </CatalogField>)}
      <label><input name="enabled" type="checkbox" defaultChecked={current?.enabled ?? false} />{' '}
        {pick('Разрешить новые расчёты и заказы по этой версии', 'Bu wersiýa boýunça täze hasaplara we sargytlara rugsat bermek')}</label>
      <CatalogField label={pick('Основание изменения', 'Üýtgetmegiň sebäbi')}>
        <textarea name="reason" required minLength={5} maxLength={500} />
      </CatalogField>
      <button type="submit" className="button">{pick('Сохранить новую версию с MFA', 'Täze wersiýany MFA bilen saklamak')}</button>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    <CommandNotice command={command} />
  </form>
}

function ScopedTariff({ cityId, categoryId }: { cityId: string; categoryId: string }) {
  const { pick } = useLanguage()
  const path = `/api/v1/admin/taxi/cities/${encodeURIComponent(cityId)}/categories/${encodeURIComponent(categoryId)}/tariff`
  const query = useCatalogRead<TariffPage>(path)
  const page = !query.isFetching && !query.isError ? query.data : undefined
  return <CatalogPanel title={pick('Тариф такси для выбранного города', 'Saýlanan şäheriň taksi bahasy')}>
    <CatalogPageStatus query={query} hasRows={!!page} />
    {page && <>
      <p>{pick('Текущая версия', 'Häzirki wersiýa')}: {page.data.current?.version ?? 0} ·{' '}
        {page.data.current?.enabled ? pick('Включена', 'Işjeň') : pick('Выключена', 'Öçürilen')}</p>
      <TariffForm key={page.headers.get('ETag')} current={page.data.current} path={path} etag={page.headers.get('ETag') ?? '"0"'} />
      <h3>{pick('Последние 20 версий', 'Soňky 20 wersiýa')}</h3>
      <div className="table-scroll"><table><thead><tr>
        <th>{pick('Версия', 'Wersiýa')}</th><th>{pick('Дата', 'Sene')}</th><th>{pick('Основание', 'Sebäp')}</th>
      </tr></thead><tbody>{page.data.history.map(row => <tr key={row.id}>
        <td>{row.version}</td><td>{row.created_at}</td><td>{row.reason}</td>
      </tr>)}</tbody></table></div>
    </>}
  </CatalogPanel>
}

export function TaxiPricingPage() {
  const { pick, locale } = useLanguage()
  const { scopeKey } = useAuth()
  const cities = useCatalogPage<City>('/api/v1/admin/cities', 'city_cursor')
  const categories = useCatalogPage<Category>('/api/v1/admin/categories', 'category_cursor')
  const [cityId, setCityId] = useState('')
  const [categoryId, setCategoryId] = useState('')
  return <div className="catalog-stack">
    <CatalogPanel title={pick('Такси: цены и таймеры', 'Taksi: bahalar we wagtlar')}>
      <CatalogPageStatus query={cities.query} hasRows={!!cities.page?.results.length} />
      <CatalogPageStatus query={categories.query} hasRows={!!categories.page?.results.length} />
      <CatalogField label={pick('Город', 'Şäher')}><select value={cityId} onChange={e => setCityId(e.target.value)}>
        <option value="">{pick('Выберите город', 'Şäher saýlaň')}</option>
        {cities.page?.results.map(city => <option key={city.id} value={city.id}>{locale === 'tk' ? city.name_tk : city.name_ru}</option>)}
      </select></CatalogField>
      <CatalogPager cursor={cities.cursor} next={cities.page?.next_cursor ?? null} change={cities.changeCursor} />
      <CatalogField label={pick('Категория такси', 'Taksi kategoriýasy')}><select value={categoryId} onChange={e => setCategoryId(e.target.value)}>
        <option value="">{pick('Выберите категорию', 'Kategoriýa saýlaň')}</option>
        {categories.page?.results.filter(category => category.workflow === 'TAXI').map(category =>
          <option key={category.id} value={category.id}>{locale === 'tk' ? category.name_tk : category.name_ru}</option>)}
      </select></CatalogField>
      <CatalogPager cursor={categories.cursor} next={categories.page?.next_cursor ?? null} change={categories.changeCursor} />
    </CatalogPanel>
    {cityId && categoryId && <ScopedTariff key={`${scopeKey}:${cityId}:${categoryId}`} cityId={cityId} categoryId={categoryId} />}
  </div>
}
