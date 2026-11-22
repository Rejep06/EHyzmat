import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { adminRequest, onSessionRequired, resetAdminRequests, setCsrfToken } from './http'

function json(body: unknown, options?: ResponseInit) {
  return new Response(JSON.stringify(body), {
    ...options,
    headers: { 'Content-Type': 'application/json', ...options?.headers },
  })
}

describe('Hyzmat administrative HTTP transport', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    resetAdminRequests()
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('loads CSRF on demand and propagates ETags, idempotency and request IDs', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ csrf_token: 'masked-csrf' }))
      .mockResolvedValueOnce(json({ version: 4 }, { headers: { ETag: '"4"', 'X-Request-ID': 'receipt-id' } }))

    const result = await adminRequest<{ version: number }>('/api/v1/admin/executor-verification/1/decision', {
      method: 'POST',
      headers: { 'If-Match': '"3"', 'Idempotency-Key': 'same-command' },
      body: { decision: 'APPROVE' },
    })
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/admin/auth/csrf')
    const mutationRequest = fetchMock.mock.calls[1]?.[1]
    const headers = new Headers(mutationRequest?.headers)
    expect(mutationRequest).toMatchObject({ credentials: 'same-origin', cache: 'no-store' })
    expect(headers.get('X-CSRFToken')).toBe('masked-csrf')
    expect(headers.get('If-Match')).toBe('"3"')
    expect(headers.get('Idempotency-Key')).toBe('same-command')
    expect(result.headers.get('ETag')).toBe('"4"')
    expect(result.requestId).toBe('receipt-id')
  })

  it('drops stale CSRF so the next user request obtains a new token', async () => {
    setCsrfToken('invalidated-csrf')
    fetchMock
      .mockResolvedValueOnce(json({ error: { code: 'CSRF_FAILED', request_id: 'csrf-id' } }, { status: 403 }))
      .mockResolvedValueOnce(json({ csrf_token: 'updated-csrf' }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    const path = '/api/v1/admin/auth/logout'

    await expect(adminRequest(path, { method: 'POST', responseType: 'none' }))
      .rejects.toMatchObject({ code: 'CSRF_FAILED', requestId: 'csrf-id' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await adminRequest(path, { method: 'POST', responseType: 'none' })
    expect(new Headers(fetchMock.mock.calls[2]?.[1]?.headers).get('X-CSRFToken')).toBe('updated-csrf')
  })

  it('flags a lost response as unknown and sends no automatic duplicate', async () => {
    setCsrfToken('active')
    fetchMock.mockRejectedValueOnce(new TypeError('Network unavailable'))
    await expect(adminRequest('/api/v1/admin/executor-verification/1/start', {
      method: 'POST',
      headers: { 'If-Match': '"1"', 'Idempotency-Key': 'one-logical-command' },
    })).rejects.toMatchObject({ code: 'NETWORK_ERROR', unknownResult: true, retryable: true })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('distinguishes bad credentials from protected-session expiration', async () => {
    const expired = vi.fn()
    const unsubscribe = onSessionRequired(expired)
    fetchMock
      .mockResolvedValueOnce(json({ error: { code: 'ADMIN_LOGIN_INVALID' } }, { status: 401 }))
      .mockResolvedValueOnce(json({ error: { code: 'AUTH_REQUIRED' } }, { status: 401 }))
    setCsrfToken('active')
    try {
      await expect(adminRequest('/api/v1/admin/auth/reauthenticate', { method: 'POST' }))
        .rejects.toMatchObject({ code: 'ADMIN_LOGIN_INVALID' })
      expect(expired).not.toHaveBeenCalled()
      await expect(adminRequest('/api/v1/admin/executor-verification'))
        .rejects.toMatchObject({ code: 'AUTH_REQUIRED' })
      expect(expired).toHaveBeenCalledTimes(1)
    } finally {
      unsubscribe()
    }
  })

  it('discards private responses which complete after account or role change', async () => {
    let respond: (value: Response) => void = () => undefined
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { respond = resolve }))
    const oldResponse = adminRequest('/api/v1/admin/executor-verification')
    resetAdminRequests()
    respond(json({ results: ['previous actor data'] }))
    await expect(oldResponse).rejects.toMatchObject({ name: 'AbortError' })
  })
})
