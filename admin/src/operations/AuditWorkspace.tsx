import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { adminRequest, ApiError } from '../api/http'
import type { components } from '../api/schema'
import { useEffectiveAccess } from '../auth/effective-access'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ApiNotice, FetchStatus, localDate, Panel, queryPath, useCommand, useScopedRead } from '../shared/operations'

type AuditPage = components['schemas']['AdminAuditPage']
type Receipt = components['schemas']['AuditExportReceipt']
type Purpose = components['schemas']['AuditExportPurposeEnum']
const path = '/api/v1/admin/audit'
const day = 86_400_000
const domains = [
  ['orders', 'Заказы', 'Sargytlar'], ['appointments', 'Запись', 'Ýazgylar'],
  ['executor', 'Исполнители', 'Ýerine ýetirijiler'], ['complaints', 'Обращения', 'Ýüz tutmalar'],
  ['catalog', 'Каталог', 'Katalog'], ['jobs', 'Вакансии', 'Iş orunlary'],
  ['access', 'Права и ограничения', 'Ygtyýarlar we çäklendirmeler'],
  ['admin', 'Административные действия', 'Dolandyryş hereketleri'],
] as const

function windowFor(days: number) {
  const end = Date.now() - 1000
  return { from_at: new Date(end - days * day).toISOString(), before_at: new Date(end).toISOString() }
}

export function AuditWorkspace() {
  const { can } = useEffectiveAccess()
  const { pick } = useLanguage()
  if (!can('admin.audit.read')) return <Panel title={pick('Журнал действий', 'Hereketleriň žurnaly')}>
    <p>{pick('У вашей учётной записи нет доступа к журналу.', 'Hasabyňyzda žurnaly görmek ygtyýary ýok.')}</p>
    <Link to="/operations/access">{pick('Посмотреть свои права', 'Öz ygtyýarlaryňyzy görmek')}</Link>
  </Panel>
  return <AuditList />
}

function AuditList() {
  const { can } = useEffectiveAccess()
  const { pick, locale } = useLanguage()
  const [days, setDays] = useState(7)
  const [action, setAction] = useState('')
  const [domain, setDomain] = useState('')
  const [filter, setFilter] = useState(() => ({ days: 7, action: '', domain: '', ...windowFor(7) }))
  const [cursor, setCursor] = useState<string | null>(null)
  const { days: appliedDays, ...params } = filter
  const results = useScopedRead<AuditPage>(['audit-list'], queryPath(path, { ...params, cursor, limit: 25 }))
  const data = results.isError ? undefined : results.data?.data

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setCursor(null)
    setFilter({ days, action: action.trim(), domain, ...windowFor(days) })
  }

  return <>
    <Panel title={pick('Журнал действий', 'Hereketleriň žurnaly')}>
      <form className="op-form" onSubmit={apply}>
        <div className="op-grid">
          <label>{pick('Период', 'Döwür')}
            <select value={days} onChange={event => setDays(Number(event.target.value))}>
              <option value={1}>{pick('За 24 часа', '24 sagat')}</option>
              <option value={7}>{pick('За 7 дней', '7 gün')}</option>
              <option value={31}>{pick('За 31 день', '31 gün')}</option>
            </select>
          </label>
          <label>{pick('Раздел', 'Bölüm')}
            <select value={domain} onChange={event => setDomain(event.target.value)}>
              <option value="">{pick('Все разделы', 'Ähli bölümler')}</option>
              {domains.map(([code, ru, tk]) => <option value={code} key={code}>{pick(ru, tk)}</option>)}
            </select>
          </label>
        </div>
        <details>
          <summary>{pick('Поиск по коду действия', 'Hereketiň kody boýunça gözleg')}</summary>
          <label>{pick('Код действия', 'Hereketiň kody')}
            <input value={action} onChange={event => setAction(event.target.value)} pattern="[a-zA-Z0-9_.\x2D]+" maxLength={100} />
          </label>
        </details>
        <div className="op-actions"><button type="submit" className="button button-primary">{pick('Показать', 'Görkezmek')}</button></div>
      </form>
      <FetchStatus pending={results.isPending} error={results.error} retry={() => void results.refetch()} />
      {data?.items.length === 0 && <p>{pick('В журнале за выбранный период нет записей по вашему доступу.',
        'Saýlanan döwürde ygtyýaryňyz boýunça ýazgy ýok.')}</p>}
      {data && data.items.length > 0 && <div className="op-table system-audit-table"><table>
        <thead><tr>
          <th scope="col">{pick('Время · Ашхабад', 'Wagt · Aşgabat')}</th>
          <th scope="col">{pick('Действие', 'Hereket')}</th>
          <th scope="col">{pick('Запись', 'Ýazgy')}</th>
        </tr></thead>
        <tbody>{data.items.map(item => <tr key={item.id}>
          <td>{localDate(item.time, locale)}</td><td>{item.action}</td>
          <td><details><summary>{item.resource_kind}</summary>
            <dl>
              <dt>{pick('ID записи', 'Ýazgynyň ID-si')}</dt><dd>{item.resource_id ?? '—'}</dd>
              <dt>{pick('ID региона', 'Sebitiň ID-si')}</dt><dd>{item.scope.region_id ?? '—'}</dd>
              <dt>{pick('ID категории', 'Kategoriýanyň ID-si')}</dt><dd>{item.scope.category_id ?? '—'}</dd>
              <dt>{pick('ID запроса', 'Talabyň ID-si')}</dt><dd>{item.request_id ?? '—'}</dd>
            </dl>
          </details></td>
        </tr>)}</tbody>
      </table></div>}
      {data && (cursor || data.next_cursor) && <nav className="op-actions" aria-label={pick('Страницы журнала', 'Žurnalyň sahypalary')}>
        {cursor && <button type="button" className="button" onClick={() => setCursor(null)}>{pick('Первая страница', 'Birinji sahypa')}</button>}
        {data.next_cursor && <button type="button" className="button" onClick={() => setCursor(data.next_cursor)}>
          {pick('Следующая страница', 'Indiki sahypa')}
        </button>}
      </nav>}
    </Panel>
    {can('admin.audit.export') && <AuditExport periodDays={appliedDays} filter={params} />}
  </>
}

