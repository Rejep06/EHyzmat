import { useState } from 'react'
import { z } from 'zod'
import { useLanguage } from '../i18n'
import { formatDate } from '../users/verification-presentation'
import {
  catalogApi, useCatalogCommand, useCatalogPage,
  type Category, type DeliveryApprovalInput, type DeliveryPolicy, type DeliveryPolicyInput,
} from './catalog-api'
import { CatalogField, CatalogPager, CatalogPageStatus, CatalogPanel, CommandNotice, InvalidFields, slug, useCatalogForm } from './catalog-ui'

const list = z.array(slug).max(100)
const limit = z.coerce.number().int().min(1).max(2_147_483_647)
const limits = [
  { name: 'max_weight_grams', ru: 'Макс. вес, г', tk: 'Iň ýokary agram, g' },
  { name: 'max_length_cm', ru: 'Макс. длина, см', tk: 'Iň ýokary uzynlyk, sm' },
  { name: 'max_width_cm', ru: 'Макс. ширина, см', tk: 'Iň ýokary in, sm' },
  { name: 'max_height_cm', ru: 'Макс. высота, см', tk: 'Iň ýokary beýiklik, sm' },
  { name: 'max_declared_value_minor', ru: 'Макс. объявленная стоимость, в сотых TMT', tk: 'Iň ýokary yglan edilen baha, TMT-niň ýüzden birinde' },
] as const satisfies readonly { name: keyof DeliveryPolicyInput; ru: string; tk: string }[]

const input = z.object({
  allowed_content_codes: list.min(1),
  prohibited_content_codes: list,
  max_weight_grams: limit,
  max_length_cm: limit,
  max_width_cm: limit,
  max_height_cm: limit,
  max_declared_value_minor: z.coerce.number().int().min(0).max(10 ** 12),
  legal_reference: z.string().trim().min(1).max(500),
  development_only: z.boolean(),
}).superRefine((policy, context) => {
  const unique = new Set([...policy.allowed_content_codes, ...policy.prohibited_content_codes])
  if (unique.size < policy.allowed_content_codes.length + policy.prohibited_content_codes.length) {
    context.addIssue({ code: 'custom', path: ['allowed_content_codes'], message: 'Duplicate category codes' })
  }
})
const approvalInput = z.object({ reason: z.string().trim().min(1).max(500) })

function values(value: FormDataEntryValue | null) {
  return typeof value === 'string' ? value.split(/[,;\s]+/).filter(Boolean) : []
}

