import { useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import type { components } from '../api/schema'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ashgabatToUtc, CursorNav, FetchStatus, localDate, Panel, queryPath, useCommand, useScopedRead, uuid } from '../shared/operations'
import { rewards, summedMinor, validSettlement, type Accrual, type Page, type Settlement } from './model'
import { CommandResult, Confirm, Empty, Money, Table } from './presentation'

const accruals = rewards + '/accruals'
const settlements = rewards + '/settlements'
type SettlementInput = components['schemas']['RewardSettlementInputRequest']

function RecordSettlement({ rows, saved }: { rows: readonly Accrual[]; saved: () => void }) {
  const { pick, locale } = useLanguage()
  const command = useCommand<Settlement>('finance-settlement-record')
  const [confirm, setConfirm] = useState<SettlementInput | null>(null)
  const [error, setError] = useState(false)
  const selection = rows.map((row) => row.id)
  const total = summedMinor(rows.map((row) => row.amount_minor))
  const disabled = command.feedback.state === 'busy' || command.pending
  function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const value = (key: string) => String(form.get(key) ?? '').trim()
    const date = ashgabatToUtc(value('confirmed_at'))
    const amount = validSettlement(rows, date, value('amount_minor'))
    const reason = value('reason')
    const external = value('external_reference')
    const document = value('document_reference')
    if (!date || amount === null || [reason, document, external].some((field) => field.length < 3)) {
      setError(true)
      return
    }
    setError(false)
    setConfirm({
      accrual_ids: selection, reason, amount_minor: amount, confirmed_at: date,
      external_reference: external, document_reference: document,
    })
  }
  return (
    <Panel title={pick('Зарегистрировать подтверждение внешнего расчёта', 'Daşarky hasaplaşygyň tassyknamasyny belle')}>
      {rows.length > 0 && (
        <>
          <p>{pick('Отразите завершённый внешний расчёт по выбранным синтетическим начислениям. Запись не инициирует перевод.',
            'Saýlanan synag hasaplamalary boýunça tamamlanan daşarky hasaplaşygy belläň. Ýazgy pul geçirmeýär.')}</p>
          <p>{pick('Выбрано', 'Saýlandy')} · {rows.length} · <Money amount={total} /></p>
          <form className="finance-form" onSubmit={prepare}>
            <div className="finance-fields">
              <label>{pick('Ссылка на внешний расчёт', 'Daşarky hasaplaşyga salgylanma')}
                <input name="external_reference" minLength={3} maxLength={160} required /></label>
              <label>{pick('Ссылка на подтверждающий документ', 'Tassyklaýjy resminama salgylanma')}
                <input name="document_reference" minLength={3} maxLength={300} required /></label>
              <label>{pick('Дата подтверждения · Ашхабад', 'Tassyklama senesi · Aşgabat')}
                <input name="confirmed_at" type="datetime-local" required /></label>
              <label>{pick('Сумма по документу в минимальных единицах TMT', 'Resminamadaky jem TMT-nyň iň kiçi birliklerinde')}
                <input name="amount_minor" inputMode="numeric" pattern="[0-9]+" required /></label>
            </div>
            <label>{pick('Основание регистрации расчёта', 'Hasaplaşygy bellige almagyň esasy')}
              <textarea name="reason" rows={2} minLength={3} maxLength={500} required /></label>
            <button className="button button-primary" type="submit" disabled={disabled}>{pick('Проверить запись внешнего расчёта', 'Daşarky hasaplaşyk ýazgysyny barla')}</button>
          </form>
          {error && <p role="alert">{pick('Проверьте одну категорию и одного управляющего, дату и сумму документа. Итог должен совпасть с выбранными начислениями.',
            'Bir kategoriýany we dolandyryjyny, senäni hem-de resminamanyň jemini barlaň. Jem saýlanan hasaplamalara deň bolmaly.')}</p>}
        </>
      )}
      <CommandResult feedback={command.feedback} pending={command.pending} onRetry={() => void command.retry(saved, saved)} />
      {confirm && <Confirm title={pick('Записать подтверждение тестового расчёта?', 'Synag hasaplaşygynyň tassyknamasyny ýazmalymy?')}
        text={<p><Money amount={confirm.amount_minor} /> · {localDate(confirm.confirmed_at, locale)} · {confirm.external_reference}</p>}
        onClose={() => setConfirm(null)}
        onConfirm={() => {
          setConfirm(null)
          void command.execute({ path: settlements, body: confirm, idempotent: true }, saved, saved)
        }} />}
    </Panel>
  )
}

