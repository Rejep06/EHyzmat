import type { FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useEffectiveAccess } from '../auth/effective-access'
import type { components } from '../api/schema'
import { useLanguage } from '../i18n'
import { AuditedProjection } from '../shared/AuditedProjection'
import { CursorNav, localDate, queryPath } from '../shared/operations'
import { preciseMinorAmount } from '../shared/money'
import { coverageStatus, insuranceApi, insuranceRoute, uuid } from './contract'

type Schemas = components['schemas']
type Partner = Schemas['PartnerRecord']
type Product = Schemas['ProductRecord']
type Policy = Schemas['PolicyRecord']
type Coverage = Schemas['CoverageRecord']
type OrderCoverage = Schemas['OrderCoverageRecords']
type RecordItem = Partner | Product | Policy | Coverage
type RecordPage = { results: RecordItem[]; next_cursor: string | null }
type RegistrySection = 'partners' | 'products' | 'policies' | 'coverage'
type Pick = ReturnType<typeof useLanguage>['pick']

const paths: Record<RegistrySection, string> = {
  partners: 'partners',
  products: 'product-versions',
  policies: 'policies',
  coverage: 'coverages',
}
const reasons = [
  ['Reconcile documented insurance records', ['Сверка страховых документов', 'Ätiýaçlandyryş resminamalaryny deňeşdirmek']],
  ['Review insurance records for an assigned case', ['Проверка записей по страховому делу', 'Ätiýaçlandyryş işi boýunça ýazgylary barlamak']],
] as const

function recordName(record: RecordItem, pick: Pick) {
  if ('display_name' in record) return record.display_name
  if ('order_id' in record) return pick('Покрытие по заказу', 'Sargyt boýunça gorag')
  return pick('Страховой полис', 'Ätiýaçlandyryş polisi')
}

function documentaryStatus(record: Policy | Coverage, pick: Pick) {
  switch (record.confirmation_state) {
    case 'DOCUMENTED_CONFIRMATION': return pick('Документально подтверждено', 'Resminama bilen tassyklandy')
    case 'SYNTHETIC_RECORD': return pick('Тестовая запись', 'Synag ýazgysy')
    default: return pick('Подтверждающий документ отсутствует', 'Tassyklaýjy resminama ýok')
  }
}

function RegistryTable({ rows, section, synthetic }: { rows: RecordItem[]; section: RegistrySection; synthetic: boolean }) {
  const { pick, locale } = useLanguage()
  if (!rows.length) return <p role="status">{pick('Доступных записей нет.', 'Elýeterli ýazgy ýok.')}</p>
  return <div className="op-table" role="region" tabIndex={0} aria-label={pick('Страховые записи', 'Ätiýaçlandyryş ýazgylary')}>
    <table>
      <thead><tr>
        <th scope="col">{pick('Запись', 'Ýazgy')}</th>
        <th scope="col">{pick('Версия', 'Wersiýa')}</th>
        <th scope="col">{pick('Внесена · Ашхабад', 'Goşuldy · Aşgabat')}</th>
        <th scope="col">{pick('Подтверждение', 'Tassyklama')}</th>
      </tr></thead>
      <tbody>{rows.map((row) => <tr key={row.id}>
        <td><Link to={queryPath(`${insuranceRoute}/${section}`, { selected: row.id, synthetic: synthetic ? 'true' : null })}>
          {recordName(row, pick)}
          {('order_id' in row || 'product_version' in row) && <> · {row.id.slice(0, 8)}</>}
        </Link></td>
        <td>{row.version}</td>
        <td>{localDate(row.recorded_at, locale)}</td>
        <td>{'confirmation_state' in row ? documentaryStatus(row, pick) : row.synthetic ? pick('Тестовая запись', 'Synag ýazgysy') : '—'}</td>
      </tr>)}</tbody>
    </table>
  </div>
}

function RecordDetail({ item, synthetic }: { item: RecordItem; synthetic: boolean }) {
  const { locale, pick } = useLanguage()
  return <>
    <h3>{recordName(item, pick)}</h3>
    <dl className="op-facts">
      <div><dt>{pick('Номер записи', 'Ýazgynyň belgisi')}</dt><dd>{item.id}</dd></div>
      <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{item.version}</dd></div>
      <div><dt>{pick('Внесена · Ашхабад', 'Goşuldy · Aşgabat')}</dt><dd>{localDate(item.recorded_at, locale)}</dd></div>
      {'confirmation_state' in item && <div><dt>{pick('Подтверждение', 'Tassyklama')}</dt><dd>{documentaryStatus(item, pick)}</dd></div>}
      {'external_reference_masked' in item && <>
        <div><dt>{pick('Номер документа', 'Resminamanyň belgisi')}</dt><dd>{item.external_reference_masked || '—'}</dd></div>
        <div><dt>{pick('Выдан · Ашхабад', 'Berildi · Aşgabat')}</dt><dd>{localDate(item.issued_at, locale)}</dd></div>
        <div><dt>{pick('С · Ашхабад', 'Başlangyjy · Aşgabat')}</dt><dd>{localDate(item.starts_at, locale)}</dd></div>
        <div><dt>{pick('По · Ашхабад', 'Soňy · Aşgabat')}</dt><dd>{localDate(item.ends_at, locale)}</dd></div>
        <div><dt>{pick('Версия программы', 'Maksatnamanyň wersiýasy')}</dt><dd>{item.product_version}</dd></div>
      </>}
      {'order_id' in item && <>
        <div><dt>{pick('Заказ', 'Sargyt')}</dt><dd><Link to={queryPath(`${insuranceRoute}/coverage`, { order: item.order_id, synthetic: synthetic ? 'true' : null })}>
          {pick('Проверить покрытие заказа', 'Sargydyň goragyny barlamak')}
        </Link></dd></div>
        <div><dt>{pick('Версия условий', 'Şertleriň wersiýasy')}</dt><dd>{item.terms_version}</dd></div>
        <div><dt>{pick('Начало риска · Ашхабад', 'Töwekgelçiligiň başy · Aşgabat')}</dt><dd>{localDate(item.risk_starts_at, locale)}</dd></div>
        <div><dt>{pick('Конец риска · Ашхабад', 'Töwekgelçiligiň soňy · Aşgabat')}</dt><dd>{localDate(item.risk_ends_at, locale)}</dd></div>
      </>}
      {'limit_minor' in item && <>
        <div><dt>{pick('Действует с · Ашхабад', 'Başlangyjy · Aşgabat')}</dt><dd>{localDate(item.valid_from, locale)}</dd></div>
        <div><dt>{pick('Действует по · Ашхабад', 'Soňy · Aşgabat')}</dt><dd>{localDate(item.valid_until, locale)}</dd></div>
        <div><dt>{pick('Лимит, мин. ед.', 'Çäk, iň kiçi birlik')}</dt><dd>{item.limit_minor == null ? '—' : `${preciseMinorAmount(item.limit_minor, locale)} ${item.currency}`}</dd></div>
      </>}
    </dl>
  </>
}

