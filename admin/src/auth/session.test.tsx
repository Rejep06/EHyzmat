import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { resetAdminRequests } from '../api/http'
import { LanguageProvider } from '../i18n'
import { AuthProvider, useAuth } from './session'

const user = { id: 'staff-id', locale: 'ru', roles: ['REGIONAL_MANAGER'] }

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function ProtectedContent() {
  const { status, user, scopeKey } = useAuth()
  return (
    <>
      <output aria-label="Actor">{status === 'authenticated' ? user.roles.join(',') : status}</output>
      <output aria-label="Cache partition">{scopeKey}</output>
    </>
  )
}

function renderSession(queryClient = new QueryClient()) {
  render(
    <QueryClientProvider client={queryClient}>
      <LanguageProvider>
        <AuthProvider><ProtectedContent /></AuthProvider>
      </LanguageProvider>
    </QueryClientProvider>,
  )
  return queryClient
}

describe('administrative session boundary', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    resetAdminRequests()
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('clears private cache when focus checks reveal a role change', async () => {
    fetchMock.mockResolvedValueOnce(response(user))
      .mockResolvedValueOnce(response({ ...user, roles: ['SUPPORT'] }))
    const queryClient = renderSession()
    await screen.findByText('REGIONAL_MANAGER')
    const firstPartition = screen.getByLabelText('Cache partition').textContent
    queryClient.setQueryData(['private-detail', firstPartition], { result: 'Old scope' })
    fireEvent(window, new Event('focus'))
    await screen.findByText('SUPPORT')
    expect(screen.getByLabelText('Cache partition')).not.toHaveTextContent(firstPartition ?? '')
    expect(queryClient.getQueryData(['private-detail', firstPartition])).toBeUndefined()
  })

  it('returns to anonymous and clears private scope on a protected 401', async () => {
    fetchMock.mockResolvedValueOnce(response(user))
      .mockResolvedValueOnce(response({ error: { code: 'AUTH_REQUIRED' } }, 401))
    const queryClient = renderSession()
    await screen.findByText('REGIONAL_MANAGER')
    queryClient.setQueryData(['private-detail'], 'Old scope')
    fireEvent(window, new Event('focus'))
    await screen.findByText('anonymous')
    expect(queryClient.getQueryData(['private-detail'])).toBeUndefined()
  })
})
