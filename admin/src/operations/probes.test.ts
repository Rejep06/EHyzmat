import { afterEach, describe, expect, it, vi } from 'vitest'
import { readProbe } from './probes'

const requestId = '370120c1-9962-4296-90b3-d3c6732f9b58'

afterEach(() => vi.unstubAllGlobals())

describe('readProbe', () => {
  it('accepts the health contract with no session credentials', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ status: 'ok' }), {
      status: 200, headers: { 'X-Request-ID': requestId },
    }))
    vi.stubGlobal('fetch', fetcher)
    await expect(readProbe('/health/live', new AbortController().signal)).resolves.toEqual({ status: 200, requestId })
    expect(fetcher).toHaveBeenCalledWith('/health/live', expect.objectContaining({
      credentials: 'omit', cache: 'no-store', redirect: 'error',
    }))
  })

  it('preserves the Stage 9 readiness failure and request ID', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      error: { code: 'SERVICE_UNAVAILABLE', request_id: requestId, retryable: true },
    }), { status: 503 })))
    await expect(readProbe('/health/ready', new AbortController().signal)).rejects.toMatchObject({
      code: 'SERVICE_UNAVAILABLE', status: 503, requestId, retryable: true,
    })
  })

  it('rejects proxy HTML with an HTTP success status', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>index</html>', { status: 200 })))
    await expect(readProbe('/health/ready', new AbortController().signal)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE', status: 200,
    })
  })

  it('does not report superseded work as a network failure', async () => {
    const controller = new AbortController()
    const fetcher = vi.fn().mockImplementation(async () => {
      controller.abort()
      throw controller.signal.reason
    })
    vi.stubGlobal('fetch', fetcher)
    await expect(readProbe('/health/ready', controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
  })
})
