import { ReferenceInput } from '../shared/ReferenceInput'
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { Link, NavLink, Navigate, Route, Routes, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/http'
import type { components } from '../api/schema'
import { useEffectiveAccess } from '../auth/effective-access'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { CursorNav, FetchStatus, idSegment, localDate, OpPage, Panel, queryPath, useScopedRead, uuid } from '../shared/operations'
import { casePath } from '../users/verification-api'
import { stateLabel, useScopeLabels } from '../users/verification-presentation'

type Person = components['schemas']['AdminUserEntry']
type Executor = components['schemas']['AdminExecutorEntry']
type Service = components['schemas']['AdminExecutorServiceEntry']

export const executorPath = (id: string) => '/people/executors/' + idSegment(id)
const userPath = (id: string) => '/people/users/' + idSegment(id)

function statusText(status: Person['status'], pick: ReturnType<typeof useLanguage>['pick']) {
  switch (status) {
    case 'ACTIVE': return pick('Активен', 'Işjeň')
    case 'SUSPENDED': return pick('Приостановлен', 'Togtadylan')
    default: return pick('Статус неизвестен', 'Ýagdaý näbelli')
  }
}

function identityText(status: Executor['identity_status'], pick: ReturnType<typeof useLanguage>['pick']) {
  switch (status) {
    case 'VERIFIED': return pick('Подтверждена', 'Tassyklandy')
    case 'EXPIRED': return pick('Подтверждение истекло', 'Tassyklama möhleti gutardy')
    case 'UNVERIFIED': return pick('Ожидает подтверждения', 'Tassyklama garaşýar')
    default: return pick('Статус неизвестен', 'Ýagdaý näbelli')
  }
}

function Fact({ title, children }: { title: string; children: ReactNode }) {
  return <div><dt>{title}</dt><dd>{children}</dd></div>
}

function Table({ columns, children }: { columns: string[]; children: ReactNode }) {
  const { pick } = useLanguage()
  return (
    <div className="op-table" role="region" tabIndex={0} aria-label={pick('Реестр', 'Sanaw')}>
      <table><thead><tr>{columns.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead><tbody>{children}</tbody></table>
    </div>
  )
}

function useRegistryPage<T>(key: string[], endpoint: string, allow: boolean, fields: Record<string, string>) {
  const [params, setParams] = useSearchParams()
  const cursor = params.get('cursor')
  const query = useScopedRead<T>(key, allow ? queryPath(endpoint, { ...fields, cursor, limit: 40 }) : null)
  const resetCursor = cursor && query.error instanceof ApiError &&
    (query.error.status === 400 || query.error.code === 'ACCESS_CHANGED')
  useEffect(() => {
    if (resetCursor) {
      const next = new URLSearchParams(params)
      next.delete('cursor')
      setParams(next, { replace: true })
    }
  }, [params, resetCursor, setParams])
  return query
}

function ScopeFields({ region, category }: { region: string; category: string }) {
  const { pick } = useLanguage()
  const names = useScopeLabels()
  return (
    <>
      <label>{pick('Территория', 'Sebit')}
        <ReferenceInput kind="regions" name="region_id" defaultValue={region} list="people-regions"
          placeholder={pick('Выберите из списка или укажите ID', 'Sanawdan saýlaň ýa-da ID görkeziň')} />
      </label>
      <datalist id="people-regions">{names.regions.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</datalist>
      <label>{pick('Категория', 'Kategoriýa')}
        <ReferenceInput kind="categories" name="category_id" defaultValue={category} list="people-categories"
          placeholder={pick('Выберите из списка или укажите ID', 'Sanawdan saýlaň ýa-da ID görkeziň')} />
      </label>
      <datalist id="people-categories">{names.categories.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</datalist>
    </>
  )
}

function AccountLookup() {
  const { pick } = useLanguage()
  const navigate = useNavigate()
  const [bad, setBad] = useState(false)
  function open(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const id = String(new FormData(event.currentTarget).get('account') ?? '').trim()
    if (!uuid.safeParse(id).success) {
      setBad(true)
      return
    }
    navigate(userPath(id))
  }
  return (
    <Panel title={pick('Открыть учётную запись', 'Ulanyjy hasabyny aç')}>
      <form className="op-form" onSubmit={open}>
        <label>{pick('UUID учётной записи', 'Hasabyň UUID-si')}<input name="account" required aria-invalid={bad} /></label>
        <div><button className="button button-secondary" type="submit">{pick('Открыть', 'Aç')}</button></div>
        {bad && <p role="alert">{pick('Укажите корректный UUID.', 'Dogry UUID-ni görkeziň.')}</p>}
      </form>
    </Panel>
  )
}

function Directory({ mode, profileId }: { mode: 'users' | 'executors' | 'services'; profileId?: string }) {
  const { pick, locale } = useLanguage()
  const names = useScopeLabels()
  const [params, setParams] = useSearchParams()
  const [bad, setBad] = useState(false)
  const region = params.get('region_id') ?? ''
  const category = params.get('category_id') ?? ''
  const display = mode === 'executors' ? params.get('display_name') ?? '' : ''
  const status = mode === 'users' ? params.get('status') ?? '' : ''
  const language = mode === 'users' ? params.get('locale') ?? '' : ''
  const scopeOk = [region, category].every((entry) => !entry || uuid.safeParse(entry).success) &&
    (!display || (display.length >= 2 && display.length <= 100)) && ['', 'ACTIVE', 'SUSPENDED'].includes(status) &&
    ['', 'ru', 'tk'].includes(language)
  type Row = Person | Executor | Service
  const path = '/api/v1/admin/' + (mode === 'services' && profileId ? 'executors/' + idSegment(profileId) + '/services' : mode)
  const query = useRegistryPage<{ results: Row[]; next_cursor: string | null }>(
    ['people-directory', mode, profileId ?? ''], path, scopeOk,
    { region_id: region, category_id: category, display_name: display, status, locale: language },
  )
  const page = !query.isError && !query.isFetching ? query.data?.data : undefined
  function filter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const next = new URLSearchParams()
    for (const [name, value] of values) {
      const text = String(value).trim()
      if (text) next.set(name, text)
    }
    if (['region_id', 'category_id'].some((field) => next.has(field) && !uuid.safeParse(next.get(field)).success) ||
      (next.has('display_name') && (next.get('display_name')?.length ?? 0) < 2)) {
      setBad(true)
      return
    }
    setBad(false)
    if (next.toString() === params.toString()) void query.refetch()
    else setParams(next)
  }
  const columns = mode === 'services'
    ? [pick('Услуга', 'Hyzmat'), pick('Территория', 'Sebit'), pick('Включена', 'Işjeň'), pick('Текущий допуск', 'Häzirki rugsat'), pick('Последняя проверка', 'Soňky barlag')]
    : [mode === 'users' ? pick('Учётная запись', 'Hasap') : pick('Исполнитель', 'Ýerine ýetiriji'),
      mode === 'users' ? pick('Статус', 'Ýagdaý') : pick('Статус личности', 'Şahsyýetiň ýagdaýy'),
      pick('Создана · Ашхабад', 'Döredildi · Aşgabat')]

  return (
    <Panel title={mode === 'services' ? pick('Услуги в вашей области', 'Çägiňizdäki hyzmatlar') : undefined}>
      <form className="op-form" onSubmit={filter} key={JSON.stringify([mode, region, category, display, status, language])}>
        <div className="op-grid">
          {mode === 'executors' && (
            <label>{pick('Имя исполнителя', 'Ýerine ýetirijiniň ady')}
              <input name="display_name" defaultValue={display} maxLength={100} />
            </label>
          )}
          <ScopeFields region={region} category={category} />
          {mode === 'users' && <>
            <label>{pick('Статус учётной записи', 'Hasabyň ýagdaýy')}<select name="status" defaultValue={status}>
              <option value="">{pick('Все', 'Ählisi')}</option>
              <option value="ACTIVE">{statusText('ACTIVE', pick)}</option>
              <option value="SUSPENDED">{statusText('SUSPENDED', pick)}</option>
            </select></label>
            <label>{pick('Язык пользователя', 'Ulanyjynyň dili')}<select name="locale" defaultValue={language}>
              <option value="">{pick('Все', 'Ählisi')}</option><option value="ru">Русский</option><option value="tk">Türkmençe</option>
            </select></label>
          </>}
        </div>
        <div className="op-actions">
          <button className="button button-primary" type="submit">{pick('Найти', 'Gözle')}</button>
          <button className="button button-secondary" type="button" onClick={() => setParams({})}>{pick('Сбросить', 'Arassala')}</button>
        </div>
        {(bad || !scopeOk) && <p role="alert">{pick('Проверьте ID области и поисковую строку (от двух символов).',
          'Çägiň ID-sini we gözleg setirini barlaň (azyndan iki nyşan).')}</p>}
      </form>
      <FetchStatus pending={query.isFetching} error={query.isError ? query.error : null} retry={() => void query.refetch()} />
      {page?.results.length === 0 && <p role="status">{pick('В вашей области по этим фильтрам записей нет.', 'Çägiňizde bu süzgüçler boýunça ýazgy ýok.')}</p>}
      {!!page?.results.length && <Table columns={columns}>{page.results.map((row) => (
        <tr key={row.id}>
          {'currently_eligible' in row
            ? <>
              <td><strong>{names.categoryName(row.category_id)}</strong><br /><small>{row.id}</small></td>
              <td>{names.regionName(row.region_id)}</td>
              <td>{row.is_enabled ? pick('Да', 'Hawa') : pick('Нет', 'Ýok')}</td>
              <td>{row.currently_eligible ? pick('Есть', 'Bar') : pick('Отсутствует', 'Ýok')}</td>
              <td>{row.latest_review_id ? (
                <Link to={casePath(row.latest_review_id)}>{stateLabel(row.latest_review_state ?? undefined, pick)}</Link>
              ) : '—'}</td>
            </>
            : 'display_name' in row
              ? <><td><Link to={executorPath(row.id)}>{row.display_name}</Link></td><td>{identityText(row.identity_status, pick)}</td><td>{localDate(row.created_at, locale)}</td></>
              : <><td><Link to={userPath(row.id)}>{row.id}</Link><br /><small>{row.locale === 'tk' ? 'Türkmençe' : 'Русский'}</small></td><td>{statusText(row.status, pick)}</td><td>{localDate(row.created_at, locale)}</td></>}
        </tr>
      ))}</Table>}
      {page && <CursorNav next={page.next_cursor} />}
    </Panel>
  )
}

function PersonDetail({ kind }: { kind: 'users' | 'executors' }) {
  const { id } = useParams()
  const { pick, locale } = useLanguage()
  const selected = id && uuid.safeParse(id).success ? id : null
  const query = useScopedRead<Person | Executor>(
    ['people-detail', kind, selected], selected ? '/api/v1/admin/' + kind + '/' + idSegment(selected) : null,
  )
  const entry = !query.isFetching && !query.isError ? query.data?.data : undefined
  return (
    <>
      <Link to={'/people/' + kind}>{pick('К реестру', 'Sanawa dolan')}</Link>
      {!selected && <p role="alert">{pick('Идентификатор недействителен.', 'Id nädogry.')}</p>}
      <FetchStatus pending={query.isFetching} error={query.isError ? query.error : null} retry={() => void query.refetch()} />
      {entry && <Panel title={'display_name' in entry ? entry.display_name : pick('Учётная запись', 'Ulanyjy hasaby')}>
        <dl className="op-facts">
          <Fact title="ID">{entry.id}</Fact>
          <Fact title={pick('Создана · Ашхабад', 'Döredildi · Aşgabat')}>{localDate(entry.created_at, locale)}</Fact>
          {'display_name' in entry
            ? <>
              <Fact title={pick('Статус личности', 'Şahsyýetiň ýagdaýy')}>{identityText(entry.identity_status, pick)}</Fact>
              {entry.latest_identity_review_id && <Fact title={pick('Последняя проверка личности', 'Soňky şahsyýet barlagy')}>
                <Link to={casePath(entry.latest_identity_review_id)}>{stateLabel(entry.latest_identity_review_state ?? undefined, pick)}</Link>
              </Fact>}
            </>
            : <>
              <Fact title={pick('Статус', 'Ýagdaý')}>{statusText(entry.status, pick)}</Fact>
              <Fact title={pick('Язык пользователя', 'Ulanyjynyň dili')}>{entry.locale === 'tk' ? 'Türkmençe' : 'Русский'}</Fact>
            </>}
        </dl>
      </Panel>}
      {entry && 'display_name' in entry && <Directory key={entry.id} mode="services" profileId={entry.id} />}
    </>
  )
}

function Workspace() {
  const { pick } = useLanguage()
  const access = useEffectiveAccess()
  const executors = access.can('admin.executors.read')
  const users = access.can('admin.users.read')
  const initial = executors ? 'executors' : 'users'
  const unavailable = <p role="alert">{pick('Этот реестр недоступен в вашей области полномочий.',
    'Bu sanaw siziň ygtyýar çägiňizde elýeterli däl.')}</p>
  return (
    <OpPage title={pick('Пользователи и исполнители', 'Ulanyjylar we ýerine ýetirijiler')}>
      {access.status === 'loading' && <p role="status">{pick('Проверяем полномочия…', 'Ygtyýar barlanylýar…')}</p>}
      {access.status === 'unavailable' && (
        <button className="button button-secondary" type="button" onClick={access.refresh}>
          {pick('Повторить проверку полномочий', 'Ygtyýar barlagyny gaýtala')}
        </button>
      )}
      {access.status === 'ready' && (
        <>
          {(executors || users) ? <nav className="op-actions" aria-label={pick('Реестры', 'Sanawlar')}>
            {executors && <NavLink className="button button-secondary" to="/people/executors">{pick('Исполнители', 'Ýerine ýetirijiler')}</NavLink>}
            {users && <NavLink className="button button-secondary" to="/people/users">{pick('Пользователи', 'Ulanyjylar')}</NavLink>}
          </nav> : unavailable}
          {(executors || users) && (
            <Routes>
              <Route index element={<Navigate to={initial} replace />} />
              <Route path="users" element={users ? <><AccountLookup /><Directory key="users" mode="users" /></> : unavailable} />
              <Route path="users/:id" element={users ? <PersonDetail kind="users" /> : unavailable} />
              <Route path="executors" element={executors ? <Directory key="executors" mode="executors" /> : unavailable} />
              <Route path="executors/:id" element={executors ? <PersonDetail kind="executors" /> : unavailable} />
              <Route path="*" element={<Navigate to={'/people/' + initial} replace />} />
            </Routes>
          )}
        </>
      )}
    </OpPage>
  )
}

export function PeopleWorkspace() {
  const { scopeKey } = useAuth()
  return <Workspace key={scopeKey} />
}
