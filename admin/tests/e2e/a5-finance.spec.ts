import { expect, test, type Page } from '@playwright/test'
import { fixture, login, responseTo } from './support'

type Actor = Parameters<typeof login>[1]
type Finance = {
  receipt_id: string
  refund_id: string
  period_from: string
  period_to: string
  category_id: string
  rule_id: string
}
const endpoint = '/api/v1/admin/finance'
const rewards = endpoint + '/rewards'

function fixtureFinance() {
  return fixture() as unknown as {
    actors: Record<'catalog_owner' | 'finance_scoped', Actor>
    finance?: Finance
    regions: { visible: string }
  }
}

function ashgabat(value: string | number) {
  return new Date((typeof value === 'number' ? value : Date.parse(value)) + 5 * 3_600_000).toISOString().slice(0, 16)
}

async function submitReport(page: Page, data: Finance, region?: string) {
  await page.getByLabel('Начало периода · Ашхабад', { exact: true }).fill(ashgabat(data.period_from))
  await page.getByLabel('Конец периода, не включительно · Ашхабад', { exact: true }).fill(ashgabat(data.period_to))
  if (region) {
    await page.getByLabel('ID территории', { exact: true }).fill(region)
    await page.getByLabel('ID категории', { exact: true }).fill(data.category_id)
  }
  const request = responseTo(page, endpoint + '/reports', 'GET')
  await page.getByRole('button', { name: 'Загрузить отчёт', exact: true }).click()
  return request
}

async function confirm(page: Page, title: string) {
  await page.getByRole('dialog', { name: title, exact: true }).getByRole('button', { name: 'Подтвердить', exact: true }).click()
}

