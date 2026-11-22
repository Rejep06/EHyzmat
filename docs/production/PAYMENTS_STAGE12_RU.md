# Подписки и необязательный платёжный HTTP bridge Stage12

## По умолчанию платная подписка выключена

На новой БД нет действующей платной политики, `HYZMAT_PAYMENT_BACKEND=disabled`. Админка: **«Подписки и бесплатный режим» → «Режим запуска»**. Платформа бесплатна для исполнителей, но это не отменяет согласованную цену поездки/услуги. Тарифы поездок задаются отдельно в «Каталог → Такси: цены».

Чтобы включить подписки позже: подготовить версию плана (цена/валюта/срок/тип), подключить и испытать банковский канал, согласовать переходный период/уведомления, создать политику, просмотреть влияние и назначить дату. Сервер блокирует платный обязательный доступ без готового канала и соответствующего плана. Ручной grant — это исключение/бесплатное право доступа, не банковская квитанция.

Страхование — отдельный модуль договоров и обращений, не реальная страховка сама по себе. Пока страховщика/договоров нет, оставьте `disabled`; лишние разделы скрыты за «Дополнительные модули». Финансовый реестр тоже не совершает банковские переводы.

## Что добавлено и что НЕ добавлено

Добавлен общий контракт HTTP payment bridge: создание hosted checkout, разрешённые redirect-hosts, идемпотентность, ограничение частоты, подпись callbacks, контроль суммы/валюты/получателя, существующий журнал платежей/возвратов/сверки. Новый checkout не выдаёт подписку сам. Её подтверждает только проверенное платёжное событие.

Конкретный банк/эквайер Туркменистана не подключён. Нужны договор, merchant account и bridge к его API, проверка платежей, отмен, возвратов и сверки. Покупка подписки в мобильном приложении/сторе требует отдельной интеграции и проверки соответствующих правил: этого кода нет. PAN/CVV в Hyzmat не передаются.

## Конфигурация оператора

```text
HYZMAT_PAYMENT_BACKEND=http
HYZMAT_PAYMENT_HTTP_APPROVED=false
HYZMAT_PAYMENT_HTTP_URL=https://YOUR_GATEWAY/create-checkout
HYZMAT_PAYMENT_HTTP_TOKEN=ОТДЕЛЬНЫЙ_СТОЙКИЙ_BEARER_TOKEN
HYZMAT_PAYMENT_HTTP_WEBHOOK_SECRET=ДРУГОЙ_СТОЙКИЙ_СЕКРЕТ
HYZMAT_PAYMENT_HTTP_PAYEE=ВАШ_ТОЧНЫЙ_MERCHANT_ID
HYZMAT_PAYMENT_CHECKOUT_HOSTS=checkout.YOUR_BANK_DOMAIN
HYZMAT_PAYMENT_RETURN_URL=https://YOUR_APP_DOMAIN/payment-return
```

Домены укажите lowercase, без wildcard; bridge URL и return URL фиксированы владельцем, HTTPS. Токены не короче32 символов, независимы от Django/MFA и друг друга. Не включайте `APPROVED=true` до проверки реального provider sandbox и собственного receiver. На закрытом интеграционном стенде флаг нужен для выполнения проверок; это не одобрение для публичного сервера.

## Создание платежа

Пользователь вызывает `POST /api/v1/payments/checkout` с мобильной Bearer-сессией, `Idempotency-Key` (UUID) и только `{"plan_version_id":"UUID"}`. Сумма, валюта и получатель выбираются сервером по одобренной версии плана. Клиент не может их подменить.

Bridge получает POST с bearer-token и Idempotency-Key, равным UUID payment intent:

```json
{
  "intent_id": "UUID",
  "amount_minor": 10000,
  "currency": "TMT",
  "payee": "MERCHANT_ID",
  "expires_at": "2026-12-01T12:05:00+00:00",
  "return_url": "https://APP_DOMAIN/payment-return"
}
```

Сумма/дата учебные, не рекомендованный тариф. Ответ bridge:

```json
{
  "intent_id": "ТОТ_ЖЕ_UUID",
  "session_id": "BANK_SESSION_ID",
  "amount_minor": 10000,
  "currency": "TMT",
  "payee": "MERCHANT_ID",
  "checkout_url": "https://checkout.BANK_DOMAIN/session/opaque-id",
  "expires_at": "2026-12-01T12:05:00+00:00"
}
```

Ответ должен точно совпасть по immutable intent/сумме/валюте/payee. Срок не позже срока intent; URL только на явно разрешённом HTTPS host:443. Response до8KB, timeout8s. Идемпотентный повтор должен вернуть ту же банковскую сессию; разные ответы для одного intent переводят попытку в ошибку, не создают два платежа.

## Подписанный callback

Endpoint: `POST /api/v1/payment-webhooks/http`, JSON до8192 байт. Заголовки:

```text
X-Hyzmat-Payment-Timestamp: UNIX_SECONDS
X-Hyzmat-Payment-Signature: lowercase_hex_HMAC_SHA256
```

Подпись вычисляется от **точных bytes тела**:

```python
signature = hmac.digest(secret.encode(), timestamp.encode('ascii') + b'.' + body_bytes, 'sha256').hex()
```

Окно подписи ±300 секунд, часы обоих серверов должны быть синхронизированы. Для доставки-повтора bridge формирует свежую подпись, но сохраняет `external_event_id`/transaction identity. Не меняйте исторический `occurred_at` ради обхода проверки сроков.

Пример полей captured-события:

```json
{
  "intent_id": "UUID",
  "external_event_id": "BANK_EVENT_ID",
  "external_transaction_id": "BANK_TRANSACTION_ID",
  "kind": "CAPTURED",
  "amount_minor": 10000,
  "currency": "TMT",
  "payee": "MERCHANT_ID",
  "fee_minor": 0,
  "insurance_transit_minor": 0,
  "occurred_at": "2026-12-01T12:02:00+00:00"
}
```

Допустимые kind и ограничения отражены в `payments/serializers.py` и основном платёжном контракте; перечисление нельзя расширять без миграции процесса. Для REFUNDED нужен уникальный `external_refund_id`, fee/insurance должны быть0. Через этот bridge страховые платежи не принимаются. Дубликаты событий не начисляют подписку повторно; несоответствия суммы/валюты/получателя не принимаются как успех. Возврат до capture может ожидать сверки; есть reconciliation worker.

Для остановки новых продаж сначала приостановите продажи в billing, а не просто отключайте provider: ещё поступающие callbacks уже созданных платежей должны обрабатываться. Отмена оплаты, провал вебхука, рассинхронизация реестра и возвраты требуют операционной сверки с реальным банком.

## Приёмка

Проверить: точную сумму в minor units, неизвестные поля, истёкший intent, другой payee/currency, неверную/старую подпись, повтор заказа и webhook, сетевой timeout и повтор с тем же ключом, redirect на посторонний домен, возврат до/после capture, двойной возврат, отказ bridge, отсутствие выдачи подписки после одного только checkout. Провести actual sandbox capture/refund с банком и сопоставить реестр.

Добавлены `hyzmat.payments.tests.test_http_bridge`; они используют синтетический шлюз, не заменяют банковскую приёмку. Текущий статус запуска тестов — в `docs/stage12/VALIDATION_RU.md`.
