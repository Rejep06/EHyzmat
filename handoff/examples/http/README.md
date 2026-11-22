# Примеры HTTP

| Файл | Маршрут и заголовки |
| --- | --- |
| `otp-request.request.json` | POST `/api/v1/auth/otp/request` с `Content-Type: application/json` и UUID `Idempotency-Key`. Номер относится только к синтетическому файловому сценарию |
| `create-home-order.request.json` | POST `/api/v1/orders` с bearer, JSON и UUID `Idempotency-Key`. Подставьте ID из seed. Поле `workflow` для создания бытового заказа опускается |
| `create-home-order.response.json` | HTTP 201, `ETag: "1"`. После этого используйте `If-Match: "1"` для команды публикации, если версия не менялась |
| `error-stale-version.response.json` | HTTP 412 от команды публикации со старой версией |

Идентификаторы placeholders. Примеры сверяются со схемами тех же операций.
