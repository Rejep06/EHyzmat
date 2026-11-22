# Hyzmat Stage12 — server deployment candidate

Start with **[START_HERE_RU.md](START_HERE_RU.md)** and **[server guide](docs/stage12/SERVER_GUIDE_RU.md)**.

This release adds self-hosted raster maps/address search, an audited manual-SMS operator queue, optional HTTP payment bridge (disabled), and admin usability improvements. It is not a claim of completed production acceptance. See [validation](docs/stage12/VALIDATION_RU.md) and [tests](docs/stage12/TESTING_RU.md).

The following Stage11/backend documentation is retained for history. Stage12 deployment and upgrade instructions take precedence.

---

# Stage 11 candidate

Start with **START_HERE_RU.md**. Stage 11 adds mandatory production taxi quotes, a new migration, city tariffs, private-volume integration and an additive checkout contract. Full-stack production acceptance remains NOT_RUN. The original architecture documentation below is retained for reference.

> **Stage 10 candidate:** текущие изменения и ограничения — [START_HERE_RU.md](START_HERE_RU.md).
> Документация Stage 9 ниже сохранена как исходная история; её PASS/GO не относятся автоматически к этому кандидату.

# Hyzmat Backend

Актуальный административный контракт — 0.11.0. [Handoff Admin A1–A6](docs/admin_backend/API_ADMIN_HANDOFF.md) · [Результаты проверок](docs/admin_backend/TEST_RESULTS.md) · [Матрица 25 запросов](docs/admin_backend/API_GAP_MATRIX.md).

Hyzmat Backend по ТЗ 1.1. API охватывает аккаунты, каталог, проверку исполнителей, бытовые заказы, такси, доставку, запись на услуги и вакансии. Для участников доступны отзывы, жалобы, апелляции и защищённая сигнализация аудиозвонков через настроенный TURN. Доступные операции описаны в [OpenAPI 3.1](contracts/openapi.yaml).

Бесплатный режим включён по умолчанию. Этап 8 добавляет учёт прав, подготовку тарифов и финансовой политики, подтверждение страховых документов и расчёт вознаграждений по утверждённым правилам. Для сценариев разработки предусмотрены отдельно включаемые тестовые адаптеры платежей и страхования. [Эксплуатация](docs/OPERATIONS.md).

Этап 9 добавляет сохранение описания карты, ручной тестовый OTP и проверку закрытых файлов через ClamAV. Для интеграции Admin и Mobile используйте [описание новых операций](docs/STAGE9_FRONTEND_DELTA.md). [Готовность к выпуску](docs/PRODUCTION_READINESS.md) · [Новые проверки](docs/TEST_EVIDENCE.md).

## Локальный запуск

Требуется Docker Compose v2. Образ PostGIS закреплён для amd64. На ARM нужен Docker Desktop или другое окружение с эмуляцией linux/amd64.

```bash
cp infra/.env.example infra/.env
```

Заполните `HYZMAT_SECRET_KEY` и `HYZMAT_DB_PASSWORD` в `infra/.env` двумя независимыми случайными значениями. Например, запустите `openssl rand -hex 32` дважды. После этого выполните:

```bash
docker compose --env-file infra/.env -f infra/compose.yaml up --build --wait
curl -fsS -i http://127.0.0.1:8000/health/live
curl -fsS -i http://127.0.0.1:8000/health/ready
curl -fsS http://127.0.0.1:8000/api/v1/app-config
```

Compose ждёт PostgreSQL и Redis, запускает миграции, API на loopback и обработчик событий и сроков заказов. Обе проверки возвращают `200 {"status":"ok"}` после успешного запуска. `/health/live` проверяет ответ процесса. `/health/ready` проверяет обязательные миграции, PostGIS, `btree_gist` и доступ к Redis. Ошибка готовности возвращает `503` со стабильным кодом `SERVICE_UNAVAILABLE`.

```bash
docker compose --env-file infra/.env -f infra/compose.yaml down
```

## Тестовый SMS и KYC

Для локального входа выставьте `HYZMAT_SMS_BACKEND=file` в `infra/.env` и пересоздайте сервис. После `POST /api/v1/auth/otp/request` с заголовком `Idempotency-Key` найдите тестовое сообщение по UUID challenge в закрытой папке контейнера `/var/lib/hyzmat/sms`. Код передаётся в `POST /api/v1/auth/otp/verify` с тем же `device_id`. Контракт содержит точные DTO. Удаляйте просроченные локальные сообщения после отладки.

