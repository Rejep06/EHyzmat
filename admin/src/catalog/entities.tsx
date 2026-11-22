import { Link, useNavigate, useParams } from 'react-router-dom'
import { z } from 'zod'
import { useLanguage } from '../i18n'
import {
  catalogApi, useCatalogCommand, useCatalogPage, useCatalogRead,
  type Category, type CategoryInput, type CategoryPatch, type Group, type GroupInput,
} from './catalog-api'
import {
  BackTo, CatalogField, CatalogPager, CatalogPageStatus, CatalogPanel, CommandNotice,
  InvalidFields, localizedWorkflow, name, slug, useCatalogForm, uuid, workflows,
} from './catalog-ui'
import { CategoryAvailability } from './availability'
import { CategoryRules } from './rules'
import { DeliveryPolicies } from './delivery-policies'

const identifiers = z.object({ code: slug, name_ru: name, name_tk: name })
const groupInput = identifiers.extend({ is_published: z.boolean() })
const categoryInput = identifiers.extend({ group: uuid, parent: uuid.nullable(), workflow: z.enum(workflows) })

function BilingualFields({ source, invalid }: { source?: Pick<Group, 'code' | 'name_ru' | 'name_tk'>; invalid: string[] }) {
  const { pick } = useLanguage()
  return (
    <div className="catalog-fields">
      <CatalogField label={pick('Код', 'Kod')}>
        <input name="code" defaultValue={source?.code} required maxLength={64} pattern="[-a-zA-Z0-9_]+" aria-invalid={invalid.includes('code')} />
      </CatalogField>
      <CatalogField label={pick('Название по-русски', 'Rusça ady')}>
        <input name="name_ru" defaultValue={source?.name_ru} required maxLength={120} aria-invalid={invalid.includes('name_ru')} />
      </CatalogField>
      <CatalogField label={pick('Название по-туркменски', 'Türkmençe ady')}>
        <input name="name_tk" defaultValue={source?.name_tk} required maxLength={120} aria-invalid={invalid.includes('name_tk')} />
      </CatalogField>
    </div>
  )
}

function BilingualSnapshot({ source }: { source: Pick<Group, 'code' | 'name_ru' | 'name_tk'> }) {
  const { pick } = useLanguage()
  return <dl className="catalog-facts">
    <div><dt>{pick('Текущий код', 'Häzirki kod')}</dt><dd>{source.code}</dd></div>
    <div><dt>{pick('Текущее название по-русски', 'Häzirki rusça ady')}</dt><dd>{source.name_ru}</dd></div>
    <div><dt>{pick('Текущее название по-туркменски', 'Häzirki türkmençe ady')}</dt><dd>{source.name_tk}</dd></div>
  </dl>
}

export function GroupList() {
  const { pick, locale } = useLanguage()
  const { query, page, cursor, changeCursor } = useCatalogPage<Group>(catalogApi.groups)
  return (
    <CatalogPanel title={pick('Группы категорий', 'Kategoriýa toparlary')}>
      {page && <Link className="button button-secondary catalog-link-button" to="/catalog/groups/new">{pick('Создать группу', 'Topar döretmek')}</Link>}
      <CatalogPageStatus query={query} hasRows={page ? !!page.results.length : undefined} />
      {page && <ul className="catalog-rows">
        {page.results.map((group) => (
          <li key={group.id}>
            <Link to={`/catalog/groups/${group.id}`}>{locale === 'ru' ? group.name_ru : group.name_tk}</Link>
            <span>{group.code} · {group.is_published ? pick('Опубликована', 'Çap edildi') : pick('Скрыта', 'Gizlenen')}</span>
          </li>
        ))}
      </ul>}
      {page && <CatalogPager cursor={cursor} next={page.next_cursor} change={changeCursor} />}
    </CatalogPanel>
  )
}

export function CategoryList() {
  const { pick, locale } = useLanguage()
  const { query, page, cursor, changeCursor } = useCatalogPage<Category>(catalogApi.categories)
  const groups = useCatalogRead<{ results: Group[] }>(catalogApi.groups + '?limit=1')
  return (
    <CatalogPanel title={pick('Категории услуг', 'Hyzmat kategoriýalary')}>
      {groups.isSuccess && !groups.isFetching && (
        <Link className="button button-secondary catalog-link-button" to="/catalog/categories/new">{pick('Создать категорию', 'Kategoriýa döretmek')}</Link>
      )}
      <CatalogPageStatus query={query} hasRows={page ? !!page.results.length : undefined} />
      {page && <ul className="catalog-rows">
        {page.results.map((category) => (
          <li key={category.id}>
            <div>
              <Link to={`/catalog/categories/${category.id}`}>{locale === 'ru' ? category.name_ru : category.name_tk}</Link>
              <div className="verification-muted">{category.code} · {localizedWorkflow(category.workflow, pick)}</div>
            </div>
            <span>{category.is_published ? pick('Опубликована', 'Çap edildi') : pick('Не опубликована', 'Çap edilmedi')}</span>
          </li>
        ))}
      </ul>}
      {page && <CatalogPager cursor={cursor} next={page.next_cursor} change={changeCursor} />}
    </CatalogPanel>
  )
}

