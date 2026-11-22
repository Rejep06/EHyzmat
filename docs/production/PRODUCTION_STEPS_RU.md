# Как довести Stage 11 до запуска — по шагам

**Ответ на главный вопрос:** нет, недостаточно загрузить геоданные. Нужны также успешный полный CI, тарифы, согласованные зоны, реальные SMS, приложения, фоновая доставка, защищённые документы, резервирование и эксплуатационная приёмка.

Этот архив — изменённый кандидат на стенд. Здесь нет доступа к вашему серверу/домену, SMS-договору, push-аккаунтам, реальным поездкам и исходникам мобильных приложений. Эти действия не отмечены как выполненные. Single-host Compose — пилотная инфраструктура, не кластер высокой доступности.

## 1. Сначала проверить и собрать исходники, отдельно от реальных пользователей

Распаковать архив. Использовать закреплённый Python 3.12.14 и Node, указанный в `admin/package.json`; не менять версии и lockfiles ради прохода проверок. Нужны native GeoDjango libraries, тестовые PostgreSQL/PostGIS и Redis. Исходный `.github/workflows/backend.yml` содержит окружение CI; дополнительно есть `.github/workflows/stage11-offline.yml`.

В тестовой среде с `HYZMAT_ENV=test` и отдельной БД:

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
uv run --no-sync python manage.py run_order_worker --once
cd ../admin
npm ci
npm run api:check
npm run geo:check
npm run typecheck
npm run lint
npm run test
npm run build
npm run test:e2e
cd ..
python contracts/tools/build_checkout.py --check
bash checks/production/validate_offline.sh
```

Для e2e нужны fixture backend и браузеры согласно `admin/README.md`. Не направлять их в production. Все команды обязаны завершиться успешно; если есть ошибки линтера, типов, миграций или бизнес-тестов — исправить на ветке кандидата и повторить, не отключать правила. В среде подготовки доступен только автономный набор, полный CI **NOT_RUN**. Новый PostGIS suite: `backend/hyzmat/taxi/tests/test_checkout.py` (19 сценариев).

Сохранить логи, версии lockfiles, результаты сканирования зависимостей/контейнеров и digest итоговых backend/admin images. Закреплённая версия сама по себе не доказывает отсутствие уязвимостей. Проверить admin RBAC, чужие order/quote IDs, CSRF, MFA, rate limits, race принятия двумя водителями, восстановление сети и rollback.

## 2. Подготовить сервер, DNS, TLS и секреты

Выделить staging, доступный с ваших реальных сетей; затем отдельное production окружение. Установить Docker с Compose plugin, Bash, Python 3.11+, curl, openssl и age. Нужны память/CPU для БД, OSRM и ClamAV; окончательный размер выбрать по нагрузочному тесту. ClamAV отдельно требователен к памяти — не размещать весь стек на минимальном малопамятном VPS без измерений.

DNS вашего домена направить на сервер. Разрешить снаружи только 80/443 и административный доступ по вашей политике. Не открывать БД, Redis, OSRM или ClamAV в интернет. Проверить доступ из Ашхабада и Туркменабата, а не только из дата-центра. Настроить TLS fullchain/privkey и автоматическое продление с reload nginx и alert срока.

```bash
cp infra/production/.env.example infra/production/.env
chmod 600 infra/production/.env
openssl rand -hex 32  # запускать отдельно для КАЖДОГО секрета
```

Заполнить `.env`: домен, allowed hosts с `127.0.0.1` для health probe; независимые SECRET_KEY, ADMIN_MFA_KEY, три пароля БД, Redis; реальные SMS параметры; reviewed digest-pinned PYTHON/UV/POSTGIS/REDIS/OSRM/NODE/NGINX/CLAMAV images; release tags backend/admin. Не копировать тестовые пароли. Не коммитить `.env`, не публиковать `docker compose config` с подставленными секретами. Убедиться, что сеть `172.29.88.0/24` не конфликтует с хостом.

## 3. Подготовить дороги Туркменистана

Граф строится из country extract, а не из прямой линии между точками:

```bash
export OSRM_IMAGE='APPROVED_IMAGE@sha256:REAL_DIGEST'
export DATASET_VERSION='tm-20261117-reviewed1'  # уникальное имя вашей сборки
export OUTPUT_ROOT='/srv/hyzmat/graphs'
bash infra/geo/build-graph.sh
```

Заменить image/digest на действительно выбранный и проверенный образ. Скрипт сам скачивает PBF Geofabrik по HTTPS, выполняет extract/partition/customize, сохраняет SHA256 и manifest. При собственном проверенном файле можно задать `LOCAL_PBF=/absolute/path/turkmenistan.osm.pbf`. Граф этой сборки в архив не вложен. В `.env` указать ту же версию, тот же digest OSRM и точную папку нового графа:

```
HYZMAT_ROUTING_BACKEND=osrm
HYZMAT_ROUTING_DATASET_VERSION=tm-20261117-reviewed1
HYZMAT_OSRM_DATA_DIR=/srv/hyzmat/graphs/tm-20261117-reviewed1
```

Проверить по реальным маршрутам в обоих городах: односторонние улицы, развороты, дворы, закрытые проезды, мосты, подъезды к вокзалу/аэропорту, окраины. Собрать не выдуманные, а измеренные диапазоны расстояний; после запуска стенда выполнить `check_geo` по ним. Нет пробок или подтверждённых актуальных перекрытий. Не обещать точное ETA из статического OSM-графа.

## 4. Подготовить изображение карты

OSRM-граф не содержит готовой картинки. Используется **растровый PNG MBTiles**, не vector PBF MBTiles. Не скачивать массово публичные OSM тайлы.

Вариант без публичного tile сервера:

1. Получить локальные векторные данные Geofabrik для Туркменистана (например, GeoPackage с той же страницы выгрузки). Сохранить источник/дату/лицензию.
2. В QGIS открыть локальные слои дорог, воды, зданий, населённых пунктов; настроить стиль и подписи. Проверить отображение обоих городов. **Не включать публичную XYZ-подложку как источник экспорта.**
3. В Processing Toolbox выбрать **Generate XYZ tiles (MBTiles)**. Формат PNG. Экспортировать обзор страны, например zoom 5–10, в `overview.mbtiles`. Отдельно фактическую пилотную территорию Ашхабада и Туркменабата на zoom 11–17 (при необходимости 18), в два файла. Диапазоны здесь — ориентир объёма; проверить размеры/читаемость и покрытие используемых масштабов приложения.
4. Объединить совместимые результаты; инструмент отвергает несовпадающие дубликаты, а не молча меняет стиль:

```bash
python infra/geo/merge_png_mbtiles.py --output /srv/hyzmat/maps/tm-pilot.mbtiles \
  /path/overview.mbtiles /path/ashgabat.mbtiles /path/turkmenabat.mbtiles
