import { useEffect, useRef, type ReactNode } from 'react'
import { useLanguage } from '../i18n'
import { ApiNotice } from '../shared/operations'
import { minorString, type Line } from './model'

export function Money({ amount, currency }: { amount: number | bigint | null | undefined; currency?: string }) {
  const { locale, pick } = useLanguage()
  const value = minorString(amount, locale, currency)
  return value ?? (amount == null ? pick('Нет данных', 'Maglumat ýok')
    : pick('Сумма превышает точность формата API', 'Jem API formatynyň takyklygyndan ýokary'))
}

export function Table({ headings, children }: { headings: string[]; children: ReactNode }) {
  const { pick } = useLanguage()
  return (
    <div className="op-table" role="region" tabIndex={0} aria-label={pick('Финансовые записи', 'Maliýe ýazgylary')}>
      <table><thead><tr>{headings.map((text) => <th scope="col" key={text}>{text}</th>)}</tr></thead>
        <tbody>{children}</tbody></table>
    </div>
  )
}

export function AllocationLines({ lines }: { lines: readonly Line[] }) {
  const { pick } = useLanguage()
  return (
    <Table headings={[
      pick('Категория', 'Kategoriýa'), pick('Вес, б.п.', 'Agram, b.p.'),
      pick('Ставка, б.п.', 'Möçber, b.p.'), pick('Распределено', 'Paýlandy'),
      pick('Управляющий', 'Dolandyryjy'), pick('Вознаграждение', 'Sylag'),
    ]}>
      {lines.map((line) => (
        <tr key={line.category_id}>
          <td className="finance-id">{line.category_id}</td><td>{line.weight_bps}</td><td>{line.reward_rate_bps}</td>
          <td><Money amount={line.amount_minor} /></td>
          <td className="finance-id">{line.manager_id ?? pick('Не назначен', 'Bellenmedi')}</td>
          <td><Money amount={line.reward_minor} /></td>
        </tr>
      ))}
    </Table>
  )
}

export function Confirm({ title, text, onClose, onConfirm }: {
  title: string; text: ReactNode; onClose: () => void; onConfirm: () => void
}) {
  const { pick } = useLanguage()
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { ref.current?.showModal() }, [])
  return (
    <dialog ref={ref} className="finance-dialog" aria-labelledby="finance-confirm-title" onCancel={onClose}>
      <h2 id="finance-confirm-title">{title}</h2><div>{text}</div>
      <div className="op-actions">
        <button className="button button-secondary" type="button" autoFocus onClick={onClose}>{pick('Отмена', 'Ýatyr')}</button>
        <button className="button button-primary" type="button" onClick={onConfirm}>{pick('Подтвердить', 'Tassykla')}</button>
      </div>
    </dialog>
  )
}

export function CommandResult({ feedback, pending, onRetry }: {
  feedback: { state: string; error?: unknown }
  pending: boolean
  onRetry: () => void
}) {
  const { pick } = useLanguage()
  return (
    <div className="finance-result">
      {feedback.state === 'failed' && <ApiNotice error={feedback.error} />}
      {feedback.state === 'success' && <p role="status">{pick('Сервер подтвердил запись.', 'Serwer ýazgyny tassyklady.')}</p>}
      {pending && (
        <p><button className="button button-secondary" type="button" disabled={feedback.state === 'busy'} onClick={onRetry}>
          {pick('Повторить исходный запрос с тем же ключом', 'Ilkinji talaby şol açar bilen gaýtala')}
        </button></p>
      )}
    </div>
  )
}

export function Empty() {
  const { pick } = useLanguage()
  return <p className="finance-muted" role="status">{pick('Нет записей по этим условиям.', 'Bu şertler boýunça ýazgy ýok.')}</p>
}
