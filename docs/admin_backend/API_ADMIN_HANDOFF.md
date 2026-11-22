# Пакет интеграции для ИИ Hyzmat Admin A1–A6

Базовый префикс `/api/v1`. Источник истины — [OpenAPI 0.11.0](../../contracts/openapi.yaml), а [машиночитаемый diff](CONTRACT_DIFF.json) перечисляет каждую добавленную и изменённую операцию. [События](../../contracts/events.json) и [WebRTC](../../contracts/call-signals.json) сохраняют прежний контракт. Вложенный исторический handoff относится к этапу 8. Исходный архив Admin сохранён. Обновление JSX/TS следует выполнить отдельно.

## Сессия и общий клиент

1. Оставьте существующие `adminAuthCsrf`, `adminAuthLogin`, `adminAuthMe`, `adminAuthReauthenticate`, `adminAuthLogout`. Используйте same-origin HTTPS и `credentials: "include"`. Для небезопасных методов передавайте `X-CSRFToken`. POST для выдачи закрытых данных тоже требует CSRF.
2. После входа вызовите `adminGetEffectiveAccess`, на возврате к вкладке повторяйте с `If-None-Match`. 304 сохраняет снимок. Изменение `access_revision` сбрасывает кеш, выбранные записи и курсоры. Для конкретного действия `adminCheckEffectiveAccess?action=…&region_id=…&category_id=…` принимает одну точную пару. Серверная карточка и команда повторно проверяют право, включая отозванные grants.
3. Передавайте неизменные фильтры и тот же `limit` с `next_cursor`. Конкретные старые списки сохраняют `page_size`. На 400 некорректного курсора или 409 `ACCESS_CHANGED` возвратитесь к первой странице. На 404 очищайте закрытую карточку. На 412 перечитайте текущую ETag. На 409 покажите причину конфликта.
4. Для команды отправьте фактический серверный `If-Match` и новый ключ. При потерянном ответе сохраните тот же ключ, тело и версию. При 403 `ADMIN_REAUTH_REQUIRED` откройте существующий диалог, выполните MFA и повторите исходный запрос. Держите одноразовые причины и секреты вне persistent UI cache.
5. Защищённые новые читательские POST используют JSON `{"purpose":"CASE_REVIEW","reason":"Сверка материалов дела · ýörite"}` либо конкретный набор кодов DTO. Передавайте тип ожидаемого ответа из схемы. Для PNG, CV и CSV клиент читает Blob, ошибки — JSON, без сохранения приватных ссылок между сессиями. В старых защищённых GET продолжайте передавать ASCII `X-Access-Reason`.

## Подключение экранов

