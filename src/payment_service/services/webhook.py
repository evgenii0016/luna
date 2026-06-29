import asyncio
import logging

import httpx

from payment_service.config import settings
from payment_service.models import Payment

logger = logging.getLogger(__name__)


async def send_webhook(payment: Payment) -> bool:
    """Отправка webhook с результатом платежа (до N попыток)"""
    payload = {
        "payment_id": str(payment.id),
        "status": payment.status.value,
        "amount": str(payment.amount),
        "currency": payment.currency.value,
        "processed_at": payment.processed_at.isoformat()
        if payment.processed_at
        else None,
    }

    delay = settings.webhook_retry_base_delay
    for attempt in range(1, settings.webhook_max_retries + 1):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(payment.webhook_url, json=payload)
                response.raise_for_status()
            logger.info("Webhook delivered for payment %s", payment.id)
            return True
        except Exception as exc:
            logger.warning(
                "Webhook attempt %s/%s failed for payment %s: %s",
                attempt,
                settings.webhook_max_retries,
                payment.id,
                exc,
            )
            if attempt < settings.webhook_max_retries:
                await asyncio.sleep(delay)
                delay *= 2

    return False