test('A5: синтетическая выручка, утверждение будущего правила, корректировка возврата и внешний расчёт', async ({ page }) => {
  const data = fixtureFinance()
  const { finance } = data
  test.skip(!finance || process.env.VITE_HYZMAT_SYNTHETIC_FINANCE !== '1', 'Requires the dedicated loopback synthetic finance fixture and opt-in.')
  if (!finance) throw new Error('Missing synthetic finance fixture.')
  await login(page, data.actors.catalog_owner, '/finance/reports')
  const synthetic = page.getByRole('checkbox', { name: 'Синтетический контур', exact: true })
  await synthetic.click()
  await expect(synthetic).toBeChecked()
  const report = await submitReport(page, finance)
  expect(report.status()).toBe(200)
  const platform = (await report.json()).platform
  expect(platform).toMatchObject({
    receipts_minor: 10000, refunds_minor: 4000, fees_minor: 500, insurance_transit_minor: 1000,
    net_platform_revenue_minor: 4500, unallocated_minor: 4500,
  })
  await expect(page.getByText('Чистая выручка Hyzmat', { exact: true })).toBeVisible()

  await page.getByRole('link', { name: 'Правила', exact: true }).click()
  await page.getByRole('button', { name: 'Создать версию правила', exact: true }).click()
  await page.getByLabel('Начало действия · Ашхабад', { exact: true }).fill(ashgabat(Date.now() + 86_400_000))
  await page.getByLabel('Ссылка на согласованные условия', { exact: true }).fill('Учебное правило будущего периода')
  await page.getByLabel('Основание создания', { exact: true }).fill('Синтетический тест версии')
  await page.getByLabel('ID категории', { exact: true }).fill(finance.category_id)
  await page.getByLabel('Доля выручки, б.п.', { exact: true }).fill('6000')
  await page.getByLabel('Ставка управляющего, б.п.', { exact: true }).fill('1250')
  await page.getByRole('button', { name: 'Проверить черновик', exact: true }).click()
  const created = responseTo(page, rewards + '/rules', 'POST')
  await confirm(page, 'Создать тестовую версию правила?')
  const rule = await created
  expect(rule.status()).toBe(201)
  const ruleId = (await rule.json()).id as string
  await page.getByLabel('Основание утверждения', { exact: true }).fill('Синтетическое утверждение будущей версии')
  await page.getByRole('button', { name: 'Проверить утверждение', exact: true }).click()
  const approved = responseTo(page, rewards + '/rules/' + ruleId + '/approve', 'POST')
  await confirm(page, 'Утвердить тестовую версию правила?')
  const approval = await approved
  expect(approval.status()).toBe(200)
  expect((await approval.json()).approved_at).toBeTruthy()
  expect((await approval.request().allHeaders())['if-match']).toBe(rule.headers().etag)

  await page.getByRole('link', { name: 'Расчёты', exact: true }).click()
  await page.getByLabel('ID подтверждённого поступления по подписке', { exact: true }).fill(finance.receipt_id)
  async function calculate(refund?: string) {
    if (refund) await page.getByLabel('ID подтверждённого возврата, если нужен', { exact: true }).fill(refund)
    const preview = responseTo(page, rewards + '/calculations/preview', 'GET')
    await page.getByRole('button', { name: 'Показать предварительный расчёт', exact: true }).click()
    const snapshot = await preview
    expect(snapshot.status()).toBe(200)
    const before = await snapshot.json()
    expect(before).toMatchObject({ rule_id: finance!.rule_id, is_test: true, net_after_minor: refund ? 4500 : 8500 })
    await page.getByLabel('Основание расчёта', { exact: true }).fill('Синтетическая проверка ведомости')
    await page.getByRole('button', { name: 'Проверить запись расчёта', exact: true }).click()
    const recorded = responseTo(page, rewards + '/calculations', 'POST')
    await confirm(page, 'Записать тестовый расчёт?')
    const result = await recorded
    expect(result.status()).toBe(201)
    expect(result.request().postDataJSON().preview_hash).toBe(before.preview_hash)
    expect((await result.json()).refund_id).toBe(refund ?? null)
  }
  await calculate()
  await expect(page.getByText(/Распределение поступления/).first()).toBeVisible()
  await calculate(finance.refund_id)

  await page.getByRole('link', { name: 'Начисления', exact: true }).click()
  const checks = page.getByRole('checkbox', { name: /^Выбрать начисление/ })
  await expect(checks).toHaveCount(2)
  await checks.first().check()
  await checks.nth(1).check()
  await page.getByLabel('Ссылка на внешний расчёт', { exact: true }).fill('synthetic-external-settlement')
  await page.getByLabel('Ссылка на подтверждающий документ', { exact: true }).fill('synthetic-external-document')
  await page.getByLabel('Дата подтверждения · Ашхабад', { exact: true }).fill(ashgabat(Date.now() - 60_000))
  await page.getByLabel('Сумма по документу в минимальных единицах TMT', { exact: true }).fill('337')
  await page.getByLabel('Основание регистрации расчёта', { exact: true }).fill('Синтетическое подтверждение внешнего расчёта')
  await page.getByRole('button', { name: 'Проверить запись внешнего расчёта', exact: true }).click()
  const settlement = responseTo(page, rewards + '/settlements', 'POST')
  await confirm(page, 'Записать подтверждение тестового расчёта?')
  const result = await settlement
  expect(result.status()).toBe(201)
  expect(await result.json()).toMatchObject({ amount_minor: 337, is_test: true })
  await page.getByRole('link', { name: 'Внешние расчёты', exact: true }).click()
  await expect(page.getByText('synthetic-external-settlement')).toBeVisible()
})

test('A5: финансовый отчёт с областью исключает выручку платформы', async ({ page }) => {
  const { finance, actors, regions } = fixtureFinance()
  test.skip(!finance, 'Requires the extended A5 fixture.')
  if (!finance) throw new Error('Missing synthetic finance fixture.')
  await login(page, actors.finance_scoped, '/finance/reports')
  const denied = await submitReport(page, finance)
  expect(denied.status()).toBe(403)
  const scoped = await submitReport(page, finance, regions.visible)
  expect(scoped.status()).toBe(200)
  expect(await scoped.json()).toMatchObject({ platform: null, category_id: finance.category_id, synthetic_only: false })
  await expect(page.getByRole('heading', { name: 'Услуги и прямые расчёты сторон', exact: true })).toBeVisible()
})
