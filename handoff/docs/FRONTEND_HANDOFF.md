# Подключение Admin Panel и Mobile Apps

Приоритет источников для разработки DTO и маршрутов. [OpenAPI 0.9.0](../contracts/openapi.yaml) описывает HTTP операции, схемы, security, preconditions и параметры. [Словарь](../contracts/vocabulary.json) содержит стабильные значения. [Журнал изменений](../contracts/CHANGELOG.md) помогает планировать обновление генерации клиента.

| Клиент | Стартовые запросы | Что подключать дальше |
| --- | --- | --- |
| Hyzmat | `GET /app-config?client_type=client`, OTP, `/me`, `/me/capabilities` | Территории, каталог, бытовые заявки, такси, доставка, запись и отдельная вкладка вакансий |
| Hyzmat Pro | `GET /app-config?client_type=executor`, OTP, `/me`, `/me/capabilities` | `/executor/me`, личность и допуски, доступность, приглашения, запись и задачи исполнителя. Название приложения само по себе прав Pro не даёт |
| Admin Panel | `GET /app-config?client_type=admin`, `/admin/auth/csrf`, `/admin/auth/login`, `/admin/auth/me` | Очереди каталога и проверок, территорий, вакансий, жалоб, ограничений, апелляций, отзывов и закрытые финансовые операции по grants |

Все маршруты в этой таблице используют `/api/v1`.

| Домен | Опорный HTTP-путь | Последовательность |
| --- | --- | --- |
| HOME_SERVICE | `/orders`, `/orders/{order_id}` | Создать черновик → publish → accept → команды выполнения → подтверждение/проблема. Новую версию цены подтверждают требуемые стороны |
| TAXI | `/orders`, `/executor/me/taxi-tracking/points`, `/taxi-orders/{order_id}/tracking` | Точки, тип заказа TAXI, приглашение/торг, поездка. ETA дорожного маршрута nullable. GPS выдаётся в действующем назначении |
| DELIVERY | `/orders`, `/categories/{category_id}/delivery-policy`, `/delivery-orders/{order_id}/*` | Условия посылки → назначение → доказательство получения → перевозка → вручение либо независимый возврат |
| APPOINTMENT | `/appointment-services`, `/appointment-availability`, `/appointments` | Каталог → доступная ревизия услуги и слот → подтвердить запись → перенос/отмена/визит |
| JOBS | `/jobs/vacancies`, `/jobs/resumes/me`, `/jobs/vacancies/{vacancy_id}/applications` | Отдельные профили, модерация, отклик с ревизией CV и отдельный чат. Заявки и статусы Jobs не попадают в заказы |
| Связь | `/conversations`, `/calls`, `/notifications` | REST-снимок и авторизованная подписка. [События и звонки](REALTIME_AND_CALLS.md) |
| Обратная связь | `/complaints`, `/complaints/{complaint_id}/appeal`, `/appeals/restrictions`, `/reviews` | Причины и разрешения на объекте. Просмотр материалов дела требует отдельных прав |
| Тарифы и защита | `/plans`, `/subscriptions/overview`, `/orders/{order_id}/coverage` | Показывать фактические доступность и статус. Коммерческие действия отключены по умолчанию |

Генерируйте DTO для отдельного API-пакета, проверяйте JSON fixtures и поддерживайте неизвестные новые значения enum. Снимок заказов и `available_actions` зависят от роли и состояния. Интеграционные тесты UI используют ограниченный тестовый сервер и [синтетические данные](TEST_DATA.md).
