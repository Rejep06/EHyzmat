import { useEffect, useRef, useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { adminRequest, ApiError } from '../api/http'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { ErrorNotice, formatDate } from '../users/verification-presentation'
import { JobAccessFields } from './JobAccessFields'
import { jobAccessForm, resumePath, type ApplicationResume, type JobAccessPurpose } from './privateJobs'

type AvailableResume = { resume: ApplicationResume; access: JobAccessPurpose }

export function JobsResume({ applicationId, onClose }: { applicationId: string; onClose: () => void }) {
  const { withStepUp } = useAuth()
  const { locale, pick } = useLanguage()
  const [view, setView] = useState<AvailableResume | null>(null)
  const [busy, setBusy] = useState<'resume' | 'file' | null>(null)
  const [error, setError] = useState<unknown>(null)
  const request = useRef<AbortController | null>(null)
  const heading = useRef<HTMLHeadingElement | null>(null)
  const { register, handleSubmit, reset, formState: { errors } } = useForm<JobAccessPurpose>({
    resolver: zodResolver(jobAccessForm),
  })

  useEffect(() => {
    heading.current?.focus()
    return () => request.current?.abort()
  }, [])

  async function readResume(access: JobAccessPurpose) {
    if (request.current) return
    const controller = new AbortController()
    request.current = controller
    setBusy('resume')
    setError(null)
    setView(null)
    try {
      const { data } = await withStepUp(() => adminRequest<ApplicationResume>(resumePath(applicationId), {
        method: 'POST', body: access, signal: controller.signal,
      }), controller.signal)
      controller.signal.throwIfAborted()
      if (data.application_id !== applicationId) throw new ApiError({ code: 'INVALID_RESPONSE' })
      setView({ resume: data, access })
      reset()
    } catch (error) {
      if (!controller.signal.aborted) setError(error)
    } finally {
      request.current = null
      if (!controller.signal.aborted) setBusy(null)
    }
  }

  async function download() {
    if (!view?.resume.file_available || request.current) return
    const controller = new AbortController()
    request.current = controller
    setBusy('file')
    setError(null)
    try {
      const result = await withStepUp(() => adminRequest(`${resumePath(applicationId)}/file`, {
        method: 'POST', body: view.access, responseType: 'blob', signal: controller.signal,
      }), controller.signal)
      if (controller.signal.aborted || document.visibilityState === 'hidden') return
      if (result.data.type.split(';')[0] !== 'text/plain') {
        throw new ApiError({ code: 'INVALID_RESPONSE', requestId: result.requestId })
      }
      const url = URL.createObjectURL(result.data)
      const link = document.createElement('a')
      link.href = url
      link.download = 'resume.txt'
      document.body.append(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 0)
    } catch (error) {
      if (!controller.signal.aborted) {
        if (error instanceof ApiError && [401, 403, 404].includes(error.status)) setView(null)
        setError(error)
      }
    } finally {
      request.current = null
      if (!controller.signal.aborted) setBusy(null)
    }
  }

  return (
    <section className="jobs-detail jobs-action" aria-labelledby="jobs-resume-heading">
      <div className="jobs-section-heading jobs-inline">
        <h3 id="jobs-resume-heading" ref={heading} tabIndex={-1}>
          {pick('Резюме по отклику', 'Ýüz tutma boýunça terjimehal')}
        </h3>
        <button type="button" onClick={onClose}>{pick('Закрыть резюме', 'Terjimehaly ýapmak')}</button>
      </div>
      {!view && (
        <form className="jobs-form" onSubmit={handleSubmit(readResume)}>
          <fieldset disabled={busy !== null}>
            <legend>{pick('Служебное чтение резюме', 'Terjimehaly iş maksady bilen okamak')}</legend>
            <JobAccessFields purpose={register('purpose')} reason={register('reason')} invalid={Boolean(errors.reason)} />
            <button type="submit">{pick('Показать отправленную версию', 'Iberilen wersiýany görkezmek')}</button>
          </fieldset>
        </form>
      )}
      {error != null && <ErrorNotice error={error}
        description={error instanceof ApiError && error.status === 404
          ? pick('Резюме или файл недоступны для этого отклика.', 'Bu ýüz tutma üçin terjimehal ýa-da faýl elýeterli däl.')
          : undefined} />}
      {busy !== null && <p role="status">{pick('Проверяем доступ…', 'Elýeterliligi barlaýarys…')}</p>}
      {view && (
        <>
          <dl className="jobs-fields">
            <div><dt>{pick('Версия резюме', 'Terjimehalyň wersiýasy')}</dt><dd>{view.resume.revision}</dd></div>
            <div><dt>{pick('Ревизия вакансии в отклике', 'Ýüz tutmadaky iş ornunyň wersiýasy')}</dt><dd>{view.resume.vacancy_revision}</dd></div>
            <div><dt>{pick('Создана · Ашхабад', 'Döredildi · Aşgabat')}</dt><dd>{formatDate(view.resume.created_at, locale)}</dd></div>
            <div><dt>{pick('Описание', 'Beýany')}</dt><dd>{view.resume.summary || '—'}</dd></div>
            <div><dt>{pick('Опыт', 'Tejribe')}</dt><dd>{view.resume.experience || '—'}</dd></div>
            <div><dt>{pick('Навыки', 'Başarnyklar')}</dt><dd>{view.resume.skills.join(', ') || '—'}</dd></div>
          </dl>
          {view.resume.file_available && (
            <button type="button" disabled={busy !== null} onClick={() => void download()}>
              {pick('Скачать файл резюме (TXT)', 'Terjimehal faýlyny ýükläp almak (TXT)')}
            </button>
          )}
        </>
      )}
    </section>
  )
}
