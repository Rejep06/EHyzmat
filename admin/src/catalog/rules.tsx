import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useForm, useWatch } from 'react-hook-form'
import { z } from 'zod'
import type { components } from '../api/schema'
import { useLanguage } from '../i18n'
import {
  catalogApi, useCatalogCommand, useCatalogPage, useCatalogRead,
  type Assignment, type Category, type Policy, type PolicyInput,
  type Price, type PublicationInput, type Requirement, type RequirementInput,
} from './catalog-api'
import {
  CatalogField, CatalogPager, CatalogPageStatus, CatalogPanel, CommandNotice, InvalidFields,
  name, slug, useCatalogForm,
} from './catalog-ui'
import { assignments, parseOrderForm, pricing, requirements } from './rule-schema'

type CategorySnapshot = { category: Category; etag: string | null }
type PickText = ReturnType<typeof useLanguage>['pick']

function ruleLabel(code: string, pick: PickText) {
  switch (code) {
    case 'DIRECT': return pick('Прямой выбор', 'Göni saýlaw')
    case 'FIRST_AVAILABLE': return pick('Первый доступный', 'Ilkinji elýeterli')
    case 'BIDDING': return pick('Предложения', 'Teklipler')
    case 'FIXED': return pick('Фиксированная цена', 'Kesgitlenen baha')
    case 'NEGOTIATED': return pick('Договорная цена', 'Ylalaşykly baha')
    case 'DIAGNOSTIC_THEN_QUOTE': return pick('Диагностика и смета', 'Anyklama we çykdajy hasaby')
    case 'DOCUMENT': return pick('Документ', 'Resminama')
    case 'QUALIFICATION': return pick('Квалификация', 'Hünär derejesi')
    case 'VEHICLE': return pick('Транспорт', 'Ulag')
    case 'DECLARATION': return pick('Декларация', 'Jarnama')
    default: return code
  }
}

const requirementInput = z.object({
  code: slug, kind: z.enum(requirements), name_ru: name, name_tk: name, is_active: z.boolean(), is_required: z.boolean(),
})

function Requirements({ category, etag }: CategorySnapshot) {
  const { pick, locale } = useLanguage()
  const path = catalogApi.category(category.id) + '/requirements'
  const { query, page, cursor, changeCursor } = useCatalogPage<Requirement>(path, 'requirement_cursor')
  const command = useCatalogCommand(`category:${category.id}:requirements`)
  const [revision, setRevision] = useState<Requirement | null>(null)
  const form = useCatalogForm(requirementInput, (body: RequirementInput) => {
    if (etag) void command.execute({ path, method: 'POST', etag, body }).then((result) => {
      if (result) setRevision(null)
    })
  }, (data) => ({ ...Object.fromEntries(data), is_active: data.has('is_active'), is_required: data.has('is_required') }))
  return (
    <CatalogPanel title={pick('Требования к исполнителям', 'Ýerine ýetirijiler üçin talaplar')}>
      <div className="catalog-stack">
        <CatalogPageStatus query={query} hasRows={page ? !!page.results.length : undefined} />
        {page && <ul className="catalog-rows">
          {page.results.map((item) => (
            <li key={item.id}>
              <div><strong>{locale === 'ru' ? item.name_ru : item.name_tk}</strong>
                <div className="verification-muted">{item.code} · {ruleLabel(item.kind, pick)} · {pick('Версия', 'Wersiýa')} {item.version}</div>
                <div>{item.is_active ? pick('Действует', 'Hereket edýär') : pick('Не действует', 'Hereket etmeýär')}
                  {item.is_required && ' · ' + pick('Обязательное', 'Hökmany')}</div>
              </div>
              <button className="button button-secondary" type="button" onClick={() => setRevision(item)}>{pick('Подготовить ревизию', 'Täze wersiýany taýýarlamak')}</button>
            </li>
          ))}
        </ul>}
        {page && <CatalogPager cursor={cursor} next={page.next_cursor} change={changeCursor} />}
        {query.isSuccess && <form key={revision?.id ?? 'new'} className="catalog-form" onSubmit={form.onSubmit}>
          <fieldset disabled={!etag || command.busy || command.unknown}>
            <legend>{revision ? pick('Ревизия требования', 'Talabyň täze wersiýasy') : pick('Новое требование', 'Täze talap')}</legend>
            <div className="catalog-fields">
              <CatalogField label={pick('Код требования', 'Talabyň kody')}>
                <input name="code" required pattern="[-a-zA-Z0-9_]+" readOnly={!!revision} defaultValue={revision?.code} maxLength={64} />
              </CatalogField>
              <CatalogField label={pick('Вид требования', 'Talabyň görnüşi')}>
                <select name="kind" defaultValue={revision?.kind ?? 'DOCUMENT'}>{requirements.map((kind) =>
                  <option key={kind} value={kind}>{ruleLabel(kind, pick)}</option>)}</select>
              </CatalogField>
              <CatalogField label={pick('Требование по-русски', 'Rusça talap')}>
                <input name="name_ru" required maxLength={120} defaultValue={revision?.name_ru} />
              </CatalogField>
              <CatalogField label={pick('Требование по-туркменски', 'Türkmençe talap')}>
                <input name="name_tk" required maxLength={120} defaultValue={revision?.name_tk} />
              </CatalogField>
            </div>
            <label className="catalog-check"><input type="checkbox" name="is_required" defaultChecked={revision?.is_required ?? true} />
              {pick('Обязательное требование', 'Hökmany talap')}</label>
            <label className="catalog-check"><input type="checkbox" name="is_active" defaultChecked={revision?.is_active ?? true} />
              {pick('Действующая ревизия', 'Hereket edýän wersiýa')}</label>
            <InvalidFields count={form.invalidFields.length} />
            <div className="catalog-actions">
              <button className="button button-primary" type="submit">{pick('Сохранить новую ревизию', 'Täze wersiýany ýazdyrmak')}</button>
              {revision && <button className="button button-secondary" type="button" onClick={() => setRevision(null)}>{pick('Новое требование', 'Täze talap')}</button>}
            </div>
          </fieldset>
        </form>}
        <CommandNotice command={command} />
      </div>
    </CatalogPanel>
  )
}

