# Развёртывание и приёмка

**Stage 11:** сначала выполните `PRODUCTION_STEPS_RU.md`. Команды ниже — базовая инструкция Stage 10; для Stage 11 используйте `bash infra/production/dc.sh` (он добавляет private-files overlay), новую миграцию и расширенные launch gates.

## 0. Не использовать development Compose как production

`infra/compose.yaml` остаётся средой разработки с синтетическими возможностями. Новый кандидат находится в `infra/production/`. Сначала выделенный staging без реальных персональных данных. Это single-host topology, не HA и не готовый managed-hosting сервис.

Перед сборкой: все тесты, линтеры/format, schema checks, сканирование зависимостей/образов. Сохранить lockfiles и версии. Новый Python-код не подтверждён полным Django-прогоном в среде подготовки архива.

## 1. Подготовить инфраструктуру

Нужны Docker с Compose plugin, сервер/домен с проверенной доступностью из целевых сетей, TLS, защищённая выдача секретов, storage, резервная площадка, администратор с SSH и аварийный план. Для host scripts — Bash, curl, Python 3.11+, openssl и age. Для backend image — Python 3.12.14 **slim-trixie** и закреплённый uv; Dockerfile устанавливает native GDAL/GEOS/PROJ. Для admin build — Node 22.13+ или 24+, nginx image с envsubst, UID/GID 101 и стандартным mime.types. Проверить совместимость выбранных конкретных digest.

Не смешивать в одном Docker host непроверенные контейнеры с этой доверенной сетью. Проверить, что `172.29.88.0/24` не конфликтует с сетью хоста; при изменении одновременно исправить IP web и `HYZMAT_TRUSTED_PROXY_CIDRS`. Нельзя делать `0.0.0.0/0` доверенным прокси. API не публикуется напрямую; nginx принимает внешний трафик и заменяет заголовки.

## 2. Секреты и конфигурация

```bash
cp infra/production/.env.example infra/production/.env
chmod 600 infra/production/.env
```

Заполнить реальные значения. Каждый из SECRET_KEY, ADMIN_MFA_KEY, DB_BOOTSTRAP_PASSWORD, DB_OWNER_PASSWORD, DB_APP_PASSWORD, REDIS_PASSWORD генерировать независимо: `openssl rand -hex 32`. Не печатать содержимое `.env`, не коммитить, не пересылать логи `docker compose config` с секретами. Вся `.env` не прокидывается в API; только явный allowlist runtime-настроек. Изменение переменных в уже созданной БД **не меняет** пароли её ролей — ротация отдельно.

Указать digest-pinned PYTHON/UV/POSTGIS/REDIS/OSRM/NODE/NGINX images после сканирования. Для PostgreSQL нужен major 17 и подходящий PostGIS. Build tags BACKEND_IMAGE/ADMIN_IMAGE использовать для кандидата; при продвижении сохранить/использовать digest собранного артефакта. Нельзя собирать разные образы под одним «готовым» release tag.

TLS-каталог: `fullchain.pem`, `privkey.pem`, доступный UID 101 на чтение, не на запись и не открытый всем. Автопродление сертификата этим Compose **не автоматизировано**; владелец должен настроить renew, reload nginx и alert срока. Если используется дополнительный CDN/LB, текущая single-ingress trust-модель требует отдельной настройки и проверки, а не слепого добавления X-Forwarded-For.

Настроить граф и подложку по `GEO_TURKMENISTAN_RU.md`, реальный SMS по `SMS_GATEWAY_RU.md`. Остальные внешние функции остаются disabled до приёмки. Ни synthetic-флаги, ни local private storage не включать как обход.

## 3. Проверки и запуск стенда

Из корня после заполнения конфигурации и файлов:

```bash
python3 infra/production/preflight.py

docker compose --env-file infra/production/.env   -f infra/production/compose.yaml --profile maps config --quiet

docker compose --env-file infra/production/.env   -f infra/production/compose.yaml --profile maps build --pull

docker compose --env-file infra/production/.env   -f infra/production/compose.yaml --profile maps up -d --wait
```

`maps` включать только при готовом читаемом PNG MBTiles. Без подложки можно проверять маршрут через координаты, но это не полная карта. Nominatim не разворачивается этим Compose: нужен отдельный частный или договорной endpoint.

`migrate` использует `hyzmat_owner`; API/worker — `hyzmat_app` без DDL/superuser. Init-script предназначен для нового volume. Для существующей БД сначала backup + отдельный restore, затем проверка ownership/grants всех таблиц/последовательностей и будущих default privileges. **Никогда не удалять production volume для «исправления» миграций.**

После старта, применяя те же compose flags:

```bash
docker compose --env-file infra/production/.env -f infra/production/compose.yaml exec api   python manage.py check --deploy

docker compose --env-file infra/production/.env -f infra/production/compose.yaml exec api   python manage.py seed_launch_cities

docker compose --env-file infra/production/.env -f infra/production/compose.yaml exec api   python manage.py configure_admin_access bootstrap
```

Bootstrap выполняется интерактивно в доверенном TTY без записи URI/TOTP/пароля в журналы. Если владелец уже есть, bootstrap откажет; не обходить проверку. Не использовать `-T` для этой команды.

