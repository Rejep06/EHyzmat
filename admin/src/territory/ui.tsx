import { useEffect, useRef, type ReactNode } from 'react'
import { ApiError, apiErrorMessage } from '../api/http'
import { useLanguage } from '../i18n'

type Translation = ReturnType<typeof useLanguage>['pick']

export function TerritoryNotice({ error, message, retry }: { error?: unknown; message?: string; retry?: () => void }) {
  const { pick } = useLanguage()
  const requestId = error instanceof ApiError ? error.requestId : null
  return (
    <div className="territory-notice" role={error ? 'alert' : 'status'}>
      <span>{message ?? territoryError(error, pick)}</span>
      {requestId && <small className="request-id">{pick('Код запроса', 'Talabyň kody')} {requestId}</small>}
      {retry && <button type="button" className="button button-secondary" onClick={retry}>{pick('Обновить', 'Täzele')}</button>}
    </div>
  )
}

function territoryError(error: unknown, pick: Translation) {
  if (error instanceof ApiError) {
    if (error.status === 412) {
      return pick('Запись изменилась. Проверьте текущую версию перед повторным сохранением.', 'Ýazgy üýtgedi. Gaýtadan saklamazdan öň häzirki wersiýany barlaň.')
    }
    if (error.code === 'CATEGORY_MANAGER_EXISTS') {
      return pick('У категории уже есть действующий управляющий.', 'Kategoriýanyň eýýäm hereket edýän dolandyryjysy bar.')
    }
    if (error.code === 'IDEMPOTENCY_CONFLICT') {
      return pick('Ключ команды уже связан с другими данными. Проверьте список назначений.', 'Bu açar başga maglumatlar bilen baglanyşykly. Wezipeleriň sanawyny barlaň.')
    }
    if (error.code === 'INVALID_TRANSITION') {
      return pick('Состояние уже изменилось. Обновите список назначений.', 'Ýagdaý eýýäm üýtgedi. Wezipeleriň sanawyny täzeläň.')
    }
    if (error.status === 409) {
      return pick('Сервер обнаружил конфликт. Проверьте код и состояние записи.', 'Serwer gapma-garşylyk tapdy. Ýazgynyň koduny we ýagdaýyny barlaň.')
    }
  }
  return apiErrorMessage(error, pick)
}

export function TerritoryConfirm({ title, children, onCancel, onConfirm, busy }: {
  title: string
  children: ReactNode
  onCancel: () => void
  onConfirm: () => void
  busy: boolean
}) {
  const { pick } = useLanguage()
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])

  return (
    <dialog ref={ref} className="mfa-dialog territory-dialog" aria-labelledby="territory-confirm-title" onCancel={(event) => {
      event.preventDefault()
      if (!busy) onCancel()
    }}>
      <h2 id="territory-confirm-title">{title}</h2>
      {children}
      <div className="dialog-actions">
        <button type="button" className="button button-secondary" disabled={busy} onClick={onCancel}>{pick('Отмена', 'Ýatyr')}</button>
        <button type="button" className="button button-primary" disabled={busy} onClick={onConfirm}>
          {busy ? pick('Отправляем…', 'Iberilýär…') : pick('Подтвердить', 'Tassykla')}
        </button>
      </div>
    </dialog>
  )
}
