import { useLanguage } from '../i18n'
import { localDate, Panel } from '../shared/operations'
import { InsuranceRegistry } from './InsuranceRegistry'
import { InsuranceForm, type Field } from './InsuranceForm'
import {
  coverageInput, coverageStatus, insuranceApi, minorAmount, partnerInput, policyInput,
  productInput, type Coverage, type CoverageInput, type Partner, type Policy, type Product,
} from './contract'

export const reasonField: Field = { name: 'reason', label: ['Служебное основание', 'Iş sebäbi'], maxLength: 500, type: 'textarea' }
export const evidenceField: Field = {
  name: 'evidence_id',
  label: ['ID проверенного документа', 'Barlanan resminamanyň ID-si'],
  help: ['Документ из дела по этому заказу, прошедший серверную проверку.', 'Bu sargyt boýunça işdäki serwer barlagyndan geçen resminama.'],
}
export const referenceField: Field = { name: 'external_reference', label: ['Внешний номер документа', 'Resminamanyň daşarky belgisi'], maxLength: 160 }

const orderField: Field = { name: 'order_id', label: ['ID заказа', 'Sargydyň ID-si'] }
const policyField: Field = { name: 'policy_id', label: ['ID полиса', 'Polisiň ID-si'] }
const policyVersion: Field = { name: 'terms_version', label: ['Версия согласованных условий', 'Ylalaşylan şertleriň wersiýasy'], type: 'number' }
const riskStart: Field = { name: 'risk_starts_at', label: ['Начало риска · Ашхабад', 'Töwekgelçiligiň başy · Aşgabat'], type: 'datetime-local' }
const nameField: Field = { name: 'display_name', label: ['Наименование', 'Ady'], maxLength: 150 }
const codeField: Field = { name: 'code', label: ['Код', 'Kod'], maxLength: 60 }

const productFields: Field[] = [
  { name: 'partner_id', label: ['ID партнёра', 'Hyzmatdaşyň ID-si'] },
  codeField, nameField,
  { name: 'category_id', label: ['ID категории', 'Kategoriýanyň ID-si'] },
  { name: 'terms_reference', label: ['Ссылка или номер утверждённых условий', 'Tassyklanan şertleriň salgysy ýa-da belgisi'], maxLength: 160 },
  { name: 'risk_codes', label: ['Коды рисков через запятую', 'Oturlar bilen bölünen töwekgelçilik kodlary'] },
  { name: 'required_evidence', label: ['Требования к документам', 'Resminamalara talaplar'], type: 'textarea', maxLength: 1000 },
  { name: 'report_within_seconds', label: ['Срок заявления · секунды', 'Arza möhleti · sekunt'], type: 'number' },
  { name: 'appeal_within_seconds', label: ['Срок апелляции · секунды', 'Şikaýat möhleti · sekunt'], type: 'number', optional: true },
  { name: 'policy_duration_seconds', label: ['Продолжительность полиса · секунды', 'Polisiň dowamlylygy · sekunt'], type: 'number' },
  { name: 'limit_minor', label: ['Лимит · минимальные единицы TMT', 'Çäk · TMT-niň iň kiçi birlikleri'], type: 'number', optional: true },
  { name: 'valid_from', label: ['Условия действуют с · Ашхабад', 'Şertleriň başlangyjy · Aşgabat'], type: 'datetime-local' },
  { name: 'valid_until', label: ['Условия действуют до · Ашхабад', 'Şertleriň soňy · Aşgabat'], type: 'datetime-local' },
  reasonField,
]

const policyFields: Field[] = [
  orderField,
  { name: 'product_id', label: ['ID версии программы', 'Maksatnama wersiýasynyň ID-si'] },
  { name: 'insured_id', label: ['ID застрахованного', 'Ätiýaçlandyrylan tarapyň ID-si'] },
  { name: 'beneficiary_id', label: ['ID выгодоприобретателя', 'Peýda alyjynyň ID-si'] },
  referenceField, policyVersion,
  { name: 'issued_at', label: ['Полис выдан · Ашхабад', 'Polis berildi · Aşgabat'], type: 'datetime-local' },
  { name: 'starts_at', label: ['Начало полиса · Ашхабад', 'Polisiň başy · Aşgabat'], type: 'datetime-local' },
  { name: 'ends_at', label: ['Окончание полиса · Ашхабад', 'Polisiň soňy · Aşgabat'], type: 'datetime-local' },
  riskStart, evidenceField, reasonField,
]

