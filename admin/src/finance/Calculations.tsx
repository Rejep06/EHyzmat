import { useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/http'
import type { components } from '../api/schema'
import { useLanguage } from '../i18n'
import { CursorNav, FetchStatus, localDate, Panel, queryPath, useCommand, useScopedRead, uuid } from '../shared/operations'
import { rewards, summedMinor, type Calculation, type Page, type Preview } from './model'
import { AllocationLines, CommandResult, Confirm, Empty, Money } from './presentation'

const endpoint = rewards + '/calculations'

function Calculate({ testWrite, saved }: { testWrite: boolean; saved: () => void }) {
  const { pick, locale } = useLanguage()
  const [target, setTarget] = useState<{ payment_id: string; refund_id?: string } | null>(null)
  const [previousCommit, setPreviousCommit] = useState<string | null>(null)
  const [error, setError] = useState(false)
  const [reason, setReason] = useState('')
  const [confirm, setConfirm] = useState<Preview | null>(null)
  const [stale, setStale] = useState(false)
  const command = useCommand<Calculation>('finance-calculation-post')
  const preview = useScopedRead<Preview>(['finance-preview'], target ? queryPath(endpoint + '/preview', target) : null, true)
  const snapshot = !preview.isFetching && !preview.isError && !stale && preview.data?.data.preview_hash !== previousCommit
    ? preview.data?.data : undefined
  const blocked = command.feedback.state === 'busy' || command.pending
  const amount = snapshot ? summedMinor(snapshot.lines.map((line) => line.amount_minor)) : null
  const surplus = snapshot && amount !== null && [snapshot.net_after_minor, snapshot.net_before_minor].every(Number.isSafeInteger)
    ? BigInt(snapshot.net_after_minor) - BigInt(snapshot.net_before_minor) - amount : null

  function read(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const paymentId = String(values.get('payment_id') ?? '').trim()
    const refundId = String(values.get('refund_id') ?? '').trim()
    if (!uuid.safeParse(paymentId).success || (refundId && !uuid.safeParse(refundId).success)) {
      setError(true)
      return
    }
    setError(false)
    setStale(false)
    setPreviousCommit(null)
    if (target?.payment_id === paymentId && target?.refund_id === (refundId || undefined)) void preview.refetch()
    else setTarget({ payment_id: paymentId, refund_id: refundId || undefined })
  }

  function written(result: Calculation) {
    setPreviousCommit(snapshot?.preview_hash ?? confirm?.preview_hash ?? null)
    setStale(true)
    setReason('')
    saved()
    if (result.payment_id !== target?.payment_id) setTarget(null)
  }

  return (
    <Panel title={pick('Предварительный расчёт', 'Deslapky hasaplama')}>
      <form className="finance-form" onSubmit={read}>
        <label>{pick('ID подтверждённого поступления по подписке', 'Abunanyň tassyklanan girdejisiniň ID-si')}
          <input name="payment_id" required /></label>
        <label>{pick('ID подтверждённого возврата, если нужен', 'Gerek bolsa, tassyklanan yzyna gaýtarmanyň ID-si')}
          <input name="refund_id" /></label>
        <button className="button button-primary" type="submit" disabled={blocked || preview.isFetching}>
          {pick('Показать предварительный расчёт', 'Deslapky hasaplamany görkez')}
        </button>
      </form>
      <p className="finance-muted">{pick('Сервер выбирает версию правила на дату поступления. Возврат отражается отдельной корректировкой.',
        'Serwer girdeji senesindäki düzgüni saýlaýar. Yzyna gaýtarmak aýratyn düzediş bilen görkezilýär.')}</p>
      {error && <p role="alert">{pick('Проверьте UUID поступления и возврата.', 'Girdejiniň we yzyna gaýtarmanyň UUID-sini barlaň.')}</p>}
      {target && <FetchStatus pending={preview.isFetching} error={preview.isError ? preview.error : null} retry={() => void preview.refetch()} />}
      {preview.error instanceof ApiError && preview.error.status === 409 && (
        <p>{pick('Проверьте, было ли правило утверждено на дату поступления и есть ли запись этой операции в журнале расчётов.',
          'Girdeji senesinde düzgüniň tassyklanandygyny we amalyň ýazgysynyň hasaplama žurnalynda bardygyny barlaň.')}</p>
      )}
      {snapshot && (
        <div className="op-stack">
          {snapshot.is_test && <p className="finance-test">{pick('Синтетическое поступление', 'Synag girdejisi')}</p>}
          <p>{pick('Версия правила', 'Düzgüniň wersiýasy')} · <span className="finance-id">{snapshot.rule_id}</span></p>
          <p>{localDate(snapshot.occurred_at, locale)} · {pick('Ашхабад', 'Aşgabat')}</p>
          <dl className="finance-facts">
            <div><dt>{pick('ID поступления', 'Girdejiniň ID-si')}</dt><dd className="finance-id">{snapshot.payment_id}</dd></div>
            {snapshot.refund_id && <div><dt>{pick('ID возврата', 'Yzyna gaýtarmanyň ID-si')}</dt><dd className="finance-id">{snapshot.refund_id}</dd></div>}
            <div><dt>{pick('Чистая выручка до операции', 'Amaldan öň arassa girdeji')}</dt><dd><Money amount={snapshot.net_before_minor} /></dd></div>
            <div><dt>{pick('Чистая выручка после операции', 'Amaldan soň arassa girdeji')}</dt><dd><Money amount={snapshot.net_after_minor} /></dd></div>
            <div><dt>{pick('Изменение нераспределённого остатка', 'Paýlanmadyk galyndynyň üýtgemegi')}</dt><dd><Money amount={surplus} /></dd></div>
          </dl>
          <AllocationLines lines={snapshot.lines} />
          {testWrite && snapshot.is_test && (
            <form className="finance-form" onSubmit={(event) => {
              event.preventDefault()
              if (!blocked && reason.trim().length >= 3) setConfirm(snapshot)
            }}>
              <label>{pick('Основание расчёта', 'Hasaplamanyň esasy')}
                <textarea required rows={2} minLength={3} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} />
              </label>
              <button className="button button-primary" type="submit" disabled={blocked || reason.trim().length < 3}>
                {pick('Проверить запись расчёта', 'Hasaplama ýazgysyny barla')}
              </button>
            </form>
          )}
        </div>
      )}
      <CommandResult feedback={command.feedback} pending={testWrite && command.pending} onRetry={() => void command.retry(written, () => setStale(true))} />
      {confirm && testWrite && confirm.is_test && (
        <Confirm title={pick('Записать тестовый расчёт?', 'Synag hasaplamasyny ýazmalymy?')}
          text={<>
            <p>{pick('Распределение по выбранной версии создаёт записи начислений в тестовом реестре.',
              'Saýlanan wersiýa boýunça paýlama synag sanawynda hasaplamalary döredýär.')}</p>
            <p>{pick('Поступление', 'Girdeji')} · <span className="finance-id">{confirm.payment_id}</span></p>
            {confirm.refund_id && <p>{pick('Возврат', 'Yzyna gaýtarmak')} · <span className="finance-id">{confirm.refund_id}</span></p>}
            <p>{pick('Чистая выручка после операции', 'Amaldan soň arassa girdeji')} · <Money amount={confirm.net_after_minor} /></p>
          </>}
          onClose={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null)
            const body: components['schemas']['RewardCalculationInputRequest'] = {
              payment_id: confirm.payment_id, rule_id: confirm.rule_id, preview_hash: confirm.preview_hash, reason: reason.trim(),
              ...(confirm.refund_id && { refund_id: confirm.refund_id }),
            }
            void command.execute({ path: endpoint, body, idempotent: true }, written, () => setStale(true))
          }} />
      )}
    </Panel>
  )
}

