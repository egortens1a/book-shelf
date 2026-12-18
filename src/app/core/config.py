from decimal import Decimal
from functools import lru_cache
from urllib.parse import quote

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # В .env позже появятся переменные для Docker (POSTGRES_USER и т.п.),
        # которых нет в этом классе. Без ignore pydantic падает на лишних ключах.
        extra="ignore",
    )

    # БД
    database_url: str
    sql_echo: bool = False

    # Бизнес-правила
    reservation_hours: int
    loan_days: int
    max_active_reservations: int
    fine_per_day: Decimal
    fine_lost: Decimal
    subscription_price: Decimal
    subscription_days: int = 30

    # JWT. Секрет без значения по умолчанию: без него приложение не стартует.
    jwt_secret_key: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # Внутренний gRPC-сервис рекомендаций.
    recommendations_grpc_target: str = "127.0.0.1:50051"
    recommendations_timeout_seconds: float = Field(default=30.0, gt=0, le=300)

    rabbitmq_url: SecretStr | None = None
    rabbitmq_host: str | None = None
    rabbitmq_user: str = "bookshelf"
    rabbitmq_password: SecretStr | None = None
    rabbitmq_queue: str = Field(default="bookshelf.notifications", min_length=1)

    @property
    def rabbitmq_connection_url(self) -> str | None:
        if self.rabbitmq_url:
            return self.rabbitmq_url.get_secret_value()
        if self.rabbitmq_host is None:
            return None
        if not self.rabbitmq_password:
            raise ValueError("RABBITMQ_PASSWORD must be set when RABBITMQ_HOST is set")
        username = quote(self.rabbitmq_user, safe="")
        password = quote(self.rabbitmq_password.get_secret_value(), safe="")
        return f"amqp://{username}:{password}@{self.rabbitmq_host}:5672/"


@lru_cache
def get_settings() -> Settings:
    """Один экземпляр на процесс: .env читается один раз."""
    return Settings()  # type: ignore[call-arg]