export function FinanceAccruals({ synthetic, testWrite }: { synthetic: boolean; testWrite: boolean }) {
  const { pick, locale } = useLanguage()
  const { user } = useAuth()
  const [params, setParams] = useSearchParams()
  const category = params.get('category_id') ?? ''
  const [invalid, setInvalid] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const path = !category || uuid.safeParse(category).success ? queryPath(accruals, {
    category_id: category, cursor: params.get('cursor'), limit: 25, synthetic_only: String(synthetic),
  }) : null
  const list = useScopedRead<Page<Accrual>>(['finance-accruals'], path, true)
  const rows = !list.isFetching && !list.isError ? list.data?.data.results : undefined
  const selection = rows?.filter((row) => selected.includes(row.id) && row.is_test && !row.settled) ?? []
  const chosen = selection[0]
  const owner = user?.roles.includes('SUPER_ADMIN')
  function filter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const value = String(new FormData(event.currentTarget).get('category') ?? '').trim()
    if (value && !uuid.safeParse(value).success) {
      setInvalid(true)
      return
    }
    setInvalid(false)
    setSelected([])
    const next = new URLSearchParams(params)
    next.delete('cursor')
    if (value) next.set('category_id', value)
    else next.delete('category_id')
    if (next.toString() === params.toString()) void list.refetch()
    else setParams(next)
  }
  return (
    <>
      <Panel title={pick('Начисления управляющим', 'Dolandyryjylara hasaplanan sylaglar')}>
        <form className="finance-form" onSubmit={filter} key={category}>
          <label>{pick('ID категории', 'Kategoriýanyň ID-si')}<input name="category" defaultValue={category} /></label>
          <button className="button button-secondary" type="submit">{pick('Применить', 'Ulan')}</button>
        </form>
        {(invalid || !path) && <p role="alert">{pick('Проверьте UUID категории.', 'Kategoriýanyň UUID-sini barlaň.')}</p>}
        <FetchStatus pending={list.isFetching} error={list.isError ? list.error : null} retry={() => void list.refetch()} />
        {rows?.length === 0 && <Empty />}
        {!!rows?.length && (
          <>
            <Table headings={[
              ...(owner && testWrite ? [pick('Выбор', 'Saýlaw')] : []),
              pick('Начисление', 'Hasaplama'), pick('Категория / управляющий', 'Kategoriýa / dolandyryjy'),
              pick('Сумма', 'Jem'), pick('Внешний расчёт', 'Daşarky hasaplaşyk'),
            ]}>
              {rows.map((row) => (
                <tr key={row.id}>
                  {owner && testWrite && (
                    <td>
                      {row.is_test && !row.settled && (
                        <input type="checkbox" aria-label={`${pick('Выбрать начисление', 'Hasaplamany saýla')} ${row.id}`}
                          checked={selected.includes(row.id)} disabled={Boolean(chosen &&
                            (chosen.manager_id !== row.manager_id || chosen.category_id !== row.category_id))}
                          onChange={(event) => setSelected(event.target.checked
                            ? [...selected, row.id] : selected.filter((id) => id !== row.id))} />
                      )}
                    </td>
                  )}
                  <td><span className="finance-id">{row.id}</span><br />{localDate(row.occurred_at, locale)}</td>
                  <td className="finance-id">{row.category_id}<br />{row.manager_id}</td>
                  <td><Money amount={row.amount_minor} /></td>
                  <td>{row.settled ? pick('Подтверждение зарегистрировано', 'Tassyknama bellige alyndy')
                    : pick('Подтверждение отсутствует', 'Tassyknama ýok')}</td>
                </tr>
              ))}
            </Table>
            <CursorNav next={list.data?.data.next_cursor} />
          </>
        )}
      </Panel>
      {owner && testWrite && <RecordSettlement rows={selection} saved={() => { setSelected([]); void list.refetch() }} />}
    </>
  )
}

export function FinanceSettlements({ synthetic }: { synthetic: boolean }) {
  const { pick, locale } = useLanguage()
  const [params] = useSearchParams()
  const list = useScopedRead<Page<Settlement>>(['finance-settlements'], queryPath(settlements, {
    cursor: params.get('cursor'), limit: 25, synthetic_only: String(synthetic),
  }), true)
  const rows = !list.isFetching && !list.isError ? list.data?.data.results : undefined
  return (
    <Panel title={pick('Зарегистрированные внешние расчёты', 'Bellige alnan daşarky hasaplaşyklar')}>
      <FetchStatus pending={list.isFetching} error={list.isError ? list.error : null} retry={() => void list.refetch()} />
      {rows?.length === 0 && <Empty />}
      {!!rows?.length && (
        <>
          <Table headings={[
            pick('Категория / управляющий', 'Kategoriýa / dolandyryjy'), pick('Сумма', 'Jem'),
            pick('Подтверждено · Ашхабад', 'Tassyklandy · Aşgabat'), pick('Документ и внешняя ссылка', 'Resminama we daşarky salgylanma'),
          ]}>
            {rows.map((row) => <tr key={row.id}>
              <td className="finance-id">{row.category_id}<br />{row.manager_id}</td>
              <td><Money amount={row.amount_minor} /></td><td>{localDate(row.confirmed_at, locale)}</td>
              <td className="finance-id">{row.document_reference}<br />{row.external_reference}</td>
            </tr>)}
          </Table>
          <CursorNav next={list.data?.data.next_cursor} />
        </>
      )}
    </Panel>
  )
}
