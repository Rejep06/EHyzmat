import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { resetAdminRequests } from '../api/http'
import { LanguageProvider } from '../i18n'
import { JobsApplications } from './JobsApplications'
import { JobsExports } from './JobsExports'
import { applicationQueryPath, exportPath, resumePath } from './privateJobs'

vi.mock('../auth/session', () => ({
  useAuth: () => ({ scopeKey: 'test-staff', withStepUp: (operation: () => Promise<unknown>) => operation() }),
}))

const mockedAccess = vi.hoisted(() => ({ application: true, resume: true }))
vi.mock('../auth/effective-access', () => ({
  useEffectiveAccess: () => ({
    status: 'ready',
    can: (action: string) => action === 'jobs.applications.read' ? mockedAccess.application : mockedAccess.resume,
  }),
}))

const region = 'b3347f87-13ea-41b0-a083-1828af11c939'
const vacancy = 'bb8cedbc-e25f-4b75-b796-ed65813915d5'
const application = '9ef2358c-3855-4968-a942-4cb2a38d92f2'
const exportId = '072062c4-f90c-4146-883a-01d03dfdcb54'

function renderPage(element: ReactNode) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <LanguageProvider><MemoryRouter>{element}</MemoryRouter></LanguageProvider>
    </QueryClientProvider>,
  )
}

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('administrative Jobs UI with stubbed requests', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    resetAdminRequests()
    fetchMock.mockReset()
    mockedAccess.application = true
    mockedAccess.resume = true
    localStorage.clear()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => vi.unstubAllGlobals())

  const metadata = {
    results: [{
      id: application, vacancy_id: vacancy, status: 'SUBMITTED', version: 1,
      created_at: '2026-01-19T12:00:00Z', updated_at: '2026-01-20T12:00:00Z',
    }],
    next_cursor: null,
  }

  async function authorizeQueue(user: ReturnType<typeof userEvent.setup>) {
    await user.selectOptions(screen.getByLabelText('Цель доступа'), 'CASE_REVIEW')
    await user.type(screen.getByLabelText('Рабочее основание'), 'Проверка отклика · ýörite')
    await user.click(screen.getByRole('button', { name: 'Открыть отклики' }))
  }

  it('sends a scoped audited POST and clears visible metadata on focus', async () => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValueOnce(response({ csrf_token: 'test-csrf' }))
      .mockResolvedValueOnce(response(metadata))
    renderPage(<JobsApplications />)
    expect(fetchMock).not.toHaveBeenCalled()
    await authorizeQueue(user)
    expect(await screen.findByText(application)).toBeVisible()
    const [path, init] = fetchMock.mock.calls[1] ?? []
    expect(path).toBe(applicationQueryPath)
    expect(init?.method).toBe('POST')
    expect(new Headers(init?.headers).get('X-CSRFToken')).toBe('test-csrf')
    expect(new Headers(init?.headers).get('X-Access-Reason')).toBeNull()
    expect(JSON.parse(String(init?.body))).toEqual({ purpose: 'CASE_REVIEW', reason: 'Проверка отклика · ýörite' })
    fireEvent(window, new Event('focus'))
    expect(screen.queryByText(application)).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('omits the CV action for staff with metadata permission alone', async () => {
    mockedAccess.resume = false
    const user = userEvent.setup()
    fetchMock.mockResolvedValueOnce(response({ csrf_token: 'test-csrf' }))
      .mockResolvedValueOnce(response(metadata))
    renderPage(<JobsApplications />)
    await authorizeQueue(user)
    expect(await screen.findByText(application)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Открыть резюме' })).toBeNull()
  })

  it('reads only the submitted revision and hides the CV after its file request receives 404', async () => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValueOnce(response({ csrf_token: 'test-csrf' }))
      .mockResolvedValueOnce(response(metadata))
      .mockResolvedValueOnce(response({
        application_id: application, vacancy_revision: 2, revision: 5,
        created_at: '2026-01-18T12:00:00Z', summary: 'Closed resume projection',
        experience: 'Synthetic work history', skills: ['Example'], file_available: true,
      }))
      .mockResolvedValueOnce(response({ error: { code: 'NOT_FOUND' } }, 404))
    renderPage(<JobsApplications />)
    await authorizeQueue(user)
    await user.click(await screen.findByRole('button', { name: 'Открыть резюме' }))
    const panel = within(screen.getByRole('region', { name: 'Резюме по отклику' }))
    expect(panel.queryByText('Closed resume projection')).toBeNull()
    await user.selectOptions(panel.getByLabelText('Цель доступа'), 'COMPLIANCE_REVIEW')
    await user.type(panel.getByLabelText('Рабочее основание'), 'Сверка версии резюме')
    await user.click(panel.getByRole('button', { name: 'Показать отправленную версию' }))
    expect(await panel.findByText('Closed resume projection')).toBeVisible()
    await user.click(panel.getByRole('button', { name: 'Скачать файл резюме (TXT)' }))
    await panel.findByText('Резюме или файл недоступны для этого отклика.')
    expect(panel.queryByText('Closed resume projection')).toBeNull()
    const paths = fetchMock.mock.calls.slice(2).map(([path]) => path)
    expect(paths).toEqual([resumePath(application), `${resumePath(application)}/file`])
    expect(fetchMock.mock.calls.slice(2).map(([, init]) => [init?.method, JSON.parse(String(init?.body))])).toEqual([
      ['POST', { purpose: 'COMPLIANCE_REVIEW', reason: 'Сверка версии резюме' }],
      ['POST', { purpose: 'COMPLIANCE_REVIEW', reason: 'Сверка версии резюме' }],
    ])
  })

  it('resends the same export after a lost reply and enables download only on confirmed READY', async () => {
    fetchMock.mockResolvedValueOnce(response({ csrf_token: 'test-csrf' }))
      .mockRejectedValueOnce(new TypeError('test: connection failed'))
      .mockResolvedValueOnce(response({ object_id: exportId, version: 1, replayed: true }, 202))
      .mockResolvedValueOnce(response({
        id: exportId, region_id: region, status: 'PENDING', version: 1, row_count: 0,
        created_at: '2026-01-20T12:00:00Z', expires_at: new Date(Date.now() + 3600000).toISOString(),
      }))
      .mockResolvedValueOnce(response({
        id: exportId, region_id: region, status: 'READY', version: 2, row_count: 1,
        created_at: '2026-01-20T12:00:00Z', expires_at: new Date(Date.now() + 3600000).toISOString(),
      }))
    const user = userEvent.setup()
    renderPage(<JobsExports />)
    fireEvent.change(screen.getByLabelText('ID территории'), { target: { value: region } })
    fireEvent.change(screen.getByLabelText(/С · Ашхабад/), { target: { value: '2026-01-20T05:00' } })
    fireEvent.change(screen.getByLabelText(/До · Ашхабад/), { target: { value: '2026-01-21T05:00' } })
    fireEvent.change(screen.getByLabelText('Основание экспорта'), { target: { value: 'Служебная проверка' } })
    await user.click(screen.getByRole('button', { name: 'Проверить запрос' }))
    expect(fetchMock).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Подтвердить запрос экспорта' }))
    await user.click(await screen.findByRole('button', { name: 'Повторить тот же запрос' }))
    await screen.findByText('В очереди на подготовку')
    expect(screen.queryByRole('button', { name: 'Скачать CSV' })).toBeNull()
    const writes = fetchMock.mock.calls.filter(([path]) => path === exportPath)
    expect(writes).toHaveLength(2)
    expect(new Headers(writes[0]?.[1]?.headers).get('Idempotency-Key')).toBeTruthy()
    expect(writes[0]?.[1]?.body).toBe(writes[1]?.[1]?.body)
    expect(new Headers(writes[0]?.[1]?.headers).get('Idempotency-Key')).toBe(
      new Headers(writes[1]?.[1]?.headers).get('Idempotency-Key'),
    )
    await user.click(screen.getByRole('button', { name: 'Проверить статус' }))
    expect(await screen.findByRole('button', { name: 'Скачать CSV' })).toBeVisible()
    fireEvent(window, new Event('focus'))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Скачать CSV' })).toBeNull())
  })
})
