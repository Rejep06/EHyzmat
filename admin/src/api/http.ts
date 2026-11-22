import type { components, paths } from './schema'

type ErrorEnvelope = components['schemas']['ErrorEnvelope']
type CsrfResponse = paths['/api/v1/admin/auth/csrf']['get']['responses'][200]['content']['application/json']

type Method = 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'
type ResponseType = 'json' | 'blob' | 'none'
type RequestOptions = {
  method?: Method
  body?: object
  headers?: HeadersInit
  signal?: AbortSignal
  responseType?: ResponseType
  timeoutMs?: number
  observeSession?: boolean
}

type ApiResponse<T> = {
  data: T
  headers: Headers
  requestId: string | null
}

type ErrorOptions = {
  code: string
  status?: number
  requestId?: string | null
  retryable?: boolean
  retryAfter?: string | null
  fields?: Record<string, unknown>
  unknownResult?: boolean
}

export class ApiError extends Error {
  readonly code: string
  readonly status: number
  readonly requestId: string | null
  readonly retryable: boolean
  readonly retryAfter: string | null
  readonly fields: Record<string, unknown>
  readonly unknownResult: boolean

  constructor({
    code,
    status = 0,
    requestId = null,
    retryable = false,
    retryAfter = null,
    fields = {},
    unknownResult = false,
  }: ErrorOptions) {
    super(code)
    this.name = 'ApiError'
    this.code = code
    this.status = status
    this.requestId = requestId
    this.retryable = retryable
    this.retryAfter = retryAfter
    this.fields = fields
    this.unknownResult = unknownResult
  }
}

let csrfToken: string | undefined
let csrfLoad: Promise<void> | undefined
let csrfRevision = 0
let adminRequests = new AbortController()
const sessionListeners = new Set<() => void>()

export function onSessionRequired(listener: () => void) {
  sessionListeners.add(listener)
  return () => {
    sessionListeners.delete(listener)
  }
}

export function setCsrfToken(token?: string) {
  csrfToken = token
  csrfLoad = undefined
  csrfRevision += 1
}

export function resetAdminRequests() {
  adminRequests.abort()
  adminRequests = new AbortController()
  setCsrfToken()
}

async function ensureCsrfToken() {
  if (csrfToken) return
  const revision = csrfRevision
  csrfLoad ??= adminRequest<CsrfResponse>('/api/v1/admin/auth/csrf', { observeSession: false })
    .then(({ data }) => {
      if (csrfRevision === revision) csrfToken = data.csrf_token
    })
    .finally(() => {
      if (csrfRevision === revision) csrfLoad = undefined
    })
  await csrfLoad
}

async function readError(response: Response, unsafe: boolean) {
  const envelope = await response.json().catch(() => undefined) as Partial<ErrorEnvelope> | undefined
  const details = envelope?.error
  return new ApiError({
    code: details?.code ?? 'REQUEST_FAILED',
    status: response.status,
    requestId: response.headers.get('X-Request-ID') ?? details?.request_id,
    retryable: details?.retryable ?? response.status >= 500,
    retryAfter: response.headers.get('Retry-After'),
    fields: details?.fields,
    unknownResult: unsafe && response.status >= 500,
  })
}