function OrderFormPreview({ input }: { input: string }) {
  const { pick } = useLanguage()
  const parsed = parseOrderForm(input)
  if (!parsed.valid) return <p className="verification-field-error" role="status">{pick('Схема формы не входит в поддерживаемый набор.', 'Forma shemasy goldanylýan topluma girmeýär.')}</p>
  if (!('properties' in parsed.schema)) return <p className="verification-muted">{pick('Дополнительных полей нет.', 'Goşmaça meýdan ýok.')}</p>
  const { properties, required } = parsed.schema
  return (
    <div className="catalog-fields">
      {Object.entries(properties).map(([key, field]) => (
        <CatalogField key={key} label={(field.title ?? key) + (required?.includes(key) ? ' *' : '')}>
          {'enum' in field ? <select disabled><option>{field.enum.join(' / ')}</option></select>
            : <input disabled type={field.type === 'boolean' ? 'checkbox' : 'format' in field
              ? (field.format === 'date-time' ? 'datetime-local' : 'date') : 'maximum' in field ? 'number' : 'text'} />}
        </CatalogField>
      ))}
    </div>
  )
}

function PolicyForm({ category, etag, selected }: CategorySnapshot & { selected: Policy | null }) {
  const { pick } = useLanguage()
  const command = useCatalogCommand(`category:${category.id}:policies`)
  const modeChoices = assignments[category.workflow]
  const priceChoices = pricing[category.workflow]
  const defaultMode = selected?.default_assignment_mode ?? (category.workflow === 'TAXI' ? 'FIRST_AVAILABLE' : 'DIRECT')
  type Fields = { assignment_modes: Assignment[]; default_assignment_mode: Assignment; pricing_models: Price[]; schema: string }
  const { register, control, handleSubmit, formState: { errors }, setError } = useForm<Fields>({
    defaultValues: {
      assignment_modes: selected?.assignment_modes ?? [defaultMode],
      default_assignment_mode: defaultMode,
      pricing_models: selected?.pricing_models ?? ['FIXED'],
      schema: selected?.order_form_schema ? JSON.stringify(selected.order_form_schema, null, 2) : '',
    },
  })
  const schema = useWatch({ name: 'schema', control })
  async function submit(values: Fields) {
    if (!etag) return
    const modes = Array.isArray(values.assignment_modes) ? values.assignment_modes : [values.assignment_modes].filter(Boolean)
    const models = Array.isArray(values.pricing_models) ? values.pricing_models : [values.pricing_models].filter(Boolean)
    if (!modes.includes(values.default_assignment_mode) ||
      (category.workflow === 'TAXI' && modes.includes('FIRST_AVAILABLE') && values.default_assignment_mode !== 'FIRST_AVAILABLE')) {
      setError('default_assignment_mode', { message: pick('Режим по умолчанию должен быть отмечен. При быстром поиске такси выберите первый доступный.',
        'Adaty usul saýlanan bolmaly. Taksiniň çalt gözleginde ilkinji elýeterli usuly saýlaň.') })
      return
    }
    if (!models.length) {
      setError('pricing_models', { message: pick('Выберите хотя бы одну модель цены.', 'Iň azyndan bir baha modelini saýlaň.') })
      return
    }
    const parsed = parseOrderForm(values.schema)
    if (!parsed.valid) {
      setError('schema', { message: pick('Исправьте JSON-схему дополнительных полей.', 'Goşmaça meýdanlaryň JSON shemasyny düzediň.') })
      return
    }
    const body: PolicyInput = {
      assignment_modes: modes, default_assignment_mode: values.default_assignment_mode,
      pricing_models: models, order_form_schema: parsed.schema,
    }
    await command.execute({ path: catalogApi.category(category.id) + '/policies', method: 'POST', etag, body })
  }
  return (
    <form className="catalog-form" onSubmit={handleSubmit(submit)}>
      <fieldset disabled={!etag || command.busy || command.unknown}>
        <legend>{pick('Новая версия правил заказа', 'Sargyt düzgünleriniň täze wersiýasy')}</legend>
        <p className="verification-muted">{pick('Сохранённая версия становится текущей для новых заказов.', 'Ýazdyrylan wersiýa täze sargytlar üçin häzirki wersiýa bolýar.')}</p>
        <div className="catalog-fields">
          <fieldset><legend>{pick('Способы назначения', 'Bellemegiň usullary')}</legend>
            {modeChoices.map((mode) => <label className="catalog-check" key={mode}><input type="checkbox" value={mode} {...register('assignment_modes')} />{ruleLabel(mode, pick)}</label>)}
          </fieldset>
          <fieldset><legend>{pick('Модели цены', 'Baha modelleri')}</legend>
            {priceChoices.map((price) => <label className="catalog-check" key={price}><input type="checkbox" value={price} {...register('pricing_models')} />{ruleLabel(price, pick)}</label>)}
            {errors.pricing_models && <p className="verification-field-error" role="alert">{errors.pricing_models.message}</p>}
          </fieldset>
        </div>
        <CatalogField label={pick('Назначение по умолчанию', 'Adaty bellemek usuly')}>
          <select {...register('default_assignment_mode')}>
            {modeChoices.map((mode) => <option key={mode} value={mode}>{ruleLabel(mode, pick)}</option>)}
          </select>
          {errors.default_assignment_mode && <span className="verification-field-error" role="alert">{errors.default_assignment_mode.message}</span>}
        </CatalogField>
        <CatalogField label={pick('Схема дополнительных полей (JSON)', 'Goşmaça meýdanlaryň shemasy (JSON)')}>
          <textarea {...register('schema')} rows={4} maxLength={16_000} spellCheck={false} />
          <small>{pick('Используйте объект с properties. Поддерживаются короткий текст с maxLength, число с минимумом и максимумом, список значений, переключатель, дата и время.', 'properties bolan obýekti ulanyň. Gysga tekst (maxLength), çäkli san, sanaw, saýlaw, sene we wagt goldanylýar.')}</small>
          {errors.schema && <span className="verification-field-error" role="alert">{errors.schema.message}</span>}
        </CatalogField>
        <div><h3>{pick('Предпросмотр полей', 'Meýdanlaryň deslapky görnüşi')}</h3><OrderFormPreview input={schema ?? ''} /></div>
        <button className="button button-primary" type="submit">{pick('Сохранить версию правил', 'Düzgünleriň wersiýasyny ýazdyrmak')}</button>
      </fieldset>
      <CommandNotice command={command} />
    </form>
  )
}

