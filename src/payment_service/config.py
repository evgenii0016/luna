from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки приложения из переменных окружения"""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_key: str = "dev-api-key-change-me"
    database_url: str = "postgresql+asyncpg://payment:payment@localhost:5432/payments"
    rabbitmq_url: str = "amqp://guest:guest@localhost:5672/"

    payments_queue: str = "payments.new"
    payments_dlq: str = "payments.new.dlq"
    payments_exchange: str = "payments"

    webhook_max_retries: int = 3
    webhook_retry_base_delay: float = 1.0

    processing_max_retries: int = 3
    processing_retry_base_delay: float = 1.0

    prefetch_count: int = 10

    outbox_poll_interval: float = 1.0
    outbox_batch_size: int = 50
    outbox_max_retries: int = 5


settings = Settings()
