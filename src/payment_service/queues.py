from faststream.rabbit import RabbitQueue

from payment_service.config import settings

payments_queue = RabbitQueue(
    name=settings.payments_queue,
    durable=True,
    arguments={
        "x-dead-letter-exchange": "",
        "x-dead-letter-routing-key": settings.payments_dlq,
    },
)

dlq_queue = RabbitQueue(name=settings.payments_dlq, durable=True)