export function adminRequest<T>(path: string, options?: RequestOptions & { responseType?: 'json' }): Promise<ApiResponse<T>>
export function adminRequest<T = Blob>(path: string, options: RequestOptions & { responseType: 'blob' }): Promise<ApiResponse<T>>
export function adminRequest<T = void>(path: string, options: RequestOptions & { responseType: 'none' }): Promise<ApiResponse<T>>
export async function adminRequest<T>(path: string, options: RequestOptions = {}): Promise<ApiResponse<T>> {
  const { body, method = 'GET', responseType = 'json', timeoutMs = 15000, signal, observeSession = true } = options
  if (!path.startsWith('/api/v1/') || path.includes('\\')) {
    throw new TypeError('Expected a same-origin Hyzmat API path')
  }
  const resolved = new URL(path, window.location.origin)
  if (resolved.origin !== window.location.origin || !resolved.pathname.startsWith('/api/v1/')) {
    throw new TypeError('Expected a same-origin Hyzmat API path')
  }
  const isAdminPath = resolved.pathname.startsWith('/api/v1/admin/')
  const requestScope = isAdminPath ? adminRequests.signal : undefined
  const unsafe = method !== 'GET'
  const headers = new Headers(options.headers)
  // DRF negotiates JSON before the document view supplies the file Content-Type.
  headers.set('Accept', 'application/json')
  headers.set('Accept-Language', document.documentElement.lang === 'tk' ? 'tk' : 'ru')
  if (body !== undefined) headers.set('Content-Type', 'application/json')

  if (isAdminPath && unsafe) {
    await ensureCsrfToken()
    requestScope?.throwIfAborted()
    if (!csrfToken) throw new ApiError({ code: 'CSRF_FAILED' })
    headers.set('X-CSRFToken', csrfToken)
  }
  signal?.throwIfAborted()
  requestScope?.throwIfAborted()

  const timeout = AbortSignal.timeout(timeoutMs)
  const requestSignals = [timeout]
  if (signal) requestSignals.push(signal)
  if (requestScope) requestSignals.push(requestScope)
  const requestSignal = AbortSignal.any(requestSignals)
  let requestId: string | null = null
  try {
    const response = await fetch(path, {
      method,
      body: body === undefined ? undefined : JSON.stringify(body),
      headers,
      signal: requestSignal,
      cache: 'no-store',
      credentials: 'same-origin',
      redirect: 'error',
    })
    requestId = response.headers.get('X-Request-ID')
    if (!response.ok) throw await readError(response, unsafe)
    let data: unknown
    if (responseType === 'blob') data = await response.blob()
    if (responseType === 'json' && response.status !== 204) data = await response.json()
    requestSignal.throwIfAborted()
    return { data: data as T, headers: response.headers, requestId }
  } catch (error) {
    signal?.throwIfAborted()
    requestScope?.throwIfAborted()
    if (timeout.aborted) {
      throw new ApiError({ code: 'TIMEOUT', requestId, retryable: true, unknownResult: unsafe })
    }
    if (error instanceof ApiError) {
      if (error.code === 'CSRF_FAILED' && isAdminPath) setCsrfToken()
      if (isAdminPath && observeSession && error.status === 401 && error.code !== 'ADMIN_LOGIN_INVALID') {
        for (const listener of sessionListeners) listener()
      }
      throw error
    }
    throw new ApiError({
      code: error instanceof SyntaxError ? 'INVALID_RESPONSE' : 'NETWORK_ERROR',
      requestId,
      retryable: true,
      unknownResult: unsafe,
    })
  }
}

type Translate = (ru: string, tk: string) => string

export function apiErrorMessage(error: unknown, pick: Translate): string {
  const code = error instanceof ApiError ? error.code : ''
  switch (code) {
    case 'ADMIN_LOGIN_INVALID':
      return pick(
        'Не удалось подтвердить данные администратора. Проверьте телефон, пароль и свежий код MFA.',
        'Dolandyryjynyň maglumatlaryny tassyklamak başartmady. Telefon belgiňizi, parolyňyzy we täze MFA kody barlaň.',
      )
    case 'ADMIN_REAUTH_REQUIRED':
      return pick('Подтвердите доступ свежим кодом MFA.', 'Elýeterliligi täze MFA kody bilen tassyklaň.')
    case 'MFA_CANCELLED':
      return pick('Подтверждение доступа отменено.', 'Elýeterliligi tassyklamak ýatyryldy.')
    case 'AUTH_REQUIRED':
      return pick('Сессия завершена. Войдите снова.', 'Sessiýa tamamlandy. Täzeden giriň.')
    case 'CSRF_FAILED':
      return pick('Защита запроса потребовала обновления. Повторите действие.', 'Talabyň goragy täzelenmeli. Hereketi gaýtalaň.')
    case 'FORBIDDEN_SCOPE':
      return pick('Для действия недостаточно полномочий.', 'Bu hereket üçin ygtyýaryňyz ýeterlik däl.')
    case 'NOT_FOUND':
      return pick('Запись недоступна. Обновите список.', 'Ýazgy elýeterli däl. Sanawy täzeläň.')
    case 'RATE_LIMITED':
      return pick('Слишком много запросов. Повторите позже.', 'Talaplar örän köp. Soňra gaýtadan synanyşyň.')
    case 'TIMEOUT':
      return pick('Сервер не ответил вовремя.', 'Serwer wagtynda jogap bermedi.')
    case 'NETWORK_ERROR':
      return pick('Связь с сервером прервалась. Проверьте подключение.', 'Serwer bilen baglanyşyk kesildi. Birikmäni barlaň.')
    case 'SERVICE_UNAVAILABLE':
    case 'PROVIDER_UNAVAILABLE':
      return pick('Сервис временно недоступен. Повторите позже.', 'Hyzmat wagtlaýyn elýeterli däl. Soňra gaýtadan synanyşyň.')
    case 'INVALID_INPUT':
    case 'BAD_REQUEST':
      return pick('Проверьте данные и повторите запрос.', 'Maglumatlary barlaň we talaby gaýtalaň.')
    default:
      return pick('Не удалось выполнить запрос.', 'Talaby ýerine ýetirmek başartmady.')
  }
}
