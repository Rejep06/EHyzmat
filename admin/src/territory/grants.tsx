import { ReferenceInput } from '../shared/ReferenceInput'
import { useEffect, useRef, useState } from 'react'
import { KeyRound, ShieldCheck } from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useEffectiveAccess } from '../auth/effective-access'
import { useLanguage } from '../i18n'
import { listGrants, sendGrant, type Grant, type GrantCommand } from './api'
import { TerritoryConfirm, TerritoryNotice } from './ui'
import { permissionLabels } from './permission-labels'
import { assignablePermissionGroups, buildGrantInput, grantRoles, grantSchema, type GrantFormInput } from './validation'

const roles = {
  SUPER_ADMIN: ['Владелец', 'Eýe'],
  REGIONAL_MANAGER: ['Управляющий регионом', 'Sebit dolandyryjysy'],
  CATEGORY_MANAGER: ['Управляющий категорией', 'Kategoriýa dolandyryjysy'],
  SUPPORT: ['Поддержка', 'Goldaw'],
  MODERATOR: ['Модератор', 'Moderator'],
  FINANCE_VIEWER: ['Просмотр финансов', 'Maliýe maglumatlaryny görmek'],
  INSURANCE_OPERATOR: ['Оператор страхования', 'Ätiýaçlandyryş operatory'],
} as const

type Pick = ReturnType<typeof useLanguage>['pick']

function roleName(role: Grant['role'], pick: Pick) {
  const labels = roles[role]
  return labels ? pick(labels[0], labels[1]) : role
}

function grantIssue(issue: string, pick: Pick) {
  switch (issue) {
    case 'SELF': return pick('Назначать права самому себе нельзя.', 'Özüňize ygtyýar bermek bolmaýar.')
    case 'REGIONAL': return pick('Укажите только регион для регионального управляющего.', 'Sebit dolandyryjysy üçin diňe sebiti görkeziň.')
    case 'CATEGORY': return pick('Укажите только категорию для управляющего категорией.', 'Kategoriýa dolandyryjysy üçin diňe kategoriýany görkeziň.')
    case 'JOBS': return pick('Права вакансий выдаются отдельным назначением.', 'Iş bildirişleriniň ygtyýarlary aýratyn bellenýär.')
    case 'EXPIRY': return pick('Укажите срок окончания в будущем.', 'Geljekdäki gutarýan möhleti görkeziň.')
    default: return pick('Проверьте UUID, срок действия, основания и права.', 'UUID-ni, möhleti, sebäbi we ygtyýarlary barlaň.')
  }
}

