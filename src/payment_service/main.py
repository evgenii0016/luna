import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from faststream.rabbit import RabbitBroker

from payment_service.api.payments import router as payments_router
from payment_service.config import settings
from payment_service.queues import dlq_queue, payments_queue
from payment_service.services.outbox import publish_pending_outbox

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

broker = RabbitBroker(settings.rabbitmq_url)


async def outbox_publisher_loop() -> None:
    """Фоновый цикл: периодически публикует pending-события из outbox в брокер"""
    while True:
        try:
            published = await publish_pending_outbox(broker)
            if published:
                logger.info("Published %s outbox events", published)
        except Exception:
            logger.exception("Outbox publisher loop error")
        await asyncio.sleep(settings.outbox_poll_interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Жизненный цикл: подключение брокера, объявление очередей, запуск publisher"""
    await broker.connect()
    await broker.declare_queue(payments_queue)
    await broker.declare_queue(dlq_queue)
    publisher_task = asyncio.create_task(outbox_publisher_loop())
    yield
    publisher_task.cancel()
    with suppress(asyncio.CancelledError):
        await publisher_task
    await broker.close()


app = FastAPI(title="Payment Processing Service", version="0.1.0", lifespan=lifespan)
app.include_router(payments_router)


@app.get("/health")
async def health():
    """Healthcheck для docker-compose и мониторинга"""
    return {"status": "ok"}
