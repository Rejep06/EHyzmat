import { Link, useNavigate, useParams } from 'react-router-dom'
import { z } from 'zod'
import { useLanguage } from '../i18n'
import { ashgabatToUtc, Crumb, idSegment, localDate, Panel, useCommand, uuid } from '../shared/operations'
import { freePolicy, provesFreePolicy, routes, type Body, type Policy, type Receipt, type ResultPage } from './billing-model'
import {
  BillingList, CommandResult, DateField, flag, policyStatus, ProtectedBilling, ReadStatus, ReasonField, reason,
  useBillingInvalidate, useBillingRead, useValidatedBillingForm,
} from './billing-shared'

import { CommercialReadinessPanel } from './history'

const policyFlags = [
  ['platform_subscription_sales_enabled', 'Продажа подписок', 'Agzalyk satmak'],
  ['executor_paid_access_enforced', 'Обязательная оплата допуска исполнителя', 'Ýerine ýetirijiniň rugsady üçin hökmany töleg'],
  ['client_pro_catalog_enabled', 'Клиентский Pro в каталоге', 'Katalogda müşderi Pro-sy'],
  ['executor_pro_catalog_enabled', 'Pro исполнителя в каталоге', 'Katalogda ýerine ýetiriji Pro-sy'],
] as const

function PolicyListContent() {
  const { pick, locale } = useLanguage()
  return (
    <div className="op-stack">
      <BillingList<Policy> title={pick('Политики доступа и расписание', 'Elýeterlilik düzgünleri we tertipnama')} path={routes.policies}
        actions={<div className="op-stack">
          <p className="op-muted">{pick('Доступны черновики с выключенными покупками, платным допуском и каталогами Pro.',
            'Satyn alyş, tölegli rugsat we Pro kataloglary ýapyk garalamalar elýeterlidir.')}</p>
          <div><Link className="button" to="/billing/policies/new">{pick('Подготовить бесплатную политику', 'Mugt düzgüni taýýarlamak')}</Link></div>
        </div>}>
        {(rows) => <ul className="billing-list">
          {rows.map((row) => <li key={row.id}>
            <div>
              <Link to={`/billing/policies/${row.id}`}>
                {provesFreePolicy(row) ? pick('Бесплатная политика', 'Mugt düzgün') : pick('Коммерческая политика', 'Täjirçilik düzgüni')} · {policyStatus(row.state, pick)}
              </Link>
              <div className="op-muted">{pick('Создана', 'Döredildi')} · {localDate(row.created_at, locale)} · Asia/Ashgabat</div>
            </div>
            <span>{row.scheduled_for && <>{pick('Запланирована на', 'Meýilleşdirilen senesi')} · {localDate(row.scheduled_for, locale)}</>}</span>
          </li>)}
        </ul>}
      </BillingList>
    </div>
  )
}

export function BillingPolicies() {
  const { pick } = useLanguage()
  return <ProtectedBilling title={pick('Политики и расписание владельца', 'Eýäniň düzgünleri we meýilnamasy')}><PolicyListContent /></ProtectedBilling>
}

function NewPolicy() {
  const { pick } = useLanguage()
  const navigate = useNavigate()
  const query = useBillingRead<ResultPage<Policy>>(routes.policies + '?limit=1')
  const permission = query.isSuccess && !query.isFetching
  const command = useCommand<Receipt>('billing:policy:new')
  const invalidate = useBillingInvalidate()
  const onSuccess = (receipt: Receipt) => {
    invalidate()
    if (uuid.safeParse(receipt.object_id).success) navigate(`/billing/policies/${receipt.object_id}`)
  }
  const form = useValidatedBillingForm(z.object({ reason }), (value) => {
    const body: Body<'createAdminBillingPolicy'> = { ...freePolicy, reason: value.reason }
    if (permission) void command.execute({ path: routes.policies, body, idempotent: true }, onSuccess)
  })
  return (
    <Panel title={pick('Черновик бесплатной политики', 'Mugt düzgüniň garalamasy')}>
      <div className="op-stack">
        <ReadStatus query={query} />
        {permission && <>
          <dl className="op-facts">{policyFlags.map(([name, ru, tk]) =>
            <div key={name}><dt>{pick(ru, tk)}</dt><dd>{flag(freePolicy[name], pick)}</dd></div>)}</dl>
          <form className="op-form billing-form" onSubmit={form.onSubmit}>
            <fieldset disabled={command.pending || command.feedback.state === 'busy'}>
              <ReasonField />
              {form.error && <p className="op-notice op-error" role="alert">{form.error}</p>}
              <button type="submit" className="button button-primary">{pick('Создать черновик политики', 'Düzgüniň garalamasyny döretmek')}</button>
            </fieldset>
          </form>
          <CommandResult action={command} onSuccess={onSuccess} />
        </>}
      </div>
    </Panel>
  )
}