function GrantForm({ actorId, onCommand }: { actorId: string; onCommand: (command: GrantCommand) => void }) {
  const { pick } = useLanguage()
  const { register, watch, setValue, handleSubmit, formState: { errors } } = useForm<GrantFormInput>({
    resolver: zodResolver(grantSchema),
    defaultValues: { userId: '', role: 'SUPPORT', regionId: '', categoryId: '', permissions: [], expiry: '', reason: '' },
  })
  const [validation, setValidation] = useState('')
  const role = watch('role')
  const chosen = watch('permissions')
  const roleInput = register('role')

  function submit(fields: GrantFormInput) {
    const input = buildGrantInput(fields, actorId)
    if (typeof input === 'string') setValidation(grantIssue(input, pick))
    else {
      setValidation('')
      onCommand({ action: 'assign', body: input, idempotencyKey: crypto.randomUUID() })
    }
  }

  return (
    <form className="territory-fields" onSubmit={handleSubmit(submit)}>
      <label className="field">{pick('UUID пользователя', 'Ulanyjynyň UUID-si')}<input {...register('userId')} required aria-invalid={Boolean(errors.userId)} /></label>
      <div className="field"><label htmlFor="staff-grant-role">{pick('Роль', 'Wezipe')}</label>
        <select id="staff-grant-role" {...roleInput} onChange={(event) => {
          void roleInput.onChange(event)
          if (event.target.value === 'REGIONAL_MANAGER') setValue('categoryId', '')
          if (event.target.value === 'CATEGORY_MANAGER') {
            setValue('regionId', '')
            setValue('permissions', watch('permissions').filter((permission) => !permission.startsWith('jobs.')))
          }
        }}>
          {grantRoles.map((value) => <option key={value} value={value}>{roleName(value, pick)}</option>)}
        </select>
      </div>
      {role !== 'CATEGORY_MANAGER' && <label className="field">{pick('UUID региона', 'Sebitiň UUID-si')}
        <ReferenceInput kind="regions" {...register('regionId')} aria-invalid={Boolean(errors.regionId)} required={role === 'REGIONAL_MANAGER'} />
      </label>}
      {role !== 'REGIONAL_MANAGER' && <label className="field">{pick('UUID категории', 'Kategoriýanyň UUID-si')}
        <ReferenceInput kind="categories" {...register('categoryId')} aria-invalid={Boolean(errors.categoryId)} required={role === 'CATEGORY_MANAGER'} />
      </label>}
      <p className="territory-meta">{pick('Если указаны регион и категория, право действует только при совпадении обоих. Пустая область означает отсутствие ограничения на этом уровне.',
        'Sebit we kategoriýa görkezilse, ygtyýar diňe ikisi gabat gelende hereket edýär. Boş çäk bu derejede çäklendirmäniň ýokdugyny aňladýar.')}</p>
      <fieldset className="territory-permissions">
        <legend>{pick('Разрешения', 'Ygtyýarlar')}</legend>
        <p className="territory-meta">{pick('Выбрано разрешений', 'Saýlanan ygtyýarlar')} · {chosen.length}</p>
        {assignablePermissionGroups.map(({ id, labels, actions }) => {
          const available = actions.filter((permission) => role !== 'CATEGORY_MANAGER' || !permission.startsWith('jobs.'))
          if (!available.length) return null
          return (
            <details className="territory-permission-group" key={id} open={id === 'registry'}>
              <summary>{pick(labels[0], labels[1])}</summary>
              <div className="territory-permission-actions">
                {available.map((permission) => {
                  const labels = permissionLabels[permission]
                  const title = labels ? pick(labels[0], labels[1]) : undefined
                  return (
                    <label className="territory-check" key={permission}>
                      <input type="checkbox" value={permission} aria-label={title} {...register('permissions')} />
                      <span className="territory-permission-label">
                        {title && <span>{title}</span>}
                        <code className={title ? 'territory-meta' : undefined}>{permission}</code>
                      </span>
                    </label>
                  )
                })}
              </div>
            </details>
          )
        })}
      </fieldset>
      <label className="field">{pick('Срок действия', 'Hereket möhleti')}
        <input {...register('expiry')} aria-describedby="grant-expiry-hint" aria-invalid={Boolean(errors.expiry)} placeholder="2027-01-01T09:30:00+05:00" />
      </label>
      <small id="grant-expiry-hint">{pick('Оставьте пустым для бессрочного назначения или укажите дату со смещением от UTC. Ашхабад UTC+05:00.',
        'Möhletsiz bellemek üçin boş goýuň ýa-da UTC süýşmesi bilen senäni görkeziň. Aşgabat UTC+05:00.')}</small>
      <label className="field">{pick('Основание', 'Esas')}
        <textarea {...register('reason')} required maxLength={500} rows={3} aria-invalid={Boolean(errors.reason)} />
      </label>
      {(validation || Object.keys(errors).length > 0) && <p role="alert">{validation || grantIssue('INVALID', pick)}</p>}
      <button className="button button-primary" type="submit">{pick('Проверить назначение', 'Wezipä bellemäni barla')}</button>
    </form>
  )
}

