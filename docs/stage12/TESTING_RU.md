# Проверка Stage12: исходники, Django, браузер, реальные карты

Ниже команды для новой копии Stage12 на WSL/Linux, **не для production-базы**. Старые 325/59 и успешный A1 относятся к Stage11. Дополнительно нужны проверки новых миграций, OTP-оператора, HTTP bridge, выбора справочников и карты. Этот документ — порядок выполнения, не утверждение, что перечисленное выполнено автором.

## 1. Быстрые проверки и полный backend

```bash
cd /ПУТЬ/Hyzmat_Stage12
bash checks/production/validate_offline.sh

# Требуются Docker, Интернет для образов/зависимостей и свободный диск.
bash infra/testing/run-backend.sh > backend-stage12.log 2>&1
code=$?; tail -60 backend-stage12.log; printf 'Exit: %s\n' "$code"
```

`run-backend.sh` создаёт случайно именованный изолированный Compose-проект, собственные свежие PostgreSQL/Redis, проверяет миграции и OpenAPI, затем весь Django suite. По завершении удаляет **только собственный** проект и его volumes. Старые `hyzmat_stage11_lab`, production и их Redis DB не используются. Поэтому сохраняемые счётчики прошлого прогона не должны давать ложные 429.

Новые Django-сценарии: `hyzmat.accounts.tests.test_operator_sms` и `hyzmat.payments.tests.test_http_bridge`. Они входят в полный suite. Их наличие не заменяет успешный прогон. После любого изменения source пересобирайте образ: старый контейнер не читает host-исходники автоматически.

Отдельно на host с Python 3.12.14/uv из lock:

```bash
cd backend
uv sync --locked
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
```

Ruff не был доступен в среде подготовки Stage12. Не отключайте правила и не подменяйте этот результат синтаксической компиляцией. Если pinned Ruff показывает только устранимые замечания: сделайте commit/копию, выполните `ruff check . --fix --no-unsafe-fixes`, `ruff format .`, осмотрите diff, повторите обе проверки и backend suite. Длинные текстовые строки переносятся соседними строковыми литералами без изменения значений. Не кладите одноразовые исправляющие скрипты внутрь `backend/`.

## 2. Полный frontend

```bash
cd ../admin
npm ci --engine-strict
npm run api:check
npm run geo:check
npm run typecheck
npm run lint
npm run test
npm run build
npm audit
npm audit --omit=dev
```

Проверка синтаксиса TS в offline-скрипте НЕ равна `typecheck`/React build. Новые unit-тесты `ReferenceInput.test.tsx` и `AddressField.test.tsx` входят в `npm run test`. Старое предупреждение picomatch нельзя считать исправленным без нового аудита. Не запускайте `npm audit fix --force` автоматически. Зафиксируйте версии и результат сканирования также для production Docker-образов.

## 3. Изолированное E2E без ручной путаницы баз/MFA/портов

Установите `uv`, Docker, `mkcert`, OpenSSL, Node поддерживаемой проектом версии, системные GDAL/GEOS/PROJ и `libnss3-tools`. Не используйте `sudo npm`/`sudo uv`. Chromium:

```bash
cd admin
npx playwright install --with-deps chromium
sudo apt install -y libnss3-tools
mkcert -install
```

Доверие Chromium в WSL не равно доверию браузера Windows. Импортируйте **публичный** CA своего mkcert, сохраняя существующую NSS DB:

```bash
NSS_DB="${HYZMAT_E2E_BROWSER_HOME:-$HOME}/.pki/nssdb"
mkdir -p "$NSS_DB"
if [ ! -f "$NSS_DB/cert9.db" ]; then
  certutil -d "sql:$NSS_DB" -N --empty-password
fi
certutil -d "sql:$NSS_DB" -A -n 'Hyzmat local mkcert CA' -t 'C,,' \
  -i "$(mkcert -CAROOT)/rootCA.pem"
```

При конфликте одинакового nickname сначала проверьте, какой сертификат установлен; не стирайте всё хранилище. Проверку TLS не выключайте глобально. Не передавайте `rootCA-key.pem`, `.env`, fixture или приватные TLS-ключи другим людям.

**Остановите старые ручные Uvicorn/Vite на 4443/4173**, не PostgreSQL вашего старого проекта. Из корня новой копии:

```bash
bash infra/testing/setup-e2e.sh stage12
```

Скрипт создаёт новый случайный Compose-проект с БД/Redis на автоматически назначенных loopback-портах, новые независимые секреты и fixture. Печатает путь `~/hyzmat-e2e-private/<НОВЫЙ_ID>/load-env.sh`, но не секреты. Сохраните этот путь; он один и тот же во всех следующих терминалах. Ничего не копируйте из production `.env`.

Терминал 1:

```bash
source "$HOME/hyzmat-e2e-private/ВАШ_НОВЫЙ_ID/load-env.sh"
cd "$REPO/backend"
uv run --no-sync uvicorn hyzmat.asgi:application --host 127.0.0.1 --port 4443 \
  --no-access-log --no-proxy-headers \
  --ssl-certfile "$ADMIN_TLS_CERT" --ssl-keyfile "$ADMIN_TLS_KEY"
```

Терминал 2:

```bash
source "$HOME/hyzmat-e2e-private/ВАШ_НОВЫЙ_ID/load-env.sh"
cd "$REPO/backend"
uv run --no-sync python manage.py run_order_worker
```

Терминал 3:

```bash
source "$HOME/hyzmat-e2e-private/ВАШ_НОВЫЙ_ID/load-env.sh"
curl --fail --cacert "$ADMIN_API_CA" https://localhost:4443/health/ready
cd "$REPO/admin"
HYZMAT_E2E_START_UI=1 npm run test:e2e -- tests/e2e/stage12-launch.spec.ts
```

Без подключения настоящих геосервисов сценарий real-geo будет **SKIPPED**, остальные два проверяют бесплатный режим и настоящую API-очередь/одноразовую выдачу/проверку OTP. SKIPPED не означает PASS карты. Playwright пишет только статусы, trace/video/screenshots отключены, чтобы не сохранять секреты. Не включайте их для приватных действий без отдельной защиты артефактов.

Для прежнего A1 после остановки этих API/worker запустите `bash infra/testing/setup-e2e.sh a1`: получится **другая** свежая БД с полным Stage9x fixture. Повторите три терминала с **её** load-env и запустите `tests/e2e/a1.spec.ts`. Для очередной изменяющей данные группы (billing/catalog/territory/finance/...) создавайте новое a1-окружение и запускайте нужный файл. Не следует бездумно запускать все suites последовательно на одном изменённом fixture.

После остановки API/worker приватный каталог содержит `cleanup.sh`, удаляющий только созданный им случайный проект. Просмотрите команду и выполните `bash <КАТАЛОГ>/cleanup.sh`. Fixture храните закрыто или удалите после проверки. При неудачной подготовке не используйте `docker system prune` и не удаляйте чужие volumes.

## 4. Реальные geo E2E и ручная приёмка

Полная геотопология и сборка данных описаны в `SERVER_GUIDE_RU.md`. Сначала проведите её на проверочном сервере. Нужны реально импортированный OSRM, Nominatim, собственный PNG renderer. `check_map_services` проверяет три сервиса, но не качество каждого подъезда.

Для запуска браузерного real-geo сценария из WSL нужен локальный доступ к тем же трём сервисам. На проверочном сервере (НЕ на публичных интерфейсах) можно создать overlay:

```yaml
services:
  osrm:
    ports: ["127.0.0.1:5000:5000"]
  geocoder:
    ports: ["127.0.0.1:8088:8080"]
  tiles:
    ports: ["127.0.0.1:8089:8080"]
```

Этот overlay подключается после основных четырёх файлов из `dc.sh` отдельной тестовой командой Compose; базовый production wrapper его не включает. Не открывайте эти порты в Internet. С рабочей машины: `ssh -N -L 5000:127.0.0.1:5000 -L 8088:127.0.0.1:8088 -L 8089:127.0.0.1:8089 USER@TEST_HOST`. Если проверочный стек локальный, SSH не требуется.

Создайте свежий Stage12 fixture. В **обоих** терминалах backend (API и worker) после load-env задайте реальные значения:

```bash
export HYZMAT_ROUTING_BACKEND=osrm
export HYZMAT_OSRM_URL=http://127.0.0.1:5000
export HYZMAT_ROUTING_DATASET_VERSION='РЕАЛЬНАЯ_ВЕРСИЯ_ИЗ_manifest.json'
export HYZMAT_NOMINATIM_URL=http://127.0.0.1:8088
export HYZMAT_MAP_TILE_URL_TEMPLATE='/maps/tiles/{z}/{x}/{y}.png'
```

Перезапустите эти процессы с тем же fixture/секретами, не генерируя MFA заново. В терминале Playwright после load-env:

```bash
export ADMIN_MAP_TARGET=http://127.0.0.1:8089
export HYZMAT_E2E_REAL_GEO=1
export HYZMAT_E2E_FROM_ADDRESS='РЕАЛЬНЫЙ_АДРЕС_ИЛИ_ОРИЕНТИР_A'
export HYZMAT_E2E_TO_ADDRESS='РЕАЛЬНЫЙ_АДРЕС_ИЛИ_ОРИЕНТИР_B'
cd "$REPO/admin"
HYZMAT_E2E_START_UI=1 npm run test:e2e -- tests/e2e/stage12-launch.spec.ts
```

Выберите два существующих публичных адреса, найденных вашим импортом, и проверьте их на карте. Не придумывайте ожидаемые километры. Тест проверяет реальный PNG, выбор поискового результата и положительный дорожный маршрут. Он НЕ доказывает, что первый результат — нужный подъезд: это ручная независимая проверка. Используйте оба города, направления A→B/B→A, дворы, мосты, запрещённые проезды и несуществующий адрес. Нет результата — показываем отсутствие, не подставляем догадку.

## 5. Условия для публичного пилота

Заполните `ACCEPTANCE_STAGE12.md`: полный suite без ошибок; миграции чистой и существующей БД; новый/старый E2E; geo smoke + местная проверка; OTP реально пришёл по SMS от оператора и принят клиентом; недоступный/заражённый файл отклонён; резервная копия восстановлена; нагрузка; MFA/права и закрытые порты; реальные клиентские приложения и фоновые приглашения водителям. Не отмечайте платежи проверенными, пока bridge и банк не подключены: они остаются выключенными.
