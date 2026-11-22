# Проверка исходной ревизии

Срез этапа 8 для разработки Admin и Mobile. Архив `Hyzmat_Backend_Stage_8.zip` имеет SHA-256 `2383f27a259ccdf91595c8cdc9f57cf2cac773f4bdce1d8ec0253439d9f20a1b`. Перед правками исходники 421 файла сверены побайтово с архивом.

Новый прогон выполнен 14 ноября 2026 по времени Asia/Tashkent, 13 ноября 21:33–21:35 UTC. Python 3.12.14, uv 0.13.6, PostgreSQL 17.11, PostGIS 3.6.4, Redis 7.4.12. Службы запускались как отдельные процессы из закреплённых OCI-образов. В CI-профиле используются синтетические данные.

| Проверка | Итог | Свежий результат |
| --- | --- | --- |
| `uv lock --check --offline`, `uv sync --locked --offline` | PASS | Разрешено 28 пакетов по lock, проверено 26 установленных пакетов. Код 0 |
| `uv run --no-sync ruff check .` и `ruff format --check .` | PASS | 396 файлов в формате. Код 0 |
| `python manage.py check --fail-level WARNING`, `migrate --noinput`, `migrate --check`, `makemigrations --check --dry-run` | PASS | Свежая база мигрирована, дрейфа нет. Код 0 |
| `python manage.py export_openapi --check` | PASS | OpenAPI 0.9.0 соответствует генерации. 263 пути, 336 операций, 586 схем. Код 0 |
| `python manage.py test --noinput --verbosity 2` | PASS | 243 из 243, 51,652 секунды. Код 0 |
| Production `python manage.py check --deploy --fail-level WARNING` | FAIL | Код 1. Django W002 (X-Frame-Options), W005 (HSTS для поддоменов), W021 (HSTS preload) |
| Docker build и Compose запуск | BLOCKED | `docker version` вернул 127. Docker socket отсутствует, изолированная контейнерная сеть не доступна. Нужен runner с Docker |
| GitHub Actions | BLOCKED | Для архива нет Git remote и доступного авторизованного runner |
| Устройства и внешние провайдеры | NOT_RUN | Публичные endpoints для теста, SIM, приложения и production-ключи в прогон не входили |

Команды Django запускались из `backend/` через `uv run --no-sync`. Подробности локального запуска приведены в [LOCAL_RUN.md](LOCAL_RUN.md).

| Сценарий запуска | Итог | Свежий результат |
| --- | --- | --- |
| Локальные HTTPS/WSS, Uvicorn и постоянный worker | PASS | Доверенный стендовый сертификат, health, ETag, файловый OTP и его точный повтор, приватный inbox и WS |
| Перезапуск API и worker, восстановление по курсору | PASS | Предыдущие credentials и история сохранились, новый outbox получен после переподключения |
| Остановка Redis и восстановление | PASS | Readiness 503 при liveness 200. После восстановления readiness 200 без перезапуска API |
| Скрипты из handoff с PostgreSQL/PostGIS и Redis | PASS | Seed, все пять сценариев в публичном каталоге, фактический вход через файловый OTP, создание и публикация HOME_SERVICE, повтор команды, получение события через WS и inbox, выход. Код 0 |

Запуск выполнен на loopback с отдельной БД, Redis и синтетическим транспортом. Для воспроизведения поднимите собственный локальный стенд по инструкции запуска.

В комплектном `scripts/smoke.py` на исходной версии пройдены health, ETag и бесплатные флаги, синтетические каталоги всех пяти направлений, файловый OTP, создание и повтор команды публикации HOME_SERVICE, доставка события постоянным воркером и подписка WebSocket. **PASS**, код 0.

Сканирование исходного Python lock через pip-audit обнаружило три advisories Django REST framework 3.17.2. Этот пакет описывает контракт разработки исходного этапа 8. Для внешнего стенда используйте исправленную ревизию этапа 9 и её lock. [Официальные записи выпуска DRF](https://www.django-rest-framework.org/community/release-notes/#3182).
