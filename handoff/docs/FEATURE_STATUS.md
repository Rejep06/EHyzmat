# Статус функций в снимке

Здесь `IMPLEMENTED_AND_TESTED` означает наличие реализации и успешную свежую локальную проверку, указанную в [доказательствах](VALIDATION.md). При отсутствии результата используйте `IMPLEMENTED_NOT_RUN`. `DEV_ONLY` относится к явному тестовому режиму. `EXTERNAL_BLOCKER` означает, что обязательная внешняя проверка или интеграция недоступна. `DEFERRED` относится к функциям, отключённым для бесплатного запуска.

| Функция | Профиль | Доказательство |
| --- | --- | --- |
| HTTP контракт, health, accounts, scopes, каталог и допуски | IMPLEMENTED_AND_TESTED | `core.tests`, `accounts.tests`, `access_control.tests`, `catalog.tests`, `executors.tests`, handoff smoke |
| HOME_SERVICE, TAXI, DELIVERY, APPOINTMENT | IMPLEMENTED_AND_TESTED | `orders.tests`, `appointments.tests`, `taxi_tracking.tests`, проверки гонок PostgreSQL |
| Job Board, отклики, moderation, отдельный чат, текстовое CV | IMPLEMENTED_AND_TESTED | `jobs.tests`, `notifications.tests.test_jobs` |
| Inbox, чат, ограничения, жалобы, апелляции, отзывы | IMPLEMENTED_AND_TESTED | `notifications.tests`, `communications.tests`, `cases.tests`, `reputation.tests`, handoff smoke |
| WebRTC и relay | IMPLEMENTED_AND_TESTED для контрактов и локальных серверных тестов. EXTERNAL_BLOCKER для целевых устройств и сетей | `calls.tests`, [контракт сигнализации](../contracts/call-signals.json) |
| Файловые OTP, KYC, вложения, доказательства и CV | DEV_ONLY | Tests соответствующих доменов, режимы прямо указаны в [FILES](FILES_AND_PRIVACY.md) |
| Production SMS, push, сканер+хранилище, дорожный маршрут | EXTERNAL_BLOCKER | [Внешние зависимости](INTEGRATION_GAPS.md) |
| Коммерческие платежи, новый полис и монетизация вакансий | DEFERRED | `billing.tests`, `payments.tests`, `insurance.tests`. Тестовые адаптеры исключены из production |