| Экран | Операции и параметры | Состояние и права |
| --- | --- | --- |
| Оболочка и grants | `adminGetEffectiveAccess`, `adminCheckEffectiveAccess`; старые `adminGrantsList/Create/Revoke` | Используйте реальные grant-пары и ETag. `SELF_GRANT_FORBIDDEN` для собственной записи |
| Реестр | `adminListUsers`, `adminGetUser`, `adminListExecutors`, `adminGetExecutor`, `adminListExecutorServices` | `admin.users.read` и `admin.executors.read` соответственно. Фильтры региона/категории и поля справочника берите из схемы. Заявка и текущий допуск — два независимых состояния |
| `/executors/verification` | `listAdminExecutorVerifications`, `getAdminExecutorVerification`, `listAdminExecutorVerificationHistory`, `reassignAdminExecutorVerification` | Покажите `available_actions`, `assigned_to_me`, `admission_verified` и `submitted_at`. `review_due_at=null` означает, что SLA не задан. Для переназначения нужна свежая MFA. История и карточка имеют собственный scope |
| Потеря ответа KYC | `readAdminExecutorVerificationReceipt`, JSON `{"idempotency_key":"..."}` | Квитанция доступна автору при текущем праве и области до семи дней. До повторного входа держите только UUID заявки и ключ в памяти или согласованном для этой сессии UI storage. Исходные документы/причины не сохраняйте для восстановления |
| KYC-документ | `readAdminExecutorVerificationDocument` POST | Старый JSON `{reason}` работает. Можно добавить `purpose`. Отдельный документный grant, текущая заявка, MFA. 503 до восстановления закрытого хранилища или сканера. Реальные документы заблокированы |
| Главный экран | `adminGetQueueSummary` | Показывайте `count=null` как недоступный показатель. Общий select не расширяет права домена. `as_of` и `access_revision` относятся к серверному расчёту. Jobs и услуги показывайте отдельно |
| Заказы и запись | `adminListOrders`, `adminGetOrder`, `adminGetAppointmentCalendar` и остальные операции из [ORDERS_APPOINTMENTS.md](ORDERS_APPOINTMENTS.md) | Используйте отдельные права чтения и действий. `road_eta_seconds=null` оставляйте неизвестным. Эскалация по делу сохраняет волю сторон. Бронь, свободный слот и недоступность ресурса отличаются |
| Каталог / публикация | `adminPreviewCategoryPublication` GET и `adminSetCategoryPublication` PUT | Показывайте блокеры, в том числе `NO_LAUNCHED_COVERAGE`. До публикации включите область с открытым городом через существующую доступность. После изменений перечитайте ETag. Контроль повторяется при PUT |
| Каталог / предложения | `adminGetCategoryProposalReview` GET, затем старый `adminTransitionCategoryProposal` POST | История, курсор, `available_actions` и безопасный blocker. Учитывайте назначение и конфликт интересов |
| Jobs / работодатели | `getAdminJobEmployer`, `listAdminJobEmployerModeration` | `jobs.vacancies.moderate` в регионе. Деталь открывается вне списка |
| Jobs / вакансии | `getAdminJobVacancy`, `listAdminJobVacancyRevisions`, `interveneAdminJobVacancy` | PAUSE/CLOSE с JSON-причиной, `jobs.vacancies.intervene` вместе с правом модерации, MFA, версия и ключ. Используйте серверные `available_interventions` |
| Jobs / отклики | `queryAdminJobApplications` с прежними фильтрами в query и целью в JSON, `readAdminJobApplicationResume`, `downloadAdminJobApplicationResumeFile` | Для CV дополнительно `jobs.applications.resume.read`; сервер берёт версию отклика и перепроверяет отзыв при каждом запросе. Существующий экспорт остаётся экспортом метаданных |
| Жалобы / очередь | `listAdminComplaints` и `getAdminComplaintActionState` | Параметр `assigned_to_me` полностью опускайте для всех доступных, отправляйте `true` для своих, `false` для прочих и неназначенных. Не переиспользуйте курсоры между режимами |
| Жалоба / назначение | `listAdminComplaintAssignmentCandidates`, прежний `actOnAdminComplaint` | Для кандидатской выдачи причина, назначение/право и MFA. Перед выполнением используйте текущую ETag объекта. Для ограниченного перехода сохраняется 403/404/409/412 |
| Жалоба / защищённые материалы | `readAdminComplaintWithReason`, `readAdminComplaintHistoryWithReason`, `readAdminComplaintEvidenceWithReason`, `readAdminComplaintEvidenceContentWithReason`, `readAdminComplaintStatements` | Текущий scope, назначение, свежая MFA, причина. Тексты объяснений дополнительно требуют `complaints.statements.read`, вложения — отдельного права доказательств. Старая история отдаёт nullable `statement` |
| Жалоба / меры | `listAdminComplaintRemedialVisits`, `previewAdminComplaintRestriction`, `readAdminRestrictionAppealWithReason` | Только согласованный визит; `safety_hold` — текущее состояние. Preview показывает предупреждение и доступные scoped последствия. Применение — прежняя отдельная команда |
| A5 / история | [G5_COMMERCIAL_HISTORY.md](G5_COMMERCIAL_HISTORY.md) | Подключите только документальные и диагностические read-сценарии. Статусы синтетических записей, подтверждённого состояния, внешней выплаты и намерения раздельны |
| A6 / наблюдаемость | `adminGetOperations` GET | `admin.operations.read`. Для ограниченной области возвращается scoped outbox без глобальной инфраструктуры. Метка heartbeat характеризует последнюю успешную работу. Глобальные адаптеры без пробы остаются `unknown`, dev/test — `test_only` |
| A6 / журнал | `adminListAuditEvents` GET, `adminPrepareAuditExport` POST, `adminDownloadAuditExport` POST | `admin.audit.read`. Для выгрузки также `admin.audit.export`, MFA, цель и UUID-ключ. Период списка ≤31 дней, CSV ≤7 дней и ≤500 строк, выдача ≤10 минут. По истечении/отзыву очистите ссылку, сформируйте новую при необходимости |

## Пример экспорта

`POST /api/v1/admin/audit/exports` с UUID в `Idempotency-Key` и JSON:

```json
{
  "domain": "complaints",
  "from_at": "2026-11-10T00:00:00Z",
  "before_at": "2026-11-11T00:00:00Z",
  "purpose": "INCIDENT_REVIEW",
  "reason": "Сверка журнала при проверке обращения"
}
```

Ответ `id, expires_at, row_count`. В течение десяти минут отправьте `POST /api/v1/admin/audit/exports/download` с `{"export_id":"<id>"}` и обычными заголовками сессии. Выдача возвращает `text/csv` на успехе.

## Локальная проверка и обновление клиента

1. Запустите PostgreSQL/PostGIS, Redis и Backend по [README](../../README.md). Для изолированных данных используйте текущие seed-команды, отдельные частные пути для файлов и тестовый TOTP. Установите реальные grants согласно операциям. Ручной OTP используется только в dev/test.
2. Замените файл источника схемы 0.10.0 на корневой 0.11.0 в отдельной рабочей копии Admin. Сгенерируйте TS штатной командой Admin `npm run api:generate`, затем `npm run api:check`, `npm run typecheck`, `npm test` и браузерные сценарии. Приводите preconditions и тексты UI к новому контракту только в frontend-ветке.
3. Для HTTP A2 подготовьте открытый регион с открытым городом, явную доступность категории и актуальный ETag. Проверяйте 409 без предпосылки, затем 200 после её настройки.
