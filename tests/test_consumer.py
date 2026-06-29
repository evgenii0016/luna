import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from payment_service.config import settings
from payment_service.consumer import (
    _process_payment_once,
    handle_dead_letter,
    process_payment,
)
from payment_service.models import Currency, DeadLetter, Payment, PaymentStatus
from payment_service.services.webhook import send_webhook

pytestmark = pytest.mark.integration


def _payment(**kwargs) -> Payment:
    defaults = {
        "id": uuid.uuid4(),
        "amount": Decimal("99.99"),
        "currency": Currency.RUB,
        "description": "test",
        "metadata_": {},
        "status": PaymentStatus.SUCCEEDED,
        "idempotency_key": "wh-1",
        "webhook_url": "https://example.com/webhook",
        "created_at": datetime.now(UTC),
        "processed_at": datetime.now(UTC),
    }
    defaults.update(kwargs)
    return Payment(**defaults)


@respx.mock
async def test_send_webhook_success() -> None:
    payment = _payment()
    route = respx.post("https://example.com/webhook").mock(
        return_value=httpx.Response(200)
    )

    result = await send_webhook(payment)

    assert result is True
    assert route.called
    request = route.calls.last.request
    body = json.loads(request.content)
    assert body["payment_id"] == str(payment.id)
    assert body["status"] == "succeeded"


@respx.mock
async def test_send_webhook_retries_then_succeeds() -> None:
    payment = _payment()
    route = respx.post("https://example.com/webhook").mock(
        side_effect=[
            httpx.Response(500),
            httpx.Response(200),
        ]
    )

    result = await send_webhook(payment)

    assert result is True
    assert route.call_count == 2


@respx.mock
async def test_send_webhook_returns_false_after_max_retries(monkeypatch) -> None:
    monkeypatch.setattr(settings, "webhook_max_retries", 2)
    payment = _payment()
    route = respx.post("https://example.com/webhook").mock(
        return_value=httpx.Response(500)
    )

    result = await send_webhook(payment)

    assert result is False
    assert route.call_count == 2


@pytest.fixture(autouse=True)
def patch_consumer_session_factory(engine, monkeypatch):
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("payment_service.consumer.async_session_factory", factory)


async def test_process_payment_once_updates_status_and_sends_webhook(
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    payment = Payment(
        amount="50.00",
        currency=Currency.EUR,
        description="consumer test",
        status=PaymentStatus.PENDING,
        idempotency_key="consumer-1",
        webhook_url="https://example.com/webhook",
    )
    db_session.add(payment)
    await db_session.commit()
    payment_id = payment.id

    message = json.dumps({"payment_id": str(payment_id)})
    monkeypatch.setattr("payment_service.consumer.asyncio.sleep", AsyncMock())
    monkeypatch.setattr("payment_service.consumer.random.random", lambda: 0.5)
    monkeypatch.setattr(
        "payment_service.consumer.send_webhook",
        AsyncMock(return_value=True),
    )

    await _process_payment_once(message)

    db_session.expire_all()
    updated = await db_session.get(Payment, payment_id)
    assert updated is not None
    assert updated.status == PaymentStatus.SUCCEEDED
    assert updated.processed_at is not None


async def test_process_payment_once_skips_already_processed(
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    payment = Payment(
        amount="50.00",
        currency=Currency.EUR,
        description="already done",
        status=PaymentStatus.SUCCEEDED,
        idempotency_key="consumer-2",
        webhook_url="https://example.com/webhook",
        processed_at=datetime.now(UTC),
    )
    db_session.add(payment)
    await db_session.commit()

    sleep_mock = AsyncMock()
    webhook_mock = AsyncMock(return_value=True)
    monkeypatch.setattr("payment_service.consumer.asyncio.sleep", sleep_mock)
    monkeypatch.setattr("payment_service.consumer.send_webhook", webhook_mock)

    await _process_payment_once(json.dumps({"payment_id": str(payment.id)}))

    sleep_mock.assert_not_awaited()
    webhook_mock.assert_not_awaited()


async def test_process_payment_sends_to_dlq_after_retries(monkeypatch) -> None:
    message = json.dumps({"payment_id": str(uuid.uuid4())})
    process_mock = AsyncMock(side_effect=RuntimeError("processing failed"))
    publish_mock = AsyncMock()
    sleep_mock = AsyncMock()

    monkeypatch.setattr("payment_service.consumer._process_payment_once", process_mock)
    monkeypatch.setattr("payment_service.consumer.broker.publish", publish_mock)
    monkeypatch.setattr("payment_service.consumer.asyncio.sleep", sleep_mock)
    monkeypatch.setattr(settings, "processing_max_retries", 3)

    await process_payment(message)

    assert process_mock.await_count == 3
    publish_mock.assert_awaited_once_with(message, queue=settings.payments_dlq)


async def test_handle_dead_letter_persists_payload(db_session: AsyncSession) -> None:
    payload = {"payment_id": str(uuid.uuid4()), "amount": "1.00"}
    await handle_dead_letter(json.dumps(payload))

    dead_letters = (await db_session.scalars(select(DeadLetter))).all()
    assert len(dead_letters) == 1
    assert dead_letters[0].queue == settings.payments_dlq
    assert dead_letters[0].payload == payload
