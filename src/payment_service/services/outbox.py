import json
import logging
from datetime import UTC, datetime

from sqlalchemy import select

from payment_service.config import settings
from payment_service.database import async_session_factory
from payment_service.models import Outbox, OutboxStatus

logger = logging.getLogger(__name__)


async def publish_pending_outbox(broker) -> int:
    """Публикует pending-события outbox в брокер; возвращает число опубликованных"""
    published = 0
    async with async_session_factory() as session:
        result = await session.execute(
            select(Outbox)
            .where(Outbox.status == OutboxStatus.PENDING)
            .order_by(Outbox.created_at)
            .limit(settings.outbox_batch_size)
            .with_for_update(skip_locked=True)
        )
        events = result.scalars().all()

        for event in events:
            try:
                await broker.publish(
                    json.dumps(event.payload),
                    queue=settings.payments_queue,
                )
                event.status = OutboxStatus.PUBLISHED
                event.processed_at = datetime.now(UTC)
                published += 1
            except Exception as exc:
                # Событие остается PENDING для повторной отправки
                # помечается FAILED только после исчерпания лимита попыток
                event.retry_count += 1
                event.error = str(exc)
                if event.retry_count >= settings.outbox_max_retries:
                    logger.error(
                        "Outbox event %s permanently failed after %s attempts",
                        event.id,
                        event.retry_count,
                    )
                    event.status = OutboxStatus.FAILED
                    event.processed_at = datetime.now(UTC)
                else:
                    logger.warning(
                        "Failed to publish outbox event %s (attempt %s), will retry",
                        event.id,
                        event.retry_count,
                    )

        if events:
            await session.commit()

    return published
