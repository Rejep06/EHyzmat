# Локальный запуск

Требуется неизменённая рабочая копия из `Hyzmat_Backend_Stage_8.zip` с хешем из [README](../README.md) и отдельный каталог этого handoff. В примерах `HYZMAT_HANDOFF` указывает на абсолютный путь к папке handoff. Jobs, записи и остальные сценарии используют один backend, PostgreSQL/PostGIS и Redis.

## Docker Compose для разработки

Compose v2. PostGIS закреплён для amd64. На ARM понадобится среда исполнения linux/amd64.

```bash
cp infra/.env.example infra/.env
# Задайте новые HYZMAT_SECRET_KEY и HYZMAT_DB_PASSWORD в infra/.env.
docker compose --env-file infra/.env -f infra/compose.yaml config --quiet
docker compose --env-file infra/.env -f infra/compose.yaml up --build --wait
curl --fail http://127.0.0.1:8000/health/live
curl --fail http://127.0.0.1:8000/health/ready
curl --fail http://127.0.0.1:8000/api/v1/app-config
```

Compose запускает `db`, `redis`, мигратор, `api` и постоянный `worker`. API привязан к loopback. Опция `HYZMAT_SMS_BACKEND=file` разрешает синтетический файловый OTP в контейнере, путь `/var/lib/hyzmat/sms`. Compose настроен на `HYZMAT_ENV=development`, поэтому полный безопасный seed из этого пакета запускайте на отдельном нативном тестовом контуре ниже. Перед перезапуском остановите конкурирующий локальный сервер того же порта. Публичную проверку Docker смотрите в [VALIDATION](VALIDATION.md).

## Нативный тестовый контур

Python 3.12.14, `uv`, GDAL/GEOS/PROJ, PostgreSQL 17 с PostGIS и `btree_gist`, Redis. Роль тестовой БД должна уметь создавать временную БД для test и устанавливать требуемые расширения. Держите БД и Redis на закрытых адресах. Используйте отдельные каталоги и секреты, `umask 077`.

Файл `infra/.env.example` находится в архиве backend. В нативном запуске из `backend/` явно экспортируйте параметры нового контура.

```bash
export HYZMAT_ENV=test HYZMAT_DB_HOST=127.0.0.1 HYZMAT_DB_NAME=hyzmat_handoff_test
export HYZMAT_ALLOWED_HOSTS=localhost,127.0.0.1
# Укажите реальные локальные HYZMAT_DB_USER, HYZMAT_DB_PASSWORD,
# HYZMAT_DB_PORT, HYZMAT_REDIS_URL, HYZMAT_SECRET_KEY.
cd backend
uv sync --locked
uv run --no-sync python manage.py check --fail-level WARNING
uv run --no-sync python manage.py migrate --noinput
uv run --no-sync python manage.py migrate --check
uv run --no-sync python manage.py makemigrations --check --dry-run
uv run --no-sync python manage.py export_openapi --check
```

Для сквозной проверки используйте [TEST_DATA](TEST_DATA.md). API и воркер запускаются в разных терминалах из `backend/` с одним тестовым окружением.

```bash
uv run --no-sync uvicorn hyzmat.asgi:application --host 127.0.0.1 --port 8000 --no-access-log --ws websockets-sansio --ws-max-size 16384
uv run --no-sync python manage.py run_order_worker
```

Для административной панели запустите API через HTTPS с доверенным локальным сертификатом, передав Uvicorn `--ssl-keyfile <path>` и `--ssl-certfile <path>`, либо используйте локальный HTTPS proxy с согласованной origin схемой. Для локального admin bootstrap/provision установите отдельный `HYZMAT_ADMIN_MFA_KEY`, выполняйте команды только в доверенном терминале.

| Клиент | Локальный адрес | Условие |
| --- | --- | --- |
| Скрипты и нативные клиенты на том же компьютере | `http://127.0.0.1:8000/api/v1`, `ws://127.0.0.1:8000/ws/v1/events` | Loopback, только dev/test |
| Админка на том же компьютере | `https://localhost:<local-tls-port>/api/v1` | UI и API должны быть одного HTTPS-origin, сертификат доверен |
| Android Emulator | `http://10.0.2.2:<local-port>/api/v1` при типовой host routing, либо локальный туннель | Разрешите конкретный Host и dev network policy. Не расширяйте production allowlist |
| iOS Simulator | `localhost` в конфигурации симулятора при доступном локальном прокси | Проверьте маршрутизацию и dev network policy |
| Физические Android/iOS | `https://<approved-test-host>/api/v1`, `wss://<approved-test-host>/ws/v1/events` | Отдельный ограниченный тестовый хост с TLS. Адрес публичного стенда не назначен |

## Проверка и повторная упаковка

Из рабочей копии этого handoff выполните `uv run --project <backend>/backend --no-sync python "$HYZMAT_HANDOFF/scripts/pack.py" --source <Hyzmat_Backend_Stage_8.zip> --output <Hyzmat_Frontend_Handoff.zip>`. Команда проверяет происхождение контрактов и валидирует JSON Schema и примеры, обновляет манифест и строит ZIP с фиксированным порядком и датами элементов. Чистая проверка ZIP выполняется с помощью `unzip -tq <archive>`. Инструкции предполагают установленное окружение backend по lock.
