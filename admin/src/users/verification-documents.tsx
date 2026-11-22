import { useCallback, useEffect, useRef, useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { Camera, FileImage, LockKeyhole, X } from 'lucide-react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'
import { ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { readVerificationDocument, type VerificationDetails, type VerificationDocument } from './verification-api'
import { ErrorNotice, formatDate } from './verification-presentation'

const accessReasonSchema = z.object({ reason: z.string().trim().min(1).max(400) })
const previewDuration = 60_000

export function documentName(index: number, pick: ReturnType<typeof useLanguage>['pick']) {
  return `${pick('Документ', 'Resminama')} ${index + 1}`
}

function DocumentPreview({
  caseId, document, onClose, onDenied,
}: {
  caseId: string
  document: VerificationDocument
  onClose: () => void
  onDenied: (error: ApiError) => void
}) {
  const { pick } = useLanguage()
  const { withStepUp } = useAuth()
  const [url, setUrl] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const pending = useRef<AbortController | null>(null)
  const preview = useRef<string | null>(null)
  const { register, handleSubmit, setFocus, reset, formState: { errors } } = useForm<z.input<typeof accessReasonSchema>>({
    resolver: zodResolver(accessReasonSchema),
    defaultValues: { reason: '' },
  })

  useEffect(() => {
    setFocus('reason')
    return () => {
      pending.current?.abort()
      if (preview.current) URL.revokeObjectURL(preview.current)
    }
  }, [setFocus])

  useEffect(() => {
    if (!url) return
    const timer = window.setTimeout(onClose, previewDuration)
    return () => window.clearTimeout(timer)
  }, [onClose, url])

  async function showDocument(reason: string) {
    if (pending.current) return
    const attempt = new AbortController()
    pending.current = attempt
    setBusy(true)
    setError(null)
    try {
      const blob = await withStepUp(() => {
        attempt.signal.throwIfAborted()
        return readVerificationDocument(caseId, document.id, reason, attempt.signal)
      }, attempt.signal)
      attempt.signal.throwIfAborted()
      const objectUrl = URL.createObjectURL(blob)
      preview.current = objectUrl
      setUrl(objectUrl)
      reset()
    } catch (caught) {
      if (!attempt.signal.aborted) {
        setError(caught)
        if (caught instanceof ApiError && (caught.status === 404 || caught.code === 'FORBIDDEN_SCOPE')) onDenied(caught)
      }
    } finally {
      if (pending.current === attempt) pending.current = null
      if (!attempt.signal.aborted) setBusy(false)
    }
  }

  return (
    <section className="verification-preview" aria-label={pick('Просмотр документа', 'Resminamany görmek')}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation()
          onClose()
        }
      }}>
      <div className="verification-inline-heading">
        <h3>{pick('Просмотр документа', 'Resminamany görmek')}</h3>
        <button type="button" className="verification-button verification-secondary"
          onClick={onClose}><X size={16} aria-hidden="true" />{pick('Закрыть документ', 'Resminamany ýapmak')}</button>
      </div>
      {url ? (
        <>
          <img src={url} alt={pick('Документ проверки', 'Barlag resminamasy')} draggable={false} />
          <p className="verification-muted">{pick('Предпросмотр автоматически закроется через минуту.', 'Deslapky görnüş bir minutdan awtomatik ýapylar.')}</p>
        </>
      ) : (
        <form onSubmit={handleSubmit(({ reason }) => showDocument(reason))}>
          <p className="verification-muted">
            {pick('Сервер проверит отдельное право и свежесть MFA. Причина просмотра попадёт в журнал доступа.',
              'Serwer aýratyn ygtyýary we MFA-nyň täzeligini barlar. Görüş sebäbi giriş žurnalyna ýazylar.')}
          </p>
          <label>
            {pick('Причина просмотра', 'Görüş sebäbi')}
            <textarea {...register('reason')} rows={2} maxLength={400} disabled={busy} required
              aria-invalid={!!errors.reason} aria-describedby={errors.reason ? 'document-purpose-error' : undefined} />
            {errors.reason && <span id="document-purpose-error" className="verification-field-error">{pick('Укажите причину просмотра.', 'Görüş sebäbini görkeziň.')}</span>}
          </label>
          <button type="submit" className="verification-button verification-primary" disabled={busy}>
            <LockKeyhole size={16} aria-hidden="true" />
            {busy ? pick('Проверяем доступ…', 'Ygtyýar barlanylýar…') : pick('Показать документ', 'Resminamany görkezmek')}
          </button>
        </form>
      )}
      {error != null && <ErrorNotice error={error} />}
    </section>
  )
}

export function VerificationDocuments({
  item, selectedId, onSelect, onClose, onDenied,
}: {
  item: VerificationDetails
  selectedId: string | null
  onSelect: (id: string) => void
  onClose: () => void
  onDenied: (error: ApiError) => void
}) {
  const { pick, locale } = useLanguage()
  const selected = item.documents.find((document) => document.id === selectedId)
  const opener = useRef<HTMLButtonElement | null>(null)

  const closePreview = useCallback(() => {
    onClose()
    opener.current?.focus()
  }, [onClose])

  if (item.state === 'NEEDS_INFORMATION') {
    return (
      <section className="verification-panel verification-card">
        <h2><Camera size={19} aria-hidden="true" />{pick('Документы', 'Resminamalar')}</h2>
        <p className="verification-muted">{pick('Документы будут доступны для запроса после повторной подачи заявки.', 'Arza gaýtadan iberilenden soň resminamalary sorap bolar.')}</p>
      </section>
    )
  }
  return (
    <section className="verification-panel verification-card">
      <h2><Camera size={19} aria-hidden="true" />{pick('Документы', 'Resminamalar')}</h2>
      {item.documents.length ? (
        <ul className="verification-documents">
          {item.documents.map((document, index) => {
            const requirement = item.requirements.find((entry) => entry.id === document.requirement_id)
            return (
              <li key={document.id}>
                <FileImage size={21} aria-hidden="true" />
                <div>
                  <strong>{documentName(index, pick)}</strong>
                  {requirement && <span>{locale === 'ru' ? requirement.name_ru : requirement.name_tk}</span>}
                  <small>{formatDate(document.created_at, locale)} · {Intl.NumberFormat(locale, {
                    maximumFractionDigits: 1,
                  }).format(document.size_bytes / 1024)} {pick('КиБ', 'KiB')}</small>
                </div>
                <button type="button" className="verification-button verification-secondary"
                  aria-expanded={selectedId === document.id} onClick={(event) => {
                    opener.current = event.currentTarget
                    onSelect(document.id)
                  }}>
                  <LockKeyhole size={15} aria-hidden="true" />{pick('Открыть документ', 'Resminamany açmak')}
                </button>
              </li>
            )
          })}
        </ul>
      ) : <p className="verification-muted">{pick('Нет доступных документов.', 'Elýeterli resminama ýok.')}</p>}
      {selected && <DocumentPreview key={selected.id} caseId={item.id} document={selected} onClose={closePreview} onDenied={onDenied} />}
    </section>
  )
}
