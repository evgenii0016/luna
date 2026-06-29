import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from payment_service.models import Outbox, OutboxStatus, PaymentStatus
from payment_service.schemas import PaymentCreate
from payment_service.services.payment import create_payment, get_payment

pytestmark = pytest.mark.integration


def _payment_create() -> PaymentCreate:
    return PaymentCreate(
        amount="250.00",
        currency="USD",
        description="Service payment",
        metadata={"customer": "alice"},
        webhook_url="https://example.com/hook",
    )


async def test_create_payment_persists_payment_and_outbox(
    db_session: AsyncSession,
) -> None:
    payment, created = await create_payment(db_session, _payment_create(), "key-1")

    assert created is True
    assert payment.status == PaymentStatus.PENDING
    assert payment.currency.value == "USD"

    outbox = await db_session.scalar(select(Outbox))
    assert outbox is not None
    assert outbox.event_type == "payment.created"
    assert outbox.status == OutboxStatus.PENDING
    assert outbox.payload["payment_id"] == str(payment.id)


async def test_create_payment_idempotent(db_session: AsyncSession) -> None:
    first, first_created = await create_payment(
        db_session, _payment_create(), "dup-key"
    )
    second, second_created = await create_payment(
        db_session, _payment_create(), "dup-key"
    )

    assert first_created is True
    assert second_created is False
    assert first.id == second.id

    outbox_count = len((await db_session.scalars(select(Outbox))).all())
    assert outbox_count == 1


async def test_get_payment_returns_none_for_missing(db_session: AsyncSession) -> None:
    result = await get_payment(db_session, uuid.uuid4())
    assert result is None
