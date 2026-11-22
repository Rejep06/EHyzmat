import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { z } from 'zod'
import { adminRequest } from '../api/http'
import { useLanguage } from '../i18n'
import { ashgabatToUtc, Crumb, FetchStatus, idSegment, localDate, Panel, useCommand, uuid } from '../shared/operations'
import { billPrice, draftPlans, planCodes, routes, type Body, type PlanVersion, type PublicPlan, type Receipt, type ResultPage } from './billing-model'
import {
  BillingList, CommandResult, DateField, days, planName, ProtectedBilling, ReadStatus, ReasonField, reason,
  TestOnly, useBillingConfig, useBillingInvalidate, useBillingRead, useSyntheticBilling, useValidatedBillingForm,
} from './billing-shared'

function PublicPlans() {
  const { pick } = useLanguage()
  const snapshot = useBillingConfig()
  const state = useQuery({
    queryKey: ['billing-public', 'plans'],
    queryFn: ({ signal }) => adminRequest<ResultPage<PublicPlan>>('/api/v1/plans', { signal }),
    refetchOnMount: 'always',
    refetchOnWindowFocus: true,
    retry: false,
  })
  const publicPlans = state.isSuccess && !state.isFetching ? state.data.data.results : null
  const flags = snapshot.isSuccess && !snapshot.isFetching ? snapshot.data.data.feature_flags : null
  return (
    <Panel title={pick('Каталог доступа для пользователей', 'Ulanyjy üçin elýeterlilik katalogy')}>
      <div className="op-stack">
        <FetchStatus pending={state.isPending || state.isFetching} error={state.error} retry={() => void state.refetch()} />
        {publicPlans && <ul className="billing-list">
          {planCodes.map((code) => {
            const entry = publicPlans.find((item) => item.code === code)
            const state = entry?.purchase_available ? pick('Покупка доступна', 'Satyn alyp bolýar')
              : code === 'CLIENT_FREE' && entry ? pick('Бесплатный доступ', 'Mugt elýeterlilik')
                : code === 'EXECUTOR_STANDARD' && entry && flags?.executor_paid_access_enforced === false && !entry.purchase_available
                  ? pick('Доступ без оплаты', 'Tölegsiz elýeterlilik')
                  : !entry ? pick('Не представлен в текущем каталоге', 'Häzirki katalogda görkezilmeýär')
                    : pick('Покупка недоступна', 'Satyn alyp bolmaýar')
            return <li key={code}><strong>{planName(code, pick)}</strong><span>{state}</span></li>
          })}
        </ul>}
        <p className="op-muted">{pick('Одна подписка исполнителя относится ко всем разрешённым категориям. Название приложения Hyzmat Pro не определяет тариф или страховое покрытие.',
          'Ýerine ýetirijiniň bir agzalygy rugsat edilen ähli kategoriýalara degişlidir. Hyzmat Pro programmasynyň ady nyrhy ýa-da ätiýaçlandyryş goragyny kesgitlemeýär.')}</p>
      </div>
    </Panel>
  )
}

function PlanVersionList() {
  const { pick, locale } = useLanguage()
  const synthetic = useSyntheticBilling()
  return (
    <div className="op-stack">
      <BillingList<PlanVersion> title={pick('История версий тарифов', 'Nyrhyň wersiýalarynyň taryhy')} path={routes.plans}
        actions={<TestOnly active={synthetic}><div><Link className="button" to="/billing/plans/new">{pick('Новый тестовый черновик тарифа', 'Täze synag nyrh taslamasy')}</Link></div></TestOnly>}>
        {(rows) => <ul className="billing-list">
          {rows.map((row) => <li key={row.id}>
            <div>
              <Link to={`/billing/plans/${row.id}`}>{planName(row.plan_code, pick)} · {pick('Редакция', 'Neşir')} {row.number}</Link>
              <div className="op-muted">{row.status === 'APPROVED' ? pick('Утверждена', 'Tassyklandy') : row.status === 'DRAFT'
                ? pick('Черновик', 'Garalama') : row.status}</div>
            </div>
            <span>{billPrice(row.price_minor, row.currency, locale) ?? pick('Сумма недоступна', 'Möçber elýeterli däl')}</span>
          </li>)}
        </ul>}
      </BillingList>
    </div>
  )
}