export function DeliveryPolicies({ category, etag }: { category: Category; etag: string | null }) {
  const { pick, locale } = useLanguage()
  const path = catalogApi.category(category.id) + '/delivery-policies'
  const { query, page, cursor, changeCursor } = useCatalogPage<DeliveryPolicy>(path, 'delivery_cursor')
  const command = useCatalogCommand(`category:${category.id}:delivery-policies`)
  const [approval, setApproval] = useState<string | null>(null)
  const createForm = useCatalogForm(input, async (body: DeliveryPolicyInput) => {
    if (!etag) return
    await command.execute({ path, method: 'POST', etag, body, idempotent: true, stepUp: true })
  }, (data) => ({
    ...Object.fromEntries(data),
    allowed_content_codes: values(data.get('allowed_content_codes')),
    prohibited_content_codes: values(data.get('prohibited_content_codes')),
    development_only: data.has('development_only'),
  }))
  const approve = useCatalogForm(approvalInput, async (body: DeliveryApprovalInput) => {
    if (!etag || !approval) return
    const response = await command.execute({
      path: `${path}/${encodeURIComponent(approval)}/approve`, method: 'POST', etag, body, idempotent: true, stepUp: true,
    })
    if (response) setApproval(null)
  })

  return (
    <CatalogPanel title={pick('Политики допустимых отправлений', 'Rugsat edilen iberiş düzgünleri')}>
      <div className="catalog-stack">
        <CatalogPageStatus query={query} hasRows={page ? !!page.results.length : undefined} />
        {page && <ul className="catalog-rows">
          {page.results.map((policy) => (
            <li key={policy.id}>
              <div><strong>{pick('Версия', 'Wersiýa')} {policy.version}</strong> · {
                policy.retired_at ? pick('Заменена', 'Çalşyldy')
                  : policy.approved_at ? pick('Утверждена', 'Tassyklandy') : pick('Ожидает утверждения', 'Tassyklama garaşýar')}</div>
              <details className="catalog-preview">
                <summary>{pick('Условия и ограничения', 'Şertler we çäklendirmeler')}</summary>
                <dl className="catalog-facts">
                  <div><dt>{pick('Разрешённые коды', 'Rugsat edilen kodlar')}</dt><dd>{policy.allowed_content_codes.join(', ')}</dd></div>
                  <div><dt>{pick('Запрещённые коды', 'Gadagan edilen kodlar')}</dt><dd>{policy.prohibited_content_codes.join(', ') || '—'}</dd></div>
                  {limits.map(({ name, ru, tk }) => <div key={name}><dt>{pick(ru, tk)}</dt><dd>{policy[name]}</dd></div>)}
                  <div><dt>{pick('Правовое основание', 'Hukuk esasy')}</dt><dd>{policy.legal_reference}</dd></div>
                  <div><dt>{pick('Только тестовая среда', 'Diňe synag gurşawy')}</dt><dd>{policy.development_only ? pick('Да', 'Hawa') : pick('Нет', 'Ýok')}</dd></div>
                  <div><dt>{pick('Утверждена', 'Tassyklandy')} · Asia/Ashgabat</dt><dd>{formatDate(policy.approved_at, locale)}</dd></div>
                  {policy.approval_reason && <div><dt>{pick('Причина утверждения', 'Tassyklamagyň sebäbi')}</dt><dd>{policy.approval_reason}</dd></div>}
                </dl>
              </details>
              {!policy.approved_at && approval !== policy.id && (
                <button className="button button-secondary" onClick={() => setApproval(policy.id)} disabled={command.busy || command.unknown}>
                  {pick('Подготовить утверждение', 'Tassyklamany taýýarlamak')}
                </button>
              )}
              {!policy.approved_at && approval === policy.id && (
                <form className="catalog-form" onSubmit={approve.onSubmit}>
                  <fieldset disabled={!etag || command.busy || command.unknown}>
                    <CatalogField label={pick('Причина утверждения', 'Tassyklamagyň sebäbi')}><textarea required name="reason" maxLength={500} rows={2} /></CatalogField>
                    <InvalidFields count={approve.invalidFields.length} />
                    <div className="catalog-actions">
                      <button className="button button-primary" type="submit">{pick('Утвердить версию', 'Wersiýany tassyklamak')}</button>
                      <button className="button button-secondary" type="button" onClick={() => setApproval(null)}>{pick('Отменить', 'Ýatyrmak')}</button>
                    </div>
                  </fieldset>
                </form>
              )}
            </li>
          ))}
        </ul>}
        {page && <CatalogPager cursor={cursor} next={page.next_cursor} change={changeCursor} />}
        {query.isSuccess && <form className="catalog-form" onSubmit={createForm.onSubmit}>
          <fieldset disabled={!etag || command.busy || command.unknown}>
            <legend>{pick('Новый проект политики', 'Düzgüniň täze taslamasy')}</legend>
            <div className="catalog-fields">
              <CatalogField label={pick('Разрешённые коды через запятую', 'Rugsat edilen kodlar, otur bilen')}>
                <textarea name="allowed_content_codes" required rows={2} />
              </CatalogField>
              <CatalogField label={pick('Запрещённые коды через запятую', 'Gadagan edilen kodlar, otur bilen')}>
                <textarea name="prohibited_content_codes" rows={2} />
              </CatalogField>
              {limits.map(({ name, ru, tk }) => <CatalogField label={pick(ru, tk)} key={name}>
                <input type="number" name={name} step="1" min={name === 'max_declared_value_minor' ? 0 : 1} required />
              </CatalogField>)}
            </div>
            <CatalogField label={pick('Правовое основание', 'Hukuk esasy')}>
              <textarea name="legal_reference" maxLength={500} required rows={2} />
            </CatalogField>
            <label className="catalog-check"><input type="checkbox" name="development_only" defaultChecked />
              {pick('Только для тестовой среды', 'Diňe synag gurşawy üçin')}</label>
            <InvalidFields count={createForm.invalidFields.length} />
            <button className="button button-primary" type="submit">{pick('Создать проект политики', 'Düzgüniň taslamasyny döretmek')}</button>
          </fieldset>
        </form>}
        <CommandNotice command={command} />
      </div>
    </CatalogPanel>
  )
}
