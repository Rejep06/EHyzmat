import { Link, useNavigate, useParams } from 'react-router-dom'
import { z } from 'zod'
import { useLanguage } from '../i18n'
import { Crumb, idSegment, localDate, Panel, useCommand, uuid } from '../shared/operations'
import { routes, type Body, type Grant, type Receipt, type ResultPage } from './billing-model'
import {
  BillingList, CommandResult, days, planName, ProtectedBilling, ReadStatus, ReasonField, reason,
  TestOnly, useBillingInvalidate, useBillingRead, useSyntheticBilling, useValidatedBillingForm,
} from './billing-shared'

function GrantList() {
  const { pick, locale } = useLanguage()
  const testMode = useSyntheticBilling()
  return (
    <>
      <BillingList<Grant> title={pick('История ручного доступа', 'El bilen ygtyýaryň taryhy')} path={routes.grants}
        actions={<TestOnly active={testMode}><div><Link className="button" to="/billing/grants/new">{pick('Выдать тестовый Standard', 'Synag Standard-y bermek')}</Link></div></TestOnly>}>
        {(rows) => <ul className="billing-list">
          {rows.map((grant) => <li key={grant.id}>
            <div>
              <Link to={`/billing/grants/${grant.id}`}>{planName(grant.plan_code, pick)}</Link>
              <div className="op-muted billing-private-id">{grant.user_id}</div>
            </div>
            <span>{grant.revoked_at ? pick('Отозван', 'Yzyna alyndy') : localDate(grant.ends_at, locale)} · Asia/Ashgabat</span>
          </li>)}
        </ul>}
      </BillingList>
    </>
  )
}

export function BillingGrants() {
  const { pick } = useLanguage()
  return <ProtectedBilling title={pick('Данные по ручным правам', 'El bilen berilýän ygtyýar maglumatlary')}><GrantList /></ProtectedBilling>
}

function GrantCreate() {
  const { pick } = useLanguage()
  const navigate = useNavigate()
  const testMode = useSyntheticBilling()
  const permitted = useBillingRead<ResultPage<Grant>>(testMode ? routes.grants + '?limit=1' : null)
  const ready = permitted.isSuccess && !permitted.isFetching
  const action = useCommand<Receipt>('billing:grant:new')
  const invalidate = useBillingInvalidate()
  const onSuccess = (receipt: Receipt) => {
    invalidate()
    if (uuid.safeParse(receipt.object_id).success) navigate(`/billing/grants/${receipt.object_id}`)
  }
  const form = useValidatedBillingForm(z.object({
    user_id: uuid, duration_days: days, reason, confirm: z.literal('synthetic'),
  }), (value) => {
    const body: Body<'createAdminManualSubscriptionGrant'> = {
      user_id: value.user_id, duration_days: value.duration_days, plan_code: 'EXECUTOR_STANDARD', reason: value.reason,
    }
    if (testMode && ready) void action.execute({ path: routes.grants, body, idempotent: true }, onSuccess)
  })

  return (
    <Panel title={pick('Выдача ручного Standard', 'Standard-y el bilen bermek')}>
      <TestOnly active={testMode}>
        <ReadStatus query={permitted} />
        {ready && <form className="op-form billing-form" onSubmit={form.onSubmit}>
          <fieldset disabled={action.feedback.state === 'busy' || action.pending}>
            <p className="op-muted">{pick('Сервер назначает период после уже выданных прав при их наличии. Эта операция не оформляет продажу или страховой полис.',
              'Öň berlen ygtyýar bar bolsa, serwer döwri şondan soň belleýär. Bu amal satuwy ýa-da ätiýaçlandyryş polisini resmileşdirmeýär.')}</p>
            <label>{pick('UUID тестового пользователя', 'Synag ulanyjysynyň UUID-si')}<input name="user_id" required autoComplete="off" /></label>
            <label>{pick('Длительность ручного доступа, дней', 'El bilen berilýän ygtyýaryň dowamlylygy, gün')}
              <input name="duration_days" type="number" min={1} max={366} required />
            </label>
            <ReasonField />
            <label className="billing-confirm"><input name="confirm" value="synthetic" type="checkbox" required />
              {pick('UUID относится к синтетическому пользователю.', 'UUID emeli ulanyja degişli.')}</label>
            {form.error && <p className="op-notice op-error" role="alert">{form.error}</p>}
            <button type="submit" className="button button-primary">{pick('Подтвердить выдачу Standard', 'Standard berilmegini tassyklamak')}</button>
          </fieldset>
        </form>}
        <CommandResult action={action} onSuccess={onSuccess} />
      </TestOnly>
    </Panel>
  )
}