export function InsuranceRegistry({ section }: { section: RegistrySection }) {
  const { pick } = useLanguage()
  const { access, status } = useEffectiveAccess()
  const allowed = access?.rules.some(rule =>
    (rule.role === 'SUPER_ADMIN' || rule.role === 'INSURANCE_OPERATOR') && rule.actions.includes('insurance.records.read'),
  ) ?? false
  const [params, setParams] = useSearchParams()
  const synthetic = params.get('synthetic') === 'true'
  const selected = uuid.safeParse(params.get('selected')).data
  const order = section === 'coverage' ? uuid.safeParse(params.get('order')).data : undefined
  const list = `${insuranceApi}/${paths[section]}`
  const cursor = params.get('cursor') || undefined
  const mode = { synthetic: String(synthetic) }
  const collectionParams = { ...mode, limit: 20, cursor }
  const path = order ? queryPath(`${insuranceApi}/orders/${order}/coverage`, collectionParams)
    : selected ? queryPath(list + '/' + selected, mode) : queryPath(list, collectionParams)
  const accessProps = { path, allowed, loading: status === 'loading', reasons }

  function selectOrder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const parsed = uuid.safeParse(String(new FormData(event.currentTarget).get('order') ?? '').trim())
    if (parsed.success) setParams({ order: parsed.data, ...(synthetic && { synthetic: 'true' }) })
  }

  return <div className="op-stack">
    <label>
      {pick('Вид данных', 'Maglumat görnüşi')}{' '}
      <select value={String(synthetic)} onChange={(event) => setParams(event.target.value === 'true' ? { synthetic: 'true' } : {})}>
        <option value="false">{pick('Рабочие записи', 'Iş ýazgylary')}</option>
        <option value="true">{pick('Тестовые записи', 'Synag ýazgylary')}</option>
      </select>
    </label>
    {synthetic && <p className="op-notice op-blocked" role="status">{pick('Тестовые записи · DEV/TEST', 'Synag ýazgylary · DEV/TEST')}</p>}
    {(selected || order) && <Link to={queryPath(`${insuranceRoute}/${section}`, { synthetic: synthetic ? 'true' : null })}>
      {pick('К списку', 'Sanawa dolanmak')}
    </Link>}
    {section === 'coverage' && allowed && <form className="op-form" key={order ?? 'list'} onSubmit={selectOrder}>
      <label>{pick('Номер заказа для проверки покрытия', 'Goragy barlamak üçin sargyt belgisi')}
        <input name="order" defaultValue={order} pattern="[0-9a-fA-F-]{36}" required />
      </label>
      <button type="submit" className="button button-secondary">{pick('Найти заказ', 'Sargydy tapmak')}</button>
    </form>}
    {order ? <AuditedProjection<OrderCoverage> key={path} {...accessProps}>{(item) => <>
      <h3>{coverageStatus(item.coverage_state, pick)}</h3>
      <dl className="op-facts">
        <div><dt>{pick('Версия заказа', 'Sargydyň wersiýasy')}</dt><dd>{item.order_version}</dd></div>
        <div><dt>{pick('Версия согласованных условий', 'Ylalaşylan şertleriň wersiýasy')}</dt><dd>{item.terms_version ?? '—'}</dd></div>
      </dl>
      <RegistryTable rows={item.results} section={section} synthetic={synthetic} />
      <CursorNav next={item.next_cursor} />
    </>}</AuditedProjection> : selected ? (
      <AuditedProjection<RecordItem> key={path} {...accessProps}
        bodyPurpose={section === 'policies' ? 'CASE_REVIEW' : undefined}>{(item) => <RecordDetail item={item} synthetic={synthetic} />}</AuditedProjection>
    ) : <AuditedProjection<RecordPage> key={path} {...accessProps}>{(item) => <>
      <RegistryTable rows={item.results} section={section} synthetic={synthetic} />
      <CursorNav next={item.next_cursor} />
    </>}</AuditedProjection>}
  </div>
}