```

5. Дать read-only доступ UID 65532, не право записи. Указать:

```
HYZMAT_MBTILES_FILE=/srv/hyzmat/maps/tm-pilot.mbtiles
HYZMAT_MAP_TILE_URL_TEMPLATE=/maps/tiles/{z}/{x}/{y}.png
```

При проверке реально просмотреть карту на всех рабочих zoom, подписи и адреса; не ограничиваться существованием файла. Сохранить атрибуцию OpenStreetMap и условия лицензирования. Отрисовка и стиль не исправляют ошибки дорог в OSM.

Адресный поиск — отдельный Nominatim-совместимый private/contracted endpoint в `HYZMAT_NOMINATIM_URL`. Его сервер/импорт не разворачиваются данным Compose. До подготовки полного адресного поиска приложение должно иметь ручной выбор точки и понятное сообщение о недоступности поиска. Не считать отсутствие адреса запретом указать точку. В production не использовать публичный autocomplete Nominatim.

## 5. Подключить SMS и защищённые документы

**SMS:** выбрать реальный шлюз/провайдера, получить HTTPS URL и токен; реализовать у шлюза контракт `SMS_GATEWAY_RU.md` или согласовать адаптер с фактическим API. Заполнить `HYZMAT_SMS_BACKEND=http`, URL/token. Проверить доставку на реальные согласованные SIM, истечение кода, повторные запросы, неверные коды, rate limits, отказ и повтор без двойной отправки. `200 OK` шлюза ещё не доказательство прихода SMS на телефон.

**Документы:** подготовить у хостера/системного администратора зашифрованный том, отдельно от открытой статики и веб-корня. Аналогично обеспечить защиту дисков БД и резервных копий. Затем:

```bash
sudo install -d -o 10001 -g 10001 -m 0700 /srv/hyzmat/private
```

Эта команда **не включает шифрование**; выполнять её на уже подготовленном защищённом томе. В `.env`: `HYZMAT_PRIVATE_HOST_DIR=/srv/hyzmat/private`, `HYZMAT_CLAMAV_IMAGE=<reviewed official digest>`. Overlay включает `private_volume` для KYC/CV, `postgres` для существующих image blobs и ClamAV INSTREAM на приватной сети. ClamAV не получает mount с документами, наружный порт не публикуется. Проверить встроенный healthcheck выбранного официального image и обновление сигнатур.

После запуска обязательно `check_private_storage`; далее настоящие сценарии загрузки/скачивания с чужой ролью, отклонение антивирусом, недоступный scanner, рестарт API, удаление и восстановление. Недоступный scanner должен блокировать загрузку, не разрешать обход. Автоматическая проверка чистых байтов не заменяет эти испытания. KYC/CV лежат в private volume; фотографии и доказательства — в БД. Резервировать нужно оба источника.

## 6. Развернуть закрытый стенд и применить миграции

Из корня проекта:

```bash
python3 infra/production/preflight.py
bash infra/production/dc.sh config --quiet
bash infra/production/dc.sh build --pull
bash infra/production/dc.sh up -d --wait
bash infra/production/dc.sh exec api python manage.py check --deploy
bash infra/production/dc.sh exec api python manage.py check_private_storage
bash infra/production/dc.sh exec api python manage.py seed_launch_cities
bash infra/production/dc.sh exec api python manage.py configure_admin_access bootstrap
```

`dc.sh` всегда добавляет private-files overlay и maps, чтобы не забыть их при очередном запуске. Не использовать его до готовности `.env`, графа, тайлов, TLS и private volume. Bootstrap интерактивный, без записи TOTP в логи. Миграции выполняются отдельной owner-ролью; runtime без DDL. Stage 11 добавляет **`taxi.0003_pricing_quotes`**. Для существующей БД сначала полный backup и репетиция на копии, а не удаление volume.

Проверить `/health/live`, `/health/ready`, `check_order_worker`, MFA/CSRF/login/logout, отсутствие redirect loop, WebSocket reconnect. Настроить мониторинг 5xx/latency, worker heartbeat, возраста outbox, SMS failures, OSRM latency/errors, scanner failures, диска, БД/Redis и сертификата. Проверить доставку настоящего alert ответственному человеку. Готовая система алертов не разворачивается этим Compose.

## 7. Настроить города, зоны, водителей и тарифы

`seed_launch_cities` создаёт черновики, не выдумывает полигоны и не открывает города. Подготовить GeoJSON настоящих пилотных зон EPSG:4326 с источником; импорт по `DEPLOY_RU.md`, сначала validation-only, затем `--apply`. В админке проверить границы, активировать зоны, регион/город и категорию TAXI с нужной доступностью. Две точки поездки должны быть в действующих зонах одного выбранного города.

Политика категории должна разрешать `FIRST_AVAILABLE`, `BIDDING` и `FIXED`. В «Каталог → Такси: цены» выбрать каждую пару город/категория; утвердить посадку, км, минуту, минимум/максимум, шаг и таймеры. Включить тариф с причиной и MFA. Новые денежные ставки не засеяны автоматически. Водителям нужны действительные проверки, автомобили, доступность и свежие GPS-точки по существующей модели.

После этого:

```bash
bash infra/production/dc.sh exec api python manage.py production_readiness \
  --require-routing --require-launched-cities --require-taxi --require-private-files