function GrantCommands({ actorId, revoke, onRevokeClosed, refresh }: {
  actorId: string; revoke: Grant | null; onRevokeClosed: () => void; refresh: () => Promise<void>
}) {
  const { pick } = useLanguage()
  const { withStepUp, scopeKey } = useAuth()
  const queryClient = useQueryClient()
  const unresolvedKey = ['staff-grant-command', scopeKey] as const
  const unresolved = useQuery<GrantCommand | null>({
    queryKey: unresolvedKey,
    enabled: false,
    gcTime: Infinity,
    queryFn: async () => null,
  }).data ?? null
  const [pending, setPending] = useState<GrantCommand | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [newGrant, setNewGrant] = useState(false)
  const [formRevision, setFormRevision] = useState(0)
  const operation = useRef<AbortController | null>(null)
  const revokeReason = useForm<{ reason: string }>({
    resolver: zodResolver(z.object({ reason: z.string().trim().min(1).max(500) })),
    defaultValues: { reason: '' },
  })
  useEffect(() => () => operation.current?.abort(), [])

  async function execute(command: GrantCommand) {
    if (operation.current) return
    const abort = new AbortController()
    operation.current = abort
    setBusy(true)
    setError(null)
    queryClient.setQueryData(unresolvedKey, command)
    try {
      await withStepUp(() => {
        abort.signal.throwIfAborted()
        return sendGrant(command, abort.signal)
      }, abort.signal)
      abort.signal.throwIfAborted()
      queryClient.setQueryData(unresolvedKey, null)
      setPending(null)
      setNewGrant(false)
      setFormRevision((revision) => revision + 1)
      revokeReason.reset()
      onRevokeClosed()
      await refresh()
    } catch (failure) {
      if (abort.signal.aborted) return
      setPending(null)
      setError(failure)
      const retryable = failure instanceof ApiError && (failure.unknownResult || failure.status === 429 ||
        (unresolved && ['CSRF_FAILED', 'MFA_CANCELLED'].includes(failure.code)))
      if (!retryable) queryClient.setQueryData(unresolvedKey, null)
    } finally {
      if (operation.current === abort) operation.current = null
      setBusy(false)
    }
  }

  const needsRecovery = unresolved !== null && !busy
  const preview = pending?.action === 'assign'
    ? { user: pending.body.user_id, region: pending.body.region_id, category: pending.body.category_id, role: pending.body.role, permissions: pending.body.permissions }
    : pending?.action === 'revoke' ? {
      user: pending.grant.user_id, region: pending.grant.region_id, category: pending.grant.category_id,
      role: pending.grant.role, permissions: pending.grant.permissions,
    } : null

  return (
    <>
      {error != null && <TerritoryNotice error={error} />}
      {needsRecovery && unresolved && <div className="territory-notice" role="status">
        <p>{pick('Исход команды требует подтверждения. Повтор сохраняет то же основание, область и ключ команды.',
          'Buýrugyň netijesi tassyklanmaly. Gaýtalamada şol bir esas, çäk we buýruk açary ulanylýar.')}</p>
        <button type="button" className="button button-secondary" onClick={() => setPending(unresolved)} disabled={busy}>
          {pick('Проверить той же командой', 'Şol bir buýruk bilen barla')}
        </button>
      </div>}
      {!needsRecovery && <button type="button" className="button button-primary" disabled={busy} onClick={() => {
        onRevokeClosed()
        setNewGrant((visible) => !visible)
      }}><KeyRound size={16} aria-hidden="true" />{pick('Назначить права', 'Ygtyýar belle')}</button>}
      {!needsRecovery && !revoke && newGrant && <GrantForm key={formRevision} actorId={actorId} onCommand={setPending} />}
      {!needsRecovery && revoke && <form className="territory-fields" onSubmit={revokeReason.handleSubmit((body) => setPending({
        action: 'revoke', body, grant: revoke, idempotencyKey: crypto.randomUUID(),
      }))}>
        <h3>{pick('Отозвать назначение', 'Wezipäni yzyna al')}</h3>
        <p className="territory-meta">{revoke.user_id} · {roleName(revoke.role, pick)}</p>
        <label className="field">{pick('Основание отзыва', 'Yzyna almagyň esasy')}
          <textarea {...revokeReason.register('reason')} maxLength={500} rows={2} required />
        </label>
        <div className="territory-actions">
          <button type="button" className="button button-secondary" onClick={() => {
            revokeReason.reset()
            onRevokeClosed()
          }}>{pick('Отмена', 'Ýatyr')}</button>
          <button type="submit" className="button button-primary">{pick('Проверить отзыв', 'Yzyna almagy barla')}</button>
        </div>
      </form>}
      {pending && preview && <TerritoryConfirm title={pending.action === 'assign'
        ? pick('Подтвердить назначение прав', 'Ygtyýar bellemegi tassykla')
        : pick('Подтвердить отзыв прав', 'Ygtyýary yzyna almagy tassykla')}
      busy={busy} onCancel={() => setPending(null)} onConfirm={() => void execute(pending)}>
        <dl className="territory-dl">
          <dt>{pick('Пользователь', 'Ulanyjy')}</dt><dd>{preview.user}</dd>
          <dt>{pick('Роль', 'Wezipe')}</dt><dd>{roleName(preview.role, pick)}</dd>
          <dt>{pick('Регион', 'Sebit')}</dt><dd>{preview.region || pick('Любой', 'Islendik')}</dd>
          <dt>{pick('Категория', 'Kategoriýa')}</dt><dd>{preview.category || pick('Любая', 'Islendik')}</dd>
          <dt>{pick('Разрешения', 'Ygtyýarlar')}</dt><dd>{preview.permissions.join(', ')}</dd>
          <dt>{pick('Основание', 'Esas')}</dt><dd>{pending.body.reason}</dd>
          {pending.action === 'assign' && <><dt>{pick('Срок действия', 'Hereket möhleti')}</dt>
            <dd>{pending.body.expires_at || pick('Бессрочно', 'Möhletsiz')}</dd></>}
        </dl>
      </TerritoryConfirm>}
    </>
  )
}

