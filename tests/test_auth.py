import pytest
from fastapi import HTTPException

from payment_service.auth import verify_api_key
from payment_service.config import settings


async def test_verify_api_key_accepts_valid_key() -> None:
    await verify_api_key(settings.api_key)


async def test_verify_api_key_rejects_invalid_key() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await verify_api_key("wrong-key")

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Invalid API key"
