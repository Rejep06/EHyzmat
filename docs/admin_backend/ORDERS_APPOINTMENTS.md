# G2 · Заказы и записи Admin

Все пути ниже начинаются с `/api/v1/admin/`. Используйте административную cookie-сессию. Если оператор открыл карточку под другой ревизией доступа, обновите права и начните загрузку списка с первой страницы. Храните `cursor` вместе с исходными фильтрами. Обычные списки выдают до 40 строк по умолчанию, максимальный `limit` равен 100.

## Центр заказов

| Экран | operationId | Путь и параметры |
| --- | --- | --- |
| Заказы Taxi, Delivery, Home Service | `adminListOrders` | GET `orders`, фильтры `workflow`, `region_id`, `category_id`, `status`, `updated_from` (включительно), `updated_to` (исключительно), `cursor`, `limit`. Сортировка `updated_at DESC, id DESC` |
| Карточка | `adminGetOrder` | GET `orders/{order_id}`. Состояние, назначение, статусные версии, последние 20 событий и 20 версий условий. Сохраните `ETag` для команды |
| Лента | `adminListOrderEvents` | GET `orders/{order_id}/events`. События содержат тип, время, версию сущности и заказа |
| Условия | `adminListOrderTerms` | GET `orders/{order_id}/terms`. Суммы в минимальных единицах TMT. Бытовые услуги отдельно возвращают `diagnostic_fee_minor` и `work_amount_minor`. Для доставки выделена `return_amount_minor` |
| Эскалация | `adminEscalateOrder` | POST `orders/{order_id}/escalate`, JSON `{case_id, reason}`. Идентификатор относится к уже открытому обращению по этому заказу |
| Контакты | `adminReadOrderContacts` | POST `orders/{order_id}/contacts`, JSON `{case_id, purpose, reason}` |
| Геопозиция | `adminReadOrderTracking` | POST `orders/{order_id}/tracking`, JSON `{case_id, purpose, reason}`. Одна последняя точка действующей поездки, до истечения срока хранения. `position` может быть `null` |

Для заказов требуется `orders.admin.read` на пару региона и категории. Команда эскалации дополнительно требует `orders.admin.escalate`, доступ к обращению, свежую MFA, CSRF, `If-Match` и UUID `Idempotency-Key`. Эскалация добавляет защищённую служебную запись и поднимает версию заказа. Статус, назначения, согласования и условия участников сохраняются. Повтор того же запроса с тем же ключом возвращает исходную квитанцию. Новая эскалация того же обращения возвращает 409. Для stale version используйте новый GET и разберите изменения перед повторным подтверждением. Конфликт интересов исключает обращение из административной области.

Контакты или GPS доступны текущему назначенному сотруднику по открытому обращению с правом `complaints.review`, свежей MFA, CSRF и дополнительным `orders.admin.contacts.read` или `orders.admin.tracking.read`. JSON-поле `purpose` принимает `CASE_REVIEW` или `SAFETY_REVIEW`, `reason` допускает Unicode и записывается в ограниченный аудит. Эти ответы помечены `no-store`. Список, базовая карточка и лента исключают контакты, маршруты, GPS, коды доставки, фотографии и частное содержимое событий. `road_eta_seconds=null` означает отсутствие рассчитанного дорожного ETA.

## Услуги по записи

| Экран | operationId | Путь и параметры |
| --- | --- | --- |
| Салоны и поставщики | `adminListAppointmentProviders`, `adminGetAppointmentProvider` | GET `appointment-providers`, GET `appointment-providers/{provider_id}` |
| Филиалы | `adminListAppointmentBranches` | GET `appointment-branches`, необязательный `provider_id` |
| Мастера и ресурсы | `adminListAppointmentResources` | GET `appointment-resources`, необязательные `branch_id`, `service_id` |
| Услуги | `adminListAppointmentServices` | GET `appointment-services`, необязательные `branch_id`, `service_id` |
| Записи | `adminListAppointments`, `adminGetAppointment` | GET `appointments`, GET `appointments/{booking_id}`. Список фильтруется также по `branch_id`, `service_id`, `resource_id`, `status`, временному окну `starts_at` и `ends_at` |
| Календарь | `adminGetAppointmentCalendar` | GET `appointment-calendar`, обязательны `branch_id`, `starts_at`, `ends_at`. `state=BOOKING` выдаёт реальные брони, `state=AVAILABLE` рассчитывает слоты для конкретных `service_id` и `resource_id` |
| История переноса | `adminListAppointmentRevisions` | GET `appointments/{booking_id}/revisions` |
| Перенос | `adminRescheduleAppointment` | POST `appointments/{booking_id}/reschedule`, JSON `{starts_at, ends_at, reason, resource_id?}`. Время изменения — UTC |
| Отмена | `adminCancelAppointment` | POST `appointments/{booking_id}/cancel`, JSON `{reason}` |

Чтение инвентаря и записей требует `appointments.admin.read`. Для календаря окно до 31 дня. В режиме `BOOKING` строки попадают в выборку при пересечении окна, у них есть `booking_id` и `booking_status`, включая исторические записи. В режиме `AVAILABLE` оба поля равны `null`. Открытые слоты рассчитываются по рабочему графику, условиям услуги, резервам и доступности мастера. Слот остаётся предложением до подтверждения бронирования.

Список ресурсов выводит мастеров с разрешением хотя бы на одну услугу в выбранной области. Филиалы и поставщики видимы при наличии связанной услуги в области. Фильтры `region_id`, `category_id` применяются к разрешённым парам до выборки. Контакты клиента и служебные основания исключены из календаря и административной карточки.

Отмена и перенос требуют отдельного права (`appointments.admin.cancel` или `appointments.admin.reschedule`), свежей MFA, CSRF, `If-Match` из карточки и UUID `Idempotency-Key`. Операции доступны для будущих записей в статусе `CONFIRMED`. Участники используют свои прежние API. Цена, длительность и буфер берутся из действовавшей версии условий. Перенос атомарно обновляет ресурсный резерв и добавляет историческую ревизию. Служебное основание сохраняется в закрытом аудите. При конфликте интервала обработайте 409 `SLOT_UNAVAILABLE` и обновите календарь. Сверка версии и повтор команды сохраняют семантику 412 и идемпотентной квитанции.
