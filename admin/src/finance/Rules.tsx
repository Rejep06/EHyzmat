import { zodResolver } from '@hookform/resolvers/zod'
import { useState, type FormEvent } from 'react'
import { useForm, useFieldArray } from 'react-hook-form'
import { Link, useSearchParams } from 'react-router-dom'
import type { z } from 'zod'
import { useLanguage } from '../i18n'
import { ashgabatToUtc, CursorNav, FetchStatus, idSegment, localDate, Panel, queryPath, useCommand, useScopedRead, uuid } from '../shared/operations'
import { useScopeLabels } from '../users/verification-presentation'
import { rewards, ruleSchema, type Page, type Rule, type RuleInput } from './model'
import { CommandResult, Confirm, Empty, Table } from './presentation'

const endpoint = rewards + '/rules'
type BasisForm = z.input<typeof ruleSchema>
type ValidBasisForm = z.output<typeof ruleSchema>
const emptyWeight = { category_id: '', revenue_weight_bps: '', reward_rate_bps: '' }

function DraftRule({ onCreated }: { onCreated: (rule: Rule) => void }) {
  const { pick, locale } = useLanguage()
  const { categories } = useScopeLabels()
  const { register, control, handleSubmit, formState, reset } = useForm<BasisForm, unknown, ValidBasisForm>({
    resolver: zodResolver(ruleSchema),
    defaultValues: { effective_at: '', terms_reference: '', reason: '', weights: [emptyWeight] },
  })
  const entries = useFieldArray({ control, name: 'weights' })
  const command = useCommand<Rule>('finance-rule-create')
  const [proposal, setProposal] = useState<RuleInput | null>(null)
  const blocked = command.feedback.state === 'busy' || command.pending
  function prepare(form: ValidBasisForm) {
    const effective = ashgabatToUtc(form.effective_at)
    if (effective) setProposal({ ...form, effective_at: effective })
  }
  function created(result: Rule) {
    reset()
    onCreated(result)
  }

  return (
    <Panel title={pick('Новая версия правила', 'Düzgüniň täze wersiýasy')}>
      <p className="finance-test">{pick('Создание и утверждение доступны в изолированном синтетическом контуре.',
        'Döretmek we tassyklamak izolirlenen synag gurşawynda elýeterli.')}</p>
      <form className="finance-form" onSubmit={handleSubmit(prepare)} noValidate>
        <label>{pick('Начало действия · Ашхабад', 'Güýje girýän wagty · Aşgabat')}
          <input type="datetime-local" {...register('effective_at')} aria-invalid={!!formState.errors.effective_at} /></label>
        <label>{pick('Ссылка на согласованные условия', 'Ylalaşylan şertlere salgylanma')}
          <input {...register('terms_reference')} maxLength={300} aria-invalid={!!formState.errors.terms_reference} /></label>
        <label>{pick('Основание создания', 'Döretmegiň esasy')}
          <textarea {...register('reason')} rows={2} maxLength={500} aria-invalid={!!formState.errors.reason} /></label>
        <datalist id="rule-categories">{categories.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</datalist>
        <p className="finance-muted">{pick('1 б.п. равен 0,01%. Остаток выручки сохраняется нераспределённым.',
          '1 b.p. 0,01%-e deň. Girdejiniň galany paýlanman galýar.')}</p>
        {entries.fields.map((field, index) => (
          <fieldset key={field.id}>
            <legend>{pick('Условия категории', 'Kategoriýanyň şertleri')} {index + 1}</legend>
            <div className="finance-fields">
              <label>{pick('ID категории', 'Kategoriýanyň ID-si')}
                <input {...register(`weights.${index}.category_id`)} list="rule-categories"
                  aria-invalid={!!formState.errors.weights?.[index]?.category_id} /></label>
              <label>{pick('Доля выручки, б.п.', 'Girdejiniň paýy, b.p.')}
                <input {...register(`weights.${index}.revenue_weight_bps`)} inputMode="numeric"
                  aria-invalid={!!formState.errors.weights?.[index]?.revenue_weight_bps} /></label>
              <label>{pick('Ставка управляющего, б.п.', 'Dolandyryjynyň möçberi, b.p.')}
                <input {...register(`weights.${index}.reward_rate_bps`)} inputMode="numeric"
                  aria-invalid={!!formState.errors.weights?.[index]?.reward_rate_bps} /></label>
            </div>
            {entries.fields.length > 1 && <button className="button button-secondary" type="button" onClick={() => entries.remove(index)}>
              {pick('Убрать строку', 'Setiri aýyr')}
            </button>}
          </fieldset>
        ))}
        {Object.keys(formState.errors).length > 0 && <p role="alert">{pick(
          'Укажите будущую дату и основание. Проверьте уникальность категорий, диапазоны ставок и сумму долей до 10 000 б.п.',
          'Geljek senäni we esasy görkeziň. Kategoriýalaryň özboluşlylygyny, möçberleri we paýlaryň 10 000 b.p. çenli jemini barlaň.',
        )}</p>}
        <div className="op-actions">
          <button className="button button-secondary" type="button" disabled={entries.fields.length >= 100}
            onClick={() => entries.append(emptyWeight)}>{pick('Добавить категорию', 'Kategoriýa goş')}</button>
          <button className="button button-primary" type="submit" disabled={blocked}>{pick('Проверить черновик', 'Garalamany barla')}</button>
        </div>
      </form>
      <CommandResult feedback={command.feedback} pending={command.pending} onRetry={() => void command.retry(created)} />
      {proposal && (
        <Confirm title={pick('Создать тестовую версию правила?', 'Düzgüniň synag wersiýasyny döretmelimi?')}
          text={<>
            <p>{localDate(proposal.effective_at, locale)} · {proposal.terms_reference}</p>
            <p>{proposal.reason}</p>
            <ul>{proposal.weights.map((weight) => (
              <li className="finance-id" key={weight.category_id}>
                {categories.find((category) => category.id === weight.category_id)?.name ?? weight.category_id}
                {' · '}{pick('доля', 'paý')} {weight.revenue_weight_bps} {pick('б.п.', 'b.p.')}
                {' · '}{pick('ставка', 'möçber')} {weight.reward_rate_bps} {pick('б.п.', 'b.p.')}
              </li>
            ))}</ul>
          </>} onClose={() => setProposal(null)} onConfirm={() => {
            setProposal(null)
            void command.execute({ path: endpoint, body: proposal, idempotent: true }, created)
          }} />
      )}
    </Panel>
  )
}

function RuleApproval({ rule, etag, refresh }: { rule: Rule; etag: string | null; refresh: () => void }) {
  const { pick, locale } = useLanguage()
  const [reason, setReason] = useState('')
  const [confirm, setConfirm] = useState(false)
  const command = useCommand<Rule>('finance-rule-approve-' + rule.id)
  const eligible = !rule.approved_at && Date.parse(rule.effective_at) > Date.now() && Boolean(etag)
  const blocked = command.feedback.state === 'busy' || command.pending
  function begin(event: FormEvent) {
    event.preventDefault()
    if (eligible && !blocked && reason.trim().length >= 3) setConfirm(true)
  }
  return (
    <>
      {eligible && (
        <form className="finance-form" onSubmit={begin}>
          <label>{pick('Основание утверждения', 'Tassyklamanyň esasy')}
            <textarea required minLength={3} maxLength={500} rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
          </label>
          <button className="button button-primary" disabled={blocked || reason.trim().length < 3} type="submit">
            {pick('Проверить утверждение', 'Tassyklamany barla')}
          </button>
        </form>
      )}
      <CommandResult feedback={command.feedback} pending={command.pending} onRetry={() => void command.retry(refresh, refresh)} />
      {confirm && (
        <Confirm title={pick('Утвердить тестовую версию правила?', 'Düzgüniň synag wersiýasyny tassyklamalymy?')}
          text={<p>{pick('Версия', 'Wersiýa')} {rule.version} · {localDate(rule.effective_at, locale)} · {rule.terms_reference}</p>}
          onClose={() => setConfirm(false)}
          onConfirm={() => {
            setConfirm(false)
            if (etag) void command.execute({
              path: endpoint + '/' + idSegment(rule.id) + '/approve',
              body: { reason: reason.trim() }, etag, idempotent: true,
            }, refresh, refresh)
          }} />
      )}
    </>
  )
}

export function FinanceRules({ testWrite }: { testWrite: boolean }) {
  const { pick, locale } = useLanguage()
  const [params, setParams] = useSearchParams()
  const cursor = params.get('cursor')
  const ruleId = params.get('rule')
  const selection = ruleId && uuid.safeParse(ruleId).success ? ruleId : null
  const list = useScopedRead<Page<Rule>>(['finance-rules'], queryPath(endpoint, { cursor, limit: 25 }), true)
  const detail = useScopedRead<Rule>(['finance-rule', selection], selection ? endpoint + '/' + idSegment(selection) : null, true)
  const rules = !list.isFetching && !list.isError ? list.data?.data.results : undefined
  const selected = !detail.isFetching && !detail.isError ? detail.data : undefined
  const labels = useScopeLabels()
  const [creating, setCreating] = useState(false)
  function ruleSearch(id: string) {
    const search = new URLSearchParams(params)
    search.set('rule', id)
    return search
  }
  function refresh(result?: Rule) {
    void list.refetch()
    if (result && result.id !== selection) setParams(ruleSearch(result.id))
    else if (selection) void detail.refetch()
  }
  return (
    <>
      <Panel title={pick('Версии правил распределения', 'Paýlanyş düzgünleriniň wersiýalary')}>
        <FetchStatus pending={list.isFetching} error={list.isError ? list.error : null} retry={() => void list.refetch()} />
        {rules?.length === 0 && <p role="status">{pick('Правило распределения не настроено.', 'Paýlanyş düzgüni sazlanmady.')}</p>}
        {!!rules?.length && (
          <>
            <Table headings={[pick('Версия', 'Wersiýa'), pick('Условия', 'Şertler'), pick('Период · Ашхабад', 'Döwür · Aşgabat'),
              pick('Статус', 'Ýagdaý'), pick('Действие', 'Hereket')]}>
              {rules.map((rule) => <tr key={rule.id}>
                <td className="finance-id">{rule.version}</td><td>{rule.terms_reference}</td>
                <td>{localDate(rule.effective_at, locale)}</td>
                <td>{rule.approved_at ? pick('Утверждена', 'Tassyklanan') : pick('Черновик', 'Garalama')}</td>
                <td><Link to={'?' + ruleSearch(rule.id)}>{pick('Открыть версию', 'Wersiýany aç')}</Link></td>
              </tr>)}
            </Table>
            <CursorNav next={list.data?.data.next_cursor} />
          </>
        )}
        {testWrite && rules && (
          <button type="button" className="button button-secondary" onClick={() => setCreating(!creating)}>
            {creating ? pick('Свернуть форму', 'Formany ýap') : pick('Создать версию правила', 'Düzgüniň wersiýasyny döret')}
          </button>
        )}
      </Panel>
      {testWrite && creating && <DraftRule onCreated={refresh} />}
      {selection && <FetchStatus pending={detail.isFetching} error={detail.isError ? detail.error : null} retry={() => void detail.refetch()} />}
      {selected && (
        <Panel title={`${pick('Правило', 'Düzgün')} · ${selected.data.version}`}>
          <p>{selected.data.terms_reference}</p>
          <p className="finance-muted">{selected.data.basis === 'CONFIRMED_NET_SUBSCRIPTIONS'
            ? pick('Чистая выручка подписок', 'Abunanyň arassa girdejisi') : selected.data.basis} · {localDate(selected.data.effective_at, locale)} · {pick('Ашхабад', 'Aşgabat')}</p>
          {selected.data.approved_at && <p>{pick('Утверждена', 'Tassyklanan')} · {localDate(selected.data.approved_at, locale)}
            {selected.data.approved_by_id && <span className="finance-id"> · {selected.data.approved_by_id}</span>}</p>}
          {selected.data.weights.length === 0 ? <Empty /> : (
            <Table headings={[pick('Категория', 'Kategoriýa'), pick('Доля, б.п.', 'Paý, b.p.'), pick('Ставка, б.п.', 'Möçber, b.p.')]}>
              {selected.data.weights.map((row) => <tr key={row.category_id}>
                <td>{labels.categoryName(row.category_id)}</td><td>{row.revenue_weight_bps}</td><td>{row.reward_rate_bps}</td>
              </tr>)}
            </Table>
          )}
          {testWrite && <RuleApproval key={selected.data.id} rule={selected.data} etag={selected.headers.get('ETag')} refresh={refresh} />}
        </Panel>
      )}
    </>
  )
}
