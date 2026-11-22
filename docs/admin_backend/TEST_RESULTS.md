# Проверки Backend для Admin A1–A6

## G0 · Чистый Backend Stage 9 и неизменённый Admin

| Результат | Проверка |
| --- | --- |
| PASS | `uv sync --offline --locked`, `uv run --no-sync ruff check .`, `uv run --no-sync ruff format --check .` · 411 исходных Python-файлов |
| PASS | `python manage.py check --fail-level WARNING`, `migrate --noinput`, `migrate --check`, `makemigrations --check --dry-run`, `export_openapi --check` на чистом архиве |
| PASS | `python manage.py test --noinput` · 265/265 за 52,923 с на PostgreSQL 17.11, PostGIS 3.6.4, Redis 7.4.12 |
| PASS | Неизменённый Admin, `npm ci --offline`, `npm run api:check` против 0.10.0, `npm run typecheck`, `npm run lint`, `npm test` · 48/48 в 13 файлах, `npm run build` |

Запуски G0 отделены от результатов исторического Stage 9 Progress. SHA256 исходного backend: `0116b61fe2d2fbafa01a1047817945790576923fe9cb4ab21257dda996c149f8`.

## G1 · Доступ, KYC и очередь обращений

| Результат | Проверка |
| --- | --- |
| PASS | Django focused suite для `access_control.tests` и `geo.tests` · 25/25. Exact pairs, реестр без дублей, ревизия при изменении и отзыве grants, отказ при self-grant, легитимный повтор |
| PASS | Django focused suite проверки исполнителей и жалоб · 13/13. Свежая MFA, решение назначенным сотрудником, квитанция, режимы очереди |
| PASS | Локальный HTTPS с ClamAV 1.4.5. После чтения синтетического PNG отключённый сканер дал 503 без байтов файла |
| BLOCKED | Внешнее private storage и срок хранения реальных документов; утверждённый KYC SLA |

Первые параллельные прогоны поймали дрейф ещё незавершённой миграции аудита и PostgreSQL-тип пустой области. Миграция и тип исправлены, целевые наборы перезапущены.

## G2 · Заказы, запись, каталог и сводка

| Результат | Проверка |
| --- | --- |
| PASS | `python manage.py test --noinput -v 1 hyzmat.orders.tests.test_admin hyzmat.appointments.tests.test_booking` · 16/16. Пагинация 61 заказа, scoped история, смена доступа, отсутствие контактов в базовой выдаче, nullable ETA, два соединения PostgreSQL на один слот |
| PASS | Целевые Django-тесты каталога и правил доставки · 15/15. Preview без мутации, блокер непокрытой географии, ETag, история предложения |
| PASS | `hyzmat.core.tests.test_admin_operations` в G4 проверил SQL сводку и отсутствие пересечения двух grant-пар |

## G3 · Jobs, жалобы, файлы

| Результат | Проверка |
| --- | --- |
| PASS | `python manage.py test --noinput -v 1 hyzmat.jobs.tests` · 30/30. Scoped детали, версионированная пауза/закрытие, отдельно CV с правом/MFA/причиной, отзыв и scanner outage |
| PASS | `python manage.py test --noinput -v 1 hyzmat.executors hyzmat.cases hyzmat.case_evidence hyzmat.access_control.tests.test_sanctions` · 35/35. Объяснения и назначение, принятый визит, preview без мутации, Unicode и его код в закрытом аудите |
| PASS | `hyzmat.executors.tests.test_review_race` · 1/1. Два конкурентных рассмотрения дают один переход/аудит и 412 проигравшему |
| BLOCKED | Внешний файловый контур; реальные документы, актуальные production-сигнатуры и юридический регламент |

## G4 · Эксплуатация и аудит