```

Для проверенных route cases файл нужно смонтировать read-only:

```bash
bash infra/production/dc.sh run --rm --no-deps \
  -v /absolute/reviewed-route-cases.json:/acceptance/routes.json:ro \
  api python manage.py check_geo /acceptance/routes.json
```

Все зелёные настройки — ещё не разрешение на запуск: команда честно сохраняет `external_acceptance=NOT_RUN`.

## 8. Подключить клиентское приложение и фоновую доставку

Передать разработчику `integrations/customer-taxi/README_RU.md`, `taxi-client.ts`, пример формы и `TAXI_FLOW_RU.md`. **Код приложения пассажира/водителя отсутствует в исходных архивах.** Сервер/админка изменены, но реальные экраны Android/iOS автоматически не обновились.

Обязательный новый путь: quote → заполненная сервером цена → выбор режима → атомарный booking. Старый `/orders` без quote в production для такси отклоняется. Нельзя включать трафик старой версии клиента, не учитывающей это изменение.

**Push — отдельная незавершённая интеграция кода**, а не только переменная окружения. Исходный provider только dev-file, нет регистратора реальных token/FCM/APNs; taxi topics не включены в push dispatcher. Мобильная команда должна реализовать provider/token lifecycle и order/offer delivery, проверить фон/убитое приложение/разрешения/дедупликацию и реальную доступность провайдера в целевых сетях. В SDK перечислены требования. До этого — лишь ограниченный пилот с приложениями на экране, не полноценный публичный сервис такси.

При необходимости звонков нужен реальный TURN и проверки устройств. Платёжные и страховые adapters не включать фиктивно. Этот релиз задаёт согласованную стоимость, **не реализует эквайринг**. Разрешённый способ расчёта и правовые условия согласовать отдельно.

## 9. Настроить и проверить backup/restore

`infra/production/backup.sh` делает зашифрованный `pg_dump` через age; нужны `AGE_RECIPIENT` и `BACKUP_DIR`. Приватный ключ age хранить вне production. **Этот скрипт сохраняет только БД, не KYC/CV volume.**

Для первого согласованного пилотного снимка в объявленное окно обслуживания: закрыть входящий трафик; остановить `web`, `api`, `worker`; убедиться, что нет иных писателей; создать DB dump и отдельно tar private volume, зашифрованный age. Пример для volume (путь и backup destination свои, запуск с нужными правами):

```bash
# Только после остановки писателей; не на активном production без плана окна.
set -euo pipefail
umask 077
bash infra/production/dc.sh stop web api worker
AGE_RECIPIENT='YOUR_AGE_PUBLIC_RECIPIENT' BACKUP_DIR='/secure/backup' \
  bash infra/production/backup.sh