function PolicyPreview({ path, etag, row, refresh }: { path: string; etag: string | null; row: Policy; refresh: () => void }) {
  const { pick } = useLanguage()
  const command = useCommand<Receipt>(path + ':preview')
  const invalidate = useBillingInvalidate()
  const form = useValidatedBillingForm(z.object({ reason }), (body: Body<'previewAdminBillingPolicy'>) => {
    if (etag && (row.state === 'PREVIEWED' || row.state === 'DRAFT')) {
      void command.execute({ path: path + '/preview', body, etag, idempotent: true }, invalidate, refresh)
    }
  })
  return (
    <Panel title={pick('Предпросмотр влияния', 'Täsiri deslapdan görmek')}>
      <div className="op-stack">
        <p className="op-muted">{pick('Сервер рассчитывает число затронутых исполнителей на момент запроса. Предпросмотр не рассылает уведомления и не меняет права.',
          'Serwer sorag pursatynda täsir edýän ýerine ýetirijileriň sanyny hasaplaýar. Deslapky syn habarnamalary ibermeýär we hukugy üýtgetmeýär.')}</p>
        <form key={row.version} className="op-form billing-form" onSubmit={form.onSubmit}>
          <fieldset disabled={!etag || command.pending || command.feedback.state === 'busy'}>
            <ReasonField />
            {form.error && <p className="op-notice op-error" role="alert">{form.error}</p>}
            <button type="submit" className="button button-primary">{pick('Рассчитать влияние политики', 'Düzgüniň täsirini hasaplamak')}</button>
          </fieldset>
        </form>
        <CommandResult action={command} onSuccess={invalidate} onConflict={refresh} />
      </div>
    </Panel>
  )
}

function PolicySchedule({ path, etag, row, refresh }: { path: string; etag: string | null; row: Policy; refresh: () => void }) {
  const { pick } = useLanguage()
  const command = useCommand<Receipt>(path + ':schedule')
  const invalidate = useBillingInvalidate()
  const isFree = provesFreePolicy(row)
  const form = useValidatedBillingForm(z.object({
    reason,
    scheduled_for: z.string().refine((value) => {
      const at = ashgabatToUtc(value)
      return !!at && Date.parse(at) > Date.now()
    }),
    confirm: z.literal('free-only'),
  }), (value) => {
    const at = ashgabatToUtc(value.scheduled_for)
    if (!at || !etag || !isFree || row.state !== 'PREVIEWED' || row.preview_at === null) return
    const body: Body<'scheduleAdminBillingPolicy'> = { reason: value.reason, scheduled_for: at }
    void command.execute({ path: path + '/schedule', body, etag, idempotent: true }, invalidate, refresh)
  })

  return (
    <Panel title={pick('Расписание применения', 'Ulanmak meýilnamasy')}>
      <div className="op-stack">
        <p className="op-muted">{pick('Для этой политики все платные функции выключены. Планирование требует готового предпросмотра и будущей даты. Сервер проверит, нет ли другого запланированного перехода.',
          'Bu düzgünde ähli tölegli funksiýalar ýapyk. Meýilnama üçin deslapky syn we geljekki sene gerek. Serwer başga meýilleşdirilen geçişiň bardygyny barlaýar.')}</p>
        {isFree && row.state === 'PREVIEWED' && row.preview_at !== null && <form className="op-form billing-form" onSubmit={form.onSubmit}>
          <fieldset disabled={!etag || command.pending || command.feedback.state === 'busy'}>
            <DateField name="scheduled_for" label={pick('Применить в будущем', 'Geljekde ulanmak')} required />
            <ReasonField />
            <label className="billing-confirm"><input name="confirm" type="checkbox" value="free-only" required />
              {pick('Проверены дата и бесплатные условия. Применение будет выполнено сервером по расписанию.',
                'Sene we mugt şertler barlandy. Serwer tertipnama boýunça ulanar.')}</label>
            {form.error && <p className="op-notice op-error" role="alert">{form.error}</p>}
            <button type="submit" className="button button-primary">{pick('Запланировать бесплатную политику', 'Mugt düzgüni meýilleşdirmek')}</button>
          </fieldset>
        </form>}
        <CommandResult action={command} onSuccess={invalidate} onConflict={refresh} />
      </div>
    </Panel>
  )
}