Для проверки ручного KYC включите `HYZMAT_KYC_LOCAL_STORAGE=true` только в локальном окружении и используйте синтетические изображения JPEG/PNG. Тестовые файлы пишутся в закрытое хранилище `/var/lib/hyzmat/kyc`. Продакшен отклоняет запуск с любым из этих локальных режимов.

Для локального прогона коммуникаций, дел и апелляций используйте [порядок эксплуатации](docs/OPERATIONS.md). Конфигурация сообщает доступность TURN и тестовых транспортов. Клиенты используют [контракт событий](contracts/events.json) и отдельный [контракт сигнализации звонков](contracts/call-signals.json).

Для первичной настройки администратора используйте доверенный интерактивный терминал.

```bash
docker compose --env-file infra/.env -f infra/compose.yaml exec api \
  python manage.py configure_admin_access bootstrap
```

Команда запрашивает номер, пароль, причину и подтверждение TOTP. Административный API требует HTTPS того же origin. [Операционный порядок входа и восстановления](docs/OPERATIONS.md).

Черновой каталог для разработки создаётся повторяемой командой:

```bash
docker compose --env-file infra/.env -f infra/compose.yaml exec api \
  python manage.py seed_dev_catalog
```

Seed создаёт черновые территории и категории без геометрии и рабочих адресов. Туркменские подписи в seed требуют проверки носителем. Для появления категории в публичном API нужны подтверждённая открытая территория, публикация и реализованный сценарий заказа.

## Бытовые заказы и события

`/api/v1/app-config` перечисляет `APPOINTMENT`, `DELIVERY`, `HOME_SERVICE` и `TAXI`. Для сквозной проверки используйте опубликованную категорию в открытой территории и исполнителя с подтверждённой личностью и одобренной услугой. Версия заказа возвращается в ETag. Команды изменения принимают `If-Match` и `Idempotency-Key`.

Чат открывается для участников назначения. Уведомления доступны через `GET /api/v1/notifications` и `/ws/v1/events`. Оба транспорта используют bearer-токен. При переподключении клиент передаёт UUID последнего обработанного события в `after`. [Формат событий](contracts/events.json).

Для локальных синтетических фото включите `HYZMAT_COMMUNICATIONS_LOCAL_STORAGE=true`. В dev/test принимаются закрытые JPEG/PNG. Production принимает запросы без фото и ждёт подключения защищённого хранилища со сканером для загрузок.

## Такси

`POST /api/v1/orders` принимает `workflow=TAXI`, точки `detail.pickup` и `detail.dropoff`, число пассажиров и багажа, комментарий и предложенную пассажиром сумму в `terms.amount_minor`. Точка допускает координаты или ручной адрес/ориентир. Быстрый поиск использует `FIRST_AVAILABLE`, торг — `BIDDING`, выбор конкретного водителя — `DIRECT` при разрешённом режиме категории. Отсутствие кандидатов отражается в состоянии поиска. Пассажир явно запускает новый раунд или переключает режим.

Для допуска такси нужны обязательное подтверждение автомобиля в политике категории, проверенная личность, одобренная услуга с собственным автомобилем и его вместимостью. Созданный ранее автомобиль с неизвестной вместимостью дополняется владельцем через `PUT /api/v1/executor/me/vehicles/{vehicle_id}/capacity`. После заполнения изменение вместимости требует нового допуска автомобиля.

Водитель отправляет точки с явным согласием через `POST /api/v1/executor/me/taxi-tracking/points`. Подбор учитывает свежую точку конкретной доступной услуги, вместимость, общую занятость, расстояние по прямой и ротацию приглашений. При торге водитель указывает сумму и собственную оценку подачи в `/orders/{order_id}/offers`, а пассажир выбирает предложение через `/select-offer`. Истёкшее предложение теряет силу.

Запланированный заказ начинает поиск по умолчанию за 15 минут до `scheduled_at`. Состояние заказа содержит `dispatch_at` до запуска поиска. Назначение выполняется только при актуальном допуске и доступности водителя. Указанное время заказа сохраняется отдельно от момента начала поиска.