Проверить `/health/live`, `/health/ready`, админский вход/MFA/CSRF/logout/revocation, WebSocket upgrade и восстановление после перезапуска API. Проверить, что не возникает HTTPS redirect loop, cookie имеет ожидаемые Secure/HttpOnly/SameSite, spoofed forwarding headers от внешнего клиента не меняют client IP/scheme.

## 4. Города и зоны обслуживания

`seed_launch_cities` создаёт или сохраняет черновики Ашхабада и Туркменабата; не публикует. Реальные источники и утверждённые GeoJSON-полигоны не выдуманы. Для проверенного файла, на узле с manage.py и разрешённым доступом к БД:

```bash
python manage.py import_service_area /path/to/reviewed.geojson   --city ashgabat --code pilot-zone --name-ru 'Пилотная зона'   --name-tk 'Synag zolagy' --source 'Реальная ссылка/номер утверждённого материала'
```

По умолчанию validation-only. `--apply` создаёт новую **неактивную** зону. Повтор кода не перезаписывает объект. В контейнере файл должен быть отдельно смонтирован read-only; команда не скачивает документы. Через админку проверить геометрию/источник, опубликовать region/city и активировать нужные зоны и категории согласно существующим правам/версиям. То же для `turkmenabat`. Владелец отвечает за достоверность границ.

Потом:

```bash
python manage.py production_readiness --require-routing --require-launched-cities
python manage.py check_geo /path/to/reviewed-route-cases.json
```

Эти команды выполняются в **той же конфигурации**, что production candidate, с доступом к БД/Redis/OSRM. Даже если все configuration checks зелёные, JSON отчёт оставляет `external_acceptance=NOT_RUN`: его нельзя выдавать за автоматическое разрешение на запуск.

## 5. Полный CI / regression

На отдельной тестовой БД и Redis, Python 3.12.14, native GeoDjango libraries:

```bash
cd backend
uv sync --locked
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync python manage.py check --fail-level WARNING
uv run --no-sync python manage.py migrate --noinput
uv run --no-sync python manage.py makemigrations --check --dry-run
uv run --no-sync python manage.py export_openapi --check
uv run --no-sync python manage.py test
```

Существующий `.github/workflows/backend.yml` сохранён. Новые Django-тесты попадут в стандартное обнаружение. Полный lint/format здесь не был выполнен; все выявленные CI замечания должны быть устранены перед promotion.

```bash
cd admin
npm ci
npm run geo:check
npm run api:check
npm run typecheck
npm run lint
npm test
npm run build
npm run test:e2e
```

Для e2e подготовить согласно исходному `admin/README.md` отдельный backend fixture/HTTPS и браузеры. Не запускать тестовые записи на реальных данных. Дополнительно вручную проверить новый экран карты: плохие координаты, NoRoute/503/429, отсутствие тайлов, смена A/B во время запроса, смена scope, запрет разрешений, истечение сессии, русский/туркменский текст, мобильный размер экрана. Vite development не является production web server; runtime map proxy предусмотрен в nginx.

## 6. Backup, восстановление, наблюдаемость

`infra/production/backup.sh` делает PG custom dump, шифрует через age на публичный ключ, атомарно публикует файл и SHA256. `AGE_RECIPIENT` и `BACKUP_DIR` задаются отдельно. Private key хранить на отдельной восстановительной площадке. Скрипт не является расписанием, offsite copy или доказательством restore; эти части должен настроить оператор.

Отдельно резервировать секреты защищённым способом, объекты приватного storage, конфигурацию, данные/версии графа и подложки. Для restore использовать **изолированную** БД: проверить хеш, расшифровать, восстановить с правильным owner, проверить migration state, права runtime роли, бизнес-инварианты, health/worker, admin access и аудит. Не восстанавливать непроверенный dump поверх live. Измерить фактические RPO/RTO и утвердить их с владельцем.

Нужны алерты: HTTP 5xx/latency, DB connection/storage, Redis memory/evictions, heartbeat worker/возраст jobs, ошибки SMS/остаток баланса, circuit breaker/доля NoRoute и snap-distance, доступность тайлов, возраст графа, сертификат, возраст offsite backup/restore drill. Готовая интеграция Prometheus/Grafana/дежурного канала **не добавлена**. Логи координат/адресов/OTP/Authorization и query tokens не включать; nginx request logs и OSRM logs отключены, ошибки адаптеров обезличены. Наблюдаемость строить по агрегатам и correlation ID, а не по сырому GPS.

## 7. Откат

Хранить предыдущие immutable app images, старый graph directory и dataset version, подложку и запись конфигурации. В Stage 11 есть новая миграция `taxi.0003_pricing_quotes`: тарифы, одноразовые расчёты, snapshot цены и PostgreSQL guards. Сначала репетиция на копии БД. Не выполнять reverse/drop этих таблиц после появления реальных заказов. Откат приложения планировать отдельно, без потери согласованных цен. При регрессии маршрутов одновременно вернуть image/graph/version; нельзя откатить только файл PBF под работающим процессом. При проблеме нового geo-функционала отключить routing/template безопасной конфигурацией; старые бизнес-функции всё равно должны пройти smoke. Откат приложения не является откатом совершённых финансовых/операционных действий.

Первичный ориентир по настройкам Django: https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/ . Его checklist — необходимая проверка, а не гарантия готовности всего продукта.