const coverageFields: Field[] = [
  orderField,
  { name: 'order_version', label: ['Текущая версия статуса заказа', 'Sargydyň häzirki ýagdaý wersiýasy'], type: 'number' },
  policyField, policyVersion, riskStart,
  { name: 'risk_ends_at', label: ['Окончание риска · Ашхабад', 'Töwekgelçiligiň soňy · Aşgabat'], type: 'datetime-local' },
  evidenceField, reasonField,
]

function receiptCommand(name: string, body: object) {
  return { path: `${insuranceApi}/${name}`, body, idempotent: true } as const
}

export function InsuranceRegisters({
  section, writes, administrator,
}: {
  section: 'partners' | 'products' | 'policies' | 'coverage'
  writes: boolean
  administrator: boolean
}) {
  const { pick, locale } = useLanguage()
  const titles = {
    partners: pick('Страховые партнёры', 'Ätiýaçlandyryş hyzmatdaşlary'),
    products: pick('Версии страховых программ', 'Ätiýaçlandyryş maksatnamalarynyň wersiýalary'),
    policies: pick('Подтверждения внешних полисов', 'Daşarky polisleriň tassyklamalary'),
    coverage: pick('Покрытие конкретного заказа', 'Belli bir sargydyň goragy'),
  }
  const canConfigure = section === 'partners' || section === 'products'
  const available = writes && (!canConfigure || administrator)
  return (
    <>
      <Panel title={titles[section]}>
        <InsuranceRegistry section={section} />
      </Panel>
      {available ? <Panel title={pick('Тестовая запись подтверждённых сведений', 'Tassyklanan maglumatlaryň synag ýazgysy')}>
        {section === 'partners' && (
          <InsuranceForm identity="insurance:partner" schema={partnerInput}
            fields={[codeField, nameField, { name: 'licence_reference', label: ['Регистрационный документ или лицензия', 'Hasaba alyş resminamasy ýa-da ygtyýarnama'], maxLength: 160 }, reasonField]}
            action={['Зафиксировать тестового партнёра', 'Synag hyzmatdaşyny ýazga almak']}
            command={(body) => receiptCommand('partners', body)}
            renderReceipt={(result: Partner) => <p>{result.display_name} · {result.id} · {pick('Тестовый партнёр', 'Synag hyzmatdaşy')}</p>}
          />
        )}
        {section === 'products' && (
          <InsuranceForm identity="insurance:product" schema={productInput} fields={productFields}
            action={['Утвердить тестовую версию условий', 'Şertleriň synag wersiýasyny tassyklamak']}
            command={(body) => receiptCommand('product-versions', body)}
            renderReceipt={(result: Product) => (
              <p>{result.display_name} · {result.id} · {pick('Версия', 'Wersiýa')} {result.version} · {minorAmount(result.limit_minor, 'TMT', locale)}</p>
            )}
          />
        )}
        {section === 'policies' && (
          <InsuranceForm identity="insurance:policy" schema={policyInput} fields={policyFields}
            action={['Зафиксировать внешний полис по документу', 'Daşarky polisi resminama boýunça ýazga almak']}
            command={(body) => receiptCommand('policy-confirmations', body)}
            renderReceipt={(result: Policy) => <p>{result.id} · {result.external_reference} · {localDate(result.ends_at, locale)}</p>}
          />
        )}
        {section === 'coverage' && (
          <InsuranceForm identity="insurance:coverage" schema={coverageInput} fields={coverageFields}
            action={['Зафиксировать документальное покрытие заказа', 'Sargydyň resminamaly goragyny ýazga almak']}
            command={({ order_id, order_version, ...body }) => ({
              ...receiptCommand(`orders/${order_id}/coverage`, body satisfies CoverageInput),
              etag: `"${order_version}"`,
            })}
            renderReceipt={(result: Coverage) => (
              <p>{coverageStatus(result.state, pick)} · {result.id} · {pick('Версия', 'Wersiýa')} {result.version}</p>
            )}
          />
        )}
      </Panel> : (
        <Panel>
          <p className="op-muted">{writes ? pick(
            'Настройку партнёра и версий программы выполняет владелец с отдельным полномочием.',
            'Hyzmatdaşy we maksatnama wersiýalaryny aýratyn ygtyýarly eýe sazlaýar.',
          ) : pick(
            'Запись доступна в явно включённом изолированном тестовом режиме.',
            'Ýazgy diňe açyk işjeňleşdirilen aýratyn synag tertibinde elýeterli.',
          )}</p>
        </Panel>
      )}
    </>
  )
}
