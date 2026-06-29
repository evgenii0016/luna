# Payment Processing Service

Сервис принимает платёж, ставит его в очередь на обработку и по завершении отправляет webhook. Статус можно проверить через API.

## Настройка

Скопируйте пример переменных окружения в корень проекта:

```bash
cp .env.example .env
```

При необходимости отредактируйте `.env`. Важны следующие параметры:

| Переменная | Назначение |
|------------|------------|
| `API_KEY` | Ключ для заголовка `X-API-Key` |
| `DATABASE_URL` | Подключение к PostgreSQL (`default: postgres` - имя сервиса в compose) |
| `RABBITMQ_URL` | Подключение к RabbitMQ (`default: rabbitmq` - имя сервиса в compose) |

## Запуск

```bash
docker compose --env-file .env -f dev/docker-compose.yml up -d --build
```

Проверка:

```bash
curl http://localhost:8000/health
```

API: `http://localhost:8000`  
RabbitMQ UI: `http://localhost:15672`

## Как пользоваться

Все запросы требуют заголовок `X-API-Key` со значением из `API_KEY  (по умолчанию `dev-api-key-change-me`).

### Создать платёж

```bash
curl -X POST http://localhost:8000/api/v1/payments \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-api-key-change-me" \
  -H "Idempotency-Key: order-123" \
  -d '{
    "amount": "100.50",
    "currency": "RUB",
    "description": "Test payment",
    "metadata": {"order_id": "123"},
    "webhook_url": "https://webhook.site/your-unique-id"
  }'
```

Ответ `202 Accepted` - платёж принят, обработка идёт в фоне:

```json
{
  "payment_id": "uuid",
  "status": "pending",
  "created_at": "2026-06-24T12:00:00Z"
}
```

Повторный запрос с тем же `Idempotency-Key` вернёт тот же платёж, дубликат не создастся.

### Получить статус платежа

```bash
curl http://localhost:8000/api/v1/payments/{payment_id} \
  -H "X-API-Key: dev-api-key-change-me"
```

Возможные статусы: `pending`, `succeeded`, `failed`.

## Как это работает

1. API сохраняет платёж и ставит задачу в очередь.
2. Consumer обрабатывает платёж асинхронно.
3. После обработки сервис вызывает `webhook_url` с итоговым статусом.