function PolicyDetail({ id }: { id: string }) {
  const { pick, locale } = useLanguage()
  const path = routes.policies + '/' + idSegment(id)
  const query = useBillingRead<Policy>(path)
  const row = !query.isError ? query.data?.data : undefined
  const etag = !query.isFetching ? query.data?.headers.get('ETag') ?? null : null
  const refresh = () => void query.refetch()

  return (
    <>
      <Panel title={pick('Версия политики', 'Düzgüniň wersiýasy')}>
        <ReadStatus query={query} />
        {row && !query.isFetching && <>
          <dl className="op-facts">
            <div><dt>{pick('Статус', 'Ýagdaý')}</dt><dd>{policyStatus(row.state, pick)}</dd></div>
            <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{row.version}</dd></div>
            <div><dt>{pick('Затронуто по расчёту', 'Hasaplamada täsir eden sany')}</dt><dd>{row.preview_affected ?? pick('Расчёта нет', 'Hasaplama ýok')}</dd></div>
            <div><dt>{pick('Предпросмотр', 'Deslapky syn')} · Asia/Ashgabat</dt><dd>{localDate(row.preview_at, locale)}</dd></div>
            <div><dt>{pick('Запланированная дата', 'Meýilleşdirilen sene')} · Asia/Ashgabat</dt><dd>{localDate(row.scheduled_for, locale)}</dd></div>
            <div><dt>{pick('Вступила в силу', 'Güýje girdi')} · Asia/Ashgabat</dt><dd>{localDate(row.activated_at, locale)}</dd></div>
            <div><dt>{pick('Завершена', 'Tamamlandy')} · Asia/Ashgabat</dt><dd>{localDate(row.finished_at, locale)}</dd></div>
            <div><dt>{pick('Основание канала покупки', 'Satyn alyş kanalynyň esasy')}</dt><dd>{row.checkout_approval_reference || '—'}</dd></div>
            {row.failure_code && <div><dt>{pick('Причина блокировки', 'Petiklemegiň sebäbi')}</dt><dd>{row.failure_code}</dd></div>}
            {policyFlags.map(([name, ru, tk]) => <div key={name}><dt>{pick(ru, tk)}</dt><dd>{flag(row[name], pick)}</dd></div>)}
          </dl>
          <p className="op-muted">{pick('API возвращает число затронутых и дату расчёта. Детализация получателей, текста уведомлений и пересчёта Trial или переходных периодов в предпросмотре отсутствует.',
            'API täsir edenleriň sanyny we hasaplamanyň senesini berýär. Alyjylaryň jikme-jigi, habarnama teksti we Trial ýa-da geçiş döwrüniň gaýtadan hasaplamasy deslapky synda ýok.')}</p>
        </>}
      </Panel>
      {row && !query.isFetching && <CommercialReadinessPanel policyPath={path} />}
      {row && <div className="op-stack billing-private-stack" hidden={query.isFetching}>
        {(row.state === 'DRAFT' || row.state === 'PREVIEWED') && <PolicyPreview path={path} etag={etag} row={row} refresh={refresh} />}
        {provesFreePolicy(row) && (row.state === 'PREVIEWED' || row.state === 'SCHEDULED') &&
          <PolicySchedule path={path} etag={etag} row={row} refresh={refresh} />}
        {!provesFreePolicy(row) && <p className="op-notice op-blocked" role="status">
          {pick('Платные функции закреплены в этой редакции. Назначение коммерческих политик недоступно в режиме бесплатного запуска.',
            'Bu neşirde tölegli funksiýalar bar. Mugt işe goýberişde täjirçilik düzgünlerini bellemek elýeterli däl.')}
        </p>}
      </div>}
    </>
  )
}

export function BillingPolicyView() {
  const { pick } = useLanguage()
  const { id } = useParams()
  return (
    <>
      <Crumb to="/billing/policies">{pick('К политикам', 'Düzgünlere')}</Crumb>
      {id && !uuid.safeParse(id).success ? <p role="alert">{pick('Некорректный ID политики.', 'Düzgüniň ID-si nädogry.')}</p>
        : <ProtectedBilling key={id ?? 'new'} title={pick('Защищённая политика', 'Goralýan düzgün')}>{id ? <PolicyDetail id={id} /> : <NewPolicy />}</ProtectedBilling>}
    </>
  )
}
