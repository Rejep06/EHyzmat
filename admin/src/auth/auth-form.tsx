import { LockKeyhole } from 'lucide-react'
import { z } from 'zod'
import type { FieldError, UseFormRegisterReturn } from 'react-hook-form'
import { ApiError, apiErrorMessage } from '../api/http'
import { useLanguage } from '../i18n'

export const mfaSchema = z.object({
  password: z.string().min(1, 'PASSWORD_REQUIRED').max(256, 'PASSWORD_TOO_LONG'),
  totp: z.string().regex(/^[0-9]{6}$/, 'TOTP_INVALID'),
})

export const loginSchema = mfaSchema.extend({
  phone: z.string().trim().min(1, 'PHONE_REQUIRED').max(40, 'PHONE_TOO_LONG'),
})

export function errorCodeMessage(error: FieldError | undefined, pick: ReturnType<typeof useLanguage>['pick']) {
  switch (error?.message) {
    case 'PASSWORD_REQUIRED':
      return pick('Введите пароль.', 'Paroly giriziň.')
    case 'PASSWORD_TOO_LONG':
      return pick('Пароль должен содержать до 256 символов.', 'Parol 256 nyşandan köp bolmaly däl.')
    case 'TOTP_INVALID':
      return pick('Введите шестизначный код MFA.', 'Alty belgili MFA koduny giriziň.')
    case 'PHONE_REQUIRED':
      return pick('Введите номер телефона.', 'Telefon belgisini giriziň.')
    case 'PHONE_TOO_LONG':
      return pick('Введите номер длиной до 40 символов.', '40 nyşana çenli telefon belgisini giriziň.')
    default:
      return undefined
  }
}

export function AuthError({ error }: { error: unknown }) {
  const { pick } = useLanguage()
  const requestId = error instanceof ApiError ? error.requestId : null
  return (
    <div className="form-error" role="alert">
      <span>{apiErrorMessage(error, pick)}</span>
      {requestId && <small>{pick('Запрос', 'Talap')} {requestId}</small>}
    </div>
  )
}

export function MfaFields({ password, totp, passwordError, totpError, idPrefix }: {
  password: UseFormRegisterReturn
  totp: UseFormRegisterReturn
  passwordError?: FieldError
  totpError?: FieldError
  idPrefix: string
}) {
  const { pick } = useLanguage()
  const passwordMessage = errorCodeMessage(passwordError, pick)
  const totpMessage = errorCodeMessage(totpError, pick)
  return (
    <>
      <div className="field">
        <label htmlFor={idPrefix + '-password'}>{pick('Пароль', 'Parol')}</label>
        <input
          {...password}
          id={idPrefix + '-password'}
          type="password"
          autoComplete="current-password"
          aria-required="true"
          aria-invalid={Boolean(passwordError)}
          aria-describedby={passwordMessage ? idPrefix + '-password-error' : undefined}
          maxLength={256}
        />
        {passwordMessage && <small id={idPrefix + '-password-error'} className="field-error">{passwordMessage}</small>}
      </div>
      <div className="field">
        <label htmlFor={idPrefix + '-totp'}>{pick('Код MFA', 'MFA kody')}</label>
        <input
          {...totp}
          id={idPrefix + '-totp'}
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          placeholder="000000"
          aria-required="true"
          aria-invalid={Boolean(totpError)}
          aria-describedby={idPrefix + '-totp-hint'}
          maxLength={6}
        />
        <small id={idPrefix + '-totp-hint'} className={totpMessage ? 'field-error' : 'field-hint'}>
          {totpMessage || pick('6 цифр из приложения-аутентификатора', 'Autentifikator programmasyndan 6 san')}
        </small>
      </div>
    </>
  )
}

export function AuthIcon() {
  return <span className="auth-icon"><LockKeyhole size={20} aria-hidden="true" /></span>
}