function AuditExport({ periodDays, filter }: { periodDays: number; filter: ReturnType<typeof windowFor> & { action: string; domain: string } }) {
  const { pick, locale } = useLanguage()
  const { withStepUp } = useAuth()
  const command = useCommand<Receipt>('audit-export')
  const [purpose, setPurpose] = useState<Purpose>('INCIDENT_REVIEW')
  const [reason, setReason] = useState('')
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [downloading, setDownloading] = useState(false)
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])

  function prepared(data: Receipt) {
    setReceipt(data)
    setReason('')
  }

  function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!reason.trim() || periodDays > 7) return
    setReceipt(null)
    setError(null)
    const body: components['schemas']['AuditExportInputRequest'] = {
      ...filter, action: filter.action || undefined, domain: filter.domain || undefined, purpose, reason: reason.trim(),
    }
    void command.execute({ path: path + '/exports', body, idempotent: true }, prepared)
  }

  async function download(exportId: string) {
    if (controller.current) return
    const active = new AbortController()
    controller.current = active
    setDownloading(true)
    setError(null)
    try {
      const result = await withStepUp(() => adminRequest(path + '/exports/download', {
        method: 'POST', body: { export_id: exportId }, responseType: 'blob', signal: active.signal,
      }), active.signal)
      if (active.signal.aborted || document.visibilityState === 'hidden') return
      if (result.data.type.split(';')[0] !== 'text/csv') {
        throw new ApiError({ code: 'INVALID_RESPONSE', requestId: result.requestId })
      }
      const url = URL.createObjectURL(result.data)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = 'hyzmat-audit.csv'
      document.body.append(anchor)
      anchor.click()
      anchor.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 0)
    } catch (failure) {
      if (!active.signal.aborted) {
        setError(failure)
        if (failure instanceof ApiError && [403, 404].includes(failure.status)) setReceipt(null)
      }
    } finally {
      controller.current = null
      if (!active.signal.aborted) setDownloading(false)
    }
  }

  return <Panel title={pick('Выгрузка журнала', 'Žurnaly eksport etmek')}>
    <p>{pick('CSV по выбранным фильтрам. До 7 дней и 500 записей. Готовый файл доступен 10 минут.',
      'Saýlanan süzgüçler boýunça CSV. 7 güne we 500 ýazga çenli. Faýl 10 minut elýeterli.')}</p>
    {periodDays > 7 ? <p>{pick('Выберите в журнале период до 7 дней и нажмите «Показать».',
      'Žurnalda 7 güne çenli döwri saýlap «Görkezmek» düwmesine basyň.')}</p>
      : <form className="op-form" onSubmit={prepare}>
        <label>{pick('Цель выгрузки', 'Eksportyň maksady')}
          <select value={purpose} onChange={event => setPurpose(event.target.value as Purpose)}>
            <option value="INCIDENT_REVIEW">{pick('Разбор инцидента', 'Hadysany öwrenmek')}</option>
            <option value="COMPLIANCE_REVIEW">{pick('Проверка соблюдения правил', 'Düzgünleriň berjaý edilişini barlamak')}</option>
          </select>
        </label>
        <label>{pick('Причина', 'Sebäp')}<textarea required maxLength={500} value={reason} onChange={event => setReason(event.target.value)} /></label>
        <div className="op-actions"><button type="submit" className="button button-primary"
          disabled={!reason.trim() || command.pending || command.feedback.state === 'busy' || downloading}>
          {pick('Подготовить CSV', 'CSV taýýarlamak')}
        </button></div>
      </form>}
    {command.feedback.error instanceof ApiError && command.feedback.error.code === 'EXPORT_TOO_LARGE' &&
      <p role="status">{pick('В выгрузке больше 500 записей. Выберите меньший период или укажите код действия.',
        '500-den köp ýazgy bar. Has gysga döwri saýlaň ýa-da hereketiň koduny ýazyň.')}</p>}
    {command.feedback.error != null && <ApiNotice error={command.feedback.error} />}
    {command.pending && <button type="button" className="button" disabled={command.feedback.state === 'busy'}
      onClick={() => void command.retry(prepared)}>{pick('Повторить тот же запрос', 'Şol talaby gaýtalamak')}</button>}
    {receipt && <div className="op-actions">
      <p role="status">{pick('Записей в файле', 'Faýldaky ýazgylar')} {receipt.row_count} · {pick('Доступен до', 'Elýeterlilik möhleti')} {localDate(receipt.expires_at, locale)}</p>
      <button type="button" className="button button-secondary" disabled={downloading} onClick={() => void download(receipt.id)}>
        {pick('Скачать CSV', 'CSV göçürip almak')}
      </button>
    </div>}
    {error instanceof ApiError && error.status === 404
      ? <p role="alert">{pick('Выгрузка больше недоступна. Подготовьте новый файл.', 'Eksport elýeterli däl. Täze faýl taýýarlaň.')}</p>
      : error != null && <ApiNotice error={error} />}
  </Panel>
}