function ManageGroupForm({ group, etag }: { group?: Group; etag?: string | null }) {
  const { pick } = useLanguage()
  const navigate = useNavigate()
  const command = useCatalogCommand(`group:${group?.id ?? 'new'}`)
  const form = useCatalogForm(groupInput, async (input: GroupInput) => {
    if (group && !etag) return
    const response = await command.execute<Group>({
      path: group ? catalogApi.group(group.id) : catalogApi.groups,
      method: group ? 'PATCH' : 'POST',
      body: input,
      etag: etag ?? undefined,
    })
    if (response && !group) navigate(`/catalog/groups/${response.id}`, { replace: true })
  }, (data) => ({ ...Object.fromEntries(data), is_published: data.has('is_published') }))

  return (
    <div className="catalog-stack">
      <CommandNotice command={command} />
      <form className="catalog-form" onSubmit={form.onSubmit}>
        <fieldset disabled={command.busy || command.unknown || (!!group && !etag)}>
          <BilingualFields source={group} invalid={form.invalidFields} />
          <label className="catalog-check"><input name="is_published" type="checkbox" defaultChecked={group?.is_published} />
            {pick('Опубликована в каталоге', 'Katalogda çap edildi')}</label>
          <InvalidFields count={form.invalidFields.length} />
          <button className="button button-primary" type="submit">{group ? pick('Сохранить группу', 'Topary ýazdyrmak') : pick('Создать группу', 'Topar döretmek')}</button>
        </fieldset>
      </form>
    </div>
  )
}

export function GroupView() {
  const { id } = useParams()
  const { pick, locale } = useLanguage()
  const path = id && uuid.safeParse(id).success ? catalogApi.group(id) : null
  const query = useCatalogRead<Group>(path)
  const group = !query.isError && query.isFetchedAfterMount ? query.data?.data : undefined
  const createPermit = useCatalogRead<{ results: Group[] }>(!id ? catalogApi.groups + '?limit=1' : null)
  return (
    <div className="catalog-stack">
      <BackTo to="/catalog/groups" label={pick('К списку групп', 'Toparlaryň sanawyna')} />
      <CatalogPanel title={group ? (locale === 'ru' ? group.name_ru : group.name_tk) : id ? pick('Группа', 'Topar') : pick('Новая группа', 'Täze topar')}>
        {id ? (path ? <CatalogPageStatus query={query} hasRows={!!group} /> : <p role="alert">{pick('Некорректный ID группы.', 'Toparyň ID-si nädogry.')}</p>)
          : <CatalogPageStatus query={createPermit} hasRows={createPermit.isSuccess} />}
        {group && <div hidden={query.isFetching}><p className="verification-muted">{pick('Версия', 'Wersiýa')} {group.version} · {group.is_published ? pick('Опубликована', 'Çap edildi') : pick('Скрыта', 'Gizlenen')}</p>
          <BilingualSnapshot source={group} />
          <ManageGroupForm key={group.id} group={group} etag={query.data?.headers.get('ETag')} /></div>}
        {!id && createPermit.isSuccess && !createPermit.isFetching && <ManageGroupForm />}
      </CatalogPanel>
    </div>
  )
}