function RevokeForm({ path, etag, refresh }: { path: string; etag: string | null; refresh: () => void }) {
  const { pick } = useLanguage()
  const testMode = useSyntheticBilling()
  const action = useCommand<Receipt>(path + ':revoke')
  const invalidate = useBillingInvalidate()
  const form = useValidatedBillingForm(z.object({ reason, confirm: z.literal('revoke') }), (value) => {
    const body: Body<'revokeAdminManualSubscriptionGrant'> = { reason: value.reason }
    if (testMode && etag) void action.execute({ path: path + '/revoke', body, etag, idempotent: true }, invalidate, refresh)
  })
  return (
    <Panel title={pick('Отзыв ручного доступа', 'El bilen berlen ygtyýary yzyna almak')}>
      <TestOnly active={testMode}>
        <form className="op-form billing-form" onSubmit={form.onSubmit}>
          <fieldset disabled={!etag || action.feedback.state === 'busy' || action.pending}>
            <p className="op-muted">{pick('Отзывается эта запись ручного доступа. История сохранится.',
              'Şu el bilen berlen ygtyýar ýazgysy yzyna alynýar. Taryh saklanar.')}</p>
            <ReasonField />
            <label className="billing-confirm"><input name="confirm" value="revoke" type="checkbox" required />
              {pick('Подтверждаю отзыв указанного тестового доступа.', 'Görkezilen synag ygtyýarynyň yzyna alynmagyny tassyklaýaryn.')}</label>
            {form.error && <p className="op-notice op-error" role="alert">{form.error}</p>}
            <button type="submit" className="button button-primary">{pick('Отозвать тестовый доступ', 'Synag ygtyýaryny yzyna almak')}</button>
          </fieldset>
        </form>
        <CommandResult action={action} onSuccess={invalidate} onConflict={refresh} />
      </TestOnly>
    </Panel>
  )
}

function GrantDetail({ id }: { id: string }) {
  const { pick, locale } = useLanguage()
  const path = routes.grants + '/' + idSegment(id)
  const query = useBillingRead<Grant>(path)
  const row = query.isSuccess && !query.isFetching ? query.data.data : null
  return (
    <>
      <Panel title={pick('Запись ручного доступа', 'El bilen berlen ygtyýar ýazgysy')}>
        <ReadStatus query={query} />
        {row && <dl className="op-facts">
          <div><dt>{pick('Тариф', 'Nyrh')}</dt><dd>{planName(row.plan_code, pick)}</dd></div>
          <div><dt>{pick('Пользователь', 'Ulanyjy')}</dt><dd className="billing-private-id">{row.user_id}</dd></div>
          <div><dt>{pick('Начало периода', 'Döwrüň başlangyjy')} · Asia/Ashgabat</dt><dd>{localDate(row.starts_at, locale)}</dd></div>
          <div><dt>{pick('Конец периода', 'Döwrüň soňy')} · Asia/Ashgabat</dt><dd>{localDate(row.ends_at, locale)}</dd></div>
          <div><dt>{pick('Отозван', 'Yzyna alyndy')} · Asia/Ashgabat</dt><dd>{localDate(row.revoked_at, locale)}</dd></div>
          <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{row.version}</dd></div>
          <div><dt>{pick('Выдавший сотрудник', 'Ygtyýary beren işgär')}</dt><dd className="billing-private-id">{row.granted_by_id}</dd></div>
          <div><dt>{pick('Основание выдачи', 'Ygtyýar bermegiň esasy')}</dt><dd className="op-private-text">{row.reason}</dd></div>
        </dl>}
      </Panel>
      {row && !row.revoked_at && <RevokeForm path={path} etag={query.data?.headers.get('ETag') ?? null} refresh={() => void query.refetch()} />}
    </>
  )
}

export function BillingGrantView() {
  const { pick } = useLanguage()
  const { id } = useParams()
  return (
    <>
      <Crumb to="/billing/grants">{pick('К ручным правам', 'El bilen berilýän ygtyýarlara')}</Crumb>
      {id && !uuid.safeParse(id).success ? <p role="alert">{pick('Некорректный ID записи.', 'Ýazgy ID-si nädogry.')}</p>
        : <ProtectedBilling key={id ?? 'new'} title={pick('Защищённый ручной доступ', 'Goralýan el bilen berilýän ygtyýar')}>
          {id ? <GrantDetail id={id} /> : <GrantCreate />}
        </ProtectedBilling>}
    </>
  )
}