export function BillingPlans() {
  const { pick } = useLanguage()
  return (
    <>
      <PublicPlans />
      <ProtectedBilling title={pick('Версии тарифов владельца', 'Eýäniň nyrh wersiýalary')}><PlanVersionList /></ProtectedBilling>
    </>
  )
}

function DraftForm() {
  const { pick } = useLanguage()
  const navigate = useNavigate()
  const allowed = useSyntheticBilling()
  const action = useCommand<Receipt>('billing:plan:new')
  const invalidate = useBillingInvalidate()
  const gate = useBillingRead<ResultPage<PlanVersion>>(allowed ? routes.plans + '?limit=1' : null)
  const confirmed = gate.isSuccess && !gate.isFetching
  const onSuccess = (receipt: Receipt) => {
    invalidate()
    if (uuid.safeParse(receipt.object_id).success) navigate(`/billing/plans/${receipt.object_id}`)
  }
  const schema = z.object({
    plan_code: z.enum(draftPlans),
    price_minor: z.string().regex(/^\d{1,16}$/).transform(Number).refine((value) => Number.isSafeInteger(value) && value > 0),
    duration_days: days, reason,
  })
  const form = useValidatedBillingForm(schema, (body: Body<'createAdminPlanVersion'>) => {
    if (allowed && confirmed) void action.execute({ path: routes.plans, body, idempotent: true }, onSuccess)
  })
  return (
    <Panel title={pick('Новый тестовый черновик тарифа', 'Täze synag nyrh taslamasy')}>
      <TestOnly active={allowed}>
        <ReadStatus query={gate} />
        {confirmed && <>
          <p className="op-muted">{pick('Цена и длительность задаются параметрами теста. Новая запись создаётся в статусе черновика.',
            'Baha we dowamlylyk synag parametrleri bilen kesgitlenýär. Täze ýazgy garalama ýagdaýynda döredilýär.')}</p>
          <form className="op-form billing-form" onSubmit={form.onSubmit}>
            <fieldset disabled={action.feedback.state === 'busy' || action.pending}>
              <label>{pick('Тариф', 'Nyrh')}
                <select name="plan_code" required defaultValue=""><option value="">{pick('Выберите тариф', 'Nyrhy saýlaň')}</option>
                  {draftPlans.map((code) => <option key={code} value={code}>{planName(code, pick)}</option>)}
                </select>
              </label>
              <label>{pick('Цена, в сотых TMT', 'Baha, TMT-niň ýüzden birinde')}
                <input name="price_minor" inputMode="numeric" pattern="[0-9]+" maxLength={16} required />
              </label>
              <label>{pick('Продолжительность, дней', 'Dowamlylygy, gün')}
                <input name="duration_days" type="number" min={1} max={366} required />
              </label>
              <ReasonField />
              {form.error && <p className="op-notice op-error" role="alert">{form.error}</p>}
              <button type="submit" className="button button-primary">{pick('Создать черновик тарифа', 'Nyrhyň garalamasyny döretmek')}</button>
            </fieldset>
          </form>
          <CommandResult action={action} onSuccess={onSuccess} />
        </>}
      </TestOnly>
    </Panel>
  )
}

function ApprovePlan({ path, etag, refresh }: { path: string; etag: string | null; refresh: () => void }) {
  const { pick } = useLanguage()
  const allowed = useSyntheticBilling()
  const invalidate = useBillingInvalidate()
  const action = useCommand<Receipt>(path + ':approve')
  const form = useValidatedBillingForm(z.object({
    reason,
    effective_at: z.string().refine((value) => !value || ashgabatToUtc(value) !== null),
    confirm: z.literal('confirmed'),
  }), (value) => {
    const effective = value.effective_at ? ashgabatToUtc(value.effective_at) : null
    const body: Body<'approveAdminPlanVersion'> = { reason: value.reason, ...(effective ? { effective_at: effective } : {}) }
    if (allowed && etag) void action.execute({ path: path + '/approve', etag, body, idempotent: true }, invalidate, refresh)
  })
  return (
    <Panel title={pick('Утверждение тестовой редакции', 'Synag neşirini tassyklamak')}>
      <TestOnly active={allowed}>
        <form className="op-form billing-form" onSubmit={form.onSubmit}>
          <fieldset disabled={action.feedback.state === 'busy' || action.pending || !etag}>
            <DateField name="effective_at" label={pick('Дата действия редакции', 'Neşiriň güýje girýän senesi')} />
            <ReasonField />
            <label className="billing-confirm"><input name="confirm" type="checkbox" value="confirmed" required />
              {pick('Проверены тестовая цена и длительность. Утверждение версии не открывает продажи.',
                'Synag bahasy we dowamlylygy barlandy. Wersiýany tassyklamak satuwy açmaýar.')}</label>
            {form.error && <p className="op-notice op-error" role="alert">{form.error}</p>}
            <button className="button button-primary" type="submit">{pick('Утвердить тестовую редакцию', 'Synag neşirini tassyklamak')}</button>
          </fieldset>
        </form>
        <CommandResult action={action} onSuccess={invalidate} onConflict={refresh} />
      </TestOnly>
    </Panel>
  )
}