# PUBLIC_RECIPIENT заменить; private key сюда не передавать.
sudo tar -C /srv/hyzmat/private -cf - . | age -r 'YOUR_AGE_PUBLIC_RECIPIENT' > /secure/backup/private.tar.age.partial
mv /secure/backup/private.tar.age.partial /secure/backup/private.tar.age
sha256sum /secure/backup/private.tar.age > /secure/backup/private.tar.age.sha256
bash infra/production/dc.sh start api worker web
```

Не перезаписывать предыдущую копию: использовать отдельную папку/имя каждой сессии; при ошибке не считать снимок успешным и не оставлять сервис остановленным без ответственного. Вместе сохранить manifest релиза, image digests и версию графа, безопасно отделив конфигурацию/секреты. Отправить зашифрованные копии на независимую площадку. Автоматизировать расписание под утверждённые RPO/RTO; для безостановочного production нужен отдельный согласованный backup/snapshot/PITR-план.

**Восстановление:** развернуть отдельный изолированный стек с пустой БД/другими volumes, не подключать SMS/push/платежи к реальным получателям; расшифровать копии на защищённом узле, восстановить PostgreSQL с правильной owner-ролью/default grants и файлы с UID 10001/0700, запустить нужную версию приложений, проверить историю тарифов/заказов/согласий, хеши документов, ACL и smoke. Сохранить измеренное время восстановления и перечень потерь. Не выполнять `pg_restore --clean` или `docker compose down -v` на рабочем production. Наличие `.age` файла не равно работоспособному backup.

## 10. Собрать доказательства и провести ограниченный пилот

Скопировать `acceptance.example.json` в закрытый каталог доказательств. После реальных испытаний заполнить reviewer/date, файлы отчётов и SHA256; каждый статус изначально NOT_RUN. Привязать к SHA256 **конечного** `RELEASE_MANIFEST.json`. Если код изменился, пересобрать manifest/images и перепроверить затронутые сценарии; не переносить PASS со старого релиза автоматически.

```bash
python infra/production/release_gate.py \
  --manifest RELEASE_MANIFEST.json --evidence /secure/acceptance/acceptance.json
```

Скрипт проверяет наличие/хеши/актуальность свидетельств, но не умеет удостоверять их правдивость или сертифицировать продукт. Отдельно ответственное лицо проверяет отчёты и даёт разрешение. Нужны операторы поддержки, процедуры инцидентов/споров, политика персональных данных, утверждённые коммерческие условия и местная правовая/операционная оценка.

Пилот: ограниченная группа проверенных водителей и тестовых пассажиров, управляемые зоны/часы работы, поддержка, наблюдение за ошибками и сверка согласованных сумм. Расширять доступ только по фактическим показателям, не по одному «health=200». Для остановки новых заказов выключить действующий тариф/доступность; уже назначенные поездки не отменять молча.

## Официальные технические источники

- Django production checklist: https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/
- Geofabrik country data: https://download.geofabrik.de/asia/turkmenistan.html
- OSRM: https://project-osrm.org/docs/v26.5.0/http/
- QGIS raster MBTiles export: https://docs.qgis.org/3.44/en/docs/user_manual/processing_algs/qgis/rastertools.html
- ClamAV Docker and INSTREAM: https://docs.clamav.net/manual/Installing/Docker.html ; https://docs.clamav.net/manual/Usage/ClamdProtocol.html

Проектные решения и настройки выше — изменения этого кандидата; источники объясняют компоненты, но не подтверждают качество конкретных местных маршрутов или успешность вашего развёртывания.
