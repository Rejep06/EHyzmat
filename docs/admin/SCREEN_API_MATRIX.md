# Матрица экранов, операций и прав · A1

## Stage 9x · активные операции

`PASS E2E` означает проверенное браузерное действие на локальном Stage 9x. HTTP smoke отдельно проходит группы API на изолированных данных. Точный набор сценариев и исключения приведены в [отчёте](STAGE9X_REPORT.md#проверки).

| Экран | operationId | Область или право | Состояние и проверка |
| --- | --- | --- | --- |
| Оболочка, обзор, собственные права | `adminAuthLogin`, `adminGetEffectiveAccess`, `adminGetQueueSummary` | Сессия сотрудника. Счётчик проверяет грант соответствующей очереди | PASS E2E · A1 и operations |
| Справочники | `adminListUsers`, `adminGetUser`, `adminListExecutors`, `adminGetExecutor`, `adminListExecutorServices` | `admin.users.read` и `admin.executors.read` в допустимой паре области | PASS E2E · stage9x-people |
| Заявки KYC | `listAdminExecutorVerifications`, `getAdminExecutorVerification`, `listAdminExecutorVerificationHistory`, `startAdminExecutorVerification`, `decideAdminExecutorVerification`, `reassignAdminExecutorVerification`, `readAdminExecutorVerificationDocument`, `readAdminExecutorVerificationReceipt` | Права проверки личности или услуги. Для документа отдельное право. Решение и переназначение требуют свежей MFA | PASS E2E · A1 и stage9x-people. Production-файлы зависят от инфраструктуры |
| Назначения | `adminGrantsList`, `adminGrantsCreate`, `adminGrantsRevoke` | Владелец с `access.grants.manage`. Сервер исключает собственные grants | PASS E2E · a2-territory |
| Каталог | `adminPreviewCategoryPublication`, `adminSetCategoryPublication`, `adminGetCategoryProposalReview`, `adminTransitionCategoryProposal` | `catalog.categories.manage` или `catalog.proposals.review` в соответствующем разделе | PASS E2E · catalog |
| Заказы | `adminListOrders`, `adminGetOrder`, `adminListOrderEvents`, `adminListOrderTerms`, `adminReadOrderContacts`, `adminReadOrderTracking`, `adminEscalateOrder` | `orders.admin.read` в области. Чувствительные операции требуют собственных прав и подходящего обращения | PASS E2E · stage9x-orders |
| Запись | `adminListAppointments`, `adminGetAppointment`, `adminGetAppointmentCalendar`, `adminListAppointmentProviders`, `adminGetAppointmentProvider`, `adminListAppointmentBranches`, `adminListAppointmentServices`, `adminListAppointmentResources`, `adminListAppointmentRevisions`, `adminCancelAppointment`, `adminRescheduleAppointment` | `appointments.admin.read`, для изменения отдельные `appointments.admin.cancel` и `appointments.admin.reschedule` | PASS E2E · stage9x-appointments. Дополнительные чтения в HTTP smoke |
| Вакансии | `getAdminJobVacancy`, `listAdminJobVacancyRevisions`, `getAdminJobEmployer`, `listAdminJobEmployerModeration`, `interveneAdminJobVacancy`, `queryAdminJobApplications`, `readAdminJobApplicationResume`, `downloadAdminJobApplicationResumeFile` | Действующее кадровое право в регионе, отдельное право на CV и MFA | PASS E2E · jobs. Выдача production CV зависит от файлового контура |
| Обращения и меры | `listAdminComplaints`, `getAdminComplaintActionState`, `listAdminComplaintAssignmentCandidates`, `readAdminComplaintWithReason`, `readAdminComplaintHistoryWithReason`, `readAdminComplaintEvidenceWithReason`, `readAdminComplaintEvidenceContentWithReason`, `readAdminComplaintStatements`, `previewAdminComplaintRestriction`, `listAdminComplaintRemedialVisits`, `readAdminRestrictionAppealWithReason` | `complaints.review` и назначение, собственные права на доказательства, объяснения, меры и апелляции | PASS E2E · a4-complaints и safety |
| Платежи | `listAdminPaymentIntents`, `getAdminPaymentTransactionIntent`, `readAdminPaymentIntentWithPurpose`, `listAdminPaymentRefunds`, `getAdminPaymentRefund` | Глобальное `payments.transactions.read`, защищённое чтение | PASS E2E · payments с синтетической историей |
| Страхование | `listAdminInsurancePartners`, `listAdminInsuranceProductVersions`, `listAdminInsurancePolicies`, `listAdminInsuranceCoverages`, `getAdminInsuranceOrderCoverage`, `readAdminInsuranceClaimWithPurpose`, `readAdminInsurancePolicyWithPurpose` | `insurance.records.read`, `insurance.cases.read` или право оформления в зависимости от операции | PASS E2E · a5-insurance. Внешние операции провайдера NOT RUN |
| История и коммерческая готовность | `getAdminCommercialReadiness`, `listAdminBillingAccessPeriods`, `listAdminBillingTransitionNotices`, `listAdminJobBoardMonetizationPolicies` | Владелец с применимым грантом. История требует `billing.history.read` и аудита | PASS E2E · stage9x-billing-history. Платный запуск BLOCKED |
| Эксплуатация, аудит, экспорт | `healthLive`, `healthReady`, `adminGetOperations`, `adminListAuditEvents`, `adminPrepareAuditExport`, `adminDownloadAuditExport` | `admin.operations.read`, `admin.audit.read` и отдельное `admin.audit.export` с MFA | PASS E2E · operations. Внешнее состояние провайдеров NOT RUN |

## История операций на Stage 9

Таблицы ниже относятся к предыдущей поставке A1–A6.

Пути API ниже отсчитываются от `/api/v1`. Полномочия относятся к конкретным grants и ограничениям сотрудника. В одном grant регион и категория пересекаются. Правила нескольких grants объединяются целиком. Вложенные объекты заново проверяются сервером. [OpenAPI 0.10.0](../../contracts/openapi.yaml) · [Авторизация](../../backend/hyzmat/access_control/authorization.py)

| Экран и действие | operationId · HTTP | Кто и в какой области | Интеграция | Проверка |
| --- | --- | --- | --- | --- |
| `/login` · открыть сессию | `adminAuthCsrf` GET `/admin/auth/csrf`; `adminAuthLogin` POST `/admin/auth/login` | Сотрудник с активным административным назначением и настроенными credentials. Пароль + TOTP, cookie и CSRF | Подключено | Успешный вход, неверный TOTP, отсутствие CSRF, ограничение попыток |
| Оболочка и защищённые маршруты | `adminAuthMe` GET `/admin/auth/me` | Действующая административная cookie-сессия | Подключено для идентификации и ролей; собственные permissions/scope и их ревизия — [ADMIN-API-01](API_CHANGE_REQUESTS.md#admin-api-01--собственные-права-сотрудника-и-версия-области) | Анонимный маршрут, выход, истечение и отзыв сессии |
| Оболочка · конфигурация среды | `appConfigRetrieve` GET `/app-config?client_type=admin` | Публичная совместимая конфигурация. Предметные права определяются отдельно | Подключено для отображения часового пояса среды | Получение конфигурации через тот же HTTPS-origin |
| Повторная MFA | `adminAuthReauthenticate` POST `/admin/auth/reauthenticate` | Тот же сотрудник, действующая сессия, CSRF, пароль и новый TOTP | Подключено | `403 ADMIN_REAUTH_REQUIRED` для KYC, обновление MFA, повтор запроса |
| Выход | `adminAuthLogout` POST `/admin/auth/logout` | Текущая административная сессия, CSRF | Подключено | Сессия отозвана, защищённый запрос больше недоступен |
| `/executors/verification` · очередь | `listAdminExecutorVerifications` GET `/admin/executor-verification` | `executor.identity.review` для заявок личности в регионе, `executor.verify.review` для заявок категории в области. Сервер исключает черновики и собственные заявки | Подключено для статуса, региона, категории и курсора. Фильтр срока [ADMIN-API-04](API_CHANGE_REQUESTS.md#admin-api-04--срок-рассмотрения-и-фильтр-очереди) | Только разрешённые строки, пустой ответ, пагинация и фильтры |
| Очередь и карточка · названия областей | `listRegions` GET `/regions`; `listCategories` GET `/categories` | Публичные справочники опубликованных территорий и категорий, локаль в `Accept-Language` | Подключено для названий и подсказок UUID. Если публичного названия в ответе нет, остаётся UUID. Scope определяет API заявок | Локализованные названия, UUID и безошибочная фильтрация |
| `/executors/verification/:verificationId` · карточка | `getAdminExecutorVerification` GET `/admin/executor-verification/{case_id}` | Те же права просмотра и область на конкретную заявку. Скрытая заявка даёт 404 | Подключено. Полная история и доступные текущему сотруднику действия — [ADMIN-API-03](API_CHANGE_REQUESTS.md#admin-api-03--назначение-доступные-действия-и-история-проверки) | Чужой регион/категория, прямой URL, отзыв доступа, ETag, обновление после конфликта |
| Карточка · прочитать документ | `readAdminExecutorVerificationDocument` POST `/admin/executor-verification/{case_id}/documents/{document_id}/content` | Право просмотра заявки и отдельное право `executor.identity.documents.read` или `executor.verify.documents.read` в области. Свежая MFA, CSRF, основание в теле, аудит | Подключено для защищённой выдачи dev/test. Хранилище production и срок доступа — [ADMIN-API-05](API_CHANGE_REQUESTS.md#admin-api-05--защищённые-файлы-kyc-вне-локального-контура) | Успех с синтетическим PNG, отзыв или отсутствие права, чужой файл, свежесть MFA, закрытый адаптер |
| Карточка · начать рассмотрение | `startAdminExecutorVerification` POST `/admin/executor-verification/{case_id}/start` | Право рассмотрения объекта в `SUBMITTED`. Начавший становится ответственным | Подключено, `Idempotency-Key`, `If-Match`, CSRF | Смена состояния, одновременное рассмотрение, устаревшая версия, повтор команды с тем же ключом |
| Карточка · уточнить, одобрить, отказать | `decideAdminExecutorVerification` POST `/admin/executor-verification/{case_id}/decision` | Право рассмотрения объекта. Ответственный за дело в `UNDER_REVIEW`. Если передаются proofs, требуется отдельное право на документы | Подключено, `Idempotency-Key`, `If-Match`, CSRF. Свежая MFA для решения — [ADMIN-API-06](API_CHANGE_REQUESTS.md#admin-api-06--согласовать-свежую-mfa-для-решения-kyc) | Решение и последующий GET, отказ другому сотруднику, обязательные подтверждения, 409/412, повтор после потери ответа |
| Полный административный реестр и профили | Отдельных операций в текущей схеме нет | Будущие отдельные permissions для пользователей и исполнителей с предметной областью | **BLOCKED** · [ADMIN-API-02](API_CHANGE_REQUESTS.md#admin-api-02--административный-реестр-пользователей-и-исполнителей) | Приёмка описана в запросе к API |

## Проверка результата исполнителем

Вход этого участника использует собственную мобильную bearer-сессию. Административные cookies в мобильные запросы не передаются. Мобильные операции ниже служат для проверки результата на настоящем API и не входят в интерфейс админки.

| Что проверяем | operationId · HTTP | Признак |
| --- | --- | --- |
| Решение по собственной заявке | `getExecutorVerification` GET `/executor/me/verification/{case_id}` | Текущее решение и версия совпадают с сохранённой командой |
| Личность | `getExecutorProfile` GET `/executor/me` | `identity_verified` отражает актуальное решение и срок |
| Услуга | `listExecutorServices` GET `/executor/me/services` | `approved_case_id`, `eligible` и `is_active` показываются и проверяются отдельно |
| Право на новые заказы в категории/регионе | `accountCapabilitiesRetrieve` GET `/me/capabilities` | Сервер возвращает `executor.orders.accept` и причину ограничения. На результат кроме KYC влияют активация, территория, требования категории, ограничения и действующая политика доступа |

Перечень в столбце «Проверка» описывает критерии, включая сценарии, требующие отдельных данных или доработки API. Фактические статусы запусков приведены в [TEST_RESULTS.md](TEST_RESULTS.md).

## A2 · Каталог и территория

| Экран | Операции Stage 9 | Условия | Состояние |
| --- | --- | --- | --- |
| `/` | `appConfigRetrieve` | Публичная конфигурация, оболочка требует действующую сессию | Флаги и ссылки подключены. Агрегаты BLOCKED |
| `/catalog/groups` | `adminListCategoryGroups`, `adminGetCategoryGroup`, `adminCreateCategoryGroup`, `adminUpdateCategoryGroup` | Глобальное `catalog.categories.manage` | Подключено |
| `/catalog/categories` и карточка | `adminListCategories`, `adminGetCategory`, `adminCreateCategory`, `adminUpdateCategory` | `catalog.categories.manage`, выборка и изменения с серверной областью | Подключено |
| Карточка категории · требования и версии | `adminListCategoryRequirements`, `adminReviseCategoryRequirement`, `adminListCategoryPolicies`, `adminCreateCategoryPolicy`, `adminListDeliveryPolicies`, `adminCreateDeliveryPolicy`, `adminApproveDeliveryPolicy` | Каталожное право, последние две операции требуют свежую MFA | Подключено, историю правил задаёт backend |
| Доступность и публикация | `adminGetCategoryAvailability`, `adminSetCategoryAvailability`, `adminSetCategoryPublication` | Каталожное право по категории и территории для доступности, зависимость от текущего состояния и версии | Подключено. Границы preview и статусов в ADMIN-API-10 |
| `/catalog/proposals` | `adminListCategoryProposals`, `adminGetCategoryProposal`, `adminTransitionCategoryProposal` | `catalog.proposals.review` в области, переходы определяет сервер | Подключено, решение не запускает публикацию |
| `/territories` | `adminListRegions`, `adminGetRegion`, `adminCreateRegion`, `adminUpdateRegion`, `adminListCities`, `adminGetCity`, `adminCreateCity`, `adminUpdateCity`, `adminListServiceAreas`, `adminGetServiceArea`, `adminCreateServiceArea`, `adminUpdateServiceArea` | `geo.territories.manage` и серверная область | Подключено |
| `/staff/grants` | `adminGrantsList`, `adminGrantsCreate`, `adminGrantsRevoke` | Глобальное право владельца `access.grants.manage`; для команд свежая MFA | Подключено. Собственные эффективные права и серверный запрет назначения самому себе — отдельные задачи |
| `/orders` | Административной выдачи заказов нет | Участнические операции не используются | BLOCKED, ADMIN-API-08 |

## A3 · Запись и Job Board

| Экран | Операции Stage 9 | Условия | Состояние |
| --- | --- | --- | --- |
| `/appointments` | `appConfigRetrieve` | Флаг публичной платформы | Флаг подключён. Управление чужими салонами, бронями и ресурсами BLOCKED, ADMIN-API-09 |
| `/jobs/employers` | `listAdminJobEmployers`, `decideAdminJobEmployer` | `jobs.vacancies.moderate` в регионе, свежая MFA для решения | Подключено. Карточка из разрешённой страницы |
| `/jobs/vacancies` | `listAdminJobVacancies`, `decideAdminJobVacancy`, `listAdminJobVacancyModeration` | `jobs.vacancies.moderate` в регионе, версия текущей модерации и свежая MFA | Подключено. Общая команда закрытия или паузы BLOCKED |
| `/jobs/reports` | `listAdminJobVacancyReports`, `getAdminJobVacancyReport`, `decideAdminJobVacancyReport` | `jobs.vacancies.moderate` в регионе, свежая MFA для решения | Подключено |
| `/jobs/applications` | `listAdminJobApplications` | `jobs.applications.read`, MFA и аудируемое основание | Метаданные подключены. Административное чтение CV BLOCKED |
| `/jobs/exports` | `requestAdminJobApplicationsExport`, `getAdminJobApplicationsExport`, `downloadAdminJobApplicationsExport` | `jobs.applications.export` и scoped доступ, своя задача, свежая MFA, worker и закрытое хранилище | Подключено. Повторная авторизация и срок управляются сервером |

## A4 · Поддержка и безопасность

| Экран | Операции Stage 9 | Условия | Состояние |
| --- | --- | --- | --- |
| `/complaints` и карточка | `listAdminComplaints`, `getAdminComplaint`, `listAdminComplaintHistory`, `actOnAdminComplaint` | `complaints.review` в точной области, назначение, основание и свежая MFA для приватных чтений; арбитраж отдельно | Подключено. Отдельный список объяснений и доступные действия требуют API |
| Доказательства и удержание | `listAdminComplaintEvidence`, `downloadAdminComplaintEvidence`, `changeAdminComplaintEvidenceHold` | Цель, MFA и отдельный доступ к файлам или удержанию. Для удержания версия доказательства | Подключено для синтетических файлов тестового хранилища |
| `/restrictions` | `adminRestrictionsList`, `adminRestrictionsRetrieve`, `adminRestrictionsIssue`, `adminRestrictionsRevoke` | `access.restrictions.manage`, область из дела, свежая MFA для команд. Широкие ограничения требуют владельца | Подключено. Выдача по ETag дела, отзыв по ETag ограничения |
| `/restriction-appeals` | `adminRestrictionAppealsList`, `adminRestrictionAppealsRetrieve`, `adminRestrictionAppealsDecide` | `access.restriction_appeals.review`, независимость субъекта и назначение, цель и свежая MFA | Подключено. Точное доказательство читается через проверку доступа к делу или назначенной апелляции |
| `/reviews` | `listAdminReviews`, `moderateOrderReview` | `reviews.moderate` в области владельца или модератора, свежая MFA | Подключено. Текст и рейтинг обрабатываются раздельно |
| `/remedial` | Административной выдачи нет | Участнические методы не вызываются | BLOCKED, ADMIN-API-14 |

Фактические выборки тестов, результаты и окружение приведены в [TEST_RESULTS.md](TEST_RESULTS.md).

## A5 · Монетизация, платежи, страхование и финансы

| Экран и операция | operationId | Permission и scope | Источник, тест, состояние |
| --- | --- | --- | --- |
| `/billing` · эффект бесплатного режима и планы | `appConfigRetrieve`, `listSubscriptionPlans` | Публичная безопасная проекция | Effective flags и каталожные записи. HTTP и Playwright · **REAL API** |
| `/billing` · конфигурация, Trial, grace и возврат в бесплатный режим | `getBillingConfiguration`, `updateBillingConfiguration`, `activatePlatformFreeMode` | Super Admin с `billing.configure`, для отдельной команды `platform.free_mode.activate`. Свежая MFA | Версия и ключ команды. Изменение действующего Trial, повтор, 412 и безопасный возврат проверены в test · **REAL API** |
| `/billing/plans` | `listAdminPlanVersions`, `getAdminPlanVersion`, `createAdminPlanVersion`, `approveAdminPlanVersion` | Глобальное `billing.configure`, владелец, свежая MFA | Реальные версии и решения на синтетическом стенде · **REAL API** для чтения, **TEST ONLY** для записи из панели |
| `/billing/policies` | `listAdminBillingPolicies`, `getAdminBillingPolicy`, `createAdminBillingPolicy`, `previewAdminBillingPolicy`, `scheduleAdminBillingPolicy` | Глобальное `billing.configure`, свежая MFA; preview и расписание по backend-условиям | Draft, preview, бесплатное расписание и отмена проверены. Коммерческий режим остаётся закрытым · **REAL API** для бесплатной политики; включение продаж **BLOCKED** |
| `/billing/grants` | `listAdminManualSubscriptionGrants`, `getAdminManualSubscriptionGrant`, `createAdminManualSubscriptionGrant`, `revokeAdminManualSubscriptionGrant` | Владелец, `billing.grants.manage`, свежая MFA | Выдача и отзыв на тестовом контуре · **REAL API** для чтения, **TEST ONLY** для записи из панели |
| `/billing/jobs` | `getJobBoardMonetizationPolicy`, `appConfigRetrieve` | Публичные флаги, защищённая версия требует `billing.configure` и MFA | Доступность сервиса и независимые платные флаги. Историческая выдача **BLOCKED** · текущая версия **REAL API** |
| `/payments` · транзакции и сверка | `listAdminPaymentTransactions`, `getAdminPaymentTransaction`, `listAdminPaymentReconciliationEvents`, `getAdminPaymentReconciliationEvent` | `payments.transactions.read` глобально у владельца/финансового просмотра; `payments.reconcile` глобально у владельца; свежая MFA | Раздельная пагинация и маскирование, сумма в минимальных единицах. HTTP и Playwright · **REAL API**. Отдельные намерения и строки возврата **BLOCKED** |
| `/insurance/claims` · журнал и дело | `listAdminInsuranceClaims`, `getAdminInsuranceClaim` | `insurance.cases.read` в точной области владельца/страхового оператора. Деталь требует MFA и цель | Настоящие решения, апелляция и отдельная выплата. Прямой чужой объект проверен · **REAL API** |
| `/insurance/claims/:claimId` · документарные решения | `recordProtectionClaimReferral`, `recordProtectionClaimDecision`, `recordExternalInsurancePayout` | `insurance.cases.manage` или отдельное `insurance.payouts.record` в области, MFA и версия | Внешние ссылки, независимый пересмотр и отдельная запись выплаты. Фактических переводов нет · **TEST ONLY** |
| `/insurance/*` · партнёры, программы, полисы, покрытие | `recordInsurancePartner`, `approveInsuranceProductVersion`, `confirmExternalInsurancePolicy`, `confirmExternalOrderCoverage` | Владелец и `insurance.configure` для первых двух, `insurance.cases.manage` в области для подтверждений; документ, разрешение и MFA | Документарные команды Stage 9 · **TEST ONLY**. Общая административная выдача и безопасный источник ETag покрытия **BLOCKED** |
| `/finance/reports` | `getFinanceReport` | `finance.reports.read`. Территориальная проекция отличается от глобальной, свежая MFA | Полуоткрытые периоды и точная сумма; отдельно расчёты исполнителей и деньги платформы. HTTP и Playwright · **REAL API** |
| `/finance/rules` | `listRewardAllocationRules`, `getRewardAllocationRule`, `createRewardAllocationRule`, `approveRewardAllocationRule` | Владелец, `rewards.rules.manage`, MFA | Реальные серверные версии, отдельное утверждение, **REAL API** для чтения, запись **TEST ONLY** |
| `/finance/calculations` | `listRewardCalculations`, `previewRewardCalculation`, `postRewardCalculation` | Владелец, `rewards.accruals.manage`, MFA | Preview с hash, историческое правило при возврате, расчёт по подтверждённому preview · чтение **REAL API**, запись **TEST ONLY** |
| `/finance/accruals`, `/finance/settlements` | `listCategoryManagerAccruals`, `listRecordedRewardSettlements`, `recordExternalRewardSettlement` | `rewards.accruals.read` в допустимой области. Чтение и запись settlements требуют владельца с `rewards.settlements.manage`. Свежая MFA | Подтверждённые строки и сведения об учтённом внешнем факте. **REAL API**, запись **TEST ONLY** |

## A6 · Эксплуатация

| Экран | operationId | Permission и scope | Источник, тест, состояние |
| --- | --- | --- | --- |
| `/operations` | `healthLive`, `healthReady` | Публичные сокращённые пробы, в панели требуется действующая сессия | HTTP 200, 503 и корреляция запроса. Нативный smoke и Playwright с остановкой и восстановлением тестового Redis · **REAL API** |
| `/operations/integrations`, `/operations/settings` | `appConfigRetrieve` | Публичные безопасные флаги, доступ к разделу у сотрудников | Функциональная доступность и эффективные настройки. Сведения об очередях и независимые пробы провайдеров **BLOCKED** |
| `/` · срез первых страниц | `listAdminExecutorVerifications`, `listAdminComplaints`, `listAdminJobVacancies`, `adminListCategories`, `appConfigRetrieve` | Право каждой очереди и серверный scope, чтение по действию сотрудника | Реальные страницы, в кэше только счётчики; cursor указывает продолжение. Общие агрегаты **BLOCKED** |
| `/operations/audit` | `adminAuthMe`, ссылки на предметную историю и `adminGrantsList` при наличии требуемой роли | Сессия, предметная авторизация. Общий аудит и собственный effective-grant snapshot требуют отдельных прав | Роли из backend. Общая история, фильтры, экспорт и карта разрешений **BLOCKED** |
| `/operations/runbooks` | — | Сессия | Безопасные инструкции поддержки из документации, без закрытого журнала и команд управления API |

[Фактические проверки и ограничения](TEST_RESULTS.md) · [Production-чек-лист панели](PRODUCTION_ADMIN_CHECKLIST.md)
