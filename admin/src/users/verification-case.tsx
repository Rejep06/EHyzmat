import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ClipboardCheck, Fingerprint, RotateCw } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useEffectiveAccess } from '../auth/effective-access'
import { useLanguage } from '../i18n'
import {
  queuePath, readVerification, readVerificationReceipt, sendVerificationCommand,
  type DecisionInput, type VerificationCommand, type VerificationSnapshot,
} from './verification-api'
import { VerificationDecision } from './verification-decision'
import { VerificationDocuments } from './verification-documents'
import { VerificationHistory, VerificationReassign } from './verification-history'
import { ErrorNotice, formatDate, kindLabel, stateLabel, useScopeLabels, VerificationStatus } from './verification-presentation'

type Notice = {
  kind: 'conflict' | 'other-reviewer' | 'unknown' | 'missing-receipt' | 'error' | 'receipt'
  error?: unknown
  version?: number
  state?: string
  acceptedAt?: string
}

function supportedVerificationKind(kind: string) {
  return kind === 'IDENTITY' || kind === 'CATEGORY'
}

function lacksAccess(error: unknown) {
  return error instanceof ApiError && [401, 403, 404].includes(error.status)
}

function CaseDetails({ snapshot }: { snapshot: VerificationSnapshot }) {
  const { pick, locale } = useLanguage()
  const names = useScopeLabels()
  const access = useEffectiveAccess()
  const { item } = snapshot
  return (
    <section className="verification-panel verification-card">
      <h2><Fingerprint size={20} aria-hidden="true" />{pick('Данные заявки', 'Arzanyň maglumatlary')}</h2>
      <dl className="verification-facts">
        <div><dt>{pick('Исполнитель', 'Ýerine ýetiriji')}</dt><dd className="verification-identifier">
          {access.can('admin.executors.read') ? <Link to={'/people/executors/' + item.profile_id}>{item.profile_id}</Link> : item.profile_id}
        </dd></div>
        <div><dt>{pick('Территория', 'Sebit')}</dt><dd>{names.regionName(item.region_id)}</dd></div>
        <div><dt>{pick('Категория', 'Kategoriýa')}</dt><dd>{item.category_id ? names.categoryName(item.category_id) : '—'}</dd></div>
        {item.service_id && <div><dt>{pick('ID услуги', 'Hyzmatyň ID-si')}</dt><dd className="verification-identifier">{item.service_id}</dd></div>}
        <div><dt>{pick('Создана · Ашхабад', 'Döredildi · Aşgabat')}</dt><dd>{formatDate(item.created_at, locale)}</dd></div>
        <div><dt>{pick('Обновлена · Ашхабад', 'Täzelendi · Aşgabat')}</dt><dd>{formatDate(item.updated_at, locale)}</dd></div>
        <div><dt>{pick('Подана · Ашхабад', 'Iberildi · Aşgabat')}</dt><dd>{formatDate(item.submitted_at, locale)}</dd></div>
        <div><dt>{pick('Срок проверки · Ашхабад', 'Barlag möhleti · Aşgabat')}</dt>
          <dd>{item.review_due_at ? formatDate(item.review_due_at, locale) : pick('Не задан', 'Bellenmedi')}</dd></div>
        <div><dt>{pick('Ответственный', 'Jogapkär')}</dt>
          <dd>{item.assigned_to_me ? pick('Назначена вам', 'Size bellendi') : pick('Вам не назначена', 'Size bellenmedi')}</dd></div>
        <div><dt>{pick('Текущее подтверждение', 'Häzirki tassyklama')}</dt>
          <dd>{item.admission_verified ? pick('Действует', 'Güýçde') : pick('Отсутствует', 'Ýok')}</dd></div>
        <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{item.version ?? '—'}</dd></div>
        {item.kind === 'IDENTITY' && item.state === 'APPROVED' && (
          <div><dt>{pick('Подтверждение действует до · Ашхабад', 'Tassyklamanyň güýji · Aşgabat')}</dt><dd>{formatDate(item.identity_valid_until, locale)}</dd></div>
        )}
      </dl>
      {item.reason && (
        <div className="verification-inset">
          <h3>{pick('Причина решения', 'Kararyň sebäbi')}</h3>
          <p className="verification-decision-reason">{item.reason}</p>
        </div>
      )}
      {item.vehicle && (
        <div className="verification-inset">
          <h3>{pick('Транспорт', 'Ulag')}</h3>
          <p>{[item.vehicle.make, item.vehicle.model, item.vehicle.color].filter(Boolean).join(' · ')}</p>
          {item.vehicle.passenger_capacity != null && <p>{pick('Пассажирских мест', 'Ýolagçy orunlary')}{' · '}{item.vehicle.passenger_capacity}</p>}
          {item.vehicle.luggage_capacity != null && <p>{pick('Мест для багажа', 'Goş üçin orunlar')}{' · '}{item.vehicle.luggage_capacity}</p>}
        </div>
      )}
      {item.requirements.length > 0 && (
        <div className="verification-inset">
          <h3>{pick('Требования категории', 'Kategoriýa talaplary')}</h3>
          <ul>
            {item.requirements.map((requirement) => (
              <li key={requirement.id}>
                {locale === 'ru' ? requirement.name_ru : requirement.name_tk}
                {requirement.is_required && <span className="verification-muted"> · {pick('Обязательно', 'Hökmany')}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

function CaseCommands({
  notice, busy, canRecover, onRecover,
}: {
  notice: Notice | null; busy: boolean; canRecover: boolean; onRecover: () => void
}) {
  const { pick, locale } = useLanguage()
  if (!notice) return null
  if (notice.kind === 'receipt') {
    return (
      <div className="verification-notice verification-success" role="status">
        <ClipboardCheck size={18} aria-hidden="true" />
        <p>{pick('Сервер подтвердил действие.', 'Serwer hereketi tassyklady.')}{' '}{stateLabel(notice.state, pick)} · {pick('Версия', 'Wersiýa')} {notice.version}
          {notice.acceptedAt && <><br />{pick('Квитанция от сервера · Ашхабад', 'Serweriň tassyknamasy · Aşgabat')} · {formatDate(notice.acceptedAt, locale)}</>}
        </p>
      </div>
    )
  }

  const descriptions = {
    conflict: pick('Заявка изменилась. Сверьте обновлённые данные и подтвердите действие заново.',
      'Arza üýtgedi. Täzelenen maglumatlary barlaň we hereketi täzeden tassyklaň.'),
    'other-reviewer': pick('Сервер отклонил действие для текущего состояния или сотрудника. Проверьте обновлённую заявку.',
      'Serwer häzirki ýagdaý ýa-da işgär üçin hereketi ret etdi. Täzelenen arzany barlaň.'),
    unknown: pick('Ответ о выполнении не получен. Запросите квитанцию исходной команды.',
      'Hereketiň netijesi gelmedi. Ilkinji buýrugyň tassyknamasyny soraň.'),
    'missing-receipt': pick('Квитанция недоступна. Сверьте текущую заявку перед новым действием.',
      'Tassyknama elýeterli däl. Täze hereketden öň häzirki arzany barlaň.'),
    error: undefined,
  }
  return (
    <div className="verification-command-notice">
      <ErrorNotice error={notice.error} description={descriptions[notice.kind]} />
      {canRecover && (
        <button className="verification-button verification-secondary" onClick={onRecover} disabled={busy}>
          <RotateCw size={16} aria-hidden="true" />{pick('Проверить квитанцию', 'Tassyknamany barla')}
        </button>
      )}
    </div>
  )
}

function CaseWorkspace({ caseId }: { caseId: string }) {
  const { pick } = useLanguage()
  const { scopeKey, withStepUp } = useAuth()
  const [search] = useSearchParams()
  const queryClient = useQueryClient()
  const [documentId, setDocumentId] = useState<string | null>(null)
  const [fileDenial, setFileDenial] = useState<ApiError | null>(null)
  const [previewEpoch, setPreviewEpoch] = useState(0)
  const [notice, setNotice] = useState<Notice | null>(null)
  const [busy, setBusy] = useState(false)
  const [hidden, setHidden] = useState(document.visibilityState === 'hidden')
  const [revokedError, setRevokedError] = useState<ApiError | null>(null)
  const attempt = useRef<AbortController | null>(null)
  const localCommand = useRef<VerificationCommand | null>(null)

  const key = ['verification-case', scopeKey, caseId] as const
  const commandKey = ['verification-receipt-pending', scopeKey, caseId] as const
  const { data: unresolved } = useQuery<string | null>({
    queryKey: commandKey,
    queryFn: skipToken,
    gcTime: Infinity,
  })
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => readVerification(caseId, signal),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  const { refetch } = query
  const lostAccess = lacksAccess(query.error)
  useEffect(() => {
    if (lostAccess) {
      localCommand.current = null
      queryClient.setQueryData(['verification-receipt-pending', scopeKey, caseId], null)
    }
  }, [caseId, lostAccess, queryClient, scopeKey])
  const closeDocument = useCallback(() => setDocumentId(null), [])
  const recheck = useCallback(() => {
    closeDocument()
    void refetch()
  }, [closeDocument, refetch])
  const recheckOnFileDenial = useCallback((error: ApiError) => {
    closeDocument()
    setFileDenial(error)
    void refetch()
  }, [closeDocument, refetch])

  const selectDocument = useCallback((id: string) => {
    setFileDenial(null)
    setDocumentId(id)
  }, [])

  useEffect(() => {
    const visibility = () => {
      const isHidden = document.visibilityState === 'hidden'
      setHidden(isHidden)
      if (isHidden) closeDocument()
      else recheck()
    }
    const activity = (event: PointerEvent | KeyboardEvent) => {
      if (!event.isTrusted || document.visibilityState !== 'visible' || Date.now() - query.dataUpdatedAt < 30_000) return
      if (event.target instanceof Element && event.target.closest('button, a, input, select, textarea, [role="dialog"]')) return
      if (!attempt.current) recheck()
    }
    window.addEventListener('focus', recheck)
    window.addEventListener('blur', closeDocument)
    window.addEventListener('pagehide', closeDocument)
    window.addEventListener('online', recheck)
    window.addEventListener('pointerdown', activity)
    window.addEventListener('keydown', activity)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      window.removeEventListener('focus', recheck)
      window.removeEventListener('blur', closeDocument)
      window.removeEventListener('pagehide', closeDocument)
      window.removeEventListener('online', recheck)
      window.removeEventListener('pointerdown', activity)
      window.removeEventListener('keydown', activity)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [closeDocument, query.dataUpdatedAt, recheck])

  useEffect(() => () => attempt.current?.abort(), [])

  async function run(candidate: VerificationCommand | string) {
    const recovering = typeof candidate === 'string'
    const idempotencyKey = typeof candidate === 'string' ? candidate : candidate.key
    const command = typeof candidate === 'string' ? localCommand.current : candidate
    if (attempt.current) return
    const controller = new AbortController()
    attempt.current = controller
    const { signal } = controller
    let dispatched = false
    const clearPending = () => {
      localCommand.current = null
      queryClient.setQueryData(commandKey, null)
    }
    closeDocument()
    setFileDenial(null)
    setBusy(true)
    setNotice(null)
    try {
      await queryClient.cancelQueries({ queryKey: key, exact: true })
      signal.throwIfAborted()
      const latest = await readVerification(caseId, signal)
      signal.throwIfAborted()
      queryClient.setQueryData(key, latest)
      setRevokedError(null)
      if (recovering) {
        try {
          const observed = await readVerificationReceipt(caseId, idempotencyKey, signal)
          signal.throwIfAborted()
          clearPending()
          setNotice({ kind: 'receipt', version: observed.version, state: observed.state, acceptedAt: observed.accepted_at })
          await queryClient.invalidateQueries({ queryKey: ['verification-queue', scopeKey] })
          await refetch()
          return
        } catch (error) {
          if (!(error instanceof ApiError && error.status === 404)) throw error
          if (!command || command.key !== idempotencyKey) {
            clearPending()
            setNotice({ kind: 'missing-receipt' })
            return
          }
        }
      }
      if (!command || (!recovering && latest.etag !== command.etag)) {
        setNotice({ kind: 'conflict' })
        return
      }
      dispatched = true
      localCommand.current = command
      queryClient.setQueryData(commandKey, command.key)
      const receipt = await withStepUp(() => sendVerificationCommand(command, signal), signal)
      signal.throwIfAborted()
      clearPending()
      setNotice({ kind: 'receipt', version: receipt.version, state: receipt.state })
      await queryClient.invalidateQueries({ queryKey: ['verification-queue', scopeKey] })
      await refetch()
    } catch (error) {
      if (signal.aborted) return
      if (error instanceof ApiError && lacksAccess(error) &&
        (!dispatched || [401, 404].includes(error.status) || error.code === 'FORBIDDEN_SCOPE')) {
        setRevokedError(error)
        clearPending()
        setNotice(null)
        const refreshed = await refetch()
        if (!signal.aborted && refreshed.isSuccess) {
          setRevokedError(null)
          setNotice({ kind: 'error', error })
        }
      } else if (error instanceof ApiError && ([412, 428].includes(error.status) || error.code === 'IDEMPOTENCY_CONFLICT')) {
        clearPending()
        setNotice({ kind: 'conflict', error })
        setPreviewEpoch((value) => value + 1)
        await refetch()
      } else if (error instanceof ApiError && error.code === 'INVALID_TRANSITION') {
        clearPending()
        setNotice({ kind: 'other-reviewer', error })
        await refetch()
      } else if (error instanceof ApiError && error.status === 429) {
        setNotice({ kind: 'error', error })
      } else if ((recovering && !dispatched) || (dispatched && error instanceof ApiError && (error.unknownResult ||
        (recovering && error.code === 'CSRF_FAILED')))) {
        setNotice({ kind: 'unknown', error })
      } else {
        clearPending()
        setNotice({ kind: 'error', error })
      }
    } finally {
      if (attempt.current === controller) attempt.current = null
      if (!signal.aborted) setBusy(false)
    }
  }

  function start(snapshot: VerificationSnapshot) {
    if (!snapshot.etag || busy || unresolved) return
    void run({ operation: 'start', etag: snapshot.etag, caseId, key: crypto.randomUUID() })
  }

  function decide(body: DecisionInput, etag: string) {
    if (busy || unresolved) return
    void run({ operation: 'decision', body, etag, caseId, key: crypto.randomUUID() })
  }

  const refreshed = !query.isError && query.isFetchedAfterMount ? query.data : undefined
  const snapshot = refreshed && !revokedError ? refreshed : undefined
  const item = snapshot?.item
  const actions = item?.available_actions ?? []
  const canStart = actions.some((action) => action.command === 'START' && action.allowed)
  const canDecide = actions.some((action) => action.command === 'DECIDE' && action.allowed)
  const canReassign = actions.some((action) => action.command === 'REASSIGN' && action.allowed)
  const pendingRecheck = query.isFetching && !busy
  const denied = revokedError ?? (lacksAccess(query.error) ? query.error : null)
  const returnTo = search.size ? `${queuePath}?${search}` : queuePath
  return (
    <section className="verification-page">
      <Link className="verification-back" to={returnTo}><ArrowLeft size={16} aria-hidden="true" />{pick('К очереди', 'Nobata dolanmak')}</Link>
      <header className="verification-heading">
        <div>
          <h1>{pick('Заявка на проверку', 'Barlag arzasy')}</h1>
          {item && !pendingRecheck && !hidden && <p>{kindLabel(item.kind, pick)}<span className="verification-case-id"> · {item.id}</span></p>}
        </div>
        <button className="verification-button verification-secondary" disabled={query.isFetching || busy}
          onClick={() => {
            setRevokedError(null)
            setFileDenial(null)
            recheck()
          }}>
          <RotateCw size={16} aria-hidden="true" />{pick('Обновить заявку', 'Arzany täzelemek')}
        </button>
      </header>

      {denied ? <ErrorNotice error={denied} description={pick('Заявка недоступна или не найдена.', 'Arza elýeterli däl ýa-da tapylmady.')} />
        : query.isError ? <ErrorNotice error={query.error} /> : null}
      {(!snapshot && !query.isError && !denied) || (pendingRecheck && !denied) ? (
        <p className="verification-feedback" role="status">{pick('Загрузка заявки…', 'Arza ýüklenýär…')}</p>
      ) : null}
      {snapshot && !hidden && (
        <div hidden={pendingRecheck}>
          <CaseCommands notice={notice ?? (unresolved && !busy ? { kind: 'unknown' } : null)} busy={busy}
            canRecover={!!unresolved} onRecover={() => unresolved && void run(unresolved)} />
          <div className="verification-detail-grid">
            <div className="verification-stack">
              <div className="verification-panel verification-card verification-state-panel">
                <div>
                  <p className="verification-muted">{pick('Текущий статус', 'Häzirki ýagdaý')}</p>
                  <VerificationStatus state={snapshot.item.state} />
                </div>
                {canStart && supportedVerificationKind(snapshot.item.kind) && (
                  <button className="verification-button verification-primary" onClick={() => start(snapshot)}
                    disabled={busy || !!unresolved || !snapshot.etag}>
                    <ClipboardCheck size={16} aria-hidden="true" />{pick('Начать проверку', 'Barlamaga başlamak')}
                  </button>
                )}
              </div>
              {!snapshot.etag && (
                <ErrorNotice description={pick('Сервер не передал версию заявки. Обновите карточку для отправки решения.',
                  'Serwer arzanyň wersiýasyny ibermedi. Karary ibermek üçin kartany täzeläň.')} />
              )}
              <CaseDetails snapshot={snapshot} />
              <VerificationHistory caseId={caseId} version={snapshot.item.version} />
              {canReassign && <VerificationReassign disabled={busy || !!unresolved || !snapshot.etag} onConfirm={(reason) => {
                if (snapshot.etag) void run({ operation: 'reassign', caseId, etag: snapshot.etag,
                  key: crypto.randomUUID(), body: { reason } })
              }} />}
              {actions.some((action) => action.command === 'DECIDE' && action.unavailable_reason === 'NOT_ASSIGNED') && !canReassign &&
                <p className="verification-muted">{pick('Решение доступно назначенному сотруднику.',
                  'Karar bellenen işgäre elýeterli.')}</p>}
            </div>
            <div className="verification-stack">
              {fileDenial && <ErrorNotice error={fileDenial} />}
              <VerificationDocuments key={`${snapshot.etag ?? snapshot.item.updated_at}:${previewEpoch}`} item={snapshot.item}
                selectedId={pendingRecheck ? null : documentId} onSelect={selectDocument} onClose={closeDocument} onDenied={recheckOnFileDenial} />
              {canDecide && supportedVerificationKind(snapshot.item.kind) && (
                <VerificationDecision snapshot={snapshot} disabled={busy || !!unresolved} onConfirm={decide} />
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  )
}

export function VerificationCase() {
  const { verificationId } = useParams()
  const { scopeKey } = useAuth()
  const { pick } = useLanguage()
  if (!verificationId || !z.uuid().safeParse(verificationId).success) {
    return (
      <section className="verification-page">
        <Link className="verification-back" to={queuePath}><ArrowLeft size={16} aria-hidden="true" />{pick('К очереди', 'Nobata dolanmak')}</Link>
        <h1>{pick('Заявка на проверку', 'Barlag arzasy')}</h1>
        <ErrorNotice description={pick('Заявка недоступна или не найдена.', 'Arza elýeterli däl ýa-da tapylmady.')} />
      </section>
    )
  }
  return <CaseWorkspace key={`${scopeKey}:${verificationId}`} caseId={verificationId} />
}
