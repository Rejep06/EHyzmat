import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'
import { useLanguage } from '../i18n'
import { FetchStatus, localDate, Panel, useCommand } from '../shared/operations'
import { effectiveAccess, routes, type Body, type Configuration, type EffectiveFlags, type JobPolicy, type Receipt } from './billing-model'
import {
  CommandResult, flag, ProtectedBilling, ReadStatus, ReasonField, reason, useBillingConfig, useBillingInvalidate,
  useBillingRead, useValidatedBillingForm,
} from './billing-shared'
import { BillingJobsHistory } from './history'

const flagsShown = [
  ['platform_subscription_sales_enabled', 'Продажа подписок', 'Agzalyk satmak'],
  ['executor_paid_access_enforced', 'Платный доступ исполнителя', 'Ýerine ýetirijiniň tölegli elýeterliligi'],
  ['client_pro_catalog_enabled', 'Клиентский Pro в каталоге', 'Katalogdaky müşderi Pro-sy'],
  ['executor_pro_catalog_enabled', 'Pro исполнителя в каталоге', 'Katalogdaky ýerine ýetiriji Pro-sy'],
  ['insurance_new_enrollment_enabled', 'Новые страховые оформления', 'Täze ätiýaçlandyryş resminamalary'],
  ['job_paid_postings_enforced', 'Платная публикация вакансий', 'Iş orunlaryny tölegli çap etmek'],
  ['job_paid_promotions_enabled', 'Платное продвижение вакансий', 'Iş orunlaryny tölegli öňe sürmek'],
] as const satisfies readonly [keyof EffectiveFlags, string, string][]

function ServerCommercialState() {
  const { pick } = useLanguage()
  const query = useBillingConfig()
  const flags = query.isSuccess && !query.isFetching ? query.data.data.feature_flags : undefined
  const state = effectiveAccess(flags)
  return (
    <Panel title={pick('Действующие условия запуска', 'Işe goýbermegiň häzirki şertleri')}>
      <div className="op-stack">
        <FetchStatus pending={query.isPending || query.isFetching} error={query.error} retry={() => void query.refetch()} />
        {flags && <>
          <p className={`op-notice ${state === 'free' ? 'op-success' : 'op-blocked'}`} role="status">
            {state === 'free' ? pick('Бесплатный режим действует', 'Mugt tertip hereket edýär')
              : pick('Сервер сообщает о включённом коммерческом режиме', 'Serwer täjirçilik tertibiniň açykdygyny görkezýär')}
          </p>
          <dl className="op-facts">{flagsShown.map(([code, ru, tk]) =>
            <div key={code}><dt>{pick(ru, tk)}</dt><dd>{flag(flags[code], pick)}</dd></div>)}</dl>
        </>}
        <p className="op-muted">{pick('Клиент и исполнитель рассчитываются за услугу напрямую. Подписки относятся к платформе. Автопродления нет.',
          'Müşderi we ýerine ýetiriji hyzmat üçin göni hasaplaşýarlar. Agzalyk platforma degişlidir. Awtomatik uzaltma ýok.')}</p>
        <p className="op-muted">{pick('Утверждённый канал покупок и готовность коммерческого запуска сервер отдельно проверяет при назначении политики. Этот экран не включает продажи, платный Standard и Pro.',
          'Serwer düzgün bellenende tassyklanan satyn alyş kanalyny we täjirçilik işe goýberilişiniň taýýarlygyny barlaýar. Bu ekran söwdany, tölegli Standard-y ýa-da Pro-ny açmaýar.')}</p>
      </div>
    </Panel>
  )
}

