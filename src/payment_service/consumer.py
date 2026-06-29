import asyncio
import json
import logging
import random
import uuid
from datetime import UTC, datetime

from faststream import FastStream
from faststream.rabbit import Channel, RabbitBroker

from payment_service.config import settings
from payment_service.database import async_session_factory
from payment_service.models import DeadLetter, Payment, PaymentStatus
from payment_service.queues import dlq_queue, payments_queue
from payment_service.services.webhook import send_webhook

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

broker = RabbitBroker(settings.rabbitmq_url)
app = FastStream(broker)


async def _process_payment_once(message: str) -> None:
    """Одна попытка обработки: эмуляция шлюза, обновление статуса, отправка webhook"""
    payload = json.loads(message)
    payment_id = uuid.UUID(payload["payment_id"])
    logger.info("Processing payment %s", payment_id)

    # При повторной доставке уже обработанный платёж пропускается:
    # webhook повторно не отправляется и не перезаписывается статус
    async with async_session_factory() as session:
        payment = await session.get(Payment, payment_id)
        if not payment:
            logger.error("Payment %s not found", payment_id)
            raise ValueError(f"Payment {payment_id} not found")
        if payment.status != PaymentStatus.PENDING:
            logger.info(
                "Payment %s already processed with status %s, skipping",
                payment_id,
                payment.status.value,
            )
            return

    # Эмуляция обработки платежа через внешний шлюз: 2-5 сек, 90% успех
    await asyncio.sleep(random.uniform(2, 5))
    success = random.random() < 0.9
    new_status = PaymentStatus.SUCCEEDED if success else PaymentStatus.FAILED

    async with async_session_factory() as session:
        payment = await session.get(Payment, payment_id)
        if not payment or payment.status != PaymentStatus.PENDING:
            return
        payment.status = new_status
        payment.processed_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(payment)
        webhook_payment = payment

    webhook_ok = await send_webhook(webhook_payment)
    if not webhook_ok:
        logger.error("Webhook delivery failed for payment %s after retries", payment_id)

    logger.info("Payment %s processed with status %s", payment_id, new_status.value)


@broker.subscriber(
    payments_queue, channel=Channel(prefetch_count=settings.prefetch_count)
)
async def process_payment(message: str) -> None:
    """Обработчик очереди payments.new: до 3 попыток, иначе сообщение уходит в DLQ"""
    delay = settings.processing_retry_base_delay
    last_exc: Exception | None = None

    for attempt in range(1, settings.processing_max_retries + 1):
        try:
            await _process_payment_once(message)
            return
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "Processing attempt %s/%s failed: %s",
                attempt,
                settings.processing_max_retries,
                exc,
            )
            if attempt < settings.processing_max_retries:
                await asyncio.sleep(delay)
                delay *= 2

    await broker.publish(message, queue=settings.payments_dlq)
    logger.error(
        "Message sent to DLQ after %s attempts: %s",
        settings.processing_max_retries,
        last_exc,
    )


@broker.subscriber(dlq_queue)
async def handle_dead_letter(message: str) -> None:
    """Сохранение окончательно упавших сообщений из DLQ в БД"""
    logger.error("Message in DLQ: %s", message)
    try:
        payload = json.loads(message)
    except (json.JSONDecodeError, TypeError):
        payload = {"raw": message}

    async with async_session_factory() as session:
        session.add(DeadLetter(queue=settings.payments_dlq, payload=payload))
        await session.commit()


def run() -> None:
    asyncio.run(app.run())


if __name__ == "__main__":
    run()
