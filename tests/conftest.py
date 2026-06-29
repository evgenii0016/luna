import os
from collections.abc import AsyncGenerator
from urllib.parse import urlparse

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# Переменные окружения должны быть заданы до импорта payment_service
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://payment:payment@localhost:5432/payments_test",
)
os.environ.setdefault("API_KEY", "test-api-key")
os.environ.setdefault("WEBHOOK_RETRY_BASE_DELAY", "0.01")
os.environ.setdefault("PROCESSING_RETRY_BASE_DELAY", "0.01")
os.environ.setdefault("OUTBOX_MAX_RETRIES", "3")

from payment_service.api.payments import router as payments_router
from payment_service.database import Base, get_session

TEST_API_KEY = os.environ["API_KEY"]


def _database_name(database_url: str) -> str:
    path = urlparse(database_url).path.lstrip("/")
    return path.split("?")[0]


def _admin_database_url(database_url: str) -> str:
    parsed = urlparse(database_url)
    return f"{parsed.scheme.replace('+asyncpg', '')}://{parsed.netloc}/postgres"


async def _ensure_database_exists(database_url: str) -> None:
    db_name = _database_name(database_url)
    admin_url = _admin_database_url(database_url)
    conn = await asyncpg.connect(admin_url)
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1",
            db_name,
        )
        if not exists:
            await conn.execute(f'CREATE DATABASE "{db_name}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session")
async def engine() -> AsyncGenerator[AsyncEngine, None]:
    database_url = os.environ["DATABASE_URL"]
    await _ensure_database_exists(database_url)

    eng = create_async_engine(database_url, echo=False)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    yield eng
    await eng.dispose()


@pytest.fixture
async def db_session(engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture(autouse=True)
async def clean_tables(engine: AsyncEngine) -> AsyncGenerator[None, None]:
    yield
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE dead_letters, outbox, payments RESTART IDENTITY CASCADE"
            )
        )


def create_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(payments_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    app = create_test_app()

    async def override_get_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_session] = override_get_session

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client

    app.dependency_overrides.clear()


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"X-API-Key": TEST_API_KEY}


@pytest.fixture
def payment_payload() -> dict:
    return {
        "amount": "100.50",
        "currency": "RUB",
        "description": "Test payment",
        "metadata": {"order_id": "123"},
        "webhook_url": "https://example.com/webhook",
    }