function CategoryCreate() {
  const { pick, locale } = useLanguage()
  const navigate = useNavigate()
  const groups = useCatalogRead<{ results: Group[] }>(catalogApi.groups + '?limit=100')
  const categories = useCatalogRead<{ results: Category[] }>(groups.isSuccess ? catalogApi.categories + '?limit=100' : null)
  const command = useCatalogCommand('category:new')
  const form = useCatalogForm(categoryInput, async (input: CategoryInput) => {
    const response = await command.execute<Category>({ path: catalogApi.categories, method: 'POST', body: input })
    if (response) navigate(`/catalog/categories/${response.id}`, { replace: true })
  }, (data) => ({ ...Object.fromEntries(data), parent: data.get('parent') || null }))

  return (
    <div className="catalog-stack">
      <BackTo to="/catalog/categories" label={pick('К списку категорий', 'Kategoriýalaryň sanawyna')} />
      <CatalogPanel title={pick('Новая категория', 'Täze kategoriýa')}>
        <CatalogPageStatus query={groups} hasRows={groups.isSuccess} />
        {groups.isSuccess && !groups.isFetching && (
          <div className="catalog-stack">
            <CommandNotice command={command} />
            <form className="catalog-form" onSubmit={form.onSubmit}>
              <fieldset disabled={command.busy || command.unknown}>
                <BilingualFields invalid={form.invalidFields} />
                <div className="catalog-fields">
                  <CatalogField label={pick('ID группы', 'Toparyň ID-si')}>
                    <input name="group" required list="catalog-group-options" aria-invalid={form.invalidFields.includes('group')} />
                    <datalist id="catalog-group-options">
                      {groups.data.data.results.map((group) => <option key={group.id} value={group.id}>{locale === 'ru' ? group.name_ru : group.name_tk}</option>)}
                    </datalist>
                  </CatalogField>
                  <CatalogField label={pick('ID родительской категории', 'Baş kategoriýanyň ID-si')}>
                    <input name="parent" list="catalog-parent-options" aria-invalid={form.invalidFields.includes('parent')} />
                    <datalist id="catalog-parent-options">
                      {categories.data?.data.results.filter((item) => !item.parent).map((item) =>
                        <option key={item.id} value={item.id}>{(locale === 'ru' ? item.name_ru : item.name_tk) + ' · ' + item.group}</option>)}
                    </datalist>
                  </CatalogField>
                  <CatalogField label={pick('Сценарий', 'Ssenariý')}>
                    <select name="workflow" required>
                      <option value="">{pick('Выберите сценарий', 'Ssenariý saýlaň')}</option>
                      {workflows.map((workflow) => <option key={workflow} value={workflow}>{localizedWorkflow(workflow, pick)}</option>)}
                    </select>
                  </CatalogField>
                </div>
                <p className="verification-muted">{pick('Группа, родитель и сценарий закрепляются при создании.', 'Topar, baş kategoriýa we ssenariý döredilende berkidilýär.')}</p>
                <InvalidFields count={form.invalidFields.length} />
                <button type="submit" className="button button-primary">{pick('Создать категорию', 'Kategoriýa döretmek')}</button>
              </fieldset>
            </form>
          </div>
        )}
      </CatalogPanel>
    </div>
  )
}

function CategorySettings({ category, etag }: { category: Category; etag: string | null }) {
  const { pick } = useLanguage()
  const group = useCatalogRead<Group>(catalogApi.group(category.group))
  const parent = useCatalogRead<Category>(category.parent ? catalogApi.category(category.parent) : null)
  const { locale } = useLanguage()
  const command = useCatalogCommand(`category:${category.id}:properties`)
  const form = useCatalogForm(identifiers, (body: CategoryPatch) => {
    if (etag) void command.execute({ path: catalogApi.category(category.id), method: 'PATCH', etag, body })
  })
  return (
    <CatalogPanel title={pick('Свойства категории', 'Kategoriýanyň häsiýetleri')}>
      <dl className="catalog-facts">
        <div><dt>{pick('Сценарий', 'Ssenariý')}</dt><dd>{localizedWorkflow(category.workflow, pick)}</dd></div>
        <div><dt>{pick('Группа', 'Topar')}</dt><dd>{(locale === 'ru' ? group.data?.data.name_ru : group.data?.data.name_tk) ?? category.group}</dd></div>
        <div><dt>{pick('Родительская категория', 'Baş kategoriýa')}</dt><dd>{(locale === 'ru' ? parent.data?.data.name_ru : parent.data?.data.name_tk) ?? category.parent ?? '—'}</dd></div>
        <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{category.version}</dd></div>
      </dl>
      <BilingualSnapshot source={category} />
      <CommandNotice command={command} />
      <form className="catalog-form" onSubmit={form.onSubmit}>
        <fieldset disabled={!etag || command.busy || command.unknown}>
          <BilingualFields source={category} invalid={form.invalidFields} />
          <InvalidFields count={form.invalidFields.length} />
          <button className="button button-primary" type="submit">{pick('Сохранить категорию', 'Kategoriýany ýazdyrmak')}</button>
        </fieldset>
      </form>
    </CatalogPanel>
  )
}

function CategoryDetail({ categoryId }: { categoryId: string }) {
  const { pick, locale } = useLanguage()
  const path = uuid.safeParse(categoryId).success ? catalogApi.category(categoryId) : null
  const query = useCatalogRead<Category>(path)
  const category = !query.isError && query.isFetchedAfterMount ? query.data?.data : undefined
  const etag = query.data?.headers.get('ETag') ?? null
  return (
    <div className="catalog-stack">
      <BackTo to="/catalog/categories" label={pick('К списку категорий', 'Kategoriýalaryň sanawyna')} />
      {path ? <CatalogPageStatus query={query} hasRows={!!category} /> : <p role="alert">{pick('Некорректный ID категории.', 'Kategoriýanyň ID-si nädogry.')}</p>}
      {category && (
        <div hidden={query.isFetching}>
          <div className="catalog-stack">
            <h2>{locale === 'ru' ? category.name_ru : category.name_tk}</h2>
            <CategorySettings category={category} etag={etag} />
            <CategoryRules category={category} etag={etag} />
            {category.workflow === 'DELIVERY' && <DeliveryPolicies category={category} etag={etag} />}
            <CategoryAvailability categoryId={category.id} />
          </div>
        </div>
      )}
    </div>
  )
}

export function CategoryView() {
  const { id } = useParams()
  return id ? <CategoryDetail key={id} categoryId={id} /> : <CategoryCreate />
}
