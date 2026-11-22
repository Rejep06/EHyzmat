# Hyzmat Admin · запуск на Backend Stage 9x

Распакуйте архив админ-панели в корень проекта из `Hyzmat_Backend_Stage_9x_Admin_A1_A6(1).zip`. Рядом должны оказаться `admin/`, `backend/`, `contracts/` и `docs/admin/`. Типы панели сгенерированы из `contracts/openapi.yaml` версии **0.11.0**. [Итог обновления](STAGE9X_REPORT.md) · [Описание API бэкенда](../admin_backend/API_ADMIN_HANDOFF.md)

## Backend и локальный HTTPS

1. Подготовьте существующий backend, миграции PostgreSQL с PostGIS и Redis. Используйте выделенный dev/test-контур. Установите `HYZMAT_ALLOWED_HOSTS=localhost,127.0.0.1`, если запускаете следующий пример с хостом `localhost`. Для административного входа нужен локальный `HYZMAT_ADMIN_MFA_KEY`, а для синтетических JPEG/PNG — закрытый каталог, `HYZMAT_KYC_ROOT` с его абсолютным путём и `HYZMAT_KYC_LOCAL_STORAGE=true`. [Настройки backend](../../infra/.env.example) · [Локальный backend](../../handoff/docs/LOCAL_RUN.md) · [Настройка административного доступа](../OPERATIONS.md#административный-вход-и-восстановление)
2. Получите локальный TLS-сертификат для `localhost` из доверенной локальной CA. Установите доверие к CA в браузере. Храните ключ и тестовые credentials вне исходников. Запустите HTTPS API в отдельном терминале с переменными backend, описанными в предыдущем пункте.

   ```bash
   cd backend
   uv sync --locked
   uv run --no-sync python manage.py migrate --noinput
   uv run --no-sync uvicorn hyzmat.asgi:application \
     --host 127.0.0.1 --port 4443 --no-access-log \
     --ssl-certfile /path/to/localhost.pem \
     --ssl-keyfile /path/to/localhost-key.pem
   ```

3. Подготовьте тестового сотрудника. Используйте `configure_admin_access bootstrap` один раз для владельца или `configure_admin_access provision` для сотрудника с уже выданным действующим grant. Для проверки регионального или категорийного scope используйте ограниченную роль. Необходимые permission codes приведены в матрице. Настройка TOTP выполняется на доверенном терминале. Дождитесь следующего кода перед первым входом, если текущий уже подтвердил настройку. [Матрица прав](SCREEN_API_MATRIX.md) · [Инструкции backend](../OPERATIONS.md#административный-вход-и-восстановление)

## Панель

Используйте Node.js 22.13+ в ветке 22 или Node.js 24+. Откройте отдельный терминал из корня проекта. [Требования Vite 7](https://v7.vite.dev/guide/)

```bash
cd admin
cp .env.example .env.local
npm ci
npm run api:check
```

Заполните `admin/.env.local` абсолютными путями. Значения читает процесс Vite.

```dotenv
ADMIN_API_TARGET=https://localhost:4443
ADMIN_TLS_CERT=/path/to/localhost.pem
ADMIN_TLS_KEY=/path/to/localhost-key.pem
ADMIN_API_CA=/path/to/local-ca.pem
```

```bash
npm run dev -- --host localhost --port 5173
```

Откройте **[дев-панель](https://localhost:5173/login)**. Vite проксирует HTTP API, сохраняя origin целиком для браузера. Аутентификация, CSRF и права обрабатываются backend. Для сборки используйте `npm run build`. Для развёртывания настройте выдачу `index.html` на маршрутах панели, включая прямое открытие карточек. Отдавайте `admin/dist/`, `/api/v1/admin/` и публичные `/api/v1/app-config`, `/api/v1/regions`, `/api/v1/cities`, `/api/v1/categories`, `/api/v1/plans`, `/health/live` и `/health/ready` с одного HTTPS-origin. Прокси должен сохранять публичный `Host` с портом, а Django должен видеть HTTPS-схему соединения. Установка проверяемого CA для HTTPS upstream настраивается через `ADMIN_API_CA`. [TLS и доверенные прокси](../OPERATIONS.md#до-production)

## Первые действия сотрудника

1. Войдите по телефону, паролю и текущему шестизначному коду из приложения-аутентификатора. На **Обзоре** откройте нужную очередь. Счётчик показывает записи, доступные вашему назначению.
2. Для проверки исполнителя откройте **Проверка исполнителей**, выберите заявку и нажмите **Начать проверку**. Для открытия документа укажите служебную причину. Затем выберите решение и, при одобрении, подтверждающий материал. При запросе повторного MFA введите новый код.
3. Для поддержки откройте **Обращения**, выберите область работы в фильтре назначения и откройте дело. В карточке видны допустимые действия и история. Для чувствительных данных панель запросит цель и основание.
4. Для заказов откройте **Заказы** и выберите тип. В карточке доступны история и условия. Для салонов откройте **Салоны и запись** и выберите календарь либо список записей. Действия «Перенести» и «Отменить» появляются в карточке при наличии права и подходящего статуса.
5. Если нужен доступ к отсутствующему в меню разделу, откройте **Эксплуатация → Мои права** и передайте администратору роль и нужную область. При изменении версии записи перечитайте карточку перед отправкой нового решения.

## Проверки разработки

```bash
npm run api:check
npm run typecheck
npm run lint
npm test
npm run build
```

Контрактные типы обновляются командой `npm run api:generate` из `admin/`. После согласованного изменения контракта одновременно обновляйте типы и проверки приложения. Генератор поддерживает OpenAPI 3.1. Точные команды выполненных проверок и их результаты приведены в отчёте. [Результаты тестов](TEST_RESULTS.md) · [Ограничения](INTEGRATION_GAPS.md) · [Генератор OpenAPI](https://openapi-ts.dev/introduction)

## Локальный E2E

Используйте отдельную пустую базу с именем `hyzmat_admin_a1_test`, `HYZMAT_ENV=test`, приватные каталоги для синтетических документов и журнала тестовых OTP. Для OTP используйте `HYZMAT_SMS_BACKEND=file` и укажите абсолютный путь к закрытому каталогу в `HYZMAT_SMS_DIRECTORY`. Свяжите backend, fixture и тесты с одними переменными `HYZMAT_*`. Приготовьте миграции, Redis и доверенный сертификат по шагам выше. Пароли и секреты TOTP синтетических сотрудников хранятся в закрытом файле тестов вне репозитория. Мобильные тесты получают токены через API по одноразовому коду из тестового каталога.

Для сценариев истечения или отзыва, которые меняют изолированную БД между браузерными запросами, перед созданием fixture задайте вызов Django shell. Тесты запускают его в том же локальном окружении.

```bash
cd backend
export ADMIN_E2E_FIXTURE=/path/to/private/a1-fixture.json
export ADMIN_E2E_DATABASE_CONTROL='["/path/to/backend/.venv/bin/python","/path/to/backend/manage.py","shell"]'
uv run --no-sync python manage.py shell -c 'import runpy; runpy.run_path("../admin/tests/integration/seed_stage9x.py", run_name="__main__")'
```

Запустите HTTPS backend согласно предыдущим шагам. Из терминала с теми же `HYZMAT_*` и `ADMIN_E2E_FIXTURE` запустите Playwright. Для HTTPS панели применяется ранее заполненный `.env.local`. Запустите также `uv run --no-sync python manage.py run_order_worker` для сценариев обработки событий и экспорта вакансий.

```bash
cd ../admin
npx playwright install chromium
export HYZMAT_E2E_FIXTURE="$ADMIN_E2E_FIXTURE"
export ADMIN_API_TARGET=https://localhost:4443
export NODE_EXTRA_CA_CERTS=/path/to/local-ca.pem
HYZMAT_E2E_START_UI=1 npm run test:e2e
```

Адрес панели по умолчанию `https://localhost:4173`. Для уже запущенной панели задайте `HYZMAT_E2E_UI_URL` с полным origin и опустите `HYZMAT_E2E_START_UI`. Для установленного локально Chromium задайте абсолютный путь к нему в `HYZMAT_E2E_CHROMIUM`. Сертификат для origin панели должен быть доверенным. Для повторного прогона используйте чистую тестовую базу и новый приватный путь к fixture.

Для отдельной сквозной проверки HTTP, включая мобильный вход и итоговый допуск, из `backend/` выполните:

```bash
export ADMIN_API_TARGET=https://localhost:4443
export ADMIN_API_CA=/path/to/local-ca.pem
uv run --no-sync python ../admin/tests/integration/smoke_http.py
```

Сценарий читает `ADMIN_E2E_FIXTURE` и изменяет только выделенные ему синтетические записи на локальном API. [Фактические результаты](TEST_RESULTS.md)

## Маршруты и тестовый стенд

| Раздел | Маршрут |
| --- | --- |
| Рабочие очереди, справочники, проверка исполнителей | `/`, `/people`, `/executors/verification` |
| Заказы и запись | `/orders`, `/appointments` |
| Каталог, территории, назначения | `/catalog`, `/territories`, `/staff/grants` |
| Вакансии и поддержка | `/jobs`, `/complaints`, `/restrictions`, `/restriction-appeals`, `/reviews`, `/remedial` |
| Монетизация, платежи, страхование и финансы | `/billing`, `/payments`, `/insurance`, `/finance` |
| Состояние системы, аудит и права | `/operations`, `/operations/audit`, `/operations/access` |

Для расширенного E2E включите штатные адаптеры dev/test KYC, Jobs CV и доказательств. Seed ожидает файловый OTP, закрытые каталоги, отдельно созданную UTF-8 БД и `HYZMAT_PAYMENT_BACKEND=disabled`. Для изменений синтетических записей флаги Vite из отчёта работают только в development с loopback HTTPS. [Переменные backend](../../infra/.env.example) · [Production-чек-лист панели](PRODUCTION_ADMIN_CHECKLIST.md)

Для каждой группы из отчёта используйте чистую БД, новый путь к fixture и тот же PostgreSQL/PostGIS, Redis, API и worker. Группы, использующие одного владельца, запускайте на отдельных чистых fixture, поскольку сервер запрещает повторное использование одного кода MFA. Для теста отказа readiness задайте `HYZMAT_E2E_REDIS_CONTROL` с локальной командой `OFF` и `ON` для выделенного Redis.

```bash
# Из backend/, с подготовленным ADMIN_E2E_FIXTURE
uv run --no-sync python ../admin/tests/integration/smoke_stage9x.py
```

[Команды браузерных проверок](STAGE9X_REPORT.md#проверки)
