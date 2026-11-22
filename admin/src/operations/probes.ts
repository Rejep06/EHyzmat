import { z } from 'zod'
import { ApiError } from '../api/http'
import type { paths } from '../api/schema'

export type ProbePath = '/health/live' | '/health/ready'
type Health = paths[ProbePath]['get']['responses'][200]['content']['application/json']

const healthy = z.object({ status: z.literal('ok') }) satisfies z.ZodType<Health>
const failure = z.object({ error: z.object({
  code: z.string(), request_id: z.uuid().optional(), retryable: z.boolean().optional(),
}) })

export async function readProbe(path: ProbePath, signal: AbortSignal, timeoutMs = 6000) {
  const timeout = AbortSignal.timeout(timeoutMs)
  let status = 0
  let requestId: string | null = null
  try {
    const response = await fetch(path, {
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      credentials: 'omit',
      redirect: 'error',
      signal: AbortSignal.any([signal, timeout]),
    })
    status = response.status
    requestId = response.headers.get('X-Request-ID')
    const json: unknown = await response.json().catch(() => null)
    signal.throwIfAborted()
    if (!response.ok) {
      const result = failure.safeParse(json)
      throw new ApiError({
        code: result.success ? result.data.error.code : 'HEALTH_CHECK_FAILED',
        status, requestId: requestId ?? (result.success ? result.data.error.request_id : null),
        retryable: status >= 500,
      })
    }
    if (!healthy.safeParse(json).success) {
      throw new ApiError({ code: 'INVALID_RESPONSE', status, requestId })
    }
    return { status, requestId }
  } catch (error) {
    signal.throwIfAborted()
    if (timeout.aborted) throw new ApiError({ code: 'TIMEOUT', status, requestId, retryable: true })
    if (error instanceof ApiError) throw error
    throw new ApiError({ code: 'NETWORK_ERROR', status, requestId, retryable: true })
  }
}
