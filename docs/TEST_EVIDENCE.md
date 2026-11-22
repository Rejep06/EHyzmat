# Свидетельства проверок · этап 9

**PASS** означает выполненную проверку с ожидаемым результатом. **FAIL** означает выполненную проверку с замечанием или ненулевым кодом. **BLOCKED** обозначает недостающую среду, доступ или ввод. **NOT_RUN** обозначает сценарий, который не исполнялся.

## Неизменённая исходная ревизия

`Hyzmat_Backend_Stage_8.zip` SHA-256 `2383f27a259ccdf91595c8cdc9f57cf2cac773f4bdce1d8ec0253439d9f20a1b`. До правок 421 файл совпал побайтово. Свежий запуск выполнен 13 ноября 2026 с 21:33:55 до 21:35:29 UTC, 14 ноября по Asia/Tashkent. Python 3.12.14, uv 0.13.6, PostgreSQL 17.11, PostGIS 3.6.4, Redis 7.4.12, x86_64. PostgreSQL и Redis запущены локальными процессами из образов, закреплённых в Compose.

| Команда или эксперимент | Итог | Код и свидетельство |
| --- | --- | --- |
| `uv lock --check --offline`; `uv sync --locked --offline` | PASS | 0. Разрешено 28 пакетов, проверено 26 установленных |
| `uv run --no-sync ruff check .`; `uv run --no-sync ruff format --check .` | PASS | 0. 396 файлов в формате |
| `python manage.py check --fail-level WARNING`, `migrate --noinput`, `migrate --check`, `makemigrations --check --dry-run` | PASS | 0. Чистая PostgreSQL с PostGIS и btree_gist, дрейфа нет |
| `python manage.py test --noinput --verbosity 2` | PASS | 0. 243/243, 51,652 с. Новый лог `stage8-baseline.log` |
| `python manage.py export_openapi --check` | PASS | 0. 0.9.0, 263 пути, 336 операций, 586 схем. Экспорт совпадает с архивом |
| Production `python manage.py check --deploy --fail-level WARNING` | FAIL | 1. W002, W005, W021. Новая ревизия проверена отдельно |
| `actionlint .github/workflows/backend.yml`; `docker-compose --env-file infra/.env.example -f infra/compose.yaml config --quiet` | PASS | 0. actionlint 1.7.11, Compose v2.40.3 |
| `docker-compose --env-file infra/.env.example -f infra/compose.yaml up --build --wait` | BLOCKED | 1. `dial unix /var/run/docker.sock: socket: operation not permitted`. Требуется Docker runner |
| `gh auth status` и проверка Git remote | BLOCKED | 1. Нет авторизованного доступа и Git remote. ID запуска отсутствует |
| HTTPS/WSS, процессный restart Uvicorn и постоянного worker, сбой Redis | PASS | 0. Синтетический OTP и точный повтор, просмотр только своих событий, возобновление по курсору после restart. Redis stop даёт readiness 503 при liveness 200, restart возвращает 200. `stage8-local-smoke.log` |

Команды Django выполнены из `backend/` через `uv run --no-sync`. Изолированные команды оболочки запускались из временного каталога. Полные журналы могут содержать идентификаторы синтетических записей. Они не включаются в публичные примеры или исходный архив.

## Дополнительные проверки исходной ревизии

