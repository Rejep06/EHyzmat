import { zodResolver } from '@hookform/resolvers/zod'
import { useEffect, useRef, useState } from 'react'
import { useForm } from 'react-hook-form'
import { useLanguage } from '../i18n'
import { AuthError, AuthIcon, MfaFields, mfaSchema } from './auth-form'
import type { MfaInput } from './session'

export function StepUpDialog({ onConfirm, onCancel }: {
  onConfirm: (data: MfaInput) => Promise<void>
  onCancel: () => void
}) {
  const { pick } = useLanguage()
  const ref = useRef<HTMLDialogElement>(null)
  const [error, setError] = useState<unknown>(null)
  const { register, reset, setFocus, handleSubmit, formState } = useForm<MfaInput>({
    resolver: zodResolver(mfaSchema),
    defaultValues: { password: '', totp: '' },
  })

  useEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])

  const submit = handleSubmit(async (input) => {
    setError(null)
    try {
      await onConfirm(input)
    } catch (failure) {
      reset()
      setError(failure)
      setFocus('password')
    }
  })

  return (
    <dialog
      ref={ref}
      aria-labelledby="mfa-title"
      aria-describedby="mfa-description"
      className="mfa-dialog"
      onCancel={(event) => {
        event.preventDefault()
        onCancel()
      }}
    >
      <AuthIcon />
      <h2 id="mfa-title">{pick('Подтвердите доступ', 'Elýeterliligi tassyklaň')}</h2>
      <p id="mfa-description">{pick(
        'Введите пароль и свежий код MFA для работы с защищёнными данными.',
        'Goralýan maglumatlar bilen işlemek üçin paroly we täze MFA koduny giriziň.',
      )}</p>
      <form className="signin-form" onSubmit={submit} noValidate>
        {error != null && <AuthError error={error} />}
        <MfaFields
          idPrefix="stepup"
          password={register('password')}
          totp={register('totp')}
          passwordError={formState.errors.password}
          totpError={formState.errors.totp}
        />
        <div className="dialog-actions">
          <button type="button" className="button button-secondary" onClick={onCancel}>{pick('Отмена', 'Ýatyr')}</button>
          <button type="submit" disabled={formState.isSubmitting} className="button button-primary">
            {formState.isSubmitting ? pick('Проверяем…', 'Barlanýar…') : pick('Подтвердить', 'Tassykla')}
          </button>
        </div>
      </form>
    </dialog>
  )
}