После назначения пассажиру раскрываются снимки водителя и автомобиля и приватный `GET /api/v1/taxi-orders/{order_id}/tracking`. Изменение маршрута или цены создаёт версию соглашения с подтверждением сторон. Поездка проходит выезд, прибытие, начало и завершение. Досрочное завершение хранит причину и отдельную заявленную сумму.

Настройки срока жизни GPS и поиск по расписанию описаны в [эксплуатации](docs/OPERATIONS.md). Дорожное ETA остаётся `null` до подключения маршрутизации. Реальная работа мобильного GPS в фоне требует проверки приложений на устройствах.

## Курьерская доставка

Перед публикацией категории уполномоченный сотрудник создаёт и утверждает версию правил отправлений через административный API. Правила задают допустимые и запрещённые виды содержимого, пределы веса, габаритов и объявленной стоимости. Синтетическая политика `development_only` действует в dev/test. Для production требуется политика с фактическим основанием. Публичные условия доступны через `GET /api/v1/categories/{category_id}/delivery-policy`.

`POST /api/v1/orders` с `workflow=DELIVERY` принимает данные отправителя, получателя, двух точек, посылки и прямой оплаты работы курьера. Сценарий рассчитан на одну посылку. Отправитель подтверждает, что сообщил получателю об использовании его контакта. До назначения курьер видит приблизительные точки и параметры груза. Полные данные доступны во время собственного назначения.

После прибытия курьер подтверждает получение груза. После перевозки — вручение или согласованный возврат. Отправитель получает одноразовый код и передаёт его соответствующей стороне, которая сообщает код при фактической передаче. Для вручения получателю достаточно кода. Аккаунт ему не требуется. Отсутствие кода оформляется запросом альтернативного подтверждения с основанием и свидетельством. Отправитель отдельно рассматривает его.

После получения груза для нового адреса, получателя или стоимости используется версия соглашения с подтверждениями сторон. При недоступности получателя записываются попытки связи и ожидание. Курьер может предложить возврат и его стоимость. Вручение и возврат имеют отдельные итоги и события. Повреждение или утрата записываются отдельным инцидентом. [Маршруты и правила работы](docs/API_DESIGN.md).

## Запись на услуги

В Hyzmat Pro владелец создаёт поставщика, филиал, сотрудников и услуги через `/api/v1/executor/me/appointment-*`. У каждой услуги есть цена, длительность, буфер и список допущенных ресурсов. График ресурса включает рабочие интервалы по дням недели и исключения на даты. Опубликованная категория и действующие допуски владельца и связанного мастера проверяются в публичном каталоге.

Клиент читает услуги и свободное время через `/api/v1/appointment-services` и `/api/v1/appointment-availability`. Для `POST /api/v1/appointments` нужны услуга, версия её условий и интервал UTC. Можно указать сотрудника или разрешить серверу выбрать доступного. Сумма относится к прямому расчёту у поставщика. После записи доступны перенос, отмена, регистрация прибытия, начало, завершение и отметка неявки.

При переносе прежняя ревизия остаётся в истории. Цена, длительность и буфер берутся из подтверждённых условий. Если новый слот занят, API возвращает `SLOT_UNAVAILABLE` с актуальными альтернативами. График, конфликтующий с подтверждённым визитом, требует переноса или отмены через команды записи. [Описание API](docs/API_DESIGN.md).

## Вакансии и отклики

Работодатель создаёт профиль через `/api/v1/jobs/employers`, заполняет территорию и подаёт его на проверку. После подтверждения он создаёт вакансию и направляет её на ручную модерацию. Только действующие опубликованные вакансии доступны в `/api/v1/jobs/vacancies`. Существенное редактирование сохраняет ревизию и требует нового решения. При паузе, закрытии или истечении срока история откликов остаётся доступной участникам.

Любой действующий мобильный аккаунт может создать закрытое резюме через `/api/v1/jobs/resumes/me` и подать отклик. Отклик фиксирует ревизии резюме и вакансии, ведёт историю статусов и открывает отдельный чат. Работодатель получает CV в области отклика, при отзыве доступ к резюме прекращается. События доставляются в общий inbox и WebSocket с проверкой области вакансии или переписки.

Размещение вакансий и отклики бесплатны. Экспорт откликов доступен уполномоченному сотруднику с действующей областью и свежей MFA. В dev/test можно явно включить загрузку синтетического текстового CV через `HYZMAT_JOBS_CV_LOCAL_STORAGE=true`. Реальная загрузка файлов требует закрытого хранилища и сканера. Текстовое резюме и отклики доступны с выключенным файловым адаптером. [Порядок работы](docs/OPERATIONS.md).