function GrantDirectory({ actorId }: { actorId: string }) {
  const { pick, locale } = useLanguage()
  const { scopeKey } = useAuth()
  const { refresh: refreshEffectiveAccess } = useEffectiveAccess()
  const [search] = useSearchParams()
  const [revoke, setRevoke] = useState<Grant | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const cursor = search.get('cursor')
  const query = useQuery({
    queryKey: ['staff-grants', scopeKey, cursor],
    queryFn: ({ signal }) => listGrants(cursor, signal),
    gcTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
  })
  const access = query.isFetchedAfterMount && !query.isError ? query.data?.data : undefined
  const data = !query.isFetching ? access : undefined
  const clock = new Intl.DateTimeFormat(locale, { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ashgabat' })

  function status(grant: Grant) {
    if (grant.revoked_at) return pick('Отозвано', 'Yzyna alyndy')
    if (grant.expires_at && Date.parse(grant.expires_at) <= Date.now()) return pick('Истекло', 'Möhleti gutardy')
    if (Date.parse(grant.starts_at) > Date.now()) return pick('Запланировано', 'Meýilleşdirildi')
    return pick('Действует', 'Hereket edýär')
  }

  return (
    <>
      {confirmed && <TerritoryNotice message={pick('Сервер подтвердил изменение прав.', 'Serwer ygtyýarlaryň üýtgedilendigini tassyklady.')} />}
      {query.isFetching && <p role="status">{pick('Загрузка назначений…', 'Wezipeler ýüklenýär…')}</p>}
      {query.isError && <TerritoryNotice error={query.error} retry={() => void query.refetch()} />}
      {access && (
        <section className="territory-panel">
          <GrantCommands key={scopeKey} actorId={actorId} revoke={revoke} onRevokeClosed={() => setRevoke(null)} refresh={async () => {
            setConfirmed(true)
            await query.refetch()
            refreshEffectiveAccess()
          }} />
        </section>
      )}
      {data?.results.length === 0 && <p role="status">{pick('В текущем списке нет назначений.', 'Häzirki sanawda wezipe ýok.')}</p>}
      {!!data?.results.length && (
        <section className="territory-panel">
          <div className="territory-table" role="region" tabIndex={0} aria-label={pick('Список назначений', 'Wezipeleriň sanawy')}>
            <table>
              <thead><tr><th scope="col">{pick('Пользователь и роль', 'Ulanyjy we wezipe')}</th>
                <th scope="col">{pick('Область и разрешения', 'Çäk we ygtyýarlar')}</th>
                <th scope="col">{pick('Состояние · Ашхабад', 'Ýagdaý · Aşgabat')}</th>
                <th scope="col">{pick('Действие', 'Hereket')}</th></tr></thead>
              <tbody>{data.results.map((grant) => (
                <tr key={grant.id}>
                  <td><strong>{roleName(grant.role, pick)}</strong><br /><small className="territory-sensitive">{grant.user_id}</small></td>
                  <td><dl className="territory-dl">
                    <dt>{pick('Регион', 'Sebit')}</dt><dd className="territory-sensitive">{grant.region_id || pick('Любой', 'Islendik')}</dd>
                    <dt>{pick('Категория', 'Kategoriýa')}</dt><dd className="territory-sensitive">{grant.category_id || pick('Любая', 'Islendik')}</dd>
                    <dt>{pick('Разрешения', 'Ygtyýarlar')}</dt><dd><code>{grant.permissions.join(', ')}</code></dd>
                    <dt>{pick('Основание', 'Esas')}</dt><dd className="territory-sensitive">{grant.reason}</dd>
                  </dl></td>
                  <td>{status(grant)}{grant.expires_at && Number.isFinite(Date.parse(grant.expires_at)) && (
                    <><br /><small>{clock.format(new Date(grant.expires_at))}</small></>
                  )}</td>
                  <td>{!grant.revoked_at && grant.role !== 'SUPER_ADMIN' && grant.user_id !== actorId && (
                    <button type="button" className="button button-secondary" onClick={() => setRevoke(grant)}>{pick('Отозвать', 'Yzyna al')}</button>
                  )}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {(cursor || data.next_cursor) && <nav className="territory-pagination" aria-label={pick('Страницы назначений', 'Wezipeleriň sahypalary')}>
            {cursor && <Link to="/staff/grants">{pick('В начало', 'Başyna')}</Link>}
            {data.next_cursor && <Link to={'?' + new URLSearchParams({ cursor: data.next_cursor })}>{pick('Следующая страница', 'Indiki sahypa')}</Link>}
          </nav>}
        </section>
      )}
    </>
  )
}

export function GrantsPage() {
  const { pick } = useLanguage()
  const { user } = useAuth()
  return (
    <section className="territory-page">
      <header className="territory-heading">
        <ShieldCheck size={22} aria-hidden="true" />
        <h1>{pick('Сотрудники и права', 'Işgärler we ygtyýarlar')}</h1>
      </header>
      {user?.roles.includes('SUPER_ADMIN') ? <GrantDirectory key={user.id} actorId={user.id} /> : (
        <TerritoryNotice error={new ApiError({ code: 'FORBIDDEN_SCOPE', status: 403 })} />
      )}
    </section>
  )
}
