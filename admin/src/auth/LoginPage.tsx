import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { useLanguage } from '../i18n'
import { AuthError, AuthIcon, MfaFields, errorCodeMessage, loginSchema } from './auth-form'
import { useAuth, type LoginInput } from './session'

export function LoginPage() {
  const { pick } = useLanguage()
  const { login, sessionEnded } = useAuth()
  const [error, setError] = useState<unknown>(null)
  const { register, resetField, setFocus, handleSubmit, formState } = useForm<LoginInput>({
    resolver: zodResolver(loginSchema),
    defaultValues: { phone: '', password: '', totp: '' },
  })
  const phoneMessage = errorCodeMessage(formState.errors.phone, pick)
  const submit = handleSubmit(async (input) => {
    setError(null)
    try {
      await login(input)
    } catch (failure) {
      resetField('password')
      resetField('totp')
      setError(failure)
      setFocus('password')
    }
  })

  return (
    <>
      <AuthIcon />
      <h1>{pick('Вход в Hyzmat Admin', 'Hyzmat Admin ulgamyna giriş')}</h1>
      <p>{pick('Войдите с рабочей учётной записью.', 'Iş hasabyňyz bilen giriň.')}</p>
      <form className="signin-form" onSubmit={submit} noValidate>
        {sessionEnded && <div className="form-error" role="status">{pick(
          'Сессия завершена. Войдите снова.', 'Sessiýa tamamlandy. Täzeden giriň.',
        )}</div>}
        {error != null && <AuthError error={error} />}
        <div className="field">
          <label htmlFor="signin-phone">{pick('Телефон', 'Telefon')}</label>
          <input
            {...register('phone')}
            id="signin-phone"
            type="tel"
            autoComplete="username"
            placeholder="+993"
            aria-required="true"
            aria-invalid={Boolean(formState.errors.phone)}
            aria-describedby={phoneMessage ? 'signin-phone-error' : undefined}
            maxLength={40}
          />
          {phoneMessage && <small id="signin-phone-error" className="field-error">{phoneMessage}</small>}
        </div>
        <MfaFields
          idPrefix="signin"
          password={register('password')}
          totp={register('totp')}
          passwordError={formState.errors.password}
          totpError={formState.errors.totp}
        />
        <button type="submit" disabled={formState.isSubmitting} className="button button-primary">
          {formState.isSubmitting ? pick('Проверяем…', 'Barlanýar…') : pick('Войти', 'Gir')}
        </button>
      </form>
    </>
  )
}

export function SessionUnavailable() {
  const { pick } = useLanguage()
  const auth = useAuth()
  const [busy, setBusy] = useState(false)

  async function retry() {
    setBusy(true)
    try {
      await auth.checkSession()
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <AuthIcon />
      <h1>{pick('Проверка сессии', 'Sessiýany barlamak')}</h1>
      {auth.status === 'unavailable' && <AuthError error={auth.error} />}
      <button type="button" className="button button-primary" disabled={busy} onClick={() => void retry()}>
        {busy ? pick('Проверяем…', 'Barlanýar…') : pick('Повторить проверку', 'Barlagy gaýtala')}
      </button>
    </>
  )
}
