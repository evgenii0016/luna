import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from payment_service.models import Outbox, OutboxStatus, Payment, PaymentStatus
from payment_service.schemas import PaymentCreate, PaymentResponse


async def _get_by_idempotency_key(
    session: AsyncSession, idempotency_key: str
) -> Payment | None:
    """Поиск платежа по idempotency-ключу"""
    return await session.scalar(
        select(Payment).where(Payment.idempotency_key == idempotency_key)
    )


async def create_payment(
    session: AsyncSession,
    data: PaymentCreate,
    idempotency_key: str,
) -> tuple[Payment, bool]:
    """Создание платежа и outbox-события в одной транзакции; идемпотентно по ключу"""
    existing = await _get_by_idempotency_key(session, idempotency_key)
    if existing:
        return existing, False

    payment = Payment(
        amount=data.amount,
        currency=data.currency,
        description=data.description,
        metadata_=data.metadata,
        status=PaymentStatus.PENDING,
        idempotency_key=idempotency_key,
        webhook_url=str(data.webhook_url),
    )
    session.add(payment)
    await session.flush()

    outbox_event = Outbox(
        event_type="payment.created",
        payload={
            "payment_id": str(payment.id),
            "amount": str(payment.amount),
            "currency": payment.currency.value,
            "webhook_url": payment.webhook_url,
        },
        status=OutboxStatus.PENDING,
    )
    session.add(outbox_event)

    try:
        await session.commit()
    except IntegrityError:
        # Конкурентный запрос с тем же idempotency-key - вернуть существующий
        await session.rollback()
        existing = await _get_by_idempotency_key(session, idempotency_key)
        if existing:
            return existing, False
        raise

    await session.refresh(payment)
    return payment, True


async def get_payment(session: AsyncSession, payment_id: uuid.UUID) -> Payment | None:
    """Получение платежа по id"""
    return await session.get(Payment, payment_id)


def payment_to_response(payment: Payment) -> PaymentResponse:
    """Преобразование модели платежа в схему ответа"""
    return PaymentResponse(
        payment_id=payment.id,
        amount=payment.amount,
        currency=payment.currency,
        description=payment.description,
        metadata=payment.metadata_,
        status=payment.status,
        webhook_url=payment.webhook_url,
        created_at=payment.created_at,
        processed_at=payment.processed_at,
    )
