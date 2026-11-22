# Авторизация и защита сессий

Все маршруты ниже отсчитываются от `/api/v1`.

## Приложения

1. Создать случайный UUID установки, сохраняемый в защищённом хранилище приложения. `POST /auth/otp/request` с полями `phone` в E.164 и `device_id` (UUID установки), заголовок `Idempotency-Key`. Ответ 202 содержит `challenge_id`, `expires_in`, `resend_after`. Код поступает по настроенному каналу. Файловый канал доступен только в dev/test.
2. `POST /auth/otp/verify` принимает `challenge_id`, тот же `device_id`, шестизначный строковый `code` и `locale` `ru` или `tk`. Ответ 200 выдаёт `session_id`, `access_token`, `refresh_token`, `access_expires_in` и `token_type=Bearer`.
3. REST и обе подписки WebSocket используют `Authorization: Bearer <access_token>`. Параметры URL и обычные логи исключают токены. `GET /me` возвращает собственный профиль. В `GET /me/devices` поле `id` используется для отзыва, поле `installation_id` есть UUID установки.
4. `POST /auth/token/refresh` с `device_id` и `refresh_token` вращает оба токена. Выполняйте refresh одним запросом на сессию, затем атомарно сохраните обе новые строки и переподключите сокеты. Повтор использованного refresh отзывает семейство. Если ответ refresh потерян и новое значение неизвестно, повторите вход через OTP.
5. `POST /auth/logout` отзывает текущую сессию. `DELETE /me/devices/{device_id}` отзывает указанную установку аккаунта. При `401 AUTH_REQUIRED` обрабатывайте истечение и отзыв одинаково с точки зрения клиента. Смена номера идёт через `/auth/phone-change/request` и `/auth/phone-change/verify`, требует кодов обоих номеров и отзывает мобильные сессии. У аккаунтов с административными credentials своя процедура смены.

OTP по умолчанию действует 300 секунд, повторный запрос допускается после 60 секунд, максимум 5 попыток на challenge. Access по умолчанию действует до 900 секунд, абсолютный срок мобильной сессии 30 суток. Сервер может настроить меньшие сроки. Обрабатывайте `OTP_INVALID_OR_EXPIRED`, `RATE_LIMITED`, `PROVIDER_UNAVAILABLE`, `AUTH_REQUIRED`.

## Административная панель

1. Открыть Admin и API в одном HTTPS-origin. Настроить proxy маршрутов `/api/v1/admin/*` и не включать произвольный CORS. Dev-сервер UI может проксировать запросы через HTTPS origin панели. Базовый backend не предоставляет настройки произвольного cross-origin доступа.
2. `GET /admin/auth/csrf` возвращает маскированный `csrf_token` и браузерную cookie `hyzmat_admin_csrf`. `POST /admin/auth/login` использует `phone`, `password`, шестизначный строковый `totp`, сохранённую cookie и заголовок `X-CSRFToken`. После входа используйте новый `csrf_token` из ответа. В браузере включите same-origin credentials.
3. Браузер отправляет `hyzmat_admin_session` и CSRF cookie по пути `/api/v1/admin/`. Обе cookie имеют Secure, HttpOnly и SameSite=Strict. На защищённых мутациях передавайте актуальный `X-CSRFToken`. Истечение бездействия по умолчанию 900 секунд, абсолютное 8 часов.
4. `GET /admin/auth/me` проверяет сессию и роли. При `ADMIN_REAUTH_REQUIRED` вызовите `POST /admin/auth/reauthenticate` с `password`, `totp` и CSRF. Свежая MFA по умолчанию действует 300 секунд. При `CSRF_FAILED` пересинхронизируйте токен и origin. `POST /admin/auth/logout` отзывает cookie-сессию.
5. Владелец создаётся один раз через интерактивный `configure_admin_access bootstrap`. Другим сотрудникам сначала выдаётся scoped grant, затем применяется `provision` на доверенном терминале. Восстановление через `recover` обновляет пароль и TOTP и инвалидирует прежнее поколение административных сессий.

Заголовок `Authorization` мобильного приложения и cookie административной сессии относятся к разным механизмам. Для WS базовый браузерный конструктор не поддерживает произвольный `Authorization`. В Admin используйте REST для предусмотренных административных списков. [Полномочия](CAPABILITIES_AND_SCOPES.md).