function PlanVersionDetail({ id }: { id: string }) {
  const { pick, locale } = useLanguage()
  const path = routes.plans + '/' + idSegment(id)
  const query = useBillingRead<PlanVersion>(path)
  const row = query.isSuccess && !query.isFetching ? query.data.data : null
  return (
    <>
      <Panel title={pick('Редакция тарифа', 'Nyrhyň neşiri')}>
        <ReadStatus query={query} />
        {row && <dl className="op-facts">
          <div><dt>{pick('Тариф', 'Nyrh')}</dt><dd>{planName(row.plan_code, pick)}</dd></div>
          <div><dt>{pick('Редакция', 'Neşir')}</dt><dd>{row.number}</dd></div>
          <div><dt>{pick('Версия ресурса', 'Resursyň wersiýasy')}</dt><dd>{row.version}</dd></div>
          <div><dt>{pick('Цена редакции', 'Neşiriň bahasy')}</dt><dd>{billPrice(row.price_minor, row.currency, locale) ?? pick('Сумма недоступна', 'Möçber elýeterli däl')}</dd></div>
          <div><dt>{pick('Продолжительность, дней', 'Dowamlylygy, gün')}</dt><dd>{row.duration_days}</dd></div>
          <div><dt>{pick('Статус', 'Ýagdaý')}</dt><dd>{row.status === 'DRAFT' ? pick('Черновик', 'Garalama') : row.status === 'APPROVED' ? pick('Утверждена', 'Tassyklandy') : row.status}</dd></div>
          <div><dt>{pick('Дата действия', 'Güýje girýän senesi')} · Asia/Ashgabat</dt><dd>{localDate(row.effective_at, locale)}</dd></div>
          <div><dt>{pick('Утверждена', 'Tassyklandy')} · Asia/Ashgabat</dt><dd>{localDate(row.approved_at, locale)}</dd></div>
          <div><dt>{pick('Создана', 'Döredildi')} · Asia/Ashgabat</dt><dd>{localDate(row.created_at, locale)}</dd></div>
          <div><dt>{pick('Утвердивший сотрудник', 'Tassan işgär')}</dt><dd className="billing-private-id">{row.approved_by_id ?? '—'}</dd></div>
        </dl>}
      </Panel>
      {row?.status === 'DRAFT' && <ApprovePlan path={path} etag={query.data?.headers.get('ETag') ?? null} refresh={() => void query.refetch()} />}
    </>
  )
}

export function BillingPlanView() {
  const { pick } = useLanguage()
  const { id } = useParams()
  const title = id ? pick('Защищённая редакция тарифа', 'Goralýan nyrh neşiri') : pick('Подготовка тестового тарифа', 'Synag nyrhyny taýýarlamak')
  return (
    <>
      <Crumb to="/billing/plans">{pick('К версиям тарифов', 'Nyrh wersiýalaryna')}</Crumb>
      {id && !uuid.safeParse(id).success ? <p role="alert">{pick('Некорректный ID версии.', 'Wersiýa ID-si nädogry.')}</p>
        : <ProtectedBilling key={id ?? 'new'} title={title}>{id ? <PlanVersionDetail id={id} /> : <DraftForm />}</ProtectedBilling>}
    </>
  )
}
