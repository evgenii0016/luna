import json
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from payment_service.config import settings
from payment_service.models import Outbox, OutboxStatus, Payment, PaymentStatus
from payment_service.services.outbox import publish_pending_outbox

pytestmark = pytest.mark.integration


async def _add_pending_outbox(session: AsyncSession, payment_id: str) -> Outbox:
    event = Outbox(
        event_type="payment.created",
        payload={
            "payment_id": payment_id,
            "amount": "10.00",
            "currency": "RUB",
            "webhook_url": "https://example.com/hook",
        },
        status=OutboxStatus.PENDING,
    )
    session.add(event)
    await session.commit()
    await session.refresh(event)
    return event


@pytest.fixture(autouse=True)
def patch_outbox_session_factory(engine, monkeypatch):
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(
        "payment_service.services.outbox.async_session_factory", factory
    )


async def test_publish_pending_outbox_publishes_events(
    db_session: AsyncSession,
) -> None:
    payment = Payment(
        amount="10.00",
        currency="RUB",
        description="",
        status=PaymentStatus.PENDING,
        idempotency_key="outbox-1",
        webhook_url="https://example.com/hook",
    )
    db_session.add(payment)
    await db_session.commit()

    event = await _add_pending_outbox(db_session, str(payment.id))
    event_id = event.id
    broker = AsyncMock()

    published = await publish_pending_outbox(broker)

    assert published == 1
    broker.publish.assert_awaited_once()
    call_kwargs = broker.publish.await_args.kwargs
    assert call_kwargs["queue"] == settings.payments_queue
    payload = json.loads(broker.publish.await_args.args[0])
    assert payload["payment_id"] == str(payment.id)

    db_session.expire_all()
    updated = await db_session.get(Outbox, event_id)
    assert updated is not None
    assert updated.status == OutboxStatus.PUBLISHED
    assert updated.processed_at is not None


async def test_publish_pending_outbox_retries_on_broker_error(
    db_session: AsyncSession,
) -> None:
    event = await _add_pending_outbox(db_session, str(uuid.uuid4()))
    event_id = event.id
    broker = AsyncMock()
    broker.publish.side_effect = RuntimeError("broker down")

    published = await publish_pending_outbox(broker)

    assert published == 0
    db_session.expire_all()
    updated = await db_session.get(Outbox, event_id)
    assert updated is not None
    assert updated.status == OutboxStatus.PENDING
    assert updated.retry_count == 1
    assert updated.error == "broker down"


async def test_publish_pending_outbox_marks_failed_after_max_retries(
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "outbox_max_retries", 2)
    event = await _add_pending_outbox(db_session, str(uuid.uuid4()))
    event.retry_count = 1
    await db_session.commit()
    event_id = event.id

    broker = AsyncMock()
    broker.publish.side_effect = RuntimeError("broker down")

    published = await publish_pending_outbox(broker)

    assert published == 0
    db_session.expire_all()
    updated = await db_session.get(Outbox, event_id)
    assert updated is not None
    assert updated.status == OutboxStatus.FAILED
    assert updated.retry_count == 2
