
from functools import lru_cache
from urllib.parse import quote

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class NotificationSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # RabbitMQ
    rabbitmq_url: SecretStr | None = None
    rabbitmq_host: str = "localhost"
    rabbitmq_user: str = "bookshelf"
    rabbitmq_password: SecretStr = SecretStr("bookshelf-dev")
    rabbitmq_queue: str = "bookshelf.notifications"

    # WebSocket-сервер
    notifications_host: str = "127.0.0.1"
    notifications_port: int = 8001

    # JWT
    jwt_secret_key: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"

    @property
    def rabbitmq_connection_url(self) -> str:
        if self.rabbitmq_url:
            return self.rabbitmq_url.get_secret_value()

        username = quote(self.rabbitmq_user, safe="")
        password = quote(
            self.rabbitmq_password.get_secret_value(),
            safe="",
        )

        return (
            f"amqp://{username}:{password}"
            f"@{self.rabbitmq_host}:5672/"
        )


@lru_cache
def get_settings() -> NotificationSettings:
    return NotificationSettings()