## Проверки из рабочей копии

Используются Python 3.12.14, uv 0.13.5, GDAL 3.9 или новее, GEOS и PROJ. Для полного набора тестов нужен доступный с хоста PostgreSQL 17 с PostGIS и `btree_gist` в установке сервера, и Redis. У локальной тестовой роли PostgreSQL должны быть права создать временную тестовую БД и установить нужные расширения в неё. Сервисам Compose для разработки внешние порты БД и Redis не назначены. CI запускает отдельные одноразовые сервисы.

Установите `HYZMAT_ENV=test` и передайте параметры своих тестовых сервисов через переменные окружения. Django читает `HYZMAT_DB_NAME`, `HYZMAT_DB_USER`, `HYZMAT_DB_PASSWORD`, `HYZMAT_DB_HOST`, `HYZMAT_DB_PORT` и `HYZMAT_REDIS_URL`. По умолчанию используются БД и роль `hyzmat`, адрес БД `127.0.0.1:5432` и Redis `redis://127.0.0.1:6379/0`.

```bash
cd backend
uv sync --locked
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync python manage.py check
uv run --no-sync python manage.py migrate --noinput
uv run --no-sync python manage.py makemigrations --check --dry-run
uv run --no-sync python manage.py export_openapi --check
uv run --no-sync python manage.py test
```

Из `backend/` запустите API и обработчик в отдельных терминалах с одинаковым окружением:

```bash
uv run --no-sync uvicorn hyzmat.asgi:application --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers --ws websockets-sansio --ws-max-size 16384
uv run --no-sync python manage.py run_order_worker
```

## Зависимости и контракты

Версии Python-пакетов закреплены в [uv.lock](backend/uv.lock). Python 3.12 входит в матрицу Django 5.2 LTS, PostgreSQL 17 — в поддерживаемый диапазон Django PostgreSQL, а DRF и генератор OpenAPI совместимы с этим Django.

- [Поддерживаемая ветка Django 5.2 LTS и текущий патч](https://www.djangoproject.com/download/)
- [Поддерживаемые версии Python и PostgreSQL в Django 5.2](https://docs.djangoproject.com/en/5.2/releases/5.2/)
- [Требования Django к PostgreSQL и psycopg](https://docs.djangoproject.com/en/5.2/ref/databases/#postgresql-notes)
- [Нативные библиотеки GeoDjango](https://docs.djangoproject.com/en/5.2/ref/contrib/gis/install/geolibs/)
- [Релизы Django REST Framework](https://www.django-rest-framework.org/community/release-notes/)
- [Матрица совместимости drf-spectacular](https://drf-spectacular.readthedocs.io/en/stable/readme.html)
- [Django Channels](https://channels.readthedocs.io/en/stable/) и [WebSocket в Uvicorn](https://uvicorn.dev/concepts/websockets/)

Версии контейнеров закреплены в [Compose](infra/compose.yaml) и [Dockerfile](infra/backend.Dockerfile). Начиная с этапа 1, GeoDjango использует нативный драйвер PostGIS. Тесты проверяют запись и чтение геометрии SRID 4326 и пространственные запросы. Python-зависимости включают phonenumbers для E.164, PyOTP для TOTP и Pillow для ограниченного локального режима KYC.

Backend публикует [OpenAPI 3.1](contracts/openapi.yaml) из кода. После изменения HTTP DTO запустите `uv run --no-sync python manage.py export_openapi` из `backend/`, проверьте diff и обновите [журнал контрактов](contracts/CHANGELOG.md). Схема событий и проектные DTO описаны отдельно.

## Документация

- [Архитектура](docs/ARCHITECTURE.md), [ERD](docs/ERD.md), [матрица прав](docs/PERMISSIONS.md) и [ADR](docs/DECISIONS.md)
- [Проект API](docs/API_DESIGN.md), [карта требований](docs/REQUIREMENTS.md) и [журнал этапов](docs/PROGRESS.md)
- [Эксплуатация](docs/OPERATIONS.md), [открытые вопросы](docs/OPEN_QUESTIONS.md) и [внешние зависимости](docs/INTEGRATION_GAPS.md)