function ConfigurationForm({ value, etag, refresh }: { value: Configuration; etag: string | null; refresh: () => void }) {
  const { pick } = useLanguage()
  const command = useCommand<Receipt>('billing:configuration')
  const invalidate = useBillingInvalidate()
  const [allowPause, setAllowPause] = useState(false)
  const { register, handleSubmit, formState: { errors }, setError } = useForm<{ trial: string; grace: string; reason: string }>({
    defaultValues: { trial: '', grace: '', reason: '' },
  })
  const action = handleSubmit((input) => {
    const body: Body<'updateBillingConfiguration'> = { reason: input.reason.trim() }
    const trial = input.trial ? z.coerce.number().int().min(1).max(366).safeParse(input.trial) : null
    const grace = input.grace ? z.coerce.number().int().min(1).max(366).safeParse(input.grace) : null
    if (trial && !trial.success) return setError('trial', { type: 'validate' })
    if (grace && !grace.success) return setError('grace', { type: 'validate' })
    if (trial?.success && trial.data !== value.trial_days) body.trial_days = trial.data
    if (grace?.success && grace.data !== value.grace_days) body.grace_days = grace.data
    if (allowPause && !value.sales_paused) body.sales_paused = true
    if (!body.reason) return setError('reason', { type: 'required' })
    if (Object.keys(body).length < 2) return setError('root', { type: 'validate' })
    if (etag) void command.execute({ path: routes.configuration, method: 'PATCH', body, etag, idempotent: true }, invalidate, refresh)
  })
  return (
    <Panel title={pick('Настройки Trial и переходного периода', 'Trial we geçiş döwrüniň sazlamalary')}>
      <div className="op-stack">
        <p className="op-muted">{pick('Trial начинается при первой фактической активации услуги. Переходный период применяется при первом вводе платного допуска. Ранее выданные периоды хранятся отдельно.',
          'Trial hyzmat ilkinji gezek işledilende başlanýar. Geçiş döwri tölegli ygtyýar ilkinji gezek girizilende ulanylýar. Öň berlen döwürler aýratyn saklanýar.')}</p>
        <form className="op-form billing-form" onSubmit={(event) => void action(event)}>
          <fieldset disabled={!etag || command.feedback.state === 'busy' || command.pending}>
            <div className="op-grid">
              <label>{pick('Длительность Trial, дней', 'Trial dowamlylygy, gün')}
                <input type="number" min={1} max={366} placeholder={String(value.trial_days)} aria-invalid={!!errors.trial} {...register('trial')} />
              </label>
              <label>{pick('Длительность переходного периода, дней', 'Geçiş döwrüniň dowamlylygy, gün')}
                <input type="number" min={1} max={366} placeholder={String(value.grace_days)} aria-invalid={!!errors.grace} {...register('grace')} />
              </label>
            </div>
            {!value.sales_paused && <label className="billing-confirm"><input type="checkbox" checked={allowPause} onChange={(event) => setAllowPause(event.target.checked)} />
              {pick('Приостановить новые покупки', 'Täze satyn alyşlary wagtlaýyn duruzmak')}</label>}
            <label>{pick('Основание изменения настроек', 'Sazlamalary üýtgetmegiň esasy')}
              <textarea maxLength={500} rows={2} aria-invalid={!!errors.reason} {...register('reason', { required: true, maxLength: 500 })} /></label>
            {Object.keys(errors).length > 0 && <p role="alert" className="op-notice op-error">{pick('Укажите изменённый параметр и основание.', 'Üýtgedilen parametri we esasy görkeziň.')}</p>}
            <button type="submit" className="button button-primary">{pick('Сохранить безопасные настройки', 'Howpsuz sazlamalary ýazdyrmak')}</button>
          </fieldset>
        </form>
        <CommandResult action={command} onSuccess={invalidate} onConflict={refresh} />
      </div>
    </Panel>
  )
}

function FreeModeForm({ etag, refresh }: { etag: string | null; refresh: () => void }) {
  const { pick } = useLanguage()
  const command = useCommand<Receipt>('billing:free-mode')
  const invalidate = useBillingInvalidate()
  const [confirmed, setConfirmed] = useState(false)
  const form = useValidatedBillingForm(z.object({ reason }), (body: Body<'activatePlatformFreeMode'>) => {
    if (etag && confirmed) void command.execute({ path: routes.freeMode, body, etag, idempotent: true }, (receipt) => {
      setConfirmed(false)
      invalidate()
      return receipt
    }, refresh)
  })

  return (
    <Panel title={pick('Возврат в бесплатный режим', 'Mugt tertibe dolanmak')}>
      <div className="op-stack">
        <p className="op-muted">{pick('Команда приостанавливает покупки, снимает платное требование для новых заказов и отменяет запланированный переход. Уже выданные периоды, старые полисы и дела сохраняются.',
          'Hereket satyn alyşlary duruzýar, täze sargytlar üçin töleg talabyny aýyrýar we meýilleşdirilen geçişi ýatyrýar. Öň berlen döwürler, polisler we işler saklanýar.')}</p>
        {!confirmed && <div><button className="button button-secondary" onClick={() => setConfirmed(true)} disabled={!etag || command.pending}>
          {pick('Подготовить возврат в бесплатный режим', 'Mugt tertibe dolanmagy taýýarlamak')}
        </button></div>}
        {confirmed && <form className="op-form billing-form" onSubmit={form.onSubmit}>
          <fieldset disabled={!etag || command.feedback.state === 'busy' || command.pending}>
            <ReasonField />
            <p className="op-muted">{pick('Сервер отдельно проверяет право возврата в бесплатный режим.', 'Serwer mugt tertibe dolanmak ygtyýaryny aýratyn barlaýar.')}</p>
            {form.error && <p role="alert" className="op-notice op-error">{form.error}</p>}
            <div className="op-actions">
              <button className="button button-primary" type="submit">{pick('Подтвердить бесплатный режим', 'Mugt tertibi tassyklamak')}</button>
              <button className="button button-secondary" type="button" onClick={() => setConfirmed(false)}>{pick('Отменить', 'Ýatyrmak')}</button>
            </div>
          </fieldset>
        </form>}
        <CommandResult action={command} onSuccess={invalidate} onConflict={refresh} />
      </div>
    </Panel>
  )
}