function Policies({ category, etag }: CategorySnapshot) {
  const { pick } = useLanguage()
  const { query, page, cursor, changeCursor } = useCatalogPage<Policy>(catalogApi.category(category.id) + '/policies', 'policy_cursor')
  const [selected, select] = useState<Policy | null>(null)
  return (
    <CatalogPanel title={pick('Версии правил заказа', 'Sargyt düzgünleriniň wersiýalary')}>
      <div className="catalog-stack">
        <CatalogPageStatus query={query} hasRows={page ? !!page.results.length : undefined} />
        {page && <ul className="catalog-rows">
          {page.results.map((policy) => (
            <li key={policy.id}>
              <div><strong>{pick('Версия', 'Wersiýa')} {policy.version}</strong> {policy.id === category.config_id && pick('· Текущая', '· Häzirki')}
                <div>{policy.assignment_modes.map((mode) => ruleLabel(mode, pick)).join(' · ')}</div>
                <div>{policy.pricing_models.map((price) => ruleLabel(price, pick)).join(' · ')}</div>
                <details className="catalog-preview"><summary>{pick('Схема версии', 'Wersiýanyň shemasy')}</summary>
                  <pre>{JSON.stringify(policy.order_form_schema ?? {}, null, 2)}</pre>
                </details>
              </div>
              <button className="button button-secondary" type="button" onClick={() => select(policy)}>{pick('Взять за основу', 'Esas hökmünde almak')}</button>
            </li>
          ))}
        </ul>}
        {page && <CatalogPager cursor={cursor} next={page.next_cursor} change={changeCursor} />}
        {query.isSuccess && Object.hasOwn(assignments, category.workflow) &&
          <PolicyForm key={selected?.id ?? 'new'} category={category} etag={etag} selected={selected} />}
      </div>
    </CatalogPanel>
  )
}

