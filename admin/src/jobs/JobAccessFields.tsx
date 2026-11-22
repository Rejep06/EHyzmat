import type { ComponentProps } from 'react'
import { useLanguage } from '../i18n'
import { applicationPurposeLabel, applicationPurposes } from './privateJobs'

export function JobAccessFields({
  purpose, reason, invalid,
}: {
  purpose: ComponentProps<'select'>
  reason: ComponentProps<'textarea'>
  invalid: boolean
}) {
  const { pick } = useLanguage()
  return (
    <>
      <label>
        {pick('Цель доступа', 'Elýeterliligiň maksady')}
        <select {...purpose} defaultValue="" required>
          <option value="" disabled>{pick('Выберите цель', 'Maksady saýlaň')}</option>
          {applicationPurposes.map((value) => (
            <option key={value} value={value}>{applicationPurposeLabel(value, pick)}</option>
          ))}
        </select>
      </label>
      <label>
        {pick('Рабочее основание', 'Iş maksadynyň sebäbi')}
        <textarea {...reason} rows={2} maxLength={500} required aria-invalid={invalid} />
        {invalid && <span role="alert">{pick('Укажите причину от 1 до 500 символов.', '1–500 belgiden ybarat sebäbi görkeziň.')}</span>}
      </label>
    </>
  )
}