function ConfigurationDetail() {
  const { pick, locale } = useLanguage()
  const query = useBillingRead<Configuration>(routes.configuration)
  const value = !query.isError ? query.data?.data : undefined
  const etag = !query.isFetching ? query.data?.headers.get('ETag') ?? null : null
  const refresh = () => void query.refetch()
  return (
    <>
      <Panel title={pick('Административная конфигурация доступа', 'Dolandyryş elýeterlilik sazlamasy')}>
        <ReadStatus query={query} />
        {value && !query.isFetching && (
          <dl className="op-facts">
            <div><dt>{pick('Версия конфигурации', 'Sazlamanyň wersiýasy')}</dt><dd>{value.version}</dd></div>
            <div><dt>{pick('Trial, дней', 'Trial, gün')}</dt><dd>{value.trial_days}</dd></div>
            <div><dt>{pick('Переходный период, дней', 'Geçiş döwri, gün')}</dt><dd>{value.grace_days}</dd></div>
            <div><dt>{pick('Покупки приостановлены вручную', 'Satyn alyşlar el bilen duruzylan')}</dt><dd>{value.sales_paused ? pick('Да', 'Hawa') : pick('Нет', 'Ýok')}</dd></div>
            <div><dt>{pick('Активная политика', 'Işjeň düzgün')}</dt><dd>{value.active_policy_id ?? '—'}</dd></div>
            <div><dt>{pick('Первый ввод платного допуска', 'Tölegli ygtyýaryň ilkinji girizilişi')} · Asia/Ashgabat</dt>
              <dd>{localDate(value.first_enforcement_at, locale)}</dd></div>
          </dl>
        )}
      </Panel>
      {value && <div className="op-stack billing-private-stack" hidden={query.isFetching}>
        <ConfigurationForm value={value} etag={etag} refresh={refresh} />
        <FreeModeForm etag={etag} refresh={refresh} />
      </div>}
    </>
  )
}

export function BillingOverview() {
  const { pick } = useLanguage()
  return (
    <>
      <ServerCommercialState />
      <ProtectedBilling title={pick('Доступ владельца', 'Eýäniň elýeterliligi')}><ConfigurationDetail /></ProtectedBilling>
    </>
  )
}

function JobPolicyDetail() {
  const { pick } = useLanguage()
  const query = useBillingRead<JobPolicy>(routes.jobs)
  const value = query.isSuccess && !query.isFetching ? query.data.data : null
  return (
    <Panel title={pick('Политика монетизации вакансий', 'Iş orunlaryny monetizasiýa etmek düzgüni')}>
      <div className="op-stack">
        <ReadStatus query={query} />
        {value && <dl className="op-facts">
          <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{value.version}</dd></div>
          <div><dt>{pick('Платная публикация', 'Tölegli çap etmek')}</dt><dd>{flag(value.job_paid_postings_enforced, pick)}</dd></div>
          <div><dt>{pick('Платное продвижение', 'Tölegli öňe sürmek')}</dt><dd>{flag(value.job_paid_promotions_enabled, pick)}</dd></div>
        </dl>}
      </div>
    </Panel>
  )
}

export function BillingJobs() {
  const { pick } = useLanguage()
  const query = useBillingConfig()
  const flags = query.isSuccess && !query.isFetching ? query.data.data.feature_flags : null
  return (
    <>
      <Panel title={pick('Действующие флаги сервиса вакансий', 'Iş orunlary hyzmatynyň hereket edýän sazlamalary')}>
        <FetchStatus pending={query.isPending || query.isFetching} error={query.error} retry={() => void query.refetch()} />
        {flags && <dl className="op-facts">
          <div><dt>{pick('Сервис вакансий', 'Iş orunlary hyzmaty')}</dt><dd>{flag(flags.job_board_enabled, pick)}</dd></div>
          <div><dt>{pick('Новые публикации', 'Täze bildirişler')}</dt><dd>{flag(flags.job_new_postings_enabled, pick)}</dd></div>
          <div><dt>{pick('Платное размещение', 'Tölegli ýerleşdirmek')}</dt><dd>{flag(flags.job_paid_postings_enforced, pick)}</dd></div>
          <div><dt>{pick('Платное продвижение', 'Tölegli öňe sürmek')}</dt><dd>{flag(flags.job_paid_promotions_enabled, pick)}</dd></div>
        </dl>}
      </Panel>
      <ProtectedBilling title={pick('Версия политики', 'Düzgüniň wersiýasy')}><JobPolicyDetail /><BillingJobsHistory /></ProtectedBilling>
    </>
  )
}