| Команда или эксперимент | Итог | Код и свидетельство |
| --- | --- | --- |
| `gitleaks dir --no-banner --redact=100` для распакованного архива, v8.30.1 | FAIL | 1, пять эвристических `generic-api-key`. Ручная проверка подтвердила четыре имени миграций и одно присваивание digest в коде. Подтверждённых секретов среди этих срабатываний нет |
| `pip-audit --no-deps` по полному экспорту lock, pip-audit 2.10.0 и PyPI Advisory API | FAIL | 1, три записи DRF 3.17.2. CVE-2026-114136, CVE-2026-114137 и CVE-2026-114138. Отдельно проверяется обновлённый lock. Проверка от 13 ноября 2026 UTC |
| Локальная выборка inbox, Uvicorn и PostgreSQL | PASS | 0, 192/192 HTTP 200. Проверено точное совпадение 50 разрешённых событий на ответ. PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)`: планирование 18,371 мс, исполнение 0,822 мс в отдельном запросе. Прогон на loopback. [Разбор](STAGE9_AUDIT.md) |

## Итоговая ревизия 0.10.0

Проверено 13 ноября 2026 с 21:39 до 21:45 UTC, 14 ноября по Asia/Tashkent, на той же закреплённой связке. В Python lock DRF обновлён с 3.17.2 до 3.18.3. [Официальные записи выпуска DRF](https://www.django-rest-framework.org/community/release-notes/#3182).

| Команда или эксперимент | Итог | Код и свидетельство |
| --- | --- | --- |
| `uv lock --check --offline`; `uv sync --locked --offline`; Ruff check/format | PASS | 0, 411 файлов Python в формате |
| `python manage.py check --fail-level WARNING`; `migrate --noinput`; `migrate --check`; `makemigrations --check --dry-run`; seed дважды; `run_order_worker --once` | PASS | 0. Миграции прошли, дрейфа нет, вывод помечает dev seed как черновики. Файл `final-tests.log` |
| `python manage.py test --noinput --verbosity 2` | PASS | 0, **265/265** за 52,372 с. Комплексный запуск с командами выше 21:43:45–21:45:17 UTC |
| `python manage.py export_openapi --check` и сравнение с архивом 0.9.0 | PASS | 0. Схема 0.10.0, 266 путей, 341 операция, 593 схемы. Определения 336 прежних операций и имена 586 прежних схем совпадают. Расширены три общих компонента |
| `python handoff/scripts/pack.py --source Hyzmat_Backend_Stage_8.zip --output Hyzmat_Frontend_Handoff.zip`; `unzip -tq` | PASS | 0. 30 файлов, проверены хеши, примеры HTTP/WS и воспроизводимость. SHA-256 `7209643b4df27e14ab356ecacb435b159ed1a98c936c34f2dca04fd766629383`. Комплектные seed/smoke прошли на базовом контракте |
| `python manage.py check --deploy --fail-level WARNING` с production defaults | FAIL | 1. Остались W005 и W021. W002 устранено, добавлен тест `X-Frame-Options: DENY` |
| Та же проверка с `HYZMAT_HSTS_INCLUDE_SUBDOMAINS=true HYZMAT_HSTS_PRELOAD=true` | PASS | 0 на синтетическом профиле. Рабочие домен и поддомены не проверены. Проверка старта отдельно отклонила manual OTP, test payments и test insurance в production. `deploy-final.log` |
| Реальный HTTPS/WSS с постоянным worker, сбой Redis, restart | PASS | 0, 21:42:35–21:43:14 UTC. Health/ETag, точный повтор тестового OTP, события только адресату, resync по курсору после перезапуска. При остановке Redis readiness 503, liveness 200 и heartbeat exit 1. После запуска Redis восстановились readiness и heartbeat без перезапуска процессов. `stage9-final-smoke.log` |
| Upgrade с активными данными этапа 8 и шифрованный backup/restore с `age` 1.2.1 | PASS | 0, 21:43:21–21:43:49 UTC. Readiness 503 → 200. Сохранены 160 старых проекций таблиц, сверены 162 восстановленные. Действующие заказы, запись, прежний повтор отклика, права на KYC/CV и байты файлов проверены. Неверный ключ и изменённый шифротекст отклонены. `stage9-upgrade-restore-final.log` |
| `python manage.py test hyzmat.executors.tests.test_verification hyzmat.communications.tests.test_communications hyzmat.jobs.tests.test_resumes hyzmat.case_evidence.tests --noinput` | PASS | 0, 35/35. Локальная закрытая загрузка, отсутствие публикации при сбое, проверка целостности и повторное сканирование ожидающих доказательств. `targeted-shared.log` |
| ClamAV 1.4.5 INSTREAM и APIClient multipart | PASS | 0. Синтетические CV и фото 201, повтор CV сохраняет идентификатор, право владельца 200, чужой запрос 404. EICAR в разрешённом типе 400, объект и запись отсутствуют. База daily 28080 от 02.08.2026. `real-clamd-http-final.log` |
| Получение свежих сигнатур ClamAV | BLOCKED | Канал обновления вернул HTTP 403. Нужна подтверждённая доставка сигнатур на внешнем узле |
| `uv export --locked --no-dev --no-emit-project --no-hashes` и `pip-audit -r … --no-deps -f json` | PASS | 0, 25 пакетов, 0 найденных advisories в PyPI Advisory API по результату 21:39:21 UTC. `stage9-pip-audit.json` |
| Gitleaks 8.30.1, итоговые исходники и сценарии проверки | FAIL | 1. Все 7 срабатываний разобраны вручную. Пять имён миграций, одна переменная digest и синтетический ключ идемпотентности. Подтверждённых секретов среди этих срабатываний нет, эвристики остаются включены |
| Trivy 0.69.3; удалённые закреплённые образы PostgreSQL/PostGIS, Python и Redis | FAIL | Сканирование выполнено с кодом инструмента 0. Порог выпуска HIGH/CRITICAL не пройден. PostGIS: 5 CRITICAL в пакетах (3 уникальных advisory) и 240 HIGH, Python: 55 HIGH, Redis: 1 MEDIUM. База v2 обновлена 19:05:12 UTC. Срабатывания относятся к пакетам базового образа и требуют проверки применимости и обновлений |
| Сборка итогового образа, его сканирование и реальный GitHub Actions | BLOCKED | Нужны Docker daemon, зарегистрированный репозиторий и runner |
| Настоящие SMS, push, карты, закрытое production-хранилище, внешние алерты | BLOCKED | Нужны выбранные провайдеры, закрытые настройки и подтверждённая среда. Внешние сообщения не отправлялись |
| Android/iOS, длинный смешанный load/burst/chaos на staging, замеры внешнего RPO/RTO | NOT_RUN | Локальные эксперименты и восстановление отдельной базы не заменяют эти прогоны |

Воспроизводимые команды локального HTTPS/WSS и upgrade/restore собраны в [checks/stage9](../checks/stage9/README.md). Оба сценария повторно прошли после упаковки сценариев. Полные временные журналы в рабочем окружении содержат синтетические испытания. Настройки сканера описаны в [OPERATIONS.md](OPERATIONS.md), вывод о запуске — в [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md).