| Результат | Проверка |
| --- | --- |
| PASS | `python manage.py test --noinput -v 1 hyzmat.core.tests.test_admin_operations hyzmat.core.tests.test_health hyzmat.notifications.tests.test_heartbeat` · 14/14. Exact scope, отзыв на списке и CSV, повтор ключа, MFA, верхний предел и исключение закрытого содержимого |
| PASS | По реальному HTTPS: 403 без права, worker `ready → degraded → ready` при паузе сверх 30 с и возобновлении того же процесса, реальные метки времени |
| BLOCKED | Реальные внешние пробы и привязка incident summary к мониторингу целевого окружения |

## G5 · A5, A6 и совместимость Admin

| Результат | Проверка |
| --- | --- |
| PASS | `python manage.py test --noinput --parallel 2 -v 1 hyzmat.insurance.tests hyzmat.billing.tests hyzmat.payments.tests` · 29/29. Точные пары, сохранение связей старого партнёра, синтетический режим, версии, read-only prerequisites и закрытые платные функции |
| PASS | Исходный Admin через HTTPS, Playwright Chromium: A1–A4 · 22/22, A5–A6 · 11/11 на отдельных документированных профилях и синтетических TOTP/данных |
| PASS | Существующие HTTP smoke из `admin/tests/integration/` · A1, A3–A4, A5–A6. Admin использует настоящие cookie/CSRF/TOTP, PostgreSQL, Redis, файлы и постоянный воркер |
| FAIL | Неизменённый HTTP smoke A2 ожидает 200 при публикации без настроенной доступности. Новый сервер вернул 409 согласно ADMIN-API-10 |
| PASS | Изолированный прогон A2 с актуальным предусловием. Preview сообщил `NO_LAUNCHED_COVERAGE`, PUT дал 409. После настройки открытой территории и обновления ETag публикация и остальные операции прошли. Исходный браузерный A2 также прошёл |
| PASS | В отдельной копии исходного Admin: `npm run api:generate`, `npm run api:check`, `npm run typecheck` под новой схемой 0.11.0. Исходный архив Admin сохранён |

Повторный исходный браузерный сценарий Jobs CSV прошёл отдельно после временного сбоя Chromium CDP. В целевых сценариях биллинга и платежей использованы раздельные seed-профили, как в исходном регламенте тестирования.

## G6 · Финальный контроль 0.11.0

| Результат | Проверка |
| --- | --- |
| PASS | `uv sync --offline --locked`, `uv run --no-sync ruff check .`, `uv run --no-sync ruff format --check .` · 438 файлов в финальном запуске |
| PASS | `python manage.py check --fail-level WARNING`, `migrate --noinput`, `migrate --check`, `makemigrations --check --dry-run`, `export_openapi --check`. Строгая OpenAPI 3.1, без предупреждений |
| PASS | `python manage.py test --noinput --verbosity 2` · 299/299 за 63,990 с, exit 0 |
| PASS | `python checks/admin_api/contract_diff.py Hyzmat_Backend_Stage_9.zip contracts/openapi.yaml`. 341 → 415 операций, 266 → 330 путей, 593 → 742 схемы. Ноль удалённых операций, переименованных operationId или исчезнувших имён схем/enum. [Точный diff](CONTRACT_DIFF.json) |
| PASS | Обновление Stage 9 на реальном PostgreSQL/PostGIS. Readiness 503 до migrate и 200 после. Совпали 162 проекции прежних физических колонок и байты KYC/CV. Прошли активные Taxi, Delivery, запись, Jobs, уведомления и совместимый повтор команды |
| PASS | Действующие процедуры HTTPS/WSS, перезапуск API/воркера, отключение Redis, liveness 200 и readiness 503 → 200. ClamAV 1.4.5 проверил локальный закрытый KYC и закрыл доступ при сбое |
| BLOCKED | Внешний staging, частный production-файловый контур, реальные провайдеры, утверждённое ведение коммерции и сроков |
| NOT_RUN | Приёмка Android/iOS на физических устройствах, production нагрузка, тесты боевых SMS/push/страховых выплат, внешние backup/restore и RPO/RTO в целевой среде |

Версии: Python 3.12.14, PostgreSQL 17.11, PostGIS 3.6.4, Redis 7.4.12. Защищённые файлы и коммерческие процессы в проверках использовали только синтетические данные.