export function FinanceCalculations({ synthetic, testWrite }: { synthetic: boolean; testWrite: boolean }) {
  const { pick, locale } = useLanguage()
  const [params] = useSearchParams()
  const list = useScopedRead<Page<Calculation>>(['finance-calculations'], queryPath(endpoint, {
    cursor: params.get('cursor'), limit: 25, synthetic_only: String(synthetic),
  }), true)
  const rows = !list.isFetching && !list.isError ? list.data?.data.results : undefined
  return (
    <>
      <Calculate testWrite={testWrite && !list.isError} saved={() => void list.refetch()} />
      <Panel title={pick('Записанные расчёты и корректировки', 'Ýazylan hasaplamalar we düzedişler')}>
        <FetchStatus pending={list.isFetching} error={list.isError ? list.error : null} retry={() => void list.refetch()} />
        {rows?.length === 0 && <Empty />}
        {rows?.map((row) => (
          <details key={row.id} className="finance-record">
            <summary>
              {row.refund_id ? pick('Корректировка возврата', 'Yzyna gaýtarmanyň düzedişi') : pick('Распределение поступления', 'Girdejiniň paýlanyşy')}
              {' · '}{localDate(row.occurred_at, locale)}{' · '}
              <span className="finance-id">{row.id}</span>
            </summary>
            <dl className="finance-facts">
              <div><dt>{pick('Поступление', 'Girdeji')}</dt><dd className="finance-id">{row.payment_id}</dd></div>
              <div><dt>{pick('Правило', 'Düzgün')}</dt><dd className="finance-id">{row.rule_id}</dd></div>
              {row.original_id && <div><dt>{pick('Исходный расчёт', 'Ilkinji hasaplama')}</dt><dd className="finance-id">{row.original_id}</dd></div>}
              {row.refund_id && <div><dt>{pick('Подтверждённый возврат', 'Tassyklanan yzyna gaýtarmak')}</dt><dd><Money amount={row.refund_amount_minor} /></dd></div>}
              <div><dt>{pick('Чистая выручка после операции', 'Amaldan soň arassa girdeji')}</dt><dd><Money amount={row.net_after_minor} /></dd></div>
            </dl>
            <AllocationLines lines={row.lines} />
          </details>
        ))}
        {rows && <CursorNav next={list.data?.data.next_cursor} />}
      </Panel>
    </>
  )
}