const publicationLabels: Record<components['schemas']['CategoryPublicationBlockerCodeEnum'], [string, string]> = {
  WORKFLOW_UNAVAILABLE: ['Сценарий заказов для этой категории недоступен.', 'Bu kategoriýanyň sargyt ssenariýasy elýeterli däl.'],
  WORKFLOW_POLICY_REQUIRED: ['Добавьте правила заказа.', 'Sargyt düzgünlerini goşuň.'],
  GROUP_NOT_PUBLISHED: ['Опубликуйте группу, в которую входит категория.', 'Kategoriýanyň toparyny çap ediň.'],
  PARENT_NOT_PUBLISHED: ['Опубликуйте родительскую категорию.', 'Baş kategoriýany çap ediň.'],
  VEHICLE_REQUIREMENT_REQUIRED: ['Добавьте обязательную проверку транспорта.', 'Ulagyň hökmany barlagyny goşuň.'],
  DELIVERY_POLICY_REQUIRED: ['Утвердите правила доставки.', 'Eltip bermek düzgünlerini tassyklaň.'],
  NO_LAUNCHED_COVERAGE: ['Откройте категорию в городе действующего региона.', 'Işjeň sebitiň şäherinde kategoriýany açyň.'],
}

function Publication({ category, etag }: CategorySnapshot) {
  const { pick } = useLanguage()
  const command = useCatalogCommand(`category:${category.id}:publication`)
  const [confirmed, setConfirmed] = useState<string | null>(null)
  const preview = useCatalogRead<components['schemas']['CategoryPublicationPreview']>(
    catalogApi.category(category.id) + '/publication/preview',
  )
  const readiness = !preview.isError && preview.isFetchedAfterMount && preview.data?.data.version === category.version
    ? preview.data.data : undefined
  const canPublish = category.is_published || (!!readiness?.publishable && !preview.isFetching)
  const confirmationKey = `${etag}:${category.is_published}`
  async function publish() {
    if (!etag || confirmationKey !== confirmed || !canPublish) return
    const body: PublicationInput = { is_published: !category.is_published }
    setConfirmed(null)
    await command.execute({ path: catalogApi.category(category.id) + '/publication', method: 'PUT', etag, body })
  }

  return (
    <CatalogPanel title={pick('Проверка перед публикацией', 'Çap etmezden öň barlag')}>
      <p role="status">{category.is_published ? pick('Категория опубликована.', 'Kategoriýa çap edildi.') : pick('Категория не опубликована.', 'Kategoriýa çap edilmedi.')}</p>
      <CatalogPageStatus query={preview} hasRows={preview.isSuccess || undefined} />
      {readiness?.publishable && <p>{pick('Категория готова к публикации.', 'Kategoriýa çap etmäge taýýar.')}</p>}
      {readiness && readiness.blockers.length > 0 && <ul className="catalog-checklist">
        {readiness.blockers.map(({ code }) => <li key={code}>{pick(...publicationLabels[code])}</li>)}
      </ul>}
      <div className="catalog-actions">
        <Link to={`/catalog/availability?category_id=${encodeURIComponent(category.id)}`}>{pick('Проверить доступность', 'Elýeterliligi barlamak')}</Link>
        {confirmationKey !== confirmed ? <button className="button button-secondary" disabled={!etag || !canPublish || command.busy || command.unknown} onClick={() => setConfirmed(confirmationKey)}>
          {category.is_published ? pick('Подготовить снятие с публикации', 'Çapdan aýyrmagy taýýarlamak') : pick('Подготовить публикацию', 'Çap etmegi taýýarlamak')}
        </button> : <>
          <button className="button button-secondary" onClick={() => setConfirmed(null)}>{pick('Отменить', 'Ýatyrmak')}</button>
          <button className="button button-primary" disabled={!canPublish || command.busy} onClick={() => void publish()}>
            {category.is_published ? pick('Подтвердить снятие с публикации', 'Çapdan aýyrmagy tassyklamak') : pick('Подтвердить публикацию', 'Çap etmegi tassyklamak')}
          </button>
        </>}
      </div>
      <CommandNotice command={command} />
    </CatalogPanel>
  )
}

export function CategoryRules(props: CategorySnapshot) {
  return <><Publication {...props} /><Requirements {...props} /><Policies {...props} /></>
}
