import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from payment_service.models import Outbox, OutboxStatus, Payment, PaymentStatus

pytestmark = pytest.mark.integration


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_create_payment_returns_202(
    client: AsyncClient,
    auth_headers: dict[str, str],
    payment_payload: dict,
    db_session: AsyncSession,
) -> None:
    response = await client.post(
        "/api/v1/payments",
        json=payment_payload,
        headers={**auth_headers, "Idempotency-Key": "order-1"},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == PaymentStatus.PENDING.value
    assert uuid.UUID(body["payment_id"])
    assert "created_at" in body

    payment = await db_session.get(Payment, uuid.UUID(body["payment_id"]))
    assert payment is not None
    assert payment.amount == Decimal("100.50")
    assert payment.currency.value == "RUB"
    assert payment.idempotency_key == "order-1"

    outbox_events = (await db_session.scalars(select(Outbox))).all()
    assert len(outbox_events) == 1
    assert outbox_events[0].status == OutboxStatus.PENDING
    assert outbox_events[0].payload["payment_id"] == body["payment_id"]


async def test_create_payment_requires_api_key(
    client: AsyncClient,
    payment_payload: dict,
) -> None:
    response = await client.post(
        "/api/v1/payments",
        json=payment_payload,
        headers={"Idempotency-Key": "order-1"},
    )
    assert response.status_code == 422


async def test_create_payment_requires_idempotency_key(
    client: AsyncClient,
    auth_headers: dict[str, str],
    payment_payload: dict,
) -> None:
    response = await client.post(
        "/api/v1/payments",
        json=payment_payload,
        headers=auth_headers,
    )
    assert response.status_code == 422


async def test_create_payment_rejects_empty_idempotency_key(
    client: AsyncClient,
    auth_headers: dict[str, str],
    payment_payload: dict,
) -> None:
    response = await client.post(
        "/api/v1/payments",
        json=payment_payload,
        headers={**auth_headers, "Idempotency-Key": "   "},
    )
    assert response.status_code == 400


async def test_create_payment_idempotency(
    client: AsyncClient,
    auth_headers: dict[str, str],
    payment_payload: dict,
    db_session: AsyncSession,
) -> None:
    headers = {**auth_headers, "Idempotency-Key": "same-key"}

    first = await client.post("/api/v1/payments", json=payment_payload, headers=headers)
    second = await client.post(
        "/api/v1/payments", json=payment_payload, headers=headers
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["payment_id"] == second.json()["payment_id"]

    payments = (await db_session.scalars(select(Payment))).all()
    outbox_events = (await db_session.scalars(select(Outbox))).all()
    assert len(payments) == 1
    assert len(outbox_events) == 1


async def test_get_payment(
    client: AsyncClient,
    auth_headers: dict[str, str],
    payment_payload: dict,
) -> None:
    create_response = await client.post(
        "/api/v1/payments",
        json=payment_payload,
        headers={**auth_headers, "Idempotency-Key": "get-test"},
    )
    payment_id = create_response.json()["payment_id"]

    response = await client.get(f"/api/v1/payments/{payment_id}", headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["payment_id"] == payment_id
    assert body["amount"] == "100.50"
    assert body["currency"] == "RUB"
    assert body["description"] == "Test payment"
    assert body["metadata"] == {"order_id": "123"}
    assert body["status"] == PaymentStatus.PENDING.value
    assert body["webhook_url"] == "https://example.com/webhook"
    assert body["processed_at"] is None


async def test_get_payment_not_found(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    response = await client.get(
        f"/api/v1/payments/{uuid.uuid4()}",
        headers=auth_headers,
    )
    assert response.status_code == 404
